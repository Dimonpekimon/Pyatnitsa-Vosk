# -*- coding: utf-8 -*-
"""Тесты локальной модели: ответы без интернета и порядок движков.

Проверяется:

* локальная модель спрашивается первой, внешняя при этом не дёргается;
* если локальная не ответила — спрашивается внешняя;
* ``LLM_LOCAL_ONLY`` не пускает в интернет вовсе;
* ``LLM_LOCAL_FIRST = False`` ставит внешнюю вперёд;
* локальный адрес не идёт через системный прокси.

Оба «сервиса» — локальные HTTP-серверы с потоковым ответом.

Запуск: ``python test_local_engine.py``.
"""

from __future__ import annotations

import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import brain
import config
from pyatnitsa_core import Pyatnitsa


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        state = self.server.state
        state["calls"] += 1
        state["models"].append(body.get("model"))
        state["last"] = body

        if state.get("status", 200) != 200:
            payload = json.dumps({"error": {"message": state.get("error", "fail")}}
                                 ).encode("utf-8")
            self.send_response(state["status"])
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        text = state["answer"]
        if not body.get("stream"):
            payload = json.dumps({"choices": [{"message": {"content": text}}]}
                                 ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        payload = ("data: " + json.dumps(
            {"choices": [{"delta": {"content": text}}]}) + "\n\n").encode("utf-8")
        self.wfile.write(b"%x\r\n" % len(payload) + payload + b"\r\n")
        done = b"data: [DONE]\n\n"
        self.wfile.write(b"%x\r\n" % len(done) + done + b"\r\n")
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()


class _Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass


class _Speaker:
    def __init__(self):
        self.spoken = []
        self.busy = False

    def say(self, text, **_kwargs):
        self.spoken.append(text)


def _start(answer: str):
    server = _Server(("127.0.0.1", 0), _Handler)
    server.state = {"calls": 0, "models": [], "answer": answer}
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, "http://127.0.0.1:%d/v1" % server.server_port


class LocalEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.local, cls.local_base = _start("Локальный ответ, сэр.")
        cls.remote, cls.remote_base = _start("Внешний ответ, сэр.")

    @classmethod
    def tearDownClass(cls):
        cls.local.shutdown()
        cls.remote.shutdown()

    def setUp(self):
        self.local.state.update(calls=0, models=[], status=200, last={})
        self.remote.state.update(calls=0, models=[], status=200, last={})
        self.saved = dict(
            LLM_PROVIDER=config.LLM_PROVIDER, LLM_API_BASE=config.LLM_API_BASE,
            LLM_MODEL=config.LLM_MODEL, LLM_API_KEY=config.LLM_API_KEY,
            GEMINI_FALLBACK_MODELS=config.GEMINI_FALLBACK_MODELS,
            LLM_STREAMING=config.LLM_STREAMING, THINKING_FILLER=config.THINKING_FILLER,
            LLM_LOCAL_MODEL=config.LLM_LOCAL_MODEL, LLM_LOCAL_BASE=config.LLM_LOCAL_BASE,
            LLM_LOCAL_FIRST=config.LLM_LOCAL_FIRST, LLM_LOCAL_ONLY=config.LLM_LOCAL_ONLY,
        )
        config.LLM_PROVIDER = "openai"
        config.LLM_API_BASE = self.remote_base
        config.LLM_MODEL = "remote-model"
        config.LLM_API_KEY = "test-key"
        config.GEMINI_FALLBACK_MODELS = []
        config.LLM_STREAMING = True
        config.THINKING_FILLER = False
        config.LLM_LOCAL_MODEL = "local-model"
        config.LLM_LOCAL_BASE = self.local_base
        config.LLM_LOCAL_FIRST = True
        config.LLM_LOCAL_ONLY = False

        self.assistant = Pyatnitsa(mode="text", enable_tts=False)
        self.assistant.brain = brain.Brain()
        self.assistant.speaker = _Speaker()

    def tearDown(self):
        for key, value in self.saved.items():
            setattr(config, key, value)

    def test_local_answers_first(self):
        answer = self.assistant.handle("почему небо синее", channel="api")
        self.assertEqual(answer, "Локальный ответ, сэр.")
        self.assertEqual(self.local.state["calls"], 1)
        self.assertEqual(self.remote.state["calls"], 0)

    def test_remote_is_used_when_local_fails(self):
        self.local.state.update(status=500)
        answer = self.assistant.handle("почему небо синее", channel="api")
        self.assertEqual(answer, "Внешний ответ, сэр.")
        self.assertEqual(self.remote.state["calls"], 1)

    def test_local_only_never_goes_online(self):
        config.LLM_LOCAL_ONLY = True
        self.local.state.update(status=500)
        answer = self.assistant.handle("почему небо синее", channel="api")
        self.assertEqual(self.remote.state["calls"], 0)
        self.assertIn("ошибкой", answer)

    def test_remote_first_when_asked(self):
        config.LLM_LOCAL_FIRST = False
        answer = self.assistant.handle("почему небо синее", channel="api")
        self.assertEqual(answer, "Внешний ответ, сэр.")
        self.assertEqual(self.local.state["calls"], 0)

    def test_no_local_model_means_remote_only(self):
        config.LLM_LOCAL_MODEL = ""
        assistant = Pyatnitsa(mode="text", enable_tts=False)
        assistant.brain = brain.Brain()
        assistant.speaker = _Speaker()
        answer = assistant.handle("почему небо синее", channel="api")
        self.assertEqual(answer, "Внешний ответ, сэр.")
        self.assertEqual(self.local.state["calls"], 0)

    def test_local_brain_ignores_proxy(self):
        """Петлевой адрес идёт напрямую, внешний — через системный прокси."""
        engine = self.assistant._local_engine()
        self.assertFalse(engine._session.trust_env)
        external = brain.Brain(provider="openai", base="https://api.example.com/v1",
                               model="m", key="k")
        self.assertTrue(external._session.trust_env)

    def test_reason_comes_from_last_attempt(self):
        self.local.state.update(status=500, error="model not found")
        self.remote.state.update(status=402, error="Insufficient balance")
        answer = self.assistant.handle("почему небо синее", channel="api")
        self.assertIn("денег", answer)

    def test_preload_asks_for_one_token(self):
        """Прогрев — это настоящий запрос: иначе Ollama не поднимет веса."""
        engine = self.assistant._local_engine()
        self.assertTrue(engine.preload())
        self.assertEqual(self.local.state["calls"], 1)
        self.assertEqual(self.local.state["models"], ["local-model"])
        body = self.local.state["last"]
        self.assertEqual(body["max_tokens"], 1)
        self.assertFalse(body["stream"])

    def test_preload_failure_is_not_fatal(self):
        self.local.state.update(status=404, error="model 'local-model' not found")
        self.assertFalse(self.assistant._local_engine().preload())

    def test_preload_skipped_for_gemini(self):
        engine = brain.Brain(provider="gemini", model="gemini-2.0-flash", key="k")
        self.assertFalse(engine.preload())

    def test_warmup_runs_in_background(self):
        """Запуск не ждёт загрузку весов: поток отдельный и демонический."""
        done = threading.Event()
        calls: list = []
        original = brain.Brain.preload

        def fake(self, *args, **kwargs):
            calls.append(self.model)
            done.set()
            return True

        brain.Brain.preload = fake
        try:
            started = time.monotonic()
            self.assistant._warm_local_model()
            elapsed = time.monotonic() - started
        finally:
            brain.Brain.preload = original
        self.assertLess(elapsed, 0.5)
        self.assertTrue(done.wait(2.0))
        self.assertEqual(calls, ["local-model"])

    def _patch_preload(self, result: bool, reachable: bool, calls: list):
        original = brain.Brain.preload

        def fake(self, *args, **kwargs):
            self.preload_reachable = reachable
            calls.append(reachable)
            return result

        brain.Brain.preload = fake
        self.addCleanup(setattr, brain.Brain, "preload", original)

    def test_warm_loop_does_not_retry_when_server_answers(self):
        """404 «модель не скачана» ожиданием не лечится — выходим сразу."""
        calls: list = []
        self._patch_preload(False, True, calls)
        engine = self.assistant._local_engine()
        started = time.monotonic()
        self.assistant._warm_loop(engine)
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertEqual(calls, [True])

    def test_warm_loop_retries_while_server_is_silent(self):
        """Сервер ещё не поднялся — пробуем снова, а не сдаёмся."""
        calls: list = []
        self._patch_preload(False, False, calls)
        saved = Pyatnitsa._WARM_DELAY, Pyatnitsa._WARM_ATTEMPTS
        Pyatnitsa._WARM_DELAY, Pyatnitsa._WARM_ATTEMPTS = 0.01, 3
        self.addCleanup(setattr, Pyatnitsa, "_WARM_DELAY", saved[0])
        self.addCleanup(setattr, Pyatnitsa, "_WARM_ATTEMPTS", saved[1])
        self.assistant._warm_loop(self.assistant._local_engine())
        self.assertEqual(calls, [False, False, False])


if __name__ == "__main__":
    unittest.main(verbosity=2)
