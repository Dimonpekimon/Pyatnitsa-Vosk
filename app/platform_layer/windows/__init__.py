# -*- coding: utf-8 -*-
"""Windows-реализация платформенного слоя.

Здесь и только здесь живут вызовы WinAPI: ``ctypes.windll``, ``win32gui``,
``winreg``, ``pycaw``, ``comtypes``, ``winrt``, ``os.startfile``. Общая логика
их не знает — это проверяет ``test_platform_guard``.

Адаптеры — тонкие: каждый метод зовёт уже существующую функцию из
``actions/*.py``, ``tts.py`` или ``vision.py``. Импорт этих модулей идёт
внутри методов, потому что ``config`` при импорте читает настройки и создаёт
папки: платформенный слой не должен делать это сам по себе.
"""

from __future__ import annotations

from ..base import Platform
from ..paths import windows_dirs
from .apps import WindowsApps
from .clipboard import WindowsClipboard
from .media import WindowsMedia
from .notify import WindowsNotify
from .ocr import WindowsOcr
from .power import WindowsPower
from .tts_playback import WindowsTtsPlayback

__all__ = ["build_platform"]


def build_platform() -> Platform:
    """Собирает Windows-реализацию всех групп контракта."""
    return Platform(
        name="windows",
        paths=windows_dirs(),
        apps=WindowsApps(),
        media=WindowsMedia(),
        power=WindowsPower(),
        notify=WindowsNotify(),
        clipboard=WindowsClipboard(),
        ocr=WindowsOcr(),
        tts=WindowsTtsPlayback(),
    )
