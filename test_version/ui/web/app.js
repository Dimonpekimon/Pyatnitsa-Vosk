/**
 * Пятница — окно ассистента (клиентская часть).
 *
 * Модуль один, но разбит на четыре независимых слоя, чтобы правка одного не
 * ломала остальные:
 *
 *   api        — HTTP-запросы к мосту (текст, стоп, сброс, звук);
 *   stream     — поток событий SSE с переподключением;
 *   viz        — столбики уровня звука на canvas;
 *   ui         — состояние окна: подписи, цвета, подсказка, сообщения.
 *
 * Состояния и их цвета (требование заказчика, см. app.css):
 *   idle      — фиолетовый: ждёт оклика «Пятница»;
 *   listening — синий: слушает команду;
 *   thinking  — жёлтый: обращается к нейросети;
 *   speaking  — зелёный: говорит.
 */
(() => {
  "use strict";

  // ==================================================================
  //  КОНСТАНТЫ
  // ==================================================================
  /** Подписи состояний. Ключи совпадают со State в voice/pipeline.py. */
  const LABELS = {
    idle: "ЖДУ ОКЛИКА",
    listening: "СЛУШАЮ",
    thinking: "ДУМАЮ",
    speaking: "ГОВОРЮ",
    stopped: "ОСТАНОВЛЕНО",
    loading: "ЗАГРУЗКА",
    off: "НЕТ СВЯЗИ",
  };

  /** Классы темы на .app — по одному на состояние. */
  const THEMES = ["state-idle", "state-listening", "state-thinking",
    "state-speaking", "state-loading", "state-off"];

  /** Через сколько гаснут столбики, если события уровня перестали приходить. */
  const LEVEL_TTL_MS = 260;
  /** Плавность столбиков: доля пути до цели за кадр. */
  const EASING = 0.22;
  /** Минимальная высота столбика: в тишине они образуют пунктирную линию. */
  const BAR_MIN_PX = 2;
  /** Ширина столбика и промежуток между ними. */
  const BAR_W = 2;
  const BAR_GAP = 6;
  /** Пределы числа столбиков: на узком окне их не должно стать «частоколом». */
  const BAR_MIN = 14;
  const BAR_MAX = 56;

  /** Правила, которые раскрывает кнопка «?» рядом с подсказкой. */
  const RULES = [
    "Скажите «Пятница» и команду одной фразой: «Пятница, который час». Обращение и команда могут быть одной фразой.",
    "После ответа 6 секунд можно говорить без оклика — каждая реплика продлевает это окно.",
    "В окне жду команды и продолжения («а завтра?», «ещё громче»). Посторонняя фраза закрывает окно.",
    "Сказали только «Пятница» — отвечу «Слушаю, сэр» и подожду команду 5 секунд.",
    "Тишина до конца окна или слово «хватит» — окно закрывается, снова нужен оклик.",
    "Кнопки: ➤ отправить, ■ прервать ответ, динамик — озвучка, ↺ сбросить контекст.",
  ];

  // ==================================================================
  //  ЭЛЕМЕНТЫ
  // ==================================================================
  const el = {
    app: document.getElementById("app"),
    card: document.getElementById("card"),
    viz: document.getElementById("viz"),
    dot: document.getElementById("dot"),
    stateLabel: document.getElementById("stateLabel"),
    badge: document.getElementById("badge"),
    cue: document.getElementById("cue"),
    cueText: document.getElementById("cueText"),
    cueCompact: document.getElementById("cueCompact"),
    cueCompactText: document.getElementById("cueCompactText"),
    cueHelp: document.getElementById("cueHelp"),
    cueRules: document.getElementById("cueRules"),
    messages: document.getElementById("messages"),
    typing: document.getElementById("typing"),
    input: document.getElementById("input"),
    send: document.getElementById("send"),
    stop: document.getElementById("stop"),
    mute: document.getElementById("mute"),
    reset: document.getElementById("reset"),
    expand: document.getElementById("expand"),
    toolDim: document.getElementById("toolDim"),
  };

  /** Оболочка Electron, если окно открыто в ней (в браузере её нет). */
  const shell = window.pyatnitsa ?? null;

  // ==================================================================
  //  СОСТОЯНИЕ ОКНА
  // ==================================================================
  const state = {
    name: "loading",
    wakeRequired: true,
    followUpLeft: 0,
    muted: false,
    voice: true,
    core: true,
    compact: false,
    dim: false,
  };

  // ==================================================================
  //  API
  // ==================================================================
  const api = {
    /**
     * POST на мост.
     * @param {string} path
     * @param {object} [body]
     * @returns {Promise<{ok: boolean, error?: string, muted?: boolean}>}
     */
    async post(path, body = {}) {
      try {
        const response = await fetch(path, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
        const data = await response.json().catch(() => ({}));
        if (response.ok && data.ok !== false) {
          return { ok: true, ...data };
        }
        return { ok: false, error: data.error ?? `HTTP ${response.status}` };
      } catch (error) {
        return { ok: false, error: error instanceof Error ? error.message : String(error) };
      }
    },

    /** @returns {Promise<object|null>} */
    async snapshot() {
      try {
        const response = await fetch("/api/state", { cache: "no-store" });
        return response.ok ? await response.json() : null;
      } catch {
        return null;
      }
    },
  };

  // ==================================================================
  //  ВИЗУАЛИЗАТОР
  // ==================================================================
  const viz = {
    ctx: el.viz.getContext("2d"),
    dpr: 1,
    width: 0,
    height: 0,
    bars: [],
    level: 0,
    lastLevelAt: 0,
    color: "#8f7bff",
    speaking: false,

    /** Пересчитывает размеры холста под окно и devicePixelRatio. */
    resize() {
      const box = el.viz.getBoundingClientRect();
      this.dpr = Math.min(window.devicePixelRatio || 1, 2);
      this.width = Math.max(1, box.width);
      this.height = Math.max(1, box.height);
      el.viz.width = Math.round(this.width * this.dpr);
      el.viz.height = Math.round(this.height * this.dpr);
      this.ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);

      const count = Math.max(BAR_MIN, Math.min(BAR_MAX,
        Math.floor((this.width - 20) / (BAR_W + BAR_GAP))));
      if (this.bars.length !== count) {
        // У каждого столбика свой характер: без разброса частот картинка
        // выглядит как один прямоугольник, а не как спектр.
        this.bars = Array.from({ length: count }, (_, index) => ({
          value: 0,
          phase: (index / count) * Math.PI * 2,
          speed: 0.7 + ((index * 37) % 100) / 140,
          gain: 0.55 + 0.45 * Math.sin((index / count) * Math.PI),
        }));
      }
    },

    /** @param {number} value уровень 0…1 из события level */
    setLevel(value) {
      this.level = Math.max(0, Math.min(1, Number(value) || 0));
      this.lastLevelAt = performance.now();
    },

    /** Цвет состояния берётся из CSS: один источник правды для точки и столбиков. */
    refreshColor() {
      const value = getComputedStyle(el.app).getPropertyValue("--state").trim();
      if (value) {
        this.color = value;
      }
    },

    /** Один кадр: сглаживание, затухание, отрисовка. */
    frame(now) {
      // События уровня перестали приходить (тишина, пауза) — гасим плавно.
      if (now - this.lastLevelAt > LEVEL_TTL_MS) {
        this.level *= 0.9;
      }
      // Пока ассистент говорит, микрофон молчит: рисуем мягкую пульсацию,
      // иначе окно выглядело бы «мёртвым» во время ответа.
      const pulse = this.speaking
        ? 0.28 + 0.16 * Math.sin(now / 180)
        : 0;
      const source = Math.max(this.level, pulse);

      const { ctx } = this;
      ctx.clearRect(0, 0, this.width, this.height);
      const center = this.height / 2;
      const total = this.bars.length * (BAR_W + BAR_GAP) - BAR_GAP;
      const left = (this.width - total) / 2;
      const amplitude = Math.max(4, this.height * 0.42);

      for (let index = 0; index < this.bars.length; index += 1) {
        const bar = this.bars[index];
        const flutter = 0.72 + 0.28 * Math.sin(now / 420 * bar.speed + bar.phase);
        const target = source * bar.gain * flutter;
        bar.value += (target - bar.value) * EASING;

        const height = Math.max(BAR_MIN_PX, bar.value * amplitude * 2);
        const alpha = 0.3 + 0.7 * Math.min(1, bar.value * 1.6);
        ctx.globalAlpha = alpha;
        ctx.fillStyle = this.color;
        const x = left + index * (BAR_W + BAR_GAP);
        this.roundRect(x, center - height / 2, BAR_W, height, BAR_W / 2);
        ctx.fill();
      }
      ctx.globalAlpha = 1;
      requestAnimationFrame((time) => this.frame(time));
    },

    /**
     * Прямоугольник со скруглением: ctx.roundRect есть не во всех Chromium,
     * а рисовать «квадратные» столбики — значит потерять вид образца.
     */
    roundRect(x, y, width, height, radius) {
      const { ctx } = this;
      const r = Math.min(radius, width / 2, height / 2);
      ctx.beginPath();
      ctx.moveTo(x + r, y);
      ctx.lineTo(x + width - r, y);
      ctx.arcTo(x + width, y, x + width, y + r, r);
      ctx.lineTo(x + width, y + height - r);
      ctx.arcTo(x + width, y + height, x + width - r, y + height, r);
      ctx.lineTo(x + r, y + height);
      ctx.arcTo(x, y + height, x, y + height - r, r);
      ctx.lineTo(x, y + r);
      ctx.arcTo(x, y, x + r, y, r);
      ctx.closePath();
    },
  };

  // ==================================================================
  //  СООБЩЕНИЯ
  // ==================================================================
  const messages = {
    /** @type {Set<string>} уже показанные события — защита от дублей replay */
    seen: new Set(),

    /**
     * Добавляет реплику.
     * @param {"user"|"assistant"|"system"} role
     * @param {string} text
     */
    add(role, text) {
      const value = (text ?? "").toString().trim();
      if (!value) {
        return;
      }
      const node = document.createElement("div");
      node.className = `msg msg--${role}`;

      const label = document.createElement("div");
      label.className = "msg__role";
      label.textContent = role === "user" ? "Вы"
        : role === "assistant" ? "Пятница" : "Система";

      const body = document.createElement("div");
      body.className = "msg__text";
      body.textContent = value;

      node.append(label, body);
      el.messages.append(node);
      // Индикатор «печатает…» всегда последний: append переносит узел, а не
      // копирует, поэтому отдельной вставки не нужно.
      el.messages.append(el.typing);
      // Прокрутка вниз: новая реплика должна быть видна без действий человека.
      el.messages.scrollTop = el.messages.scrollHeight;
    },

    /** Приветственная подсказка, пока в окне пусто. */
    ensureHint() {
      // Индикатор «печатает…» — тоже элемент ленты, но подсказкой не считается.
      if (el.messages.querySelector(".msg:not(.msg--typing)")) {
        return;
      }
      if (document.getElementById("hint")) {
        return;
      }
      const hint = document.createElement("p");
      hint.className = "hint";
      hint.id = "hint";
      hint.textContent = "Скажите «Пятница…» или напишите здесь. "
        + "Столбики наверху показывают уровень звука.";
      el.messages.insertBefore(hint, el.typing);
    },

    /** Убирает подсказку, когда появилась первая настоящая реплика. */
    dropHint() {
      document.getElementById("hint")?.remove();
    },

    /**
     * Восстанавливает историю после переподключения.
     * @param {Array<object>} items события шины
     */
    replay(items) {
      if (!Array.isArray(items)) {
        return;
      }
      el.messages.replaceChildren();
      // Индикатор живёт в той же ленте — после очистки возвращаем его на место.
      el.messages.append(el.typing);
      this.seen.clear();
      for (const event of items) {
        this.applyEvent(event, true);
      }
      if (el.messages.childElementCount <= 1) {
        this.ensureHint();
      }
    },

    /**
     * Показывает одно событие шины, если оно про реплику.
     * @param {object} event
     * @param {boolean} replaying — восстановление истории, без анимации
     */
    applyEvent(event, replaying = false) {
      const key = `${event.type}:${event.seq}`;
      if (!replaying && this.seen.has(key)) {
        return;
      }
      this.seen.add(key);

      if (event.type === "heard" && event.text) {
        this.dropHint();
        this.add("user", event.text);
      } else if (event.type === "answer" && event.text) {
        // Ответ пришёл — «печатает…» больше не нужно, даже если состояние
        // сменится на «говорю» на несколько миллисекунд позже.
        el.typing.hidden = true;
        this.add("assistant", event.text);
      } else if (event.type === "system" && event.text) {
        this.dropHint();
        this.add("system", event.text);
      }
    },
  };

  // ==================================================================
  //  ОТРИСОВКА СОСТОЯНИЯ
  // ==================================================================
  /** Применяет тему (цвет точки, подписи, подсветки). */
  function applyTheme(name) {
    const theme = `state-${name}`;
    for (const candidate of THEMES) {
      el.app.classList.toggle(candidate, candidate === theme);
    }
    viz.refreshColor();
  }

  /** Подпись состояния: в окне продолжения «жду» превращается в «слушаю». */
  function labelFor(name) {
    if (name === "idle" && !state.wakeRequired) {
      return LABELS.listening;
    }
    return LABELS[name] ?? LABELS.loading;
  }

  /** Текст подсказки под заголовком. */
  function cueText() {
    if (!state.voice) {
      return "Микрофон выключен — пишите в поле ниже.";
    }
    switch (state.name) {
      case "listening":
        return "Слушаю команду…";
      case "thinking":
        return "Обращаюсь к нейросети…";
      case "speaking":
        return "Говорю. «Стоп» — прервать.";
      case "stopped":
        return "Голос остановлен — пишите в поле ниже.";
      default:
        break;
    }
    if (state.wakeRequired) {
      return "Сейчас нужен оклик: «Пятница, …» — дальше можно без него.";
    }
    const left = Math.max(0, Math.ceil(state.followUpLeft));
    return `Можно без оклика — ещё ${left} с. Говорите сразу.`;
  }

  /** Короткий текст для компактного вида: пилюля не должна занимать пол-окна. */
  function cueShort() {
    if (!state.voice) {
      return "Только текст";
    }
    switch (state.name) {
      case "listening":
        return "Слушаю";
      case "thinking":
        return "Думаю";
      case "speaking":
        return "Говорю";
      case "stopped":
        return "Остановлено";
      default:
        break;
    }
    if (state.wakeRequired) {
      return "Жду оклика";
    }
    return `Без оклика · ${Math.max(0, Math.ceil(state.followUpLeft))} с`;
  }

  /** Перерисовывает всё, что зависит от состояния. */
  function render() {
    applyTheme(state.name);
    el.stateLabel.textContent = labelFor(state.name);
    el.cueText.textContent = cueText();
    el.cueCompactText.textContent = cueShort();
    const open = state.name === "idle" && !state.wakeRequired;
    el.cue.classList.toggle("cue--open", open);
    el.cueCompact.classList.toggle("cue--open", open);

    // «Печатает…» — пока думает нейросеть. Ответ придёт событием answer, и
    // индикатор исчезнет сам: он живёт ровно столько, сколько состояние.
    const typing = state.name === "thinking";
    if (typing !== !el.typing.hidden) {
      el.typing.hidden = !typing;
      if (typing) {
        el.messages.append(el.typing);
        el.messages.scrollTop = el.messages.scrollHeight;
      }
    }

    // Кнопка «стоп» активна только когда есть что прерывать.
    el.stop.disabled = !(state.name === "thinking" || state.name === "speaking");
    el.mute.classList.toggle("btn--off", state.muted);
    el.mute.title = state.muted ? "Озвучка выключена" : "Озвучка включена";
    el.mute.setAttribute("aria-pressed", String(state.muted));

    // Значок справа от подписи: то, что человек должен знать сразу.
    const badges = [];
    if (!state.core) {
      badges.push(["Ядро не на связи", true]);
    }
    if (!state.voice) {
      badges.push(["без микрофона", false]);
    }
    if (badges.length === 0) {
      el.badge.hidden = true;
    } else {
      const [text, warn] = badges[0];
      el.badge.hidden = false;
      el.badge.textContent = text;
      el.badge.classList.toggle("badge--warn", warn);
    }
    viz.speaking = state.name === "speaking";
  }

  /**
   * Применяет поля состояния из события или снимка /api/state.
   * @param {object} payload
   */
  function applyState(payload) {
    if (!payload) {
      return;
    }
    if (typeof payload.state === "string") {
      state.name = payload.state;
    }
    if (typeof payload.wake_required === "boolean") {
      state.wakeRequired = payload.wake_required;
    }
    if (typeof payload.follow_up_left === "number") {
      state.followUpLeft = payload.follow_up_left;
    }
    if (typeof payload.muted === "boolean") {
      state.muted = payload.muted;
    }
    if (typeof payload.voice === "boolean") {
      state.voice = payload.voice;
    }
    if (typeof payload.core === "boolean") {
      state.core = payload.core;
    }
    render();
  }

  // ==================================================================
  //  ПОТОК СОБЫТИЙ
  // ==================================================================
  const stream = {
    source: null,

    start() {
      this.stop();
      const source = new EventSource("/api/stream");
      this.source = source;

      source.onopen = () => {
        el.badge.hidden = true;
        render();
      };

      source.onerror = () => {
        // EventSource переподключается сам; окно показывает правду: связи нет.
        state.name = "off";
        state.wakeRequired = true;
        render();
      };

      source.onmessage = (message) => {
        let event;
        try {
          event = JSON.parse(message.data);
        } catch {
          return;
        }
        this.handle(event);
      };
    },

    stop() {
      this.source?.close();
      this.source = null;
    },

    /** @param {object} event */
    handle(event) {
      switch (event.type) {
        case "hello":
          applyState(event);
          break;
        case "replay":
          messages.replay(event.items);
          break;
        case "state":
          applyState(event);
          break;
        case "level":
          viz.setLevel(event.level);
          break;
        case "mute":
          state.muted = Boolean(event.muted);
          render();
          break;
        case "heard":
        case "answer":
        case "system":
          messages.applyEvent(event);
          break;
        default:
          break;
      }
    },
  };

  // ==================================================================
  //  ДЕЙСТВИЯ
  // ==================================================================
  /** Отправляет набранную команду. */
  async function send() {
    const text = el.input.value.trim();
    if (!text) {
      return;
    }
    el.input.value = "";
    const result = await api.post("/api/message", { text });
    if (!result.ok) {
      messages.add("system", result.error === "busy"
        ? "Занята прошлой репликой — повторите через секунду."
        : `Не отправлено: ${result.error}`);
    }
  }

  /**
   * Над интерактивным ли элементом курсор.
   * @param {MouseEvent} event
   * @returns {boolean}
   */
  function isInteractive(event) {
    if (!state.compact) {
      return true; // в диалоге интерактивно всё окно
    }
    const rect = el.expand.getBoundingClientRect();
    const pad = 2; // курсор чуть мимо кнопки — всё ещё «попал»
    return event.clientX >= rect.left - pad && event.clientX <= rect.right + pad
      && event.clientY >= rect.top - pad && event.clientY <= rect.bottom + pad;
  }

  /**
   * Переключает вид окна.
   * @param {boolean} compact — только столбики
   * @param {boolean} notifyShell — сообщить оболочке (она меняет размер окна)
   */
  function setMode(compact, notifyShell) {
    state.compact = compact;
    el.app.classList.toggle("app--compact", compact);
    el.app.classList.toggle("app--dialog", !compact);
    if (notifyShell) {
      shell?.setUiMode(compact ? "compact" : "dialog");
    }
    // Диалог всегда интерактивен: иначе первая же попытка напечатать уходила
    // бы на рабочий стол под окном.
    if (!compact) {
      shell?.setIgnoreMouse(false);
    }
  }

  /**
   * Переключает прозрачность окна.
   * @param {boolean} dim
   * @param {boolean} notifyShell
   */
  function setDim(dim, notifyShell) {
    state.dim = dim;
    el.app.classList.toggle("app--dim", dim);
    el.toolDim.classList.toggle("tool--on", dim);
    if (notifyShell) {
      shell?.setOverlayMode(dim ? "dim" : "normal");
    }
  }

  /** Кнопка «⤢»: компактный вид ↔ диалог. */
  function toggleMode() {
    setMode(!state.compact, true);
  }

  // ==================================================================
  //  ПРИВЯЗКА
  // ==================================================================
  function bind() {
    el.send.addEventListener("click", () => void send());
    el.input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        void send();
      }
    });
    el.stop.addEventListener("click", () => void api.post("/api/interrupt"));
    el.reset.addEventListener("click", () => void api.post("/api/reset"));
    el.mute.addEventListener("click", async () => {
      const result = await api.post("/api/mute", { muted: !state.muted });
      if (result.ok && typeof result.muted === "boolean") {
        state.muted = result.muted;
        render();
      }
    });
    el.expand.addEventListener("click", toggleMode);
    el.toolDim.addEventListener("click", () => setDim(!state.dim, true));

    el.cueHelp.addEventListener("click", () => {
      const opened = el.cueRules.hidden;
      el.cueRules.hidden = !opened;
      el.cueHelp.classList.toggle("cue__help--on", opened);
    });

    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        void api.post("/api/interrupt");
      }
    });

    // Electron: клики «сквозь» окно, пока курсор над неинтерактивной частью.
    // Без этого компактный вид перехватывал бы мышь у рабочего стола.
    if (shell) {
      // В компактном виде интерактивен только уголок «развернуть»: считаем по
      // координатам, потому что при сквозных кликах события приходят как
      // движения, и target у них — сама страница, а не кнопка.
      document.addEventListener("mousemove", (event) => {
        shell.setIgnoreMouse(!isInteractive(event));
      });
      // Режим могли переключить из трея или горячей клавишей: окно уже другого
      // размера, и страница обязана показать то же, что видит оболочка.
      shell.onUiMode?.((mode) => setMode(mode === "compact", false));
      shell.onOverlayMode?.((mode) => setDim(mode === "dim", false));
    }

    window.addEventListener("resize", () => viz.resize());
  }

  // ==================================================================
  //  СТАРТ
  // ==================================================================
  async function init() {
    if (!shell) {
      document.body.classList.add("web");
    }
    // Обратный отсчёт окна продолжения считаем сами: сервер присылает только
    // момент перехода, а «ещё 4 с» должно уменьшаться каждую секунду.
    setInterval(() => {
      if (state.name === "idle" && !state.wakeRequired && state.followUpLeft > 0) {
        state.followUpLeft = Math.max(0, state.followUpLeft - 0.25);
        if (state.followUpLeft === 0) {
          state.wakeRequired = true;
        }
        render();
      }
    }, 250);

    for (const rule of RULES) {
      const item = document.createElement("li");
      item.textContent = rule;
      el.cueRules.append(item);
    }

    viz.resize();
    viz.refreshColor();
    requestAnimationFrame((time) => viz.frame(time));
    bind();

    const snapshot = await api.snapshot();
    if (snapshot) {
      applyState(snapshot);
    } else {
      state.name = "off";
    }
    messages.ensureHint();
    stream.start();
    el.input.focus();
  }

  void init();
})();
