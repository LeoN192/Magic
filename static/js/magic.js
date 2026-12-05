/* ============================================================
   magic.js — логика игры (минимальный интерфейс)
   Ванильный JS, без сторонних движков.
   ============================================================ */

(() => {
  "use strict";

  const DATA = window.GAME_DATA || { name: "Игрок", avatar: "", visits: 1 };

  // -------------------- Настройки игры --------------------
  const ROUND_TIME = 22;        // длительность раунда, сек
  const BOSS_CHANCE = 0.20;     // 20% появлений — босс
  const SPAWN_START = 850;      // стартовый интервал появления, мс
  const SPAWN_END = 380;        // интервал к концу раунда, мс
  const LIFE_START = 950;       // сколько аватарка видна в начале, мс
  const LIFE_END = 520;         // ...и в конце, мс
  const BOSS_LIFE_MULT = 1.15;  // босс живёт чуть дольше

  // -------------------- DOM --------------------
  const gameWrap = document.getElementById("gameWrap");
  const board = document.getElementById("board");
  const scoreEl = document.getElementById("score");
  const timerEl = document.getElementById("timer");
  const startOverlay = document.getElementById("startOverlay");
  const endOverlay = document.getElementById("endOverlay");
  const startBtn = document.getElementById("startBtn");
  const againBtn = document.getElementById("againBtn");
  const endTitle = document.getElementById("endTitle");
  const endScore = document.getElementById("endScore");
  const endPointsWord = document.getElementById("endPointsWord");
  const hammer = document.getElementById("hammer");
  const fxLayer = document.getElementById("fxLayer");

  if (!board) return;

  const holes = Array.from(board.querySelectorAll(".hole")).map((el, index) => ({
    el,
    index,
    active: false,
    boss: false,
    hit: false,
    timeout: null,
  }));

  // -------------------- Состояние --------------------
  let score = 0;
  let running = false;
  let timeLeft = ROUND_TIME;
  let endTime = 0;
  let spawnTimer = null;
  let tickTimer = null;
  let swingTimer = null;
  let audioCtx = null;
  let firstMove = false;

  // -------------------- Утилиты --------------------
  const pick = (arr) => arr[Math.floor(Math.random() * arr.length)];

  function progress() {
    return Math.min(1, Math.max(0, 1 - timeLeft / ROUND_TIME));
  }

  function pointsWord(n) {
    const n10 = n % 10;
    const n100 = n % 100;
    if (n10 === 1 && n100 !== 11) return "очко";
    if (n10 >= 2 && n10 <= 4 && (n100 < 12 || n100 > 14)) return "очка";
    return "очков";
  }

  // -------------------- Звук (Web Audio API) --------------------
  function audio() {
    if (!audioCtx) {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return null;
      audioCtx = new AC();
    }
    if (audioCtx.state === "suspended") audioCtx.resume();
    return audioCtx;
  }

  function playBonk(boss) {
    const ctx = audio();
    if (!ctx) return;
    const now = ctx.currentTime;

    // Тон с падающей высотой
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "triangle";
    osc.frequency.setValueAtTime(boss ? 300 : 520, now);
    osc.frequency.exponentialRampToValueAtTime(boss ? 65 : 120, now + 0.18);
    gain.gain.setValueAtTime(0.0001, now);
    gain.gain.exponentialRampToValueAtTime(boss ? 0.5 : 0.35, now + 0.008);
    gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.22);
    osc.connect(gain).connect(ctx.destination);
    osc.start(now);
    osc.stop(now + 0.24);

    // Короткий шумовой щелчок удара
    const len = Math.floor(ctx.sampleRate * 0.06);
    const buffer = ctx.createBuffer(1, len, ctx.sampleRate);
    const data = buffer.getChannelData(0);
    for (let i = 0; i < len; i++) {
      data[i] = (Math.random() * 2 - 1) * (1 - i / len);
    }
    const noise = ctx.createBufferSource();
    noise.buffer = buffer;
    const filter = ctx.createBiquadFilter();
    filter.type = "bandpass";
    filter.frequency.value = boss ? 500 : 900;
    const nGain = ctx.createGain();
    nGain.gain.setValueAtTime(boss ? 0.25 : 0.18, now);
    nGain.gain.exponentialRampToValueAtTime(0.0001, now + 0.06);
    noise.connect(filter).connect(nGain).connect(ctx.destination);
    noise.start(now);
    noise.stop(now + 0.07);
  }

  // -------------------- Молоток --------------------
  function onPointerMove(e) {
    hammer.style.left = e.clientX + "px";
    hammer.style.top = e.clientY + "px";
    if (!firstMove) {
      firstMove = true;
      hammer.classList.add("visible");
    }
  }

  function swing() {
    hammer.classList.remove("hit");
    void hammer.offsetWidth; // перезапуск анимации
    hammer.classList.add("hit");
    clearTimeout(swingTimer);
    swingTimer = setTimeout(() => hammer.classList.remove("hit"), 90);
  }

  // -------------------- Всплывающие «+1» / «+3» --------------------
  function showDelta(x, y, delta, boss) {
    const el = document.createElement("div");
    el.className = "score-pop" + (boss ? " boss" : "");
    el.textContent = "+" + delta;
    el.style.left = x + "px";
    el.style.top = y + "px";
    fxLayer.appendChild(el);
    setTimeout(() => el.remove(), 850);
  }

  function shakeScreen() {
    gameWrap.classList.remove("shake");
    void gameWrap.offsetWidth;
    gameWrap.classList.add("shake");
    setTimeout(() => gameWrap.classList.remove("shake"), 380);
  }

  // -------------------- Игровая логика --------------------
  function updateScore() {
    scoreEl.textContent = String(score);
  }

  function spawnMole() {
    if (!running) return;
    const free = holes.filter((h) => !h.active);
    if (!free.length) return;

    const h = pick(free);
    const boss = Math.random() < BOSS_CHANCE;

    h.active = true;
    h.boss = boss;
    h.hit = false;
    h.el.classList.add("active");
    if (boss) h.el.classList.add("boss");

    const p = progress();
    let life = LIFE_START - (LIFE_START - LIFE_END) * p;
    if (boss) life *= BOSS_LIFE_MULT;
    h.timeout = setTimeout(() => hideMole(h), life);
  }

  function hideMole(h) {
    clearTimeout(h.timeout);
    h.active = false;
    h.boss = false;
    h.hit = false;
    h.el.classList.remove("active", "boss", "hit");
  }

  function onHolePointerDown(e, h) {
    if (!running) return;
    // только левая кнопка мыши / основной тап
    if (e.button !== undefined && e.button !== 0) return;

    swing();

    if (h.hit || !h.active) return;

    h.hit = true;
    clearTimeout(h.timeout);

    const boss = h.boss;
    score += boss ? 3 : 1;
    updateScore();

    h.el.classList.add("hit");
    playBonk(boss);
    showDelta(e.clientX, e.clientY, boss ? 3 : 1, boss);
    if (boss) shakeScreen();

    setTimeout(() => hideMole(h), 280);
  }

  function scheduleSpawn() {
    if (!running) return;
    const p = progress();
    const delay = SPAWN_START - (SPAWN_START - SPAWN_END) * p;
    spawnTimer = setTimeout(() => {
      spawnMole();
      scheduleSpawn();
    }, delay);
  }

  function tick() {
    if (!running) return;
    const remaining = Math.max(0, (endTime - performance.now()) / 1000);
    timeLeft = remaining;
    const shown = Math.ceil(remaining);
    timerEl.textContent = String(shown);
    timerEl.classList.toggle("low", shown <= 5);

    if (remaining <= 0) {
      endRound();
      return;
    }
    tickTimer = setTimeout(tick, 100);
  }

  function startRound() {
    clearTimeout(spawnTimer);
    clearTimeout(tickTimer);

    holes.forEach(hideMole);
    score = 0;
    updateScore();
    timeLeft = ROUND_TIME;
    timerEl.textContent = String(ROUND_TIME);
    timerEl.classList.remove("low");
    startOverlay.classList.remove("show");
    endOverlay.classList.remove("show");

    audio(); // разблокируем звук по действию пользователя

    running = true;
    endTime = performance.now() + ROUND_TIME * 1000;
    tick();
    scheduleSpawn();
  }

  function endRound() {
    running = false;
    clearTimeout(spawnTimer);
    clearTimeout(tickTimer);
    holes.forEach(hideMole);
    timeLeft = 0;
    timerEl.textContent = "0";
    timerEl.classList.remove("low");
    showEnd();
  }

  function showEnd() {
    endTitle.textContent = "Раунд завершён";
    endScore.textContent = String(score);
    endPointsWord.textContent = pointsWord(score);
    endOverlay.classList.add("show");
  }

  // -------------------- События --------------------
  document.addEventListener("pointermove", onPointerMove, { passive: true });

  holes.forEach((h) => {
    h.el.addEventListener("pointerdown", (e) => onHolePointerDown(e, h));
  });

  board.addEventListener("contextmenu", (e) => e.preventDefault());

  startBtn.addEventListener("click", startRound);
  againBtn.addEventListener("click", startRound);

  document.addEventListener("keydown", (e) => {
    if ((e.key === "Enter" || e.key === " ") && startOverlay.classList.contains("show")) {
      e.preventDefault();
      startRound();
    }
  });

  // -------------------- Стартовое состояние --------------------
  updateScore();
  timerEl.textContent = String(ROUND_TIME);
})();
