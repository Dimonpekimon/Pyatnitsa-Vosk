# -*- coding: utf-8 -*-
"""Тесты потокового ответа: Пятница говорит, не дожидаясь конца генерации.

Зачем: главная причина ощущения «тупит» — тишина на 2-4 секунды, пока
модель напишет весь ответ. Здесь проверяется, что первое предложение
звучит раньше, чем приходит последнее, и что ответ не читается дважды.

Шлюз поддельный: локальный HTTP-сервер, который отдаёт ``data:`` куски
с паузами. Сети, кроме loopback, нет.

Запуск: ``python test_streaming.py``.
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

ANSWER_PARTS = ["Небо синее", " из-за рассеяния света.",
                " Короткие волны рассеиваются сильнее."]
FULL_TEXT = "".join(ANSWER_PARTS)


class _Handler(BaseHTTPRequestHandler):
    """Мок шлюза: отдаёт поток с паузами между кусками.

    HTTP/1.1 и chunked-кодирование обязательны: с HTTP/1.0 без длины тела
    клиент ждёт закрытия соединения и «поток» превращается в обычный ответ.
    """

    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _chunk(self, payload: bytes) -> None:
        self.wfile.write(b"%x\r\n" % len(payload) + payload + b"\r\n")
        self.wfile.flush()

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        state = self.server.state
        state["requests"].append(body)
        state["started"] = time.perf_counter()

        if not body.get("stream"):
            payload = json.dumps({"choices": [{"message": {"content": FULL_TEXT}}]}
                                 ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        if state.get("status", 200) != 200:
            payload = json.dumps(
                {"error": {"message": state.get("error", "Insufficient balance")}}
            ).encode("utf-8")
            self.send_response(state["status"])
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        for index, part in enumerate(ANSWER_PARTS):
            if index:
                time.sleep(0.3)
            chunk = {"choices": [{"delta": {"content": part}}]}
            self._chunk(("data: " + json.dumps(chunk) + "\n\n").encode("utf-8"))
        self._chunk(b"data: [DONE]\n\n")
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()
        state["finished"] = time.perf_counter()


class _Server(ThreadingHTTPServer):
    """Тихий сервер: обрыв соединения клиентом — не ошибка теста."""

    def handle_error(self, request, client_address):
        pass


class _Speaker:
    """Заглушка озвучки: запоминает фразы и время вызова."""

    def __init__(self):
        self.spoken = []
        self.busy = False

    def say(self, text, **_kwargs):
        self.spoken.append((time.perf_counter(), text))

    def answers(self):
        return [text for _moment, text in self.spoken]


class StreamingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = _Server(("127.0.0.1", 0), _Handler)
        cls.server.state = {"requests": []}
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = "http://127.0.0.1:%d/v1" % cls.server.server_port

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        self.server.state = {"requests": []}
        self.saved = (config.LLM_PROVIDER, config.LLM_API_BASE, config.LLM_MODEL,
                      config.LLM_API_KEY, config.GEMINI_FALLBACK_MODELS,
                      config.LLM_STREAMING, config.THINKING_FILLER,
                      config.LLM_LOCAL_MODEL)
        config.LLM_PROVIDER = "openai"
        config.LLM_API_BASE = self.base
        config.LLM_MODEL = "mock-model"
        config.LLM_API_KEY = "test-key"
        config.GEMINI_FALLBACK_MODELS = []
        config.LLM_STREAMING = True
        config.THINKING_FILLER = True
        # Локальная модель выключена: иначе ответит настоящая Ollama с машины,
        # а тест проверяет поток от подставного сервера.
        config.LLM_LOCAL_MODEL = ""

        self.assistant = Pyatnitsa(mode="text", enable_tts=False)
        self.assistant.brain = brain.Brain()
        self.speaker = _Speaker()
        self.assistant.speaker = self.speaker

    def tearDown(self):
        (config.LLM_PROVIDER, config.LLM_API_BASE, config.LLM_MODEL,
         config.LLM_API_KEY, config.GEMINI_FALLBACK_MODELS,
         config.LLM_STREAMING, config.THINKING_FILLER,
         config.LLM_LOCAL_MODEL) = self.saved

    def test_stream_is_requested(self):
        self.assistant.handle("почему небо синее", channel="api")
        body = self.server.state["requests"][-1]
        self.assertTrue(body.get("stream"))

    def test_first_sentence_sounds_before_stream_ends(self):
        started = time.perf_counter()
        self.assistant.handle("почему небо синее", channel="api")
        total = time.perf_counter() - started
        answers = [moment for moment, text in self.speaker.spoken
                   if text.startswith("Небо синее")]
        self.assertTrue(answers, "первое предложение не озвучено: %r"
                        % self.speaker.answers())
        # Поток идёт ~0.6 с; первое предложение должно прозвучать заметно раньше.
        self.assertLess(answers[0] - started, total - 0.15)

    def test_answer_is_split_into_sentences(self):
        self.assistant.handle("почему небо синее", channel="api")
        spoken = [text for text in self.speaker.answers()
                  if text.startswith("Небо") or text.startswith("Короткие")]
        self.assertEqual(spoken, ["Небо синее из-за рассеяния света.",
                                  "Короткие волны рассеиваются сильнее."])

    def test_full_answer_is_not_read_twice(self):
        self.assistant.handle("почему небо синее", channel="api")
        self.assertEqual(self.speaker.answers().count(FULL_TEXT), 0)

    def test_full_text_is_returned_for_interface(self):
        answer = self.assistant.handle("почему небо синее", channel="api")
        self.assertEqual(answer, FULL_TEXT)

    def test_filler_sounds_before_answer(self):
        self.assistant.handle("почему небо синее", channel="api")
        first = self.speaker.spoken[0][1]
        self.assertNotIn("Небо", first)

    def test_streaming_can_be_disabled(self):
        config.LLM_STREAMING = False
        answer = self.assistant.handle("почему небо синее", channel="api")
        self.assertEqual(answer, FULL_TEXT)
        self.assertFalse(self.server.state["requests"][-1].get("stream"))
        # Отбивка плюс ответ целиком — и ничего по частям.
        self.assertEqual(self.speaker.answers()[-1], FULL_TEXT)
        self.assertEqual(len(self.speaker.answers()), 2)

    def test_error_reason_is_spoken_once(self):
        """Отбивка плюс причина — и ни одного повтора ответа."""
        self.server.state["status"] = 402
        self.server.state["error"] = "Insufficient balance"
        answer = self.assistant.handle("почему небо синее", channel="api")
        self.assertIn("денег", answer)
        reasons = [text for text in self.speaker.answers() if "денег" in text]
        self.assertEqual(reasons, [answer])


if __name__ == "__main__":
    unittest.main(verbosity=2)
