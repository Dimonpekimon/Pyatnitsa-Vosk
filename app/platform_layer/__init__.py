# -*- coding: utf-8 -*-
"""Платформенный слой: единственное место, где код знает про ОС.

Пакет называется ``platform_layer``, а не ``platform``, намеренно: при запуске
из ``app/`` в проекте живут плоские импорты (``import config``,
``from actions import Actions``), и пакет ``platform`` затмил бы stdlib-модуль
``platform``. Тогда сломались бы и сам ``platform``, и всё, что его
использует, — включая ``pip`` и ``logging``.

Использование::

    from platform_layer import get_platform

    platform = get_platform()
    platform.paths.ensure_dirs()
    print(platform.apps.open_url("https://example.com"))

Реализация выбирается по ``sys.platform`` один раз за процесс. Импорт самого
пакета дешёвый: адаптеры подтягивают ``config``/``actions`` только в момент
вызова, потому что импорт ``config`` читает настройки и создаёт папки.
"""

from __future__ import annotations

import sys
import threading

from .base import Platform
from .stub import build_stub_platform

__all__ = ["Platform", "get_platform", "reset_platform"]

#: Ленивый singleton. Гонка возможна только на первом обращении из двух
#: потоков сразу (ядро и Telegram-бот стартуют параллельно), поэтому создание
#: идёт под замком с повторной проверкой.
_platform: Platform | None = None
_lock = threading.Lock()


def get_platform() -> Platform:
    """Реализация для текущей ОС. Создаётся один раз, дальше — тот же объект."""
    global _platform
    if _platform is not None:
        return _platform
    with _lock:
        if _platform is None:
            _platform = _build_platform()
        return _platform


def reset_platform() -> None:
    """Сбрасывает singleton.

    Нужен тестам (каждый проверяет свой выбор ОС) и повторной инициализации,
    если окружение поменялось на ходу.
    """
    global _platform
    with _lock:
        _platform = None


def _build_platform() -> Platform:
    """Собирает реализацию под текущую ОС. Неизвестная ОС — рабочая заглушка."""
    if sys.platform == "win32":
        from .windows import build_platform as build_windows_platform

        return build_windows_platform()
    if sys.platform.startswith("linux"):
        from .linux import build_platform as build_linux_platform

        return build_linux_platform()
    return build_stub_platform()
