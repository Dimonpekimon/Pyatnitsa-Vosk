# -*- coding: utf-8 -*-
"""Тесты причины ошибки нейросети — той, что Пятница произносит вслух.

Раньше на любую поломку выбиралась готовая фраза из банка: «включите VPN»
или «пополните баланс». Причина при этом терялась — в журнале было видно
только ``ConnectionError``, а человек слышал догадку, которая часто была
неверной. Теперь причина разбирается из цепочки исключений и из ответа
сервиса, переводится на русский и подставляется в реплику.

Проверяется:

* сетевые причины различаются (DNS, TLS, отказ, сброс, прокси);
* английские формулировки шлюзов переводятся в короткую причину;
* незнакомый текст не читается вслух по-английски;
* реплика всегда содержит причину и звучит по-русски.

Запуск: ``python test_error_reason.py`` (или ``python -m unittest``).
"""

from __future__ import annotations

import json
import socket
import unittest

import requests

import brain
from responses import ResponseBank


def _with_cause(outer: Exception, inner: Exception) -> Exception:
    outer.__cause__ = inner
    return outer


class NetworkReasonTests(unittest.TestCase):
    """``describe_network_error`` — корень сетевой ошибки по-русски."""

    def test_dns_failure(self):
        exc = _with_cause(
            requests.exceptions.ConnectionError("Max retries exceeded"),
            socket.gaierror("[Errno 11001] getaddrinfo failed"))
        self.assertIn("DNS", brain.describe_network_error(exc))

    def test_tls_break(self):
        exc = _with_cause(
            requests.exceptions.ConnectionError("Max retries exceeded"),
            OSError("EOF occurred in violation of protocol (_ssl.c:1016)"))
        self.assertIn("TLS", brain.describe_network_error(exc))

    def test_connection_reset(self):
        exc = _with_cause(
            requests.exceptions.ConnectionError("Connection aborted"),
            ConnectionResetError("[WinError 10054] remote host closed"))
        self.assertIn("сброшено", brain.describe_network_error(exc))

    def test_connection_refused(self):
        exc = _with_cause(
            requests.exceptions.ConnectionError("Max retries"),
            ConnectionRefusedError("[WinError 10061] no connection"))
        self.assertIn("отклонил", brain.describe_network_error(exc))

    def test_dead_proxy(self):
        exc = requests.exceptions.ProxyError("Cannot connect to proxy")
        self.assertIn("прокси", brain.describe_network_error(exc))


class HttpReasonTests(unittest.TestCase):
    """``error_reason`` — причина из ответа сервиса."""

    def test_balance(self):
        self.assertEqual(brain.error_reason(402, "Insufficient balance"),
                         "на счету сервиса нет денег")

    def test_key(self):
        self.assertEqual(brain.error_reason(401, "Unauthorized: invalid api key"),
                         "ключ не принят")

    def test_model_not_found(self):
        self.assertEqual(brain.error_reason(400, "Invalid model: ministral-14b"),
                         "такой модели у сервиса нет")

    def test_model_not_found_words_apart(self):
        """«model <имя> not found» — слова не рядом, но смысл тот же."""
        self.assertEqual(brain.error_reason(404, "model ministral-14b not found"),
                         "такой модели у сервиса нет")

    def test_rate_limit(self):
        self.assertEqual(brain.error_reason(429, "rate limit exceeded"),
                         "исчерпан лимит запросов")

    def test_context_too_long(self):
        self.assertEqual(
            brain.error_reason(400, "maximum context length is 8192 tokens"),
            "запрос слишком длинный для этой модели")

    def test_unknown_english_is_not_spoken(self):
        """Незнакомый английский текст вслух не читаем — только код."""
        reason = brain.error_reason(418, "teapot overflow")
        self.assertEqual(reason, "сервис ответил ошибкой 418")

    def test_russian_detail_is_kept(self):
        self.assertEqual(brain.error_reason(400, "Сервис перегружен"),
                         "Сервис перегружен")

    def test_nothing_known(self):
        self.assertEqual(brain.error_reason(None, ""), "сервис не объяснил причину")


class VoiceTests(unittest.TestCase):
    """Реплика: причина на месте и без английского текста."""

    def test_reason_is_inserted(self):
        phrase = ResponseBank.error_phrase("такой модели у сервиса нет")
        self.assertIn("такой модели у сервиса нет", phrase)
        self.assertNotIn("{reason}", phrase)

    def test_empty_reason_has_fallback(self):
        self.assertIn("не объяснил", ResponseBank.error_phrase(""))

    def test_no_guessed_vpn_or_balance(self):
        """Готовых догадок в банке больше нет: они выбирались наугад."""
        self.assertFalse(ResponseBank.has("brain_offline"))
        self.assertFalse(ResponseBank.has("brain_balance"))
        self.assertFalse(ResponseBank.has("brain_key"))


class GatewayPathTests(unittest.TestCase):
    """Полный путь: сбой шлюза -> причина в исключении."""

    def test_network_error_carries_reason(self):
        bot = brain.Brain()
        bot.provider = "openai"

        def boom(*_args, **_kwargs):
            raise _with_cause(
                requests.exceptions.ConnectionError("Max retries exceeded"),
                socket.gaierror("[Errno 11001] getaddrinfo failed"))

        bot._send = boom
        with self.assertRaises(brain.BrainUnavailable) as ctx:
            bot.ask("привет")
        self.assertIn("DNS", ctx.exception.reason)
        self.assertIn("api", ctx.exception.reason)

    def test_402_carries_reason(self):
        bot = brain.Brain()
        bot.provider = "openai"
        bot._send = lambda *_a, **_k: _FakeResponse(
            402, {"error": {"message": "Insufficient balance"}})
        with self.assertRaises(brain.BrainUnavailable) as ctx:
            bot.ask("привет")
        self.assertEqual(ctx.exception.reason, "на счету сервиса нет денег")
        self.assertEqual(ctx.exception.status, 402)


class _FakeResponse:
    def __init__(self, status: int, payload: dict):
        self.status_code = status
        self._payload = payload
        self.text = json.dumps(payload, ensure_ascii=False)

    def json(self):
        return self._payload


if __name__ == "__main__":
    unittest.main(verbosity=2)
