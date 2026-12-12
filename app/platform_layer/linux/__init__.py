# -*- coding: utf-8 -*-
"""Linux-реализация платформенного слоя.

Все группы реализованы через то, что есть в любом дистрибутиве: XDG-каталоги,
xdg-open, .desktop-файлы, notify-send, pactl, brightnessctl, loginctl, /proc и
/sys. Ни одной новой зависимости Python это не требует — только системные
пакеты, и каждый адаптер сам проверяет, что из них установлено.

Философия та же, что была у заглушек: молчаливый no-op опаснее ошибки. Если
инструмента нет, адаптер возвращает готовую фразу для голоса («для звука нужен
pactl») и пишет причину в журнал сбоев, а не делает вид, что всё сработало.
"""

from __future__ import annotations

from ..base import Platform
from ..paths import linux_dirs
from .apps import LinuxApps
from .clipboard import LinuxClipboard
from .media import LinuxMedia
from .notify import LinuxNotify
from .ocr import LinuxOcr
from .power import LinuxPower
from .system import LinuxSystem
from .tts_playback import LinuxTtsPlayback
from .window_manager import LinuxWindowManager

__all__ = ["build_platform"]


def build_platform() -> Platform:
    """Собирает Linux-реализацию всех групп."""
    return Platform(
        name="linux",
        paths=linux_dirs(),
        apps=LinuxApps(),
        media=LinuxMedia(),
        power=LinuxPower(),
        notify=LinuxNotify(),
        clipboard=LinuxClipboard(),
        ocr=LinuxOcr(),
        tts=LinuxTtsPlayback(),
        system=LinuxSystem(),
        window_manager=LinuxWindowManager(),
    )
