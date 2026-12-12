# -*- coding: utf-8 -*-
"""Media для Windows: снимок экрана, мультимедийные клавиши, звук, яркость.

Громкость, медиа-клавиши и снимок экрана перенесены из ``actions/system.py``
и ``actions/media.py`` без изменения поведения (этап 1). Яркость пока
делегирует в ``Actions``: ``screen-brightness-control`` кроссплатформен и
переедет на этапе 4 вместе со своей Linux-реализацией.
"""

from __future__ import annotations

import ctypes
from pathlib import Path

from ._failures import note_failure as _fail


class WindowsMedia:
    """Контракт ``Media``: экран, звук, яркость."""

    def __init__(self) -> None:
        #: Кэш COM-интерфейса громкости: инициализация COM небесплатна,
        #: а громкость дёргают чаще всего.
        self._volume = None

    # ---------------- ЭКРАН ----------------
    def can_grab(self) -> bool:
        """Снимок возможен, если установлен Pillow (``ImageGrab``)."""
        from config import FEATURES

        return bool(FEATURES["PIL"])

    def grab(self, path: Path) -> bool:
        """Снимок всех экранов через ``ImageGrab``."""
        try:
            from PIL import ImageGrab

            ImageGrab.grab(all_screens=True).save(path)
            return True
        except Exception as exc:  # noqa: BLE001
            _fail("скриншот", f"ImageGrab не снял экран: {exc}")
            return False

    def brightness(self, direction: str = "up", step: int = 10,
                   level: int | None = None) -> str:
        """Яркость через WMI/DDC (``screen-brightness-control``).

        Проверка наличия пакета здесь, а не в общей логике: на Linux яркость
        делает brightnessctl, и требование «поставьте screen-brightness-control»
        там было бы просто неправдой.
        """
        from config import FEATURES

        if not FEATURES["screen_brightness_control"]:
            return ("Установите screen-brightness-control: "
                    "pip install screen-brightness-control")
        try:
            import screen_brightness_control as sbc

            values = sbc.get_brightness()
            current = values[0] if isinstance(values, list) else values
            if level is not None:
                new_level = min(100, max(0, int(level)))
            else:
                new_level = min(100, max(0, current + (step if direction == "up" else -step)))
            sbc.set_brightness(new_level)
            return f"Яркость экрана теперь {new_level} процентов."
        except Exception as exc:  # noqa: BLE001
            _fail("яркость", f"Ошибка управления яркостью: {exc}")
            return "Не удалось изменить яркость, сэр."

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
        from config import FEATURES

        if not FEATURES["pycaw"]:
            # Проверка именно здесь: на Linux звук идёт через pactl, и
            # «поставьте pycaw» там было бы советом поставить ненужное.
            return "Для управления звуком установите pycaw: pip install pycaw comtypes"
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
