# -*- coding: utf-8 -*-
"""Linux-реализация платформенного слоя.

Этап 0 закрыл только фундамент: каталоги по XDG работают по-настоящему,
остальные группы — заглушки, которые падают с понятным сообщением. Так видно
не «тихо ничего не произошло», а конкретную недоделку и её этап в PORTING.md.

Пути не заглушка намеренно: XDG — это не системный API, а обычные переменные
окружения, и они одинаково работают на любом дистрибутиве (Arch, Debian,
Fedora). Поэтому этап 0 уже даёт Linux рабочие каталоги настроек и кэша.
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
from .tts_playback import LinuxTtsPlayback

__all__ = ["build_platform"]


def build_platform() -> Platform:
    """Собирает Linux-реализацию: рабочие пути и заглушки остальных групп."""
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
    )
