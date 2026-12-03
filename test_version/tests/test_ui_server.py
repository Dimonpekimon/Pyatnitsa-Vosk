# -*- coding: utf-8 -*-
"""Тесты HTTP/SSE-моста: маршруты, защита от чужих страниц, статика.

Сервер поднимается на эфемерном порту с сессией-заглушкой: ни моделей, ни
микрофона, ни ядра — проверяется транспорт и контракт с окном.
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import pytest

from ui.events import EventBus
from ui.server import WEB_DIR, UiServer


class FakeSession:
    """Сессия-заглушка: помнит команды и отдаёт фиксированный статус."""

    def __init__(self) -> None:
        self.texts: list[str] = []
        self.interrupts = 0
        self.resets = 0
        self.muted = False
        self.busy = False

    def status(self) -> dict:
        """Статус в том же виде, что у настоящей сессии."""
        return {"state": "idle", "wake_required": True, "follow_up_left": 0.0,
                "muted": self.muted, "voice": True, "core": True,
                "queued": 0, "windows": 0, "follow_up_sec": 6.0,
                "keywords": ["пятница"]}

    def submit_text(self, text: str) -> bool:
        """``busy`` включает отказ, как переполненная очередь."""
        if self.busy:
            return False
        self.texts.append(text)
        return True

    def interrupt(self) -> None:
        """Считает «стоп»."""
        self.interrupts += 1

    def reset(self) -> None:
        """Считает сбросы."""
        self.resets += 1

    def set_muted(self, muted: bool) -> bool:
        """Переключает озвучку."""
        self.muted = bool(muted)
        return self.muted


@pytest.fixture()
def bridge():
    """Поднятый мост с заглушкой сессии; после теста гасится."""
    session = FakeSession()
    bus = EventBus()
    server = UiServer(session, bus, host="127.0.0.1", port=0)
    assert server.start(), "мост не занял эфемерный порт"
    try:
        yield server, session, bus
    finally:
        server.stop()


def get(url: str, headers: dict[str, str] | None = None) -> tuple[int, bytes]:
    """GET с возвратом кода и тела (ошибки не превращаются в исключения)."""
    request = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=3) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def post(url: str, payload: dict | None = None,
         headers: dict[str, str] | None = None) -> tuple[int, dict]:
    """POST JSON с возвратом кода и разобранного ответа."""
    body = json.dumps(payload or {}).encode("utf-8")
    request = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    try:
        with urllib.request.urlopen(request, timeout=3) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"{}")


def test_health(bridge):
    """Мост отвечает на health — по нему окно понимает, что связь есть."""
    server, _session, _bus = bridge
    status, body = get(server.url + "api/health")
    assert status == 200
    assert json.loads(body)["ok"] is True


def test_state_reports_session(bridge):
    """Состояние окна берётся из сессии, а не из догадок клиента."""
    server, _session, _bus = bridge
    status, body = get(server.url + "api/state")
    payload = json.loads(body)
    assert status == 200
    assert payload["state"] == "idle"
    assert payload["follow_up_sec"] == 6.0


def test_static_index_is_served(bridge):
    """Корень отдаёт страницу окна, а не JSON-заглушку."""
    server, _session, _bus = bridge
    status, body = get(server.url)
    assert status == 200
    assert "Пятница" in body.decode("utf-8")


def test_static_assets_are_served(bridge):
    """CSS и JS лежат рядом и отдаются с правильным типом."""
    server, _session, _bus = bridge
    status, body = get(server.url + "app.css")
    assert status == 200
    assert b"--state-thinking" in body


def test_path_traversal_is_blocked(bridge):
    """Выход за пределы ui/web запрещён."""
    server, _session, _bus = bridge
    status, _body = get(server.url + "..%2F..%2Fpyatnitsa_v2.py")
    assert status == 404


def test_message_reaches_session(bridge):
    """Текст из окна доходит до сессии, а перед этим прерывает ответ."""
    server, session, _bus = bridge
    status, payload = post(server.url + "api/message", {"text": "который час"})
    assert status == 200
    assert payload["ok"] is True
    assert session.texts == ["который час"]
    assert session.interrupts == 1


def test_empty_message_is_rejected(bridge):
    """Пустая строка не уходит в конвейер."""
    server, session, _bus = bridge
    status, _payload = post(server.url + "api/message", {"text": "   "})
    assert status == 400
    assert session.texts == []


def test_busy_session_returns_429(bridge):
    """Занятая сессия отвечает 429 — окно покажет «занята», а не потеряет текст."""
    server, session, _bus = bridge
    session.busy = True
    status, payload = post(server.url + "api/message", {"text": "ещё громче"})
    assert status == 429
    assert payload["error"] == "busy"


def test_interrupt_and_reset(bridge):
    """Кнопки «стоп» и «↺» вызывают команды сессии."""
    server, session, _bus = bridge
    assert post(server.url + "api/interrupt")[0] == 200
    assert post(server.url + "api/reset")[0] == 200
    assert session.interrupts == 1
    assert session.resets == 1


def test_mute_toggles(bridge):
    """Без параметра озвучка переключается, с параметром — ставится явно."""
    server, session, _bus = bridge
    status, payload = post(server.url + "api/mute", {})
    assert status == 200
    assert payload["muted"] is True
    assert session.muted is True

    status, payload = post(server.url + "api/mute", {"muted": False})
    assert payload["muted"] is False
    assert session.muted is False


def test_wrong_content_type_is_rejected(bridge):
    """Тело не-JSON не разбирается: иначе можно прислать что угодно."""
    server, _session, _bus = bridge
    request = urllib.request.Request(
        server.url + "api/message", data=b"text=hi", method="POST",
        headers={"Content-Type": "text/plain"},
    )
    with pytest.raises(urllib.error.HTTPError) as error:
        urllib.request.urlopen(request, timeout=3)
    assert error.value.code == 415


def test_foreign_origin_is_forbidden(bridge):
    """Страница с чужого сайта не может управлять ассистентом."""
    server, session, _bus = bridge
    status, _payload = post(server.url + "api/interrupt", {},
                            headers={"Origin": "https://evil.example"})
    assert status == 403
    assert session.interrupts == 0


def test_stream_sends_hello_and_replay(bridge):
    """Поток событий начинается с состояния и истории реплик."""
    server, _session, bus = bridge
    bus.publish("answer", {"text": "Готово."})

    with urllib.request.urlopen(server.url + "api/stream", timeout=3) as response:
        lines = [response.readline().decode("utf-8") for _ in range(4)]

    payloads = [json.loads(line[len("data: "):]) for line in lines if line.startswith("data: ")]
    assert payloads[0]["type"] == "hello"
    assert payloads[0]["state"] == "idle"
    assert payloads[1]["type"] == "replay"
    assert payloads[1]["items"][0]["text"] == "Готово."


def test_stream_pushes_live_events(bridge):
    """Событие, опубликованное после подключения, приходит в поток."""
    server, _session, bus = bridge
    with urllib.request.urlopen(server.url + "api/stream", timeout=3) as response:
        # hello + пустая строка, replay + пустая строка — по два чтения на кадр.
        for _ in range(4):
            response.readline()
        bus.publish("heard", {"text": "открой проводник"})
        line = response.readline().decode("utf-8")

    payload = json.loads(line[len("data: "):])
    assert payload["type"] == "heard"
    assert payload["text"] == "открой проводник"


def test_quit_asks_launcher_to_stop():
    """«Остановить Пятницу» из трея: мост дёргает колбэк лаунчера.

    Без этого ярлык на pythonw нечем было бы выключить — консоли нет,
    Ctrl+C некуда нажать.
    """
    session = FakeSession()
    bus = EventBus()
    stopped = threading.Event()
    server = UiServer(session, bus, host="127.0.0.1", port=0, on_quit=stopped.set)
    assert server.start()
    try:
        status, payload = post(server.url + "api/quit", {})
        assert status == 200
        assert payload["ok"] is True
        assert stopped.wait(1.0) is True
    finally:
        server.stop()


def test_web_dir_contains_page():
    """Страница окна лежит там, где её ищет мост."""
    assert (WEB_DIR / "index.html").is_file()
    assert (WEB_DIR / "app.js").is_file()
    assert (WEB_DIR / "app.css").is_file()
