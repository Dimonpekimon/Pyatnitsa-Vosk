# -*- coding: utf-8 -*-
"""Оверлей: флаги обхода, поиск Electron и остановка окна.

Проверяется то, что можно проверить без графической сессии: сам Electron здесь
не запускается. Остановка проверяется на настоящем процессе — это единственный
способ убедиться, что группа процессов гасится целиком.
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

import overlay


class FlagsTests(unittest.TestCase):
    """Файл-памятка обхода: читается, чистится и переживает мусор."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.flags_file = Path(self._tmp.name) / "overlay_flags.json"
        patcher = mock.patch.object(overlay, "FLAGS_FILE", self.flags_file)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_roundtrip(self):
        overlay._save_flags(list(overlay.FALLBACK_FLAGS))
        self.assertEqual(overlay._load_flags(), list(overlay.FALLBACK_FLAGS))

    def test_foreign_flags_are_dropped(self):
        """Чужой флаг (например, сохранённый на другой ОС) не применяется."""
        self.flags_file.write_text(json.dumps({"flags": ["--no-sandbox", "--evil"]}),
                                   encoding="utf-8")
        loaded = overlay._load_flags()
        for flag in loaded:
            self.assertIn(flag, overlay.FALLBACK_FLAGS)

    def test_broken_file_is_not_an_error(self):
        self.flags_file.write_text("{ это не json", encoding="utf-8")
        self.assertEqual(overlay._load_flags(), [])

    def test_missing_file_is_not_an_error(self):
        self.assertEqual(overlay._load_flags(), [])

    def test_fallback_flags_match_the_platform(self):
        """На Windows обход — про sandbox GPU, на Linux — про user namespaces."""
        expected = "--disable-gpu-sandbox" if os.name == "nt" else "--no-sandbox"
        self.assertEqual(overlay.FALLBACK_FLAGS, [expected])


class NodeLookupTests(unittest.TestCase):
    """Поиск Node: явная настройка важнее PATH и стандартных мест."""

    def test_explicit_path_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "node"
            fake.write_text("", encoding="utf-8")
            with mock.patch.dict(os.environ, {"PYATNITSA_NODE": str(fake)}):
                self.assertEqual(overlay.node_path(), str(fake))

    def test_install_dirs_have_no_duplicates(self):
        dirs = list(overlay._node_install_dirs())
        self.assertEqual(len(dirs), len(set(dirs)))

    def test_launch_without_electron_reports_none(self):
        with mock.patch.object(overlay, "electron_path", return_value=None):
            self.assertIsNone(overlay._launch_once("http://127.0.0.1:8765", []))


class StopTests(unittest.TestCase):
    """Остановка гасит процесс и не падает при повторном вызове."""

    def _spawn(self) -> subprocess.Popen:
        return subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            start_new_session=(os.name != "nt"),
        )

    def test_stop_terminates_process(self):
        process = self._spawn()
        self.addCleanup(lambda: process.poll() is None and process.kill())
        overlay_process = overlay.OverlayProcess(process, allow_fallback=False)
        overlay_process.stop(timeout=10)
        self.assertIsNotNone(process.poll(), msg="процесс остался жив")

    def test_stop_is_idempotent(self):
        process = self._spawn()
        self.addCleanup(lambda: process.poll() is None and process.kill())
        overlay_process = overlay.OverlayProcess(process, allow_fallback=False)
        overlay_process.stop(timeout=10)
        overlay_process.stop(timeout=10)     # второй вызов ничего не делает
        self.assertIsNotNone(process.poll())

    @unittest.skipIf(os.name == "nt", "группы процессов — только POSIX")
    def test_stop_kills_the_whole_group(self):
        """Electron порождает детей: они должны умереть вместе с родителем."""
        script = (
            "import subprocess, sys, time\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
            "print(child.pid, flush=True)\n"
            "time.sleep(30)\n"
        )
        process = subprocess.Popen([sys.executable, "-c", script],
                                   stdout=subprocess.PIPE, start_new_session=True,
                                   text=True)
        self.addCleanup(lambda: process.poll() is None and process.kill())
        child_pid = int(process.stdout.readline().strip())
        overlay.OverlayProcess(process, allow_fallback=False).stop(timeout=10)
        self.assertIsNotNone(process.poll())
        with self.assertRaises(ProcessLookupError):
            os.kill(child_pid, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
