"use strict";
/**
 * Мост в страницу окна.
 *
 * Странице доступны только пять действий оболочки — и ни одного узла Node.
 * Всё остальное (команды, стоп, сброс) страница делает сама через HTTP-мост,
 * поэтому расширять этот список не нужно.
 */
const { contextBridge, ipcRenderer } = require("electron");

/** Каналы IPC. Один список на две стороны: опечатка не «теряет» вызов молча. */
const CH = {
  config: "ui:config",
  ignoreMouse: "ui:ignore-mouse",
  uiMode: "ui:mode",
  overlayMode: "ui:overlay",
  quit: "ui:quit",
};

contextBridge.exposeInMainWorld("pyatnitsa", {
  /** Настройки окна: адрес моста и текущие режимы. */
  getConfig: () => ipcRenderer.invoke(CH.config),
  /** Пропускать ли клики мимо окна (компактный вид поверх рабочего стола). */
  setIgnoreMouse: (value) => ipcRenderer.send(CH.ignoreMouse, Boolean(value)),
  /** Компактный вид ↔ диалог. */
  setUiMode: (mode) => ipcRenderer.send(CH.uiMode, mode === "dialog" ? "dialog" : "compact"),
  /** Обычная непрозрачность ↔ полупрозрачный режим. */
  setOverlayMode: (mode) => ipcRenderer.send(CH.overlayMode, mode === "dim" ? "dim" : "normal"),
  /** Режим переключили из трея или горячей клавишей — страница подстраивается. */
  onUiMode: (callback) => ipcRenderer.on(CH.uiMode, (_event, mode) => callback(mode)),
  /** То же для прозрачности. */
  onOverlayMode: (callback) => ipcRenderer.on(CH.overlayMode, (_event, mode) => callback(mode)),
  /** Выход из приложения. */
  quit: () => ipcRenderer.send(CH.quit),
});
