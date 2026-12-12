# -*- coding: utf-8 -*-
"""Импорт приложения не требует Windows-пакетов.

Главное условие работы на Linux: ни один модуль ядра не должен тянуть
``pywin32``, ``pycaw``, ``comtypes``, ``winrt``, ``winsound``, ``winreg``,
``pyautogui`` или ``pyperclip`` на этапе импорта. Пакетов этих на Linux либо
нет вовсе, либо они требуют системных библиотек.

Проверка идёт в отдельном процессе с заблокированными модулями: так она
одинаково работает на обеих ОС и на Windows ловит то же, что сломается на
Linux. Без этого «портирование» проверялось бы только живым запуском, а его
в CI нет.
"""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent

#: Пакеты, которых не должно быть в цепочке импорта: Windows-only либо
#: требующие системных библиотек рабочего стола.
BLOCKED = (
    "win32gui", "win32con", "win32api", "win32com", "win32process",
    "win32clipboard", "pythoncom", "winreg", "winrt", "pycaw", "comtypes",
    "winsound", "pyautogui", "pyttsx3", "pyperclip",
)

#: Модули, которые обязаны импортироваться: от них зависит запуск ядра.
MODULES = (
    "config", "utils", "actions", "handlers", "tts", "vision", "brain",
    "speech", "asr", "scheduler", "telegram_bot", "api", "overlay", "music",
    "scenarios", "pyatnitsa_core", "launcher", "make_shortcut",
)

#: Скрипт проверки: блокирует пакеты и импортирует модули по одному, чтобы
#: в отчёте было видно, какой именно упал.
#:
#: Заблокированные модули ещё и вычищаются из ``sys.modules``: ``winreg`` на
#: Windows попадает туда при старте интерпретатора, и без чистки ``import``
#: вернул бы готовый модуль, не спросив meta_path.
SCRIPT = """
import sys

BLOCKED = {blocked!r}
MODULES = {modules!r}


class Blocker:
    \"\"\"Запрещает импорт пакетов из BLOCKED — как на чужой ОС.\"\"\"

    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in BLOCKED:
            raise ImportError("пакета нет на этой ОС: " + name)
        return None


for loaded in [name for name in sys.modules if name.split(".")[0] in BLOCKED]:
    del sys.modules[loaded]
sys.meta_path.insert(0, Blocker())

failed = []
for module in MODULES:
    try:
        __import__(module)
    except Exception as exc:
        failed.append("{{}}: {{}}: {{}}".format(module, type(exc).__name__, exc))

print("\\n".join(failed))
raise SystemExit(1 if failed else 0)
"""

#: Скрипт проверки звука: пакет установлен, но его импорт падает.
#:
#: ``sounddevice`` поднимает PortAudio прямо при импорте, и на машине без
#: звукового сервера (headless, контейнер, CI) это ``PortAudioError`` — не
#: ImportError. Падение эмулируется на ``exec_module``, а не на ``find_spec``:
#: ``config._has`` проверяет наличие пакета через find_spec и обязан видеть его
#: на месте — как на реальной машине с установленным sounddevice.
AUDIO_SCRIPT = """
import importlib.abc
import importlib.machinery
import sys

MODULES = {modules!r}
FAILING = {failing!r}


class FailingLoader(importlib.abc.Loader):
    \"\"\"Модуль есть, но импорт падает: как PortAudio без сервера.\"\"\"

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        raise RuntimeError("PortAudioError: Can not connect to server")


class FailingFinder(importlib.abc.MetaPathFinder):
    \"\"\"Отдаёт падающий загрузчик только для FAILING.\"\"\"

    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] != FAILING:
            return None
        return importlib.machinery.ModuleSpec(name, FailingLoader())


for loaded in [n for n in list(sys.modules) if n.split(".")[0] == FAILING]:
    del sys.modules[loaded]
sys.meta_path.insert(0, FailingFinder())

failed = []
for module in MODULES:
    try:
        __import__(module)
    except Exception as exc:
        failed.append("{{}}: {{}}: {{}}".format(module, type(exc).__name__, exc))

print("\\n".join(failed))
raise SystemExit(1 if failed else 0)
"""


class ImportWithoutWindowsTests(unittest.TestCase):
    """Ядро импортируется без Windows-пакетов."""

    @classmethod
    def setUpClass(cls):
        script = SCRIPT.format(blocked=BLOCKED, modules=MODULES)
        cls.result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=str(APP_DIR), capture_output=True, text=True, timeout=300,
        )

    def test_imports_succeed(self):
        if self.result.returncode != 0:
            self.fail(
                "Без Windows-пакетов не импортировались:\n"
                + (self.result.stdout.strip() or self.result.stderr.strip())
                + "\nПеренесите вызов в platform_layer/windows/ или сделайте "
                  "импорт внутри метода.",
            )

    def test_blocker_really_blocks(self):
        """Защита от «заблокировали пустоту»: контрольный пакет обязан упасть.

        ``win32gui`` берём, а не ``winreg``: ``winreg`` на Windows уже лежит в
        ``sys.modules`` с момента старта, и проверка ничего бы не показала.
        """
        script = (
            f"BLOCKED = {BLOCKED!r}\n"
            "class Blocker:\n"
            "    def find_spec(self, name, path=None, target=None):\n"
            "        if name.split('.')[0] in BLOCKED:\n"
            "            raise ImportError('заблокировано')\n"
            "        return None\n"
            "import sys\n"
            "for loaded in [n for n in sys.modules if n.split('.')[0] in BLOCKED]:\n"
            "    del sys.modules[loaded]\n"
            "sys.meta_path.insert(0, Blocker())\n"
            "try:\n"
            "    import win32gui\n"
            "except ImportError:\n"
            "    raise SystemExit(0)\n"
            "raise SystemExit(1)\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=str(APP_DIR), capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)


class AudioUnavailableTests(unittest.TestCase):
    """Нет звукового сервера — приложение всё равно импортируется.

    ``sounddevice`` поднимает PortAudio при импорте и падает с
    ``PortAudioError``, если сервера нет. Так выглядит headless-машина,
    контейнер и CI: ядро обязано подняться, а озвучка — уйти на запасной путь.
    """

    @classmethod
    def setUpClass(cls):
        script = AUDIO_SCRIPT.format(modules=MODULES, failing="sounddevice")
        cls.result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=str(APP_DIR), capture_output=True, text=True, timeout=300,
        )

    def test_imports_survive_missing_audio_server(self):
        if self.result.returncode != 0:
            self.fail(
                "Без звукового сервера не импортировались:\n"
                + (self.result.stdout.strip() or self.result.stderr.strip())
                + "\nИмпорт sounddevice ловится шире, чем ImportError: "
                  "PortAudioError поднимается уже при импорте.",
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
