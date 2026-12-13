# -*- coding: utf-8 -*-
"""Контракт платформенного слоя: выбор ОС, Linux-реализация и заглушка.

Проверяется три вещи:

* ``get_platform()`` выбирает реализацию по ``sys.platform`` и делает это один
  раз за процесс;
* Linux-реализация собирается на любой ОС и отвечает по контракту — на Windows
  её команды просто не находятся, и адаптер честно об этом говорит;
* ``stub`` — рабочая реализация: её можно использовать в тестах, ничего не
  трогая в системе.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import platform_layer
from platform_layer import base, stub
from platform_layer.paths import AppDirs

APP_DIR = Path(__file__).resolve().parent

#: Все группы контракта: имя поля в ``Platform`` -> протокол.
GROUPS = {
    "paths": base.Paths,
    "apps": base.Apps,
    "media": base.Media,
    "power": base.Power,
    "notify": base.Notify,
    "clipboard": base.Clipboard,
    "ocr": base.Ocr,
    "tts": base.TtsPlayback,
    "system": base.System,
    "window_manager": base.WindowManager,
}


def _expected_platform_name() -> str:
    """Имя платформы, которое обязан вернуть ``get_platform()`` на этой ОС."""
    if sys.platform == "win32":
        return "windows"
    if sys.platform.startswith("linux"):
        return "linux"
    return "stub"


class CurrentPlatformTests(unittest.TestCase):
    """Платформа текущей ОС и её контракт."""

    def setUp(self):
        platform_layer.reset_platform()
        self.addCleanup(platform_layer.reset_platform)

    def test_name_matches_sys_platform(self):
        self.assertEqual(platform_layer.get_platform().name, _expected_platform_name())

    def test_singleton_is_reused(self):
        first = platform_layer.get_platform()
        self.assertIs(first, platform_layer.get_platform())

    def test_reset_creates_new_instance(self):
        first = platform_layer.get_platform()
        platform_layer.reset_platform()
        self.assertIsNot(first, platform_layer.get_platform())

    def test_every_group_satisfies_its_contract(self):
        platform = platform_layer.get_platform()
        for name, contract in GROUPS.items():
            with self.subTest(group=name):
                self.assertIsInstance(getattr(platform, name), contract)


class DispatchTests(unittest.TestCase):
    """Выбор реализации по ``sys.platform``, включая незнакомые ОС."""

    def test_linux_platform_builds_linux_implementation(self):
        with mock.patch("sys.platform", "linux"):
            platform = platform_layer._build_platform()
        self.assertEqual(platform.name, "linux")

    def test_linux2_also_counts_as_linux(self):
        with mock.patch("sys.platform", "linux2"):
            platform = platform_layer._build_platform()
        self.assertEqual(platform.name, "linux")

    def test_unknown_os_falls_back_to_stub(self):
        with mock.patch("sys.platform", "darwin"):
            platform = platform_layer._build_platform()
        self.assertEqual(platform.name, "stub")


class LinuxPlatformTests(unittest.TestCase):
    """Linux-реализация собирается и отвечает по контракту.

    Тесты идут на любой ОС: ни один вызов не должен требовать настоящего Linux,
    иначе ubuntu-job проверял бы не то, что нужно. Проверяем то, что от ОС не
    зависит — состав групп и «нет инструмента — есть внятный ответ».
    """

    def setUp(self):
        with mock.patch("sys.platform", "linux"):
            self.platform = platform_layer._build_platform()

    def test_paths_follow_xdg(self):
        """Пути — не заглушка: XDG работает на любом дистрибутиве."""
        self.assertTrue(str(self.platform.paths.data_dir()).endswith("pyatnitsa"))

    def test_all_groups_satisfy_contract(self):
        for name, contract in GROUPS.items():
            with self.subTest(group=name):
                self.assertIsInstance(getattr(self.platform, name), contract)

    def test_no_group_is_a_stub_anymore(self):
        """Регресс-защита: NotImplementedError из Linux-групп больше не летит.

        Этап 0 отдавал заглушки, которые падали с «пока не реализовано». Если
        такое исключение вернётся, пользователь услышит его посреди разговора,
        поэтому вызываем самые «системные» методы и ждём ответ, а не падение.
        Значение не проверяем: на Windows команд просто нет, и адаптер честно
        отвечает «не удалось» — это правильный ответ, а не сбой.
        """
        calls = (
            (self.platform.media, "can_grab", ()),
            (self.platform.power, "battery", ()),
            (self.platform.clipboard, "raw", ()),
            (self.platform.system, "processor", ()),
            (self.platform.system, "memory_usage", ()),
            (self.platform.system, "uptime_seconds", ()),
            (self.platform.window_manager, "handles", ()),
            (self.platform.window_manager, "foreground_title", ()),
            (self.platform.ocr, "recognize", (Path("/tmp/none.png"),)),
        )
        for group, method, args in calls:
            with self.subTest(group=type(group).__name__, method=method):
                getattr(group, method)(*args)  # падение — уже провал подтеста

    def test_missing_tools_give_a_phrase_not_a_crash(self):
        """Нет pactl/brightnessctl — ответ для голоса, а не исключение."""
        volume = self.platform.media.volume("up")
        self.assertIsInstance(volume, str)
        self.assertTrue(volume)

    def test_desktop_shortcut_is_a_desktop_file(self):
        """Ярлык на Linux — .desktop-файл; это чистая запись файла, без ОС."""
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / "Пятница.desktop"
            ok = self.platform.apps.create_shortcut(
                link, Path("/usr/bin/python3"), "main.py --background",
                Path(tmp), "Пятница — голосовой ассистент",
            )
            self.assertTrue(ok)
            body = link.read_text(encoding="utf-8")
        self.assertIn("[Desktop Entry]", body)
        self.assertIn("Exec=/usr/bin/python3 main.py --background", body)
        self.assertIn("Terminal=false", body)


class StubPlatformTests(unittest.TestCase):
    """Заглушка работает: не падает и запоминает вызовы."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.platform = stub.build_stub_platform(
            AppDirs(config=root / "config", data=root / "data", cache=root / "cache",
                    documents=root / "documents", screenshots=root / "screenshots"),
        )

    def test_paths_are_created(self):
        self.platform.paths.ensure_dirs()
        self.assertTrue(self.platform.paths.config_dir().is_dir())
        self.assertTrue(self.platform.paths.data_dir().is_dir())
        self.assertTrue(self.platform.paths.cache_dir().is_dir())

    def test_clipboard_roundtrip(self):
        self.platform.clipboard.set("привет")
        self.assertEqual(self.platform.clipboard.raw(), "привет")
        self.assertIn("привет", self.platform.clipboard.get())

    def test_apps_report_calls(self):
        self.assertTrue(self.platform.apps.launch("telegram"))
        self.platform.apps.open_url("https://example.com")
        self.assertTrue(self.platform.apps.called("launch"))
        self.assertTrue(self.platform.apps.called("open_url"))

    def test_power_and_notify_do_nothing_harmful(self):
        self.platform.power.shutdown()
        self.assertTrue(self.platform.notify.notify("Пятница", "готово"))
        self.assertTrue(self.platform.power.called("shutdown"))

    def test_screenshot_and_ocr_are_empty(self):
        self.assertFalse(self.platform.media.can_grab())
        self.assertFalse(self.platform.media.grab(Path("/tmp/x.png")))
        self.assertEqual(self.platform.ocr.recognize(Path("/tmp/x.png")), "")

    def test_satisfies_contracts(self):
        for name, contract in GROUPS.items():
            with self.subTest(group=name):
                self.assertIsInstance(getattr(self.platform, name), contract)


class ImportIsolationTests(unittest.TestCase):
    """Пакет импортируется без зависимостей приложения.

    Это и есть условие зелёного ubuntu-job: на чистом раннере нет ни pycaw,
    ни winrt, ни даже requests — и импорт платформенного слоя не должен их
    требовать. Проверяется в отдельном процессе, чтобы не зависеть от того,
    что успели импортировать другие тесты.
    """

    SCRIPT = (
        "import sys, platform_layer\n"
        "platform_layer.get_platform()\n"
        "loaded = [name for name in ('config', 'actions', 'tts', 'vision') if name in sys.modules]\n"
        "print(','.join(loaded))\n"
    )

    def test_get_platform_does_not_pull_app_modules(self):
        result = subprocess.run(
            [sys.executable, "-c", self.SCRIPT],
            cwd=str(APP_DIR), capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual("", result.stdout.strip())

    def test_windows_package_imports_without_winapi(self):
        """Импорт windows-адаптеров не требует Windows: WinAPI — внутри методов."""
        import importlib

        module = importlib.import_module("platform_layer.windows")
        self.assertTrue(callable(module.build_platform))


if __name__ == "__main__":
    unittest.main()
