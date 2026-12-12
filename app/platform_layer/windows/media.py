# -*- coding: utf-8 -*-
"""Media для Windows: снимок экрана, мультимедийные клавиши, звук, яркость.

Громкость и медиа-клавиши перенесены из ``actions/system.py`` и
``actions/media.py`` без изменения поведения (этап 1). Снимок экрана и
яркость пока делегируют в ``Actions``: ``ImageGrab`` и
``screen-brightness-control`` кроссплатформенны и переедут на этапах 3–4
вместе со своими Linux-реализациями.
"""

from __future__ import annotations

import ctypes
from pathlib import Path

from ._actions import get_actions
from ._failures import note_failure as _fail


class WindowsMedia:
    """Контракт ``Media``: экран, звук, яркость."""

    def __init__(self) -> None:
        #: Кэш COM-интерфейса громкости: инициализация COM небесплатна,
        #: а громкость дёргают чаще всего.
        self._volume = None

    # ---------------- ЭКРАН ----------------
    def screenshot(self, prefix: str = "Screenshot") -> Path | None:
        """Снимок всех экранов с таймаутом (см. ``Actions.screenshot``)."""
        return get_actions().screenshot(prefix=prefix)

    def brightness(self, direction: str = "up", step: int = 10,
                   level: int | None = None) -> str:
        """Яркость через WMI/DDC (screen-brightness-control)."""
        return get_actions().brightness(direction, step, level)

    # ---------------- КЛАВИШИ ----------------
    def media_key(self, vk_code: int) -> None:
        """Нажатие мультимедийной клавиши через ``keybd_event``."""
        try:
            user32 = ctypes.windll.user32
            user32.keybd_event(vk_code, 0, 0, 0)
            user32.keybd_event(vk_code, 0, 2, 0)
        except Exception as exc:  # noqa: BLE001
            _fail("медиа-клавиша", f"Ошибка медиа-клавиши: {exc}")

    # ---------------- ГРОМКОСТЬ ----------------
    def _volume_interface(self):
        """COM-интерфейс громкости. Кэшируется на адаптере."""
        if self._volume is not None:
            return self._volume
        from ctypes import POINTER, cast

        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

        device = AudioUtilities.GetSpeakers()
        if hasattr(device, "EndpointVolume"):          # pycaw >= 2024
            self._volume = device.EndpointVolume
        else:                                          # старый API
            interface = device.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            self._volume = cast(interface, POINTER(IAudioEndpointVolume))
        return self._volume

    def volume(self, direction: str = "up", step: float = 0.1,
               level: int | None = None) -> str:
        """Меняет громкость через Core Audio."""
        try:
            volume = self._volume_interface()
            if direction == "mute":
                volume.SetMute(1, None)
                return "Звук отключён, сэр."
            if direction == "unmute":
                volume.SetMute(0, None)
                return "Звук снова включён."
            if level is not None:
                new_level = min(100, max(0, int(level))) / 100.0
            else:
                current = volume.GetMasterVolumeLevelScalar()
                delta = step if direction == "up" else -step
                new_level = min(1.0, max(0.0, current + delta))
            volume.SetMasterVolumeLevelScalar(new_level, None)
            if volume.GetMute():
                volume.SetMute(0, None)
            percent = int(round(new_level * 100))
            verb = "увеличил" if direction == "up" else "уменьшил"
            return f"Громкость {verb} до {percent} процентов."
        except Exception as exc:  # noqa: BLE001
            _fail("громкость", f"Ошибка управления громкостью: {exc}")
            return "Не удалось изменить громкость, сэр."
