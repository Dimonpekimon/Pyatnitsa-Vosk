# -*- coding: utf-8 -*-
"""Ярлык тестовой Пятницы на рабочем столе.

Отдельный от рабочей версии: имя «Пятница (тест)», своя иконка и свой рабочий
каталог. Рабочий ярлык «Пятница» не трогается — обе версии можно держать
рядом и запускать по очереди (микрофон они делят, но порт не занимают:
тестовая версия API не поднимает).

Ярлык запускает интерпретатор с ``pyatnitsa_v2.py``, а не ``.bat``: так в
заголовке консоли видно «Пятница», Ctrl+C останавливает конвейер штатно, а
логи печатаются сразу. Консоль для тестовой версии — преимущество, не
недостаток: по ней видно, какой этап сработал.

Запуск::

    python make_shortcut.py                 # создать или обновить ярлык
    python make_shortcut.py --remove        # удалить ярлык
    python make_shortcut.py --name "Пятница 2"
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
#: Иконка рабочей версии: своя у теста была бы лишней сущностью.
ICON = BASE_DIR.parent / "app" / "assets" / "icon.ico"
ENTRY = BASE_DIR / "pyatnitsa_v2.py"
DEFAULT_NAME = "Пятница (тест)"
DESCRIPTION = "Пятница — тестовая версия (VAD → KWS → STT → NLU → TTS)"


def desktop_dir() -> Path:
    """Рабочий стол пользователя, с учётом OneDrive и русской локали."""
    candidates = [
        Path.home() / "Desktop",
        Path.home() / "OneDrive" / "Desktop",
        Path.home() / "Рабочий стол",
    ]
    for path in candidates:
        if path.is_dir():
            return path
    return candidates[0]


def shortcut_path(name: str) -> Path:
    """Полный путь к ярлыку."""
    return desktop_dir() / f"{name}.lnk"


def create(name: str) -> Path:
    """Создаёт (или перезаписывает) ярлык и возвращает его путь.

    Используется ``WScript.Shell`` через pywin32 — тот же способ, что в
    ``app/make_shortcut.py``: PowerShell в этой среде блокирует COM, а
    pywin32 работает.
    """
    import win32com.client  # pywin32: ленивый импорт, чтобы модуль читался и без него

    target = Path(sys.executable)
    path = shortcut_path(name)
    shell = win32com.client.Dispatch("WScript.Shell")
    link = shell.CreateShortCut(str(path))
    link.Targetpath = str(target)
    # Аргумент в кавычках: путь может содержать пробелы (Documents, имя папки).
    link.Arguments = f'"{ENTRY}"'
    link.WorkingDirectory = str(BASE_DIR)
    link.Description = DESCRIPTION
    if ICON.exists():
        link.IconLocation = str(ICON)
    link.save()
    return path


def remove(name: str) -> bool:
    """Удаляет ярлык; возвращает ``True``, если он был."""
    path = shortcut_path(name)
    if not path.exists():
        return False
    path.unlink()
    return True


def read_back(path: Path) -> dict:
    """Читает свойства ярлыка обратно — проверка, что записалось то, что нужно."""
    import win32com.client

    shell = win32com.client.Dispatch("WScript.Shell")
    link = shell.CreateShortCut(str(path))
    return {
        "target": link.Targetpath,
        "arguments": link.Arguments,
        "working_dir": link.WorkingDirectory,
        "icon": link.IconLocation,
    }


def main(argv: list[str] | None = None) -> int:
    """Разбирает ключи и создаёт либо удаляет ярлык."""
    parser = argparse.ArgumentParser(description="Ярлык тестовой Пятницы")
    parser.add_argument("--name", default=DEFAULT_NAME, help="имя ярлыка")
    parser.add_argument("--remove", action="store_true", help="удалить ярлык")
    args = parser.parse_args(argv)

    if args.remove:
        removed = remove(args.name)
        print("Ярлык удалён." if removed else "Ярлыка не было.")
        return 0

    if not ENTRY.exists():
        print(f"Нет точки входа: {ENTRY}")
        return 1

    path = create(args.name)
    info = read_back(path)
    print(f"Ярлык: {path}")
    print(f"  цель:    {info['target']} {info['arguments']}")
    print(f"  папка:   {info['working_dir']}")
    print(f"  иконка:  {info['icon']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
