# -*- coding: utf-8 -*-
"""Пути платформенного слоя: %APPDATA% на Windows и XDG на Linux.

Тесты платформенно-независимы: обе ветки проверяются на любой ОС, потому что
окружение и домашний каталог передаются в резолверы аргументами. Поэтому
Windows-ветка проверяется и в ubuntu-CI, и наоборот.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from platform_layer import paths
from platform_layer.base import Paths

#: Типичное окружение Windows-пользователя bob.
WINDOWS_ENV = {
    "APPDATA": r"C:\Users\bob\AppData\Roaming",
    "LOCALAPPDATA": r"C:\Users\bob\AppData\Local",
}
WINDOWS_HOME = Path(r"C:\Users\bob")


class WindowsPathsTests(unittest.TestCase):
    """Windows: настройки в Roaming, данные и кэш — в Local."""

    def test_appdata_and_localappdata_are_used(self):
        dirs = paths.windows_dirs(env=WINDOWS_ENV, home=WINDOWS_HOME)
        self.assertEqual(dirs.config_dir(), Path(WINDOWS_ENV["APPDATA"]) / "Pyatnitsa")
        self.assertEqual(dirs.data_dir(), Path(WINDOWS_ENV["LOCALAPPDATA"]) / "Pyatnitsa")
        self.assertEqual(dirs.cache_dir(),
                         Path(WINDOWS_ENV["LOCALAPPDATA"]) / "Pyatnitsa" / "cache")

    def test_missing_env_falls_back_to_profile(self):
        dirs = paths.windows_dirs(env={}, home=WINDOWS_HOME)
        self.assertEqual(dirs.config_dir(), WINDOWS_HOME / "AppData" / "Roaming" / "Pyatnitsa")
        self.assertEqual(dirs.data_dir(), WINDOWS_HOME / "AppData" / "Local" / "Pyatnitsa")

    def test_blank_env_is_treated_as_missing(self):
        """APPDATA="" — не путь, а «переменная вычищена»."""
        dirs = paths.windows_dirs(env={"APPDATA": "   ", "LOCALAPPDATA": ""}, home=WINDOWS_HOME)
        self.assertEqual(dirs.config_dir(), WINDOWS_HOME / "AppData" / "Roaming" / "Pyatnitsa")

    def test_reads_real_environment_when_not_passed(self):
        with mock.patch.dict(os.environ, WINDOWS_ENV, clear=True):
            dirs = paths.windows_dirs(home=WINDOWS_HOME)
        self.assertEqual(dirs.config_dir(), Path(WINDOWS_ENV["APPDATA"]) / "Pyatnitsa")


class LinuxPathsTests(unittest.TestCase):
    """Linux: XDG Base Directory Specification."""

    def test_xdg_variables_are_used(self):
        env = {
            "XDG_CONFIG_HOME": "/home/bob/.config-custom",
            "XDG_DATA_HOME": "/home/bob/.data-custom",
            "XDG_CACHE_HOME": "/home/bob/.cache-custom",
        }
        dirs = paths.linux_dirs(env=env, home=Path("/home/bob"))
        self.assertEqual(dirs.config_dir(), Path("/home/bob/.config-custom/pyatnitsa"))
        self.assertEqual(dirs.data_dir(), Path("/home/bob/.data-custom/pyatnitsa"))
        self.assertEqual(dirs.cache_dir(), Path("/home/bob/.cache-custom/pyatnitsa"))

    def test_xdg_fallbacks_without_variables(self):
        dirs = paths.linux_dirs(env={}, home=Path("/home/bob"))
        self.assertEqual(dirs.config_dir(), Path("/home/bob/.config/pyatnitsa"))
        self.assertEqual(dirs.data_dir(), Path("/home/bob/.local/share/pyatnitsa"))
        self.assertEqual(dirs.cache_dir(), Path("/home/bob/.cache/pyatnitsa"))

    def test_blank_xdg_is_treated_as_missing(self):
        """По спецификации пустая переменная равна незаданной."""
        dirs = paths.linux_dirs(
            env={"XDG_CONFIG_HOME": "", "XDG_DATA_HOME": "  ", "XDG_CACHE_HOME": ""},
            home=Path("/home/bob"),
        )
        self.assertEqual(dirs.config_dir(), Path("/home/bob/.config/pyatnitsa"))
        self.assertEqual(dirs.cache_dir(), Path("/home/bob/.cache/pyatnitsa"))

    def test_relative_xdg_is_ignored(self):
        """Относительный путь в XDG недопустим: иначе каталог уехал бы в cwd."""
        dirs = paths.linux_dirs(env={"XDG_CONFIG_HOME": "config"}, home=Path("/home/bob"))
        self.assertEqual(dirs.config_dir(), Path("/home/bob/.config/pyatnitsa"))

    def test_tilde_is_expanded_to_given_home(self):
        """~ раскрывается в переданный домашний каталог, а не в реальный."""
        dirs = paths.linux_dirs(env={"XDG_DATA_HOME": "~/share"}, home=Path("/home/bob"))
        self.assertEqual(dirs.data_dir(), Path("/home/bob/share/pyatnitsa"))


class EnsureDirsTests(unittest.TestCase):
    """ensure_dirs создаёт всё три каталога и не падает на повторе."""

    def test_creates_all_three(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dirs = paths.AppDirs(config=root / "c", data=root / "d", cache=root / "k")
            self.assertFalse((root / "c").exists())
            dirs.ensure_dirs()
            for path in (dirs.config_dir(), dirs.data_dir(), dirs.cache_dir()):
                self.assertTrue(path.is_dir(), msg=f"не создан {path}")

    def test_is_idempotent(self):
        """Второй запуск ассистента не должен падать на существующих папках."""
        with tempfile.TemporaryDirectory() as tmp:
            dirs = paths.linux_dirs(env={"XDG_CONFIG_HOME": tmp}, home=Path(tmp))
            dirs.ensure_dirs()
            dirs.ensure_dirs()
            self.assertTrue(dirs.config_dir().is_dir())

    def test_satisfies_paths_contract(self):
        dirs = paths.windows_dirs(env=WINDOWS_ENV, home=WINDOWS_HOME)
        self.assertIsInstance(dirs, Paths)


if __name__ == "__main__":
    unittest.main()
