# -*- coding: utf-8 -*-
"""Media для Linux: снимок экрана, громкость, яркость, медиа-клавиши.

Инструменты разные в разных дистрибутивах, поэтому каждый метод пробует
несколько утилит по порядку и честно говорит, если ни одной нет. Ни одной
новой зависимости Python это не требует — только системные пакеты.
"""

from __future__ import annotations

import re
from pathlib import Path

from .._failures import note_failure as _fail
from ._run import first_available, run

#: Чем снимать экран: Wayland → GNOME → KDE → ImageMagick → X11.
SCREENSHOT_TOOLS = ("grim", "gnome-screenshot", "spectacle", "import", "scrot")

#: Виртуальные коды клавиш Windows → действия playerctl/pactl.
MEDIA_KEYS = {
    0xB3: ("playerctl", "play-pause"),
    0xB0: ("playerctl", "next"),
    0xB1: ("playerctl", "previous"),
    0xAD: ("pactl", "mute"),
    0xAF: ("pactl", "up"),
    0xAE: ("pactl", "down"),
}

#: Проценты в выводе ``pactl get-sink-volume``: «front-left: 32768 / 50% …».
VOLUME_PERCENT_RE = re.compile(r"(\d+)%")


class LinuxMedia:
    """Контракт ``Media``: PipeWire/PulseAudio, brightnessctl, grim."""

    def can_grab(self) -> bool:
        """Снимок возможен, если нашлась хоть одна утилита захвата."""
        return first_available(SCREENSHOT_TOOLS) is not None

    def grab(self, path: Path) -> bool:
        """Снимок экрана в файл. False — ни один инструмент не сработал."""
        tool = first_available(SCREENSHOT_TOOLS)
        if tool is None:
            _fail("скриншот", "Нет ни grim, ни gnome-screenshot, ни import, ни scrot")
            return False
        commands = {
            "grim": ["grim", str(path)],
            "gnome-screenshot": ["gnome-screenshot", "-f", str(path)],
            "spectacle": ["spectacle", "-b", "-n", "-o", str(path)],
            "import": ["import", "-window", "root", str(path)],
            "scrot": ["scrot", str(path)],
        }
        ok, _output = run(commands[tool], timeout=15.0)
        return ok and path.exists()

    def media_key(self, vk_code: int) -> None:
        """Мультимедийная клавиша: playerctl или pactl."""
        action = MEDIA_KEYS.get(vk_code)
        if action is None:
            return
        tool, verb = action
        if tool == "playerctl":
            run(["playerctl", verb])
            return
        if verb == "mute":
            run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "toggle"])
            return
        self.volume(verb, step=0.05)

    def volume(self, direction: str = "up", step: float = 0.1,
               level: int | None = None) -> str:
        """Громкость через pactl (PulseAudio и PipeWire-pulse)."""
        if first_available(("pactl",)) is None:
            return "Для звука нужен pactl: установите пакет pulseaudio-utils."
        if direction in ("mute", "unmute"):
            state = "1" if direction == "mute" else "0"
            if not run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", state])[0]:
                return "Не удалось изменить громкость, сэр."
            return "Звук отключён, сэр." if direction == "mute" else "Звук снова включён."

        if level is not None:
            percent = min(100, max(0, int(level)))
            ok, _ = run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{percent}%"])
            verb = "увеличил"
        else:
            delta = max(1, int(round(step * 100)))
            sign = "+" if direction == "up" else "-"
            ok, _ = run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{sign}{delta}%"])
            verb = "увеличил" if direction == "up" else "уменьшил"
        if not ok:
            _fail("громкость", "pactl не изменил громкость")
            return "Не удалось изменить громкость, сэр."
        percent = self._current_volume()
        if percent is None:
            return f"Громкость {verb}."
        return f"Громкость {verb} до {percent} процентов."

    def brightness(self, direction: str = "up", step: int = 10,
                   level: int | None = None) -> str:
        """Яркость через brightnessctl — работает и в X11, и в Wayland."""
        if first_available(("brightnessctl",)) is None:
            return "Для яркости нужен brightnessctl: установите пакет brightnessctl."
        if level is not None:
            target = f"{min(100, max(0, int(level)))}%"
        else:
            sign = "+" if direction == "up" else "-"
            target = f"{sign}{abs(int(step))}%"
        if not run(["brightnessctl", "set", target])[0]:
            _fail("яркость", f"brightnessctl set {target} не сработал")
            return "Не удалось изменить яркость, сэр."
        percent = self._current_brightness()
        if percent is None:
            return "Яркость изменена."
        return f"Яркость экрана теперь {percent} процентов."

    # ---------------- ВНУТРЕННЕЕ ----------------
    @staticmethod
    def _current_volume() -> int | None:
        """Текущая громкость в процентах. None — прочитать не удалось."""
        ok, output = run(["pactl", "get-sink-volume", "@DEFAULT_SINK@"])
        if not ok:
            return None
        match = VOLUME_PERCENT_RE.search(output)
        return int(match.group(1)) if match else None

    @staticmethod
    def _current_brightness() -> int | None:
        """Текущая яркость в процентах: ``brightnessctl get`` и ``max``."""
        ok_current, current = run(["brightnessctl", "get"])
        ok_max, maximum = run(["brightnessctl", "max"])
        if not (ok_current and ok_max):
            return None
        try:
            return int(round(100 * int(current) / int(maximum)))
        except (ValueError, ZeroDivisionError):
            return None
