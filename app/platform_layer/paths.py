# -*- coding: utf-8 -*-
"""Каталоги приложения: %APPDATA% на Windows, XDG на Linux.

Модуль намеренно чистый: окружение и домашний каталог передаются аргументами,
поэтому Windows-ветку можно проверить на Linux и наоборот — этим и занимается
``test_platform_paths``.

Существующие пути в ``config.py`` пока не переключены на этот слой: этап 0
только добавляет возможность и не меняет поведение Windows-версии.
Переключение — этап 6, вместе с переносом настроек из реестра в JSON.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Mapping

#: Имя папки под %APPDATA%/%LOCALAPPDATA%. С заглавной — как принято в Windows.
WINDOWS_APP_DIR = "Pyatnitsa"

#: Имя папки под XDG-каталогами. Со строчной — как принято в Linux.
LINUX_APP_DIR = "pyatnitsa"


@dataclass(frozen=True)
class AppDirs:
    """Каталоги приложения. Реализует контракт ``Paths``."""

    config: Path
    data: Path
    cache: Path

    def config_dir(self) -> Path:
        """Каталог настроек."""
        return self.config

    def data_dir(self) -> Path:
        """Каталог данных: модели, кэш озвучки, заметки, лог."""
        return self.data

    def cache_dir(self) -> Path:
        """Кэш, который не жалко потерять."""
        return self.cache

    def ensure_dirs(self) -> None:
        """Создаёт все три каталога. Повторный вызов безопасен.

        ``exist_ok=True`` закрывает гонку между двумя запусками ассистента:
        второй не упадёт на уже созданной папке.
        """
        for path in (self.config, self.data, self.cache):
            path.mkdir(parents=True, exist_ok=True)


def windows_dirs(env: Mapping[str, str] | None = None,
                 home: Path | None = None) -> AppDirs:
    """Каталоги Windows: %APPDATA%\\Pyatnitsa и %LOCALAPPDATA%\\Pyatnitsa.

    Настройки — в Roaming (переезжают с профилем), данные и кэш — в Local
    (привязаны к машине). Кэш лежит внутри данных, как и в текущем
    ``config.CACHE_DIR``: так его видно рядом с моделями и легко почистить.
    """
    source = os.environ if env is None else env
    base = Path.home() if home is None else Path(home)

    roaming = _env_value(source, "APPDATA") or base / "AppData" / "Roaming"
    local = _env_value(source, "LOCALAPPDATA") or base / "AppData" / "Local"
    data = Path(local) / WINDOWS_APP_DIR
    return AppDirs(
        config=Path(roaming) / WINDOWS_APP_DIR,
        data=data,
        cache=data / "cache",
    )


def linux_dirs(env: Mapping[str, str] | None = None,
               home: Path | None = None) -> AppDirs:
    """Каталоги Linux по XDG Base Directory Specification.

    Переменные необязательны: без них берутся значения по умолчанию
    (~/.config, ~/.local/share, ~/.cache), и приложение всё равно работает.

    Пути считаются POSIX-овыми, а не хостовыми: XDG определён только для
    POSIX, а на Windows ``Path("/home/bob").is_absolute()`` вернул бы False,
    и проверка «переменная задана абсолютным путём» ломалась бы не по делу.
    """
    source = os.environ if env is None else env
    base = _posix_home(home)
    return AppDirs(
        config=Path(_xdg_dir(source, "XDG_CONFIG_HOME", base / ".config", base) / LINUX_APP_DIR),
        data=Path(_xdg_dir(source, "XDG_DATA_HOME", base / ".local" / "share", base) / LINUX_APP_DIR),
        cache=Path(_xdg_dir(source, "XDG_CACHE_HOME", base / ".cache", base) / LINUX_APP_DIR),
    )


def _posix_home(home: Path | None) -> PurePosixPath:
    """Домашний каталог как POSIX-путь — независимо от ОС, где идёт проверка."""
    return PurePosixPath(Path.home().as_posix() if home is None else Path(home).as_posix())


def _env_value(source: Mapping[str, str], name: str) -> str | None:
    """Значение переменной окружения; пустая строка считается «не задано».

    ``APPDATA=""`` встречается после «чистки» системы и в урезанных
    окружениях служб: считать это путём нельзя — получился бы каталог
    относительно текущей папки.
    """
    value = (source.get(name) or "").strip()
    return value or None


def _xdg_dir(source: Mapping[str, str], name: str, default: PurePosixPath,
             home: PurePosixPath) -> PurePosixPath:
    """XDG-переменная или значение по умолчанию.

    По спецификации XDG пустое значение означает «не задано», а
    относительный путь недопустим — и то и другое молча заменяется значением
    по умолчанию. Иначе каталоги уехали бы в текущую папку запуска.

    ``~`` в начале раскрывается вручную, а не через ``expanduser``: домашний
    каталог приходит аргументом, и подставлять вместо него реальный было бы
    неверно (в тестах и в службах он другой).
    """
    value = _env_value(source, name)
    if value is None:
        return default
    if value == "~" or value.startswith("~/"):
        value = str(home) + value[1:]
    path = PurePosixPath(value)
    return path if path.is_absolute() else default
