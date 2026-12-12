# -*- coding: utf-8 -*-
"""Контракт платформенного слоя: выбор ОС, заглушки Linux и рабочая заглушка.

Проверяется три вещи, на которых держится этап 0:

* ``get_platform()`` выбирает реализацию по ``sys.platform`` и делает это один
  раз за процесс;
* Linux-заглушки не «молчат», а падают с понятным сообщением;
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
        groups = {
            "paths": base.Paths,
            "apps": base.Apps,
            "media": base.Media,
            "power": base.Power,
            "notify": base.Notify,
            "clipboard": base.Clipboard,
            "ocr": base.Ocr,
            "tts": base.TtsPlayback,
        }
        for name, contract in groups.items():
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


class LinuxStubTests(unittest.TestCase):
    """Каждый метод Linux-заглушки обязан явно сказать, что не реализован."""

    #: (группа, метод, аргументы) — по одному вызову на каждый метод контракта.
    CALLS = (
        ("apps", "launch", ("xdg-open", ["https://example.com"])),
        ("apps", "open_path", (Path("/tmp/file.txt"), "файл")),
        ("apps", "open_url", ("https://example.com",)),
        ("apps", "open_app", ("telegram",)),
        ("apps", "open_terminal", ()),
        ("apps", "open_settings", ("звук",)),
        ("apps", "open_common_folder", ("загрузки",)),
        ("apps", "find_shortcut", ("telegram",)),
        ("media", "screenshot", ()),
        ("media", "media_key", (0xB3,)),
        ("media", "volume", ("up",)),
        ("media", "brightness", ("down",)),
        ("power", "lock_screen", ()),
        ("power", "shutdown", ()),
        ("power", "reboot", ()),
        ("power", "cancel_shutdown", ()),
        ("power", "sleep_mode", ()),
        ("power", "monitor_off", ()),
        ("power", "battery", ()),
        ("notify", "notify", ("Заголовок", "Текст")),
        ("clipboard", "get", ()),
        ("clipboard", "set", ("текст",)),
        ("clipboard", "raw", ()),
        ("ocr", "recognize", (Path("/tmp/screen.png"),)),
        ("tts", "play", (Path("/tmp/voice.wav"),)),
        ("tts", "stop", ()),
    )

    def setUp(self):
        with mock.patch("sys.platform", "linux"):
            self.platform = platform_layer._build_platform()

    def test_paths_are_real_not_stub(self):
        """Пути — единственная группа, которая на Linux работает по-настоящему."""
        self.assertTrue(str(self.platform.paths.data_dir()).endswith("pyatnitsa"))

    def test_every_method_raises_with_clear_message(self):
        for group, method, args in self.CALLS:
            with self.subTest(group=group, method=method):
                target = getattr(getattr(self.platform, group), method)
                with self.assertRaises(NotImplementedError) as caught:
                    target(*args)
                message = str(caught.exception)
                self.assertIn("Linux", message)
                self.assertIn("PORTING.md", message)


class StubPlatformTests(unittest.TestCase):
    """Заглушка работает: не падает и запоминает вызовы."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.platform = stub.build_stub_platform(
            AppDirs(config=root / "config", data=root / "data", cache=root / "cache"),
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
        self.assertIsNone(self.platform.media.screenshot())
        self.assertEqual(self.platform.ocr.recognize(Path("/tmp/x.png")), "")

    def test_satisfies_contracts(self):
        self.assertIsInstance(self.platform.apps, base.Apps)
        self.assertIsInstance(self.platform.clipboard, base.Clipboard)
        self.assertIsInstance(self.platform.tts, base.TtsPlayback)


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
