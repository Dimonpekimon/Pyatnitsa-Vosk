# -*- coding: utf-8 -*-
"""Проверки запускатора «Пятница.exe».

Лаунчер — единственная точка входа с рабочего стола, и его ошибки не видны:
из Проводника нет консоли. Поэтому проверяем ровно то, от чего зависит
«щелчок по ярлыку что-то делает»: ожидание готовности ядра, распознавание
падения на старте и текст, который увидит человек.

Запуск::

    python -m unittest test_launcher
"""

import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import launcher


class FakeProcess:
    """Подмена Popen: живёт заданное число опросов, потом «умирает»."""

    def __init__(self, alive_ticks=None, code=1):
        self.pid = 4242
        self._ticks = alive_ticks
        self._code = code

    def poll(self):
        if self._ticks is None:
            return None
        if self._ticks <= 0:
            return self._code
        self._ticks -= 1
        return None


class WaitReadyTests(unittest.TestCase):
    """Ожидание готовности: главное — не считать успехом падение на загрузке."""

    def test_ready_when_core_answers_and_process_lives(self):
        process = FakeProcess(alive_ticks=None)
        with mock.patch.object(launcher, "api_alive", return_value=True), \
                mock.patch.object(launcher, "STABLE_SEC", 0.3), \
                mock.patch.object(launcher, "log"):
            self.assertTrue(launcher.wait_ready(process, None, seconds=3.0))

    def test_dead_process_is_failure(self):
        process = FakeProcess(alive_ticks=0)
        with mock.patch.object(launcher, "api_alive", return_value=False), \
                mock.patch.object(launcher, "log"):
            self.assertFalse(launcher.wait_ready(process, None, seconds=3.0))

    def test_crash_after_first_answer_is_failure(self):
        """Раньше здесь возвращалось True: ядро ответило, а через секунду упало."""
        process = FakeProcess(alive_ticks=1)
        with mock.patch.object(launcher, "api_alive", return_value=True), \
                mock.patch.object(launcher, "STABLE_SEC", 1.0), \
                mock.patch.object(launcher, "log"):
            self.assertFalse(launcher.wait_ready(process, None, seconds=3.0))

    def test_silent_but_alive_is_unknown(self):
        process = FakeProcess(alive_ticks=None)
        with mock.patch.object(launcher, "api_alive", return_value=False), \
                mock.patch.object(launcher, "log"):
            self.assertIsNone(launcher.wait_ready(process, None, seconds=0.6))


class PortTests(unittest.TestCase):
    """Порт нужен, чтобы отличить «никого нет» от зависшего экземпляра."""

    def test_busy_port(self):
        with mock.patch.object(launcher.socket, "create_connection") as connect:
            connect.return_value.__enter__.return_value = object()
            self.assertTrue(launcher.port_open())

    def test_free_port(self):
        with mock.patch.object(launcher.socket, "create_connection",
                               side_effect=OSError("отказано")):
            self.assertFalse(launcher.port_open())


class HealthCheckTests(unittest.TestCase):
    """«Ядро живо?» — проверка, от которой зависит «не поднимать вторую»."""

    def test_alive_core_is_detected(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                body = b'{"ok": true}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):  # noqa: D401
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/api/health"
            with mock.patch.object(launcher, "API_HEALTH", url):
                self.assertTrue(launcher.api_alive())
        finally:
            server.shutdown()
            server.server_close()

    def test_dead_proxy_does_not_hide_running_core(self):
        """Мёртвый прокси в настройках не должен превращаться во «второй запуск»."""
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

            def log_message(self, *args):  # noqa: D401
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/api/health"
            broken = {
                "HTTP_PROXY": "http://127.0.0.1:9",
                "HTTPS_PROXY": "http://127.0.0.1:9",
                "ALL_PROXY": "http://127.0.0.1:9",
                "NO_PROXY": "",
            }
            with mock.patch.object(launcher, "API_HEALTH", url), \
                    mock.patch.dict(os.environ, broken):
                self.assertTrue(launcher.api_alive())
        finally:
            server.shutdown()
            server.server_close()

    def test_dead_core_is_not_alive(self):
        with mock.patch.object(launcher, "API_HEALTH",
                               "http://127.0.0.1:9/api/health"):
            self.assertFalse(launcher.api_alive(timeout=0.4))


class LogTailTests(unittest.TestCase):
    """Хвост журнала попадает в окно с ошибкой — значит должен читаться."""

    def test_returns_last_lines(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "data").mkdir()
            (root / "data" / "pyatnitsa.log").write_text(
                "\n".join(f"строка {number}" for number in range(1, 11)),
                encoding="utf-8",
            )
            tail = launcher.log_tail(root, lines=3)
            self.assertEqual(tail.splitlines(), ["строка 8", "строка 9", "строка 10"])

    def test_missing_log_is_empty(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(launcher.log_tail(Path(folder)), "")
        self.assertEqual(launcher.log_tail(None), "")


class LaunchRetryTests(unittest.TestCase):
    """Сорвавшаяся попытка повторяется, удачная — прекращает попытки."""

    def test_retries_after_failure(self):
        with mock.patch.object(launcher, "_launch_once", side_effect=[False, True]) as once, \
                mock.patch.object(launcher, "RETRY_PAUSE_SEC", 0.0), \
                mock.patch.object(launcher, "log"):
            self.assertTrue(launcher.launch(Path("."), Path("pythonw.exe")))
        self.assertEqual(once.call_count, 2)

    def test_stops_after_success(self):
        with mock.patch.object(launcher, "_launch_once", return_value=True) as once, \
                mock.patch.object(launcher, "log"):
            self.assertTrue(launcher.launch(Path("."), Path("pythonw.exe")))
        self.assertEqual(once.call_count, 1)

    def test_gives_up_after_all_attempts(self):
        with mock.patch.object(launcher, "_launch_once", return_value=False) as once, \
                mock.patch.object(launcher, "RETRY_PAUSE_SEC", 0.0), \
                mock.patch.object(launcher, "log"):
            self.assertFalse(launcher.launch(Path("."), Path("pythonw.exe")))
        self.assertEqual(once.call_count, launcher.LAUNCH_ATTEMPTS)


if __name__ == "__main__":
    unittest.main(verbosity=2)
