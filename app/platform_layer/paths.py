# -*- coding: utf-8 -*-
"""Каталоги приложения: рядом с программой на Windows, XDG на Linux.

Модуль намеренно чистый: окружение и домашний каталог передаются аргументами,
поэтому Windows-ветку можно проверить на Linux и наоборот — этим и занимается
``test_platform_paths``.

Почему Windows не переехал в %APPDATA%: там сейчас лежат настройки, модели и
кэш озвучки, и перенос сменил бы путь у уже установленной версии — файл
настроек «потерялся» бы вместе с ключом нейросети. Установленная раскладка
(%APPDATA%\\Pyatnitsa) остаётся готовой веткой ``windows_dirs`` для этапа 8,
когда переезд можно будет сделать с миграцией.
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

#: Имя папки со снимками экрана. Одно на обе ОС: по нему ищут файлы.
SCREENSHOT_DIR_NAME = "Скриншоты Пятницы"


@dataclass(frozen=True)
class AppDirs:
    """Каталоги приложения. Реализует контракт ``Paths``."""

    config: Path
    data: Path
    cache: Path
    documents: Path
    screenshots: Path

    def config_dir(self) -> Path:
        """Каталог настроек."""
        return self.config

    def data_dir(self) -> Path:
        """Каталог данных: модели, кэш озвучки, заметки, лог."""
        return self.data

    def cache_dir(self) -> Path:
        """Кэш, который не жалко потерять."""
        return self.cache

    def documents_dir(self) -> Path:
        """«Документы» пользователя — для текстовых файлов вроде списка команд."""
        return self.documents

    def screenshots_dir(self) -> Path:
        """Куда складывать снимки экрана."""
        return self.screenshots

    def ensure_dirs(self) -> None:
        """Создаёт каталоги приложения. Повторный вызов безопасен.

        ``exist_ok=True`` закрывает гонку между двумя запусками ассистента:
        второй не упадёт на уже созданной папке.

        «Документы» и «Изображения» не создаются: это папки пользователя, и
        заводить их от имени приложения невежливо. Папку под снимки создаёт
        тот, кто снимает, — и только когда снимает.
        """
        for path in (self.config, self.data, self.cache):
            path.mkdir(parents=True, exist_ok=True)


def windows_dirs(env: Mapping[str, str] | None = None,
                 home: Path | None = None,
                 root: Path | None = None) -> AppDirs:
    """Каталоги Windows.

    ``root`` задан — переносная раскладка: настройки и данные лежат рядом с
    программой. Именно так работает текущая версия, и это поведение сохранено.

    ``root`` не задан — установленная раскладка: настройки в
    %APPDATA%\\Pyatnitsa (переезжают с профилем), данные и кэш — в
    %LOCALAPPDATA%\\Pyatnitsa (привязаны к машине). Эта ветка ждёт этапа 8:
    переезд возможен только вместе с миграцией настроек.
    """
    source = os.environ if env is None else env
    base = Path.home() if home is None else Path(home)

    if root is not None:
        portable = Path(root)
        data = portable / "data"
        return AppDirs(
            config=portable,
            data=data,
            cache=data / "tts_cache",
            documents=base / "Documents",
            screenshots=base / "Documents" / SCREENSHOT_DIR_NAME,
        )

    roaming = _env_value(source, "APPDATA") or base / "AppData" / "Roaming"
    local = _env_value(source, "LOCALAPPDATA") or base / "AppData" / "Local"
    data = Path(local) / WINDOWS_APP_DIR
    return AppDirs(
        config=Path(roaming) / WINDOWS_APP_DIR,
        data=data,
        cache=data / "cache",
        documents=base / "Documents",
        screenshots=base / "Documents" / SCREENSHOT_DIR_NAME,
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
    documents = _xdg_dir(source, "XDG_DOCUMENTS_DIR", base / "Documents", base)
    pictures = _xdg_dir(source, "XDG_PICTURES_DIR", base / "Pictures", base)
    return AppDirs(
        config=Path(_xdg_dir(source, "XDG_CONFIG_HOME", base / ".config", base) / LINUX_APP_DIR),
        data=Path(_xdg_dir(source, "XDG_DATA_HOME", base / ".local" / "share", base) / LINUX_APP_DIR),
        cache=Path(_xdg_dir(source, "XDG_CACHE_HOME", base / ".cache", base) / LINUX_APP_DIR),
        documents=Path(documents),
        screenshots=Path(pictures / SCREENSHOT_DIR_NAME),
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

    ``~`` и ``$HOME`` в начале раскрываются вручную, а не через
    ``expanduser``: домашний каталог приходит аргументом, и подставлять вместо
    него реальный было бы неверно (в тестах и в службах он другой). Второй
    вариант встречается в ``~/.config/user-dirs.dirs``, который пишет
    xdg-user-dirs: там путь записан как ``$HOME/Документы``.
    """
    value = _env_value(source, name)
    if value is None:
        return default
    for prefix in ("~", "$HOME", "${HOME}"):
        if value == prefix:
            value = str(home)
            break
        if value.startswith(prefix + "/"):
            value = str(home) + value[len(prefix):]
            break
    path = PurePosixPath(value)
    return path if path.is_absolute() else default
