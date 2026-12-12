# -*- coding: utf-8 -*-
"""Media для Windows: снимок экрана, мультимедийные клавиши, звук, яркость.

Как и остальные адаптеры, только делегирует: ``ImageGrab``, ``keybd_event``,
``pycaw`` и ``screen-brightness-control`` остаются в ``actions/media.py`` и
``actions/system.py`` до этапов 3–4.
"""

from __future__ import annotations

from pathlib import Path

from ._actions import get_actions


class WindowsMedia:
    """Контракт ``Media`` поверх готовых методов ``Actions``."""

    def screenshot(self, prefix: str = "Screenshot") -> Path | None:
        """Снимок всех экранов с таймаутом (см. ``Actions.screenshot``)."""
        return get_actions().screenshot(prefix=prefix)

    def media_key(self, vk_code: int) -> None:
        """Нажатие мультимедийной клавиши через ``keybd_event``."""
        get_actions().media_key(vk_code)

    def volume(self, direction: str = "up", step: float = 0.1,
               level: int | None = None) -> str:
        """Громкость через Core Audio (pycaw)."""
        return get_actions().volume(direction, step, level)

    def brightness(self, direction: str = "up", step: int = 10,
                   level: int | None = None) -> str:
        """Яркость через WMI/DDC (screen-brightness-control)."""
        return get_actions().brightness(direction, step, level)
