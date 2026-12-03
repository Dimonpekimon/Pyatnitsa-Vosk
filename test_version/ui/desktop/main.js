"use strict";
/**
 * Оболочка окна Пятницы: прозрачное окно поверх всех, два вида и два режима
 * прозрачности, трей, горячие клавиши.
 *
 * Логика взята у настольного окна рабочей Пятницы 3.7 и упрощена ровно в одном
 * месте: оболочка больше **не запускает** Python и не пересылает события.
 * Мост (ui/server.py) поднимает ui/launcher.py, а страница сама читает поток
 * событий по HTTP. Оболочке осталась только «рама»: окно, трей, клавиши.
 *
 * Адрес страницы приходит в PYATNITSA_UI_URL — его печатает лаунчер.
 */

const path = require("node:path");
const fs = require("node:fs");
const { app, BrowserWindow, Menu, Tray, ipcMain, nativeImage, screen, globalShortcut } =
  require("electron");

// Аудио в оверлее не нужно, но без этого флага Chromium может «усыпить»
// requestAnimationFrame у окна без фокуса — столбики замрут на последнем кадре.
app.commandLine.appendSwitch("autoplay-policy", "no-user-gesture-required");
app.setAppUserModelId("ru.dima.pyatnitsa.v2.ui");

// Аварийный выключатель для машин, где драйвер роняет GPU-процесс.
if (process.env.PYATNITSA_DISABLE_GPU === "1") {
  app.disableHardwareAcceleration();
}

/** Адрес моста со страницей: его передаёт лаунчер. */
const UI_URL = process.env.PYATNITSA_UI_URL ?? "http://127.0.0.1:8766/";
/** Отступ окна от края экрана. */
const MARGIN = 24;
/** Полупрозрачный режим. */
const DIM_OPACITY = 0.35;
/** Размеры окна: компактный вид — только столбики, диалог — переписка. */
const SIZES = {
  compact: { width: 320, height: 168 },
  dialog: { width: 430, height: 470 },
};
/** Куда смотреть за иконкой трея (иконка живёт в рабочей версии). */
const TRAY_CANDIDATES = [
  path.join(__dirname, "..", "..", "..", "app", "desktop", "assets", "tray.png"),
  path.join(__dirname, "assets", "tray.png"),
];

const CH = {
  config: "ui:config",
  ignoreMouse: "ui:ignore-mouse",
  uiMode: "ui:mode",
  overlayMode: "ui:overlay",
  quit: "ui:quit",
};

/** @type {BrowserWindow|null} */
let win = null;
/** @type {Tray|null} */
let tray = null;
/** Режимы окна: переживают перезапуск внутри сессии. */
const prefs = { overlayMode: "normal", uiMode: "dialog" };
let quitting = false;

// ------------------------------------------------------------------ окно
function createWindow() {
  const { workArea } = screen.getPrimaryDisplay();
  const size = SIZES[prefs.uiMode];
  win = new BrowserWindow({
    width: size.width,
    height: size.height,
    x: Math.round(workArea.x + workArea.width - size.width - MARGIN),
    y: Math.round(workArea.y + workArea.height - size.height - MARGIN),
    show: false,
    frame: false, // без рамки и заголовка
    transparent: true, // фон окна прозрачный: карточка «висит» на рабочем столе
    backgroundColor: "#00000000",
    hasShadow: false, // тень Windows нарисовала бы прямоугольник
    resizable: false,
    movable: true,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    skipTaskbar: true, // оверлею не место на панели задач
    alwaysOnTop: true,
    title: "Пятница",
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
      backgroundThrottling: false,
      spellcheck: false,
    },
  });

  // 'screen-saver' — самый высокий уровень: окно остаётся поверх полноэкранных
  // приложений. Просто alwaysOnTop:true этого не даёт.
  win.setAlwaysOnTop(true, "screen-saver");
  win.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });

  win.once("ready-to-show", () => {
    win?.showInactive(); // showInactive: не отбираем фокус у активного окна
    applyOverlayMode(prefs.overlayMode);
    if (process.env.PYATNITSA_UI_DEV === "1") {
      win?.webContents.openDevTools({ mode: "detach" });
    }
  });

  win.on("closed", () => {
    win = null;
  });

  // Новых окон не бывает: внешние ссылки не должны открываться внутри оверлея.
  win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));

  void win.loadURL(UI_URL).catch((error) => {
    console.error("Страница окна не загрузилась:", error);
  });
}

function send(channel, payload) {
  if (win && !win.isDestroyed()) {
    win.webContents.send(channel, payload);
  }
}

/** Обычный режим — 100 % непрозрачности, полупрозрачный — 35 %. */
function applyOverlayMode(mode) {
  prefs.overlayMode = mode === "dim" ? "dim" : "normal";
  if (win && !win.isDestroyed()) {
    win.setOpacity(prefs.overlayMode === "dim" ? DIM_OPACITY : 1);
  }
  send(CH.overlayMode, prefs.overlayMode);
  rebuildTrayMenu();
}

/** Компактный (только столбики) ↔ диалог (история + ввод). */
function applyUiMode(mode) {
  prefs.uiMode = mode === "compact" ? "compact" : "dialog";
  if (win && !win.isDestroyed()) {
    const bounds = win.getBounds();
    const size = SIZES[prefs.uiMode];
    const { workArea } = screen.getDisplayMatching(bounds);
    // Якорь — правый нижний угол: окно растёт вверх и влево, не «убегая».
    const x = Math.min(Math.max(bounds.x + bounds.width - size.width, workArea.x),
      workArea.x + workArea.width - size.width);
    const y = Math.min(Math.max(bounds.y + bounds.height - size.height, workArea.y),
      workArea.y + workArea.height - size.height);
    win.setBounds({ x, y, width: size.width, height: size.height });
    // В диалоге человек явно хочет взаимодействовать — снимаем сквозной режим.
    if (prefs.uiMode === "dialog") {
      win.setIgnoreMouseEvents(false);
    }
  }
  send(CH.uiMode, prefs.uiMode);
  rebuildTrayMenu();
}

function toggleOverlayMode() {
  applyOverlayMode(prefs.overlayMode === "dim" ? "normal" : "dim");
}

function toggleUiMode() {
  applyUiMode(prefs.uiMode === "dialog" ? "compact" : "dialog");
}

function toggleVisible() {
  if (!win) {
    // Окно закрыли, а приложение живёт в трее — возвращаем его.
    createWindow();
    return;
  }
  if (win.isVisible()) {
    win.hide();
    return;
  }
  win.showInactive();
  win.setAlwaysOnTop(true, "screen-saver");
}

// ------------------------------------------------------------------ трей
function trayImage() {
  const file = TRAY_CANDIDATES.find((candidate) => fs.existsSync(candidate));
  if (!file) {
    return null;
  }
  const image = nativeImage.createFromPath(file);
  return image.isEmpty() ? null : image;
}

function createTray() {
  const image = trayImage();
  if (!image) {
    // Без иконки Tray на Windows бросает исключение — просто живём без трея.
    console.warn("Иконка трея не найдена: меню в трее недоступно");
    return;
  }
  tray = new Tray(image);
  tray.on("click", toggleVisible);
  rebuildTrayMenu();
}

function rebuildTrayMenu() {
  if (!tray) {
    return;
  }
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: "Показать / скрыть", click: toggleVisible },
    { type: "separator" },
    {
      label: "Обычный режим",
      type: "radio",
      checked: prefs.overlayMode === "normal",
      click: () => applyOverlayMode("normal"),
    },
    {
      label: "Полупрозрачный режим",
      type: "radio",
      checked: prefs.overlayMode === "dim",
      click: () => applyOverlayMode("dim"),
    },
    { type: "separator" },
    {
      label: "Диалог",
      type: "radio",
      checked: prefs.uiMode === "dialog",
      click: () => applyUiMode("dialog"),
    },
    {
      label: "Компактный вид",
      type: "radio",
      checked: prefs.uiMode === "compact",
      click: () => applyUiMode("compact"),
    },
    { type: "separator" },
    { label: "Прервать речь", click: () => void interrupt() },
    { type: "separator" },
    { label: "Остановить Пятницу", click: () => void shutdown() },
  ]));
  tray.setToolTip("Пятница — тестовая версия");
}

/** «Стоп» из трея и по горячей клавише: тот же маршрут, что у кнопки в окне. */
async function interrupt() {
  try {
    await fetch(new URL("/api/interrupt", UI_URL), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
      signal: AbortSignal.timeout(2000),
    });
  } catch {
    // Мост мог ещё не подняться — молчать здесь правильнее, чем пугать окном.
  }
}

/**
 * Полная остановка: просим мост выключить ассистента и закрываем окно.
 *
 * Без этого пункта «Выход» закрывал бы только оверлей, а сам ассистент
 * продолжал слушать — при запуске с ярлыка консоли нет, и остановить его было
 * бы нечем.
 */
async function shutdown() {
  try {
    await fetch(new URL("/api/quit", UI_URL), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
      signal: AbortSignal.timeout(2000),
    });
  } catch {
    // Ассистент уже остановлен или мост недоступен — всё равно выходим.
  }
  app.quit();
}

function registerShortcuts() {
  const bind = (accelerator, action) => {
    if (!globalShortcut.register(accelerator, action)) {
      console.warn(`Горячая клавиша занята: ${accelerator}`);
    }
  };
  bind("Control+Alt+J", toggleOverlayMode);
  bind("Control+Alt+U", toggleUiMode);
  bind("Control+Alt+Space", () => void interrupt());
  bind("Control+Alt+Q", () => void shutdown());
}

// ------------------------------------------------------------------ IPC
function registerIpc() {
  ipcMain.handle(CH.config, () => ({
    apiBase: UI_URL,
    overlayMode: prefs.overlayMode,
    uiMode: prefs.uiMode,
  }));
  // Самый частый вызов: приходит на каждое движение мыши.
  ipcMain.on(CH.ignoreMouse, (_event, raw) => {
    if (!win || win.isDestroyed()) {
      return;
    }
    win.setIgnoreMouseEvents(raw === true, { forward: true });
  });
  ipcMain.on(CH.uiMode, (_event, raw) => applyUiMode(raw));
  ipcMain.on(CH.overlayMode, (_event, raw) => applyOverlayMode(raw));
  ipcMain.on(CH.quit, () => app.quit());
}

// ------------------------------------------------------------------ запуск
if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", () => {
    // Второй запуск ярлыка — это просьба показать окно. Если его закрыли
    // (а приложение осталось в трее), создаём заново.
    if (!win) {
      createWindow();
      return;
    }
    win.showInactive();
    win.setAlwaysOnTop(true, "screen-saver");
  });

  void app.whenReady().then(() => {
    registerIpc();
    createWindow();
    createTray();
    registerShortcuts();
    console.log(`Окно Пятницы: ${UI_URL}`);
  });
}

app.on("window-all-closed", () => {
  // Закрыли окно — приложение остаётся в трее: ассистент работает, окно можно
  // вернуть из трея или повторным запуском ярлыка. Совсем выходим только если
  // трея нет (тогда возвращать окно было бы нечем).
  if (!tray) {
    app.quit();
  }
});

// Слабый драйвер видеокарты иногда роняет renderer при создании GL-контекста.
// Один раз перезапускаемся в программном режиме.
app.on("render-process-gone", (_event, _contents, details) => {
  if (quitting) {
    return;
  }
  const alreadySoftware = process.argv.includes("--disable-gpu");
  if (!alreadySoftware && details.reason === "crashed") {
    console.warn("Renderer упал — перезапуск с --disable-gpu");
    app.relaunch({ args: [...process.argv.slice(1), "--disable-gpu"] });
    app.exit(0);
  }
});

app.on("before-quit", () => {
  quitting = true;
  globalShortcut.unregisterAll();
});
