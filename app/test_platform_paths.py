# -*- coding: utf-8 -*-
"""Пути платформенного слоя: %APPDATA% на Windows и XDG на Linux.

Тесты платформенно-независимы: обе ветки проверяются на любой ОС, потому что
окружение и домашний каталог передаются в резолверы аргументами. Поэтому
Windows-ветка проверяется и в ubuntu-CI, и наоборот.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from platform_layer import paths
from platform_layer.base import Paths

import config

APP_DIR = Path(__file__).resolve().parent

#: Типичное окружение Windows-пользователя bob.
WINDOWS_ENV = {
    "APPDATA": r"C:\Users\bob\AppData\Roaming",
    "LOCALAPPDATA": r"C:\Users\bob\AppData\Local",
}
WINDOWS_HOME = Path(r"C:\Users\bob")


def make_dirs(root: Path) -> paths.AppDirs:
    """Каталоги во временной папке — для тестов, которым нужны все поля."""
    return paths.AppDirs(
        config=root / "config",
        data=root / "data",
        cache=root / "cache",
        documents=root / "documents",
        screenshots=root / "screenshots",
    )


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

    def test_portable_layout_keeps_files_next_to_program(self):
        """Так работает установленная версия: менять это нельзя.

        Перенос настроек в %APPDATA% потерял бы файл у уже установленной
        версии — вместе с ключом нейросети и выбранным голосом.
        """
        dirs = paths.windows_dirs(env=WINDOWS_ENV, home=WINDOWS_HOME, root=Path(r"D:\Pyatnitsa"))
        self.assertEqual(dirs.config_dir(), Path(r"D:\Pyatnitsa"))
        self.assertEqual(dirs.data_dir(), Path(r"D:\Pyatnitsa") / "data")
        self.assertEqual(dirs.cache_dir(), Path(r"D:\Pyatnitsa") / "data" / "tts_cache")

    def test_documents_and_screenshots_are_in_documents(self):
        """Скриншоты лежат в «Документах» — там их ищет пользователь."""
        dirs = paths.windows_dirs(env=WINDOWS_ENV, home=WINDOWS_HOME, root=Path(r"D:\Pyatnitsa"))
        self.assertEqual(dirs.documents_dir(), WINDOWS_HOME / "Documents")
        self.assertEqual(dirs.screenshots_dir(),
                         WINDOWS_HOME / "Documents" / paths.SCREENSHOT_DIR_NAME)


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

    def test_screenshots_go_to_pictures(self):
        """В Linux снимки ждут в «Изображениях», а не в «Документах»."""
        dirs = paths.linux_dirs(env={}, home=Path("/home/bob"))
        self.assertEqual(dirs.screenshots_dir(),
                         Path("/home/bob/Pictures") / paths.SCREENSHOT_DIR_NAME)

    def test_localized_user_dirs_are_honoured(self):
        """xdg-user-dirs пишет ``$HOME/Изображения`` — это надо раскрыть."""
        env = {"XDG_PICTURES_DIR": "$HOME/Изображения",
               "XDG_DOCUMENTS_DIR": "${HOME}/Документы"}
        dirs = paths.linux_dirs(env=env, home=Path("/home/bob"))
        self.assertEqual(dirs.screenshots_dir(),
                         Path("/home/bob/Изображения") / paths.SCREENSHOT_DIR_NAME)
        self.assertEqual(dirs.documents_dir(), Path("/home/bob/Документы"))


class EnsureDirsTests(unittest.TestCase):
    """ensure_dirs создаёт каталоги приложения и не падает на повторе."""

    def test_creates_all_three(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dirs = make_dirs(root)
            self.assertFalse((root / "config").exists())
            dirs.ensure_dirs()
            for path in (dirs.config_dir(), dirs.data_dir(), dirs.cache_dir()):
                self.assertTrue(path.is_dir(), msg=f"не создан {path}")

    def test_user_folders_are_not_created(self):
        """«Документы» и «Изображения» — папки пользователя, их не заводим."""
        with tempfile.TemporaryDirectory() as tmp:
            dirs = make_dirs(Path(tmp))
            dirs.ensure_dirs()
            self.assertFalse(dirs.documents_dir().exists())
            self.assertFalse(dirs.screenshots_dir().exists())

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


class ConfigPathsTests(unittest.TestCase):
    """``config.py`` берёт каталоги у платформенного слоя, а не считает сам.

    Проверка идёт отдельным процессом с подменённым ``get_platform``: только
    так видно, что на Linux настройки действительно уезжают в XDG, а не
    остаются рядом с программой.

    ``sys.platform`` здесь не подменяется намеренно: от него зависит стандартная
    библиотека (`shutil` на «win32» тянет `_winapi`), и такой тест падал бы на
    Linux раньше, чем проверял что-то по делу.
    """

    SCRIPT = """
import json
from pathlib import Path

import platform_layer
from platform_layer import paths

home = Path({home!r})


class FakePlatform:
    \"\"\"Платформа нужной ОС: только каталоги, остальное не нужно.\"\"\"

    name = {name!r}
    paths = {dirs}


platform_layer.get_platform = lambda: FakePlatform()

import config

print(json.dumps({{
    "settings": str(config.SETTINGS_FILE),
    "data": str(config.DATA_DIR),
    "cache": str(config.CACHE_DIR),
    "screenshots": str(config.SCREENSHOT_DIR),
    "commands": str(config.COMMANDS_FILE),
}}))
"""

    def _config_paths(self, dirs_call: str, name: str, home: Path) -> dict:
        env = dict(os.environ)
        for key in list(env):
            if key.startswith("XDG_"):
                del env[key]
        env["HOME"] = str(home)
        env["USERPROFILE"] = str(home)          # Path.home() на Windows
        script = self.SCRIPT.format(home=str(home), name=name, dirs=dirs_call)
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=str(APP_DIR), env=env, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr[-2000:])
        return json.loads(result.stdout.strip().splitlines()[-1])

    def test_linux_uses_xdg(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            paths_ = self._config_paths("paths.linux_dirs(env={}, home=home)", "linux", home)
        self.assertEqual(paths_["settings"],
                         str(home / ".config" / "pyatnitsa" / "pyatnitsa_settings.json"))
        self.assertEqual(paths_["data"], str(home / ".local" / "share" / "pyatnitsa"))
        self.assertEqual(paths_["cache"], str(home / ".cache" / "pyatnitsa"))
        self.assertEqual(paths_["screenshots"],
                         str(home / "Pictures" / "Скриншоты Пятницы"))

    def test_windows_keeps_files_next_to_program(self):
        """Поведение Windows не меняется: настройки рядом с программой."""
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            dirs = f"paths.windows_dirs(env={{}}, home=home, root=Path({str(APP_DIR)!r}))"
            paths_ = self._config_paths(dirs, "windows", home)
        self.assertEqual(paths_["settings"], str(APP_DIR / "pyatnitsa_settings.json"))
        self.assertEqual(paths_["data"], str(APP_DIR / "data"))
        self.assertEqual(paths_["cache"], str(APP_DIR / "data" / "tts_cache"))

    def test_settings_migrate_from_program_dir(self):
        """Скопировал папку с программой и запустил — настройки должны переехать."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "pyatnitsa_settings.json").write_text(
                '{"ASSISTANT_NAME": "Пятница"}', encoding="utf-8")
            target = base / "config" / "pyatnitsa_settings.json"
            target.parent.mkdir()
            with mock.patch.object(config, "BASE_DIR", base), \
                    mock.patch.object(config, "SETTINGS_FILE", target):
                config._migrate_settings()
            self.assertTrue(target.is_file(), msg="настройки не переехали")
            self.assertIn("ASSISTANT_NAME", target.read_text(encoding="utf-8"))

    def test_existing_settings_are_not_overwritten(self):
        """Свои настройки главнее старых рядом с программой."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "pyatnitsa_settings.json").write_text('{"old": 1}', encoding="utf-8")
            target = base / "config" / "pyatnitsa_settings.json"
            target.parent.mkdir()
            target.write_text('{"new": 2}', encoding="utf-8")
            with mock.patch.object(config, "BASE_DIR", base), \
                    mock.patch.object(config, "SETTINGS_FILE", target):
                config._migrate_settings()
            self.assertEqual(target.read_text(encoding="utf-8"), '{"new": 2}')


if __name__ == "__main__":
    unittest.main()
