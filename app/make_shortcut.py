# -*- coding: utf-8 -*-
"""Ярлык «Пятница» на рабочем столе — фоновый запуск без консоли.

Если в папке проекта есть собранный ``Пятница.exe`` (см. ``build_exe.py``),
ярлык указывает на него и никаких аргументов не передаёт: лаунчер сам находит
Python и ``main.py``. Если лаунчера нет, ярлык запускает ``Пятница.exe`` —
копию ``pythonw.exe`` — с аргументами ``main.py --background``. Диспетчер
задач берёт имя процесса из имени файла, поэтому ассистент виден там как
«Пятница.exe», а не как «pythonw.exe».

Режим запуска:

* окна консоли нет — ассистент живёт в фоне;
* текстовый ввод не спрашивается (набирать его негде);
* лог пишется в ``data/pyatnitsa.log``;
* управление — голосом («Пятница, ...») и через настольное окно,
  которое открывается вместе с ассистентом.

Тот же режим можно включить вручную: ``python main.py --background``.

На Linux скрипт делает то же самое, но ярлык — это ``.desktop``-файл
(``Terminal=false``), а копия интерпретатора не нужна. Формат файла и путь к
рабочему столу выбирает платформенный слой, см. ``platform_layer``.

Запуск::

    python make_shortcut.py                      # создать или обновить ярлык
    python make_shortcut.py --remove             # удалить ярлык
    python make_shortcut.py --name "Ассистент"   # другое имя ярлыка
    python make_shortcut.py --no-exe-copy        # не делать копию интерпретатора
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_NAME = "Пятница"
PYATNITSA_EXE_NAME = "Пятница.exe"
DESCRIPTION = "Пятница — голосовой ассистент (фоновый запуск, настольное окно)"

# Настоящий лаунчер весит несколько мегабайт, копия pythonw.exe — около 100 КБ.
# По размеру и различаем: перезаписывать собранный лаунчер копией нельзя.
LAUNCHER_MIN_BYTES = 1024 * 1024


def desktop_dir() -> Path:
    """Рабочий стол пользователя — его знает платформенный слой.

    Windows: ``Desktop``, в том числе переехавший в OneDrive. Linux:
    ``$XDG_DESKTOP_DIR`` или ``~/Desktop``.
    """
    from platform_layer import get_platform

    return get_platform().apps.desktop_dir()


def pythonw() -> Path:
    """Интерпретатор для запуска без окна консоли.

    На Windows это ``pythonw.exe`` рядом с текущим интерпретатором; на Linux
    консоли у ярлыка нет по построению (``Terminal=false``), поэтому берём
    ``sys.executable`` как есть.
    """
    candidate = Path(sys.executable).with_name("pythonw.exe")
    return candidate if candidate.exists() else Path(sys.executable)


def is_windows() -> bool:
    """Нужно ли готовить копию интерпретатора под именем «Пятница.exe»."""
    from platform_layer import get_platform

    return get_platform().name == "windows"


def link_path(name: str) -> Path:
    """Путь ярлыка: ``.lnk`` на Windows, ``.desktop`` на Linux."""
    suffix = ".lnk" if is_windows() else ".desktop"
    return desktop_dir() / f"{name}{suffix}"


def _log_file() -> Path:
    """Куда пишется журнал: на Linux это XDG-каталог данных, а не ``data/``."""
    from config import LOG_FILE

    return LOG_FILE


def launcher_exe() -> Path | None:
    """Собранный лаунчер «Пятница.exe», если он есть (см. build_exe.py)."""
    target = BASE_DIR / PYATNITSA_EXE_NAME
    try:
        if target.exists() and target.stat().st_size >= LAUNCHER_MIN_BYTES:
            return target
    except OSError:
        pass
    return None


def pyatnitsa_exe() -> Path:
    """Копия pythonw.exe под именем «Пятница.exe» — имя процесса в диспетчере.

    Диспетчер задач показывает имя файла, а не заголовок окна, поэтому
    переименованная копия интерпретатора видна как «Пятница.exe». Python при
    этом работает нормально: свою библиотеку он находит по реестру, а не по
    имени файла — проверено на этой машине (``sys.prefix`` определяется верно,
    сторонние пакеты импортируются).

    Собранный лаунчер не трогаем: он и есть «Пятница.exe», и перезапись
    копией интерпретатора уничтожила бы его.

    Если скопировать не удалось (нет прав, занят файл) — возвращаем обычный
    ``pythonw.exe``: ярлык всё равно рабочий, просто имя процесса будет другим.

    На Linux копия интерпретатора не нужна и вредна: там имя процесса в
    списке задач берётся не из имени файла, а ``.desktop``-запись и так
    называется «Пятница».
    """
    built = launcher_exe()
    if built is not None:
        return built
    if not is_windows():
        return pythonw()

    target = BASE_DIR / PYATNITSA_EXE_NAME
    source = pythonw()
    try:
        if not target.exists() or target.stat().st_size != source.stat().st_size:
            shutil.copy2(source, target)
    except OSError as exc:
        print(f"[i] Не удалось подготовить {PYATNITSA_EXE_NAME}: {exc}")
        return source
    return target


def create_shortcut(name: str, exe_copy: bool = True) -> int:
    from platform_layer import get_platform

    main_py = BASE_DIR / "main.py"
    link = link_path(name)

    # Лаунчер знает, что запускать, — аргументы ему не нужны.
    built = launcher_exe() if exe_copy else None
    if built is not None:
        target = built
        arguments = ""
    else:
        target = pyatnitsa_exe() if exe_copy else pythonw()
        arguments = f'"{main_py}" --background'

    if not get_platform().apps.create_shortcut(
            link, target, arguments, BASE_DIR, DESCRIPTION):
        print(f"Не удалось создать ярлык: {link}")
        print("  подробности — в журнале сбоев (см. «Пятница, что не работает»).")
        return 1

    print(f"Ярлык создан: {link}")
    print(f"  команда:      {target.name} {arguments}".rstrip())
    print(f"  рабочая папка: {BASE_DIR}")
    print(f"  окна консоли нет, лог — {_log_file()}, "
          "интерфейс откроется вместе с ассистентом.")
    if built is not None:
        print("  лаунчер сам находит Python и запускает ядро (pythonw.exe).")
    else:
        print(f"  в диспетчере задач процесс виден как «{target.name}».")
    return 0


def remove_shortcut(name: str) -> int:
    link = link_path(name)
    removed = False
    if link.exists():
        link.unlink()
        print(f"Ярлык удалён: {link}")
        removed = True
    else:
        print(f"Ярлыка нет: {link}")

    # Копию интерпретатора убираем вместе с ярлыком — это её единственный смысл.
    exe = BASE_DIR / PYATNITSA_EXE_NAME
    if is_windows() and exe.exists():
        try:
            exe.unlink()
            print(f"Копия интерпретатора удалена: {exe}")
        except OSError as exc:
            print(f"[i] Не удалось удалить {exe}: {exc}")

    return 0 if removed else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Ярлык Пятницы на рабочем столе")
    parser.add_argument("--name", default=DEFAULT_NAME, help="имя ярлыка")
    parser.add_argument("--remove", action="store_true", help="удалить ярлык")
    parser.add_argument("--no-exe-copy", action="store_true",
                        help="не делать копию pythonw.exe под именем «Пятница.exe»")
    args = parser.parse_args()

    if args.remove:
        return remove_shortcut(args.name)
    return create_shortcut(args.name, exe_copy=not args.no_exe_copy)


if __name__ == "__main__":
    sys.exit(main())
