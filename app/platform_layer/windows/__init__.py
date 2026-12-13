# -*- coding: utf-8 -*-
"""Windows-реализация платформенного слоя.

Здесь и только здесь живут вызовы WinAPI: ``ctypes.windll``, ``win32gui``,
``winreg``, ``pycaw``, ``comtypes``, ``winrt``, ``os.startfile``. Общая логика
их не знает — это проверяет ``test_platform_guard``.

Адаптеры повторяют прежний код Windows-версии: те же команды, те же тексты
ответов. Импорт ``config``, ``actions`` и ``utils`` идёт внутри методов,
потому что ``config`` при импорте читает настройки и создаёт папки:
платформенный слой не должен делать это сам по себе.
"""

from __future__ import annotations

from pathlib import Path

from ..base import Platform
from ..paths import windows_dirs
from .apps import WindowsApps
from .clipboard import WindowsClipboard
from .media import WindowsMedia
from .notify import WindowsNotify
from .ocr import WindowsOcr
from .power import WindowsPower
from .system import WindowsSystem
from .tts_playback import WindowsTtsPlayback
from .window_manager import WindowsWindowManager

__all__ = ["build_platform"]

#: Каталог программы: ``app/``, где лежат ``config.py`` и ``data/``.
#: ``platform_layer/windows/__init__.py`` → на два уровня вверх.
PROGRAM_DIR = Path(__file__).resolve().parents[2]


def build_platform() -> Platform:
    """Собирает Windows-реализацию всех групп контракта."""
    return Platform(
        name="windows",
        # Переносная раскладка: настройки и данные рядом с программой, как было
        # до порта. Установочная (%APPDATA%) ждёт этапа 8 и миграции настроек.
        paths=windows_dirs(root=PROGRAM_DIR),
        apps=WindowsApps(),
        media=WindowsMedia(),
        power=WindowsPower(),
        notify=WindowsNotify(),
        clipboard=WindowsClipboard(),
        ocr=WindowsOcr(),
        tts=WindowsTtsPlayback(),
        system=WindowsSystem(),
        window_manager=WindowsWindowManager(),
    )
