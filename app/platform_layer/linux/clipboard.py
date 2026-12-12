# -*- coding: utf-8 -*-
"""Clipboard для Linux: wl-clipboard (Wayland) или xclip/xsel (X11)."""

from __future__ import annotations

import subprocess

from ._run import first_available, run

#: Чем читать и писать буфер. Порядок важен: Wayland-сессия не видит X11-буфер.
WAYLAND = ("wl-copy", "wl-paste")
X11 = ("xclip", "xsel")


class LinuxClipboard:
    """Контракт ``Clipboard``: буфер обмена рабочего стола."""

    def get(self) -> str:
        """Содержимое буфера фразой для голоса."""
        content = self.raw()
        if not content:
            return "Буфер обмена пуст."
        return f"В буфере обмена: {content[:300]}"

    def set(self, text: str) -> str:
        """Кладёт текст в буфер обмена."""
        if self._write(text):
            return "Скопировал в буфер обмена."
        return "Не удалось записать в буфер обмена."

    def raw(self) -> str:
        """Содержимое буфера как есть, без обрезки."""
        if first_available(("wl-paste",)):
            ok, output = run(["wl-paste", "--no-newline"])
            return output if ok else ""
        if first_available(("xclip",)):
            ok, output = run(["xclip", "-selection", "clipboard", "-o"])
            return output if ok else ""
        if first_available(("xsel",)):
            ok, output = run(["xsel", "--clipboard", "--output"])
            return output if ok else ""
        return ""

    @staticmethod
    def _write(text: str) -> bool:
        """Пишет в буфер тем инструментом, который есть в системе."""
        if first_available(("wl-copy",)):
            return _feed(["wl-copy"], text)
        if first_available(("xclip",)):
            return _feed(["xclip", "-selection", "clipboard"], text)
        if first_available(("xsel",)):
            return _feed(["xsel", "--clipboard", "--input"], text)
        return False


def _feed(command: list[str], text: str) -> bool:
    """Отдаёт текст команде через stdin: буфер обмена не берёт аргументов."""
    try:
        result = subprocess.run(command, input=text, text=True, timeout=5.0,
                                capture_output=True)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0
