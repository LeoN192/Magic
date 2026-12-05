"""
app.py — Flask-приложение «сайт-визитка + раздел Magic».

Маршруты:
    /                       — страница «О себе»
    /login                  — экран входа (Яндекс ID + демо-режим)
    /login/yandex           — редирект на Яндекс OAuth
    /auth/yandex/callback   — обработка ответа Яндекса
    /login/demo             — вход в демо-режиме (без OAuth)
    /magic                  — игра (только после входа)
    /logout                 — выход

Конфигурация берётся из переменных окружения (см. .env.example):
    CLIENT_ID, CLIENT_SECRET, REDIRECT_URI, SECRET_KEY
"""

import os
import secrets
from datetime import timedelta
from functools import wraps
from hashlib import sha256
from urllib.parse import urlencode

import requests
from dotenv import load_dotenv
from flask import (
    Flask,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

# Загружаем переменные из .env рядом с app.py (если файл есть)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

# ---------------------------------------------------------------------------
# Конфигурация
# ---------------------------------------------------------------------------
app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY", "dev-secret-key-change-me"),
    CLIENT_ID=os.environ.get("CLIENT_ID", ""),
    CLIENT_SECRET=os.environ.get("CLIENT_SECRET", ""),
    REDIRECT_URI=os.environ.get(
        "REDIRECT_URI", "http://localhost:5000/auth/yandex/callback"
    ),
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
)

# За прокси (Render и т. п.) доверяем заголовкам X-Forwarded-*,
# чтобы внешние ссылки и редиректы строились с https.
if os.environ.get("TRUST_PROXY") == "1":
    from werkzeug.middleware.proxy_fix import ProxyFix

    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

# На HTTPS-домене cookie сессии отправляется только по HTTPS.
if app.config["REDIRECT_URI"].startswith("https://"):
    app.config.update(
        SESSION_COOKIE_SECURE=True,
        SESSION_COOKIE_SAMESITE="Lax",
    )

if app.config["SECRET_KEY"] == "dev-secret-key-change-me":
    app.logger.warning(
        "SECRET_KEY не задан — используется dev-ключ. "
        "Для продакшена задайте SECRET_KEY в переменных окружения."
    )

# Адреса Яндекса
YANDEX_AUTH_URL = "https://oauth.yandex.ru/authorize"
YANDEX_TOKEN_URL = "https://oauth.yandex.ru/token"
YANDEX_INFO_URL = "https://login.yandex.ru/info"
YANDEX_AVATAR_URL = "https://avatars.yandex.net/get-yapic/{avatar_id}/islands-200"

# Локальные аватары (используются в демо-режиме и как fallback)
FALLBACK_AVATARS = [
    {"file": "img/avatars/cat.svg", "label": "Кот в очках"},
    {"file": "img/avatars/robot.svg", "label": "Робот"},
    {"file": "img/avatars/alien.svg", "label": "Пришелец"},
    {"file": "img/avatars/potato.svg", "label": "Картошка"},
    {"file": "img/avatars/cactus.svg", "label": "Кактус"},
    {"file": "img/avatars/ninja.svg", "label": "Ниндзя"},
]
FALLBACK_FILES = {a["file"] for a in FALLBACK_AVATARS}


# ---------------------------------------------------------------------------
# Вспомогательные функции
# ---------------------------------------------------------------------------
def yandex_enabled() -> bool:
    """Настроен ли OAuth через Яндекс."""
    return bool(app.config["CLIENT_ID"] and app.config["CLIENT_SECRET"])


def pick_fallback_avatar(name: str) -> str:
    """Детерминированно выбираем смешной аватар по имени."""
    idx = int(sha256(name.encode("utf-8")).hexdigest(), 16) % len(FALLBACK_AVATARS)
    return FALLBACK_AVATARS[idx]["file"]


def resolve_avatar(avatar: str) -> str:
    """Превращаем сохранённое значение в готовый URL.

    В сессии может лежать либо полный http(s)-URL (Яндекс), либо путь к
    локальному файлу внутри static/.
    """
    if avatar and avatar.startswith(("http://", "https://")):
        return avatar
    if avatar not in FALLBACK_FILES:
        avatar = FALLBACK_AVATARS[0]["file"]
    return url_for("static", filename=avatar)


def set_user(name: str, avatar: str) -> None:
    """Сохраняем пользователя в сессии."""
    session.permanent = True
    session["user_name"] = name
    session["user_avatar"] = avatar
    session.setdefault("visits", 0)


def login_required(view):
    """Пускать только вошедших пользователей."""

    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_name" not in session:
            flash("Сначала войдите, чтобы продолжить.", "warning")
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)

    return wrapped


# ---------------------------------------------------------------------------
# Главная страница «О себе»
# ---------------------------------------------------------------------------
@app.route("/")
def index():
    return render_template("index.html")


# ---------------------------------------------------------------------------
# Вход
# ---------------------------------------------------------------------------
@app.route("/login")
def login():
    return render_template(
        "login.html",
        yandex_enabled=yandex_enabled(),
        fallback_avatars=FALLBACK_AVATARS,
    )


@app.route("/login/yandex")
def login_yandex():
    """Отправляем пользователя на страницу авторизации Яндекса."""
    if not yandex_enabled():
        flash(
            "Яндекс ID не настроен. Используйте демо-режим.",
            "warning",
        )
        return redirect(url_for("login"))

    state = secrets.token_urlsafe(24)
    session["oauth_state"] = state
    session["oauth_next"] = request.args.get("next") or url_for("magic")

    params = {
        "response_type": "code",
        "client_id": app.config["CLIENT_ID"],
        "redirect_uri": app.config["REDIRECT_URI"],
        "state": state,
    }
    return redirect(f"{YANDEX_AUTH_URL}?{urlencode(params)}")


@app.route("/auth/yandex/callback")
def yandex_callback():
    """Обрабатываем ответ Яндекса: меняем code на токен и читаем профиль."""
    # Пользователь мог отказаться от доступа
    if request.args.get("error"):
        flash("Вход через Яндекс отменён.", "warning")
        return redirect(url_for("login"))

    state = request.args.get("state", "")
    expected_state = session.pop("oauth_state", None)
    if not expected_state or not secrets.compare_digest(state, expected_state):
        flash("Ошибка проверки состояния. Попробуйте войти ещё раз.", "danger")
        return redirect(url_for("login"))

    code = request.args.get("code")
    if not code:
        flash("Яндекс не вернул код авторизации.", "danger")
        return redirect(url_for("login"))

    try:
        token_resp = requests.post(
            YANDEX_TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": app.config["CLIENT_ID"],
                "client_secret": app.config["CLIENT_SECRET"],
            },
            timeout=10,
        )
        token_resp.raise_for_status()
        access_token = token_resp.json().get("access_token")
        if not access_token:
            raise ValueError("Нет access_token в ответе")

        info_resp = requests.get(
            YANDEX_INFO_URL,
            params={"format": "json"},
            headers={"Authorization": f"OAuth {access_token}"},
            timeout=10,
        )
        info_resp.raise_for_status()
        info = info_resp.json()
    except (requests.RequestException, ValueError) as exc:
        app.logger.warning("Ошибка OAuth Яндекса: %s", exc)
        flash("Не удалось получить данные от Яндекса. Попробуйте демо-режим.", "danger")
        return redirect(url_for("login"))

    name = (
        info.get("real_name")
        or info.get("display_name")
        or info.get("login")
        or "Пользователь Яндекса"
    )

    avatar_id = info.get("avatar_id")
    if avatar_id and not info.get("is_avatar_empty"):
        avatar = YANDEX_AVATAR_URL.format(avatar_id=avatar_id)
    else:
        avatar = pick_fallback_avatar(name)

    set_user(name, avatar)

    next_url = session.pop("oauth_next", None) or url_for("magic")
    return redirect(next_url)


@app.route("/login/demo", methods=["POST"])
def login_demo():
    """Вход без OAuth: имя + один из тестовых аватаров."""
    name = (request.form.get("name") or "").strip()
    if not name:
        name = "Таинственный гость"
    name = name[:40]

    avatar = request.form.get("avatar", "")
    if avatar not in FALLBACK_FILES:
        avatar = pick_fallback_avatar(name)

    set_user(name, avatar)
    return redirect(url_for("magic"))


@app.route("/logout")
def logout():
    session.clear()
    flash("Вы вышли из аккаунта.", "info")
    return redirect(url_for("index"))


# ---------------------------------------------------------------------------
# Игра
# ---------------------------------------------------------------------------
@app.route("/magic")
@login_required
def magic():
    # Счётчик визитов в игру (хранится в сессии)
    session["visits"] = session.get("visits", 0) + 1

    return render_template(
        "magic.html",
        user_name=session["user_name"],
        avatar_url=resolve_avatar(session.get("user_avatar", "")),
        visits=session["visits"],
    )


# ---------------------------------------------------------------------------
# Запуск
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    debug = os.environ.get("FLASK_DEBUG", "1") == "1"
    app.run(host="0.0.0.0", port=port, debug=debug)
