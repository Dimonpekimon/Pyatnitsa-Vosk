# -*- coding: utf-8 -*-
"""Подключение ядра Пятницы 3.7 к тестовой версии.

Тестовая версия — отдельная папка, но **не отдельная копия проекта**: ядро
(``pyatnitsa_core``, ``brain``, ``actions``, ``handlers``, ``asr``) лежит в
``installer/app`` и импортируется оттуда как есть. Так рабочая версия 3.7 не
меняется ни на строку, а исправления в ядре автоматически попадают в тест.

Модуль обязан импортироваться **первым**: остальные модули пакета на этапе
импорта обращаются к ``config`` и ``utils``.
"""

from __future__ import annotations

import sys
from pathlib import Path

#: Папка тестовой версии (здесь лежат ``voice``, ``tests``, ``data``).
BASE_DIR = Path(__file__).resolve().parent
#: Папка установщика: в ней рядом лежит рабочее приложение ``app``.
INSTALLER_DIR = BASE_DIR.parent
#: Ядро Пятницы 3.7 — источник команд, нейросети и настроек.
APP_DIR = INSTALLER_DIR / "app"


def install() -> Path:
    """Добавляет ядро в ``sys.path`` и возвращает путь к нему.

    Порядок важен: папка тестовой версии обязана идти **раньше** ядра. В
    ядре есть модуль ``voice.py`` (синтез через SAPI), и при обратном порядке
    он заслоняет пакет ``voice`` тестовой версии — Python честно говорит
    «voice is not a package».

    Идемпотентно: повторный вызов не плодит дубликаты в ``sys.path``.
    """
    if not APP_DIR.is_dir():
        raise RuntimeError(
            f"Не найдено ядро Пятницы: {APP_DIR}. "
            "Тестовая версия должна лежать в installer/test_version рядом с installer/app."
        )
    for path in (str(APP_DIR), str(BASE_DIR)):
        if path in sys.path:
            sys.path.remove(path)
    # Сначала ядро, затем тестовая версия поверх него — так локальные модули
    # (``voice``, ``_bootstrap``) выигрывают у одноимённых модулей ядра.
    sys.path.insert(0, str(APP_DIR))
    sys.path.insert(0, str(BASE_DIR))
    return APP_DIR


APP_PATH = install()
