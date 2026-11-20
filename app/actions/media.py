# -*- coding: utf-8 -*-
"""Снимок экрана, буфер обмена и мультимедийные клавиши.

Часть класса ``Actions`` (см. ``actions/__init__.py``): методы живут здесь,
а сам класс остаётся фасадом с теми же именами.
"""

from __future__ import annotations

import ctypes
import threading
from datetime import datetime
from pathlib import Path

import config

from .failures import note as _fail

# =====================================================================
#  СНИМОК ЭКРАНА
# =====================================================================
#: Сколько ждём захват экрана. ``ImageGrab`` блокируется, когда рабочий стол
#: занят полноэкранной игрой или защищённой поверхностью, а снимок выполняется
#: под общей блокировкой команд: зависший захват останавливал и остальные
#: команды, включая «пока». Снаружи это выглядело как «ассистент умер».
SCREENSHOT_TIMEOUT_SEC = 10.0


class MediaMixin:
    # ---------------- МЕДИА ----------------
    def media_key(self, vk_code: int) -> None:
        try:
            user32 = ctypes.windll.user32
            user32.keybd_event(vk_code, 0, 0, 0)
            user32.keybd_event(vk_code, 0, 2, 0)
        except Exception as exc:  # noqa: BLE001
            _fail("медиа-клавиша", f"Ошибка медиа-клавиши: {exc}")

    # ---------------- СКРИНШОТ ----------------
    def screenshot(self, prefix: str = "Screenshot") -> Path | None:
        """Снимок всех экранов в файл. None — снять не удалось.

        Захват выполняется в отдельном потоке с ожиданием: ``ImageGrab``
        блокируется, когда рабочий стол занят полноэкранной игрой или
        защищённой поверхностью, а команда при этом держит общую блокировку.
        Зависший захват останавливал вообще всё — включая «пока»: снаружи это
        выглядело как «Пятница умерла». Лучше честно не снять снимок, чем
        заморозить ассистента.
        """
        if not config.FEATURES["PIL"]:
            return None
        # Таймаут и логгер берём из пакета, а не из этого модуля: тест
        # подменяет их через patch.object(actions, ...), и значение должно
        # читаться в момент вызова, а не при импорте.
        from . import SCREENSHOT_TIMEOUT_SEC, log
        try:
            config.SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            log(f"Папка скриншотов недоступна: {exc}", "error")
            return None
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = config.SCREENSHOT_DIR / f"Pyatnitsa_{prefix}_{stamp}.png"

        result: dict = {}

        def grab() -> None:
            try:
                self._grab_screen(path)
                result["ok"] = True
            except Exception as exc:  # noqa: BLE001
                result["error"] = exc

        worker = threading.Thread(target=grab, name="screenshot", daemon=True)
        worker.start()
        worker.join(SCREENSHOT_TIMEOUT_SEC)
        if worker.is_alive():
            log(f"Снимок экрана не успел за {SCREENSHOT_TIMEOUT_SEC:g} с "
                "(похоже, полноэкранная игра или защищённая поверхность)", "warn")
            return None
        if "error" in result:
            _fail("скриншот", f"Ошибка скриншота: {result['error']}")
            return None
        return path if result.get("ok") else None

    @staticmethod
    def _grab_screen(path: Path) -> None:
        """Собственно захват экрана. Отдельным методом — чтобы подменять в тестах."""
        from PIL import ImageGrab

        ImageGrab.grab(all_screens=True).save(path)

    # ---------------- БУФЕР ОБМЕНА ----------------
    def clipboard_get(self) -> str:
        if not config.FEATURES["pyperclip"]:
            return "Установите pyperclip: pip install pyperclip"
        try:
            import pyperclip
            content = (pyperclip.paste() or "").strip()
            if not content:
                return "Буфер обмена пуст."
            return f"В буфере обмена: {content[:300]}"
        except Exception as exc:  # noqa: BLE001
            _fail("буфер обмена", f"Ошибка чтения буфера: {exc}")
            return "Не удалось прочитать буфер обмена."

    def clipboard_set(self, text: str) -> str:
        if not config.FEATURES["pyperclip"]:
            return "Установите pyperclip: pip install pyperclip"
        try:
            import pyperclip
            pyperclip.copy(text)
            return "Скопировал в буфер обмена."
        except Exception as exc:  # noqa: BLE001
            _fail("буфер обмена", f"Ошибка записи буфера: {exc}")
            return "Не удалось записать в буфер обмена."
