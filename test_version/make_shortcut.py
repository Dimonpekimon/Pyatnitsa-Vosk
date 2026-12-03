# -*- coding: utf-8 -*-
"""Ярлык тестовой Пятницы на рабочем столе.

Отдельный от рабочей версии: имя «Пятница (тест)», своя иконка и свой рабочий
каталог. Рабочий ярлык «Пятница» не трогается — обе версии можно держать
рядом и запускать по очереди (микрофон они делят, но порт не занимают:
тестовая версия API не поднимает).

Ярлык запускает версию **с окном** и **без консоли** (``pythonw.exe`` +
``pyatnitsa_v2.py --ui``): двойной щелчок по «Пятница (тест)» должен вести себя
как обычное приложение — окно и ничего больше. Логи в этом режиме пишутся в
``app/data/pyatnitsa.log``.

Запуск::

    python make_shortcut.py                 # окно, без консоли (по умолчанию)
    python make_shortcut.py --console       # окно + консоль с логами
    python make_shortcut.py --voice-only    # только голос, без окна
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
#: Ключ окна: с ним запускается мост и настольный оверлей.
UI_ARGUMENT = "--ui"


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


def _python_for(windowless: bool) -> Path:
    """Интерпретатор для ярлыка.

    ``pythonw.exe`` — тот же Python без консольного окна: приложение выглядит
    как обычное. Если рядом с текущим интерпретатором его нет (нестандартная
    сборка), остаётся ``python.exe`` — лучше консоль, чем нерабочий ярлык.
    """
    target = Path(sys.executable)
    if not windowless or target.name.startswith("pythonw"):
        return target
    candidate = target.with_name(target.name.replace("python", "pythonw", 1))
    return candidate if candidate.exists() else target


def create(name: str, *, windowless: bool = True, ui: bool = True) -> Path:
    """Создаёт (или перезаписывает) ярлык и возвращает его путь.

    ``windowless`` — без консольного окна, ``ui`` — с окном ассистента
    (иначе только голос в консоли).

    Используется ``WScript.Shell`` через pywin32 — тот же способ, что в
    ``app/make_shortcut.py``: PowerShell в этой среде блокирует COM, а
    pywin32 работает.
    """
    import win32com.client  # pywin32: ленивый импорт, чтобы модуль читался и без него

    target = _python_for(windowless)
    path = shortcut_path(name)
    shell = win32com.client.Dispatch("WScript.Shell")
    link = shell.CreateShortCut(str(path))
    link.Targetpath = str(target)
    # Аргумент в кавычках: путь может содержать пробелы (Documents, имя папки).
    link.Arguments = f'"{ENTRY}" {UI_ARGUMENT}' if ui else f'"{ENTRY}"'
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
    parser.add_argument("--console", action="store_true",
                        help="с консолью: видно логи и работает Ctrl+C")
    parser.add_argument("--voice-only", action="store_true",
                        help="без окна: только голос в консоли")
    args = parser.parse_args(argv)

    if args.remove:
        removed = remove(args.name)
        print("Ярлык удалён." if removed else "Ярлыка не было.")
        return 0

    if not ENTRY.exists():
        print(f"Нет точки входа: {ENTRY}")
        return 1

    path = create(args.name, windowless=not args.console, ui=not args.voice_only)
    info = read_back(path)
    print(f"Ярлык: {path}")
    print(f"  цель:    {info['target']} {info['arguments']}")
    print(f"  папка:   {info['working_dir']}")
    print(f"  иконка:  {info['icon']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
