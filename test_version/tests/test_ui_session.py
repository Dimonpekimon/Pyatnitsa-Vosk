# -*- coding: utf-8 -*-
"""Тесты сессии окна: очередь реплик, команды, деградация без ядра.

Конвейер подменён заглушкой, поэтому тесты не грузят модели и не трогают
микрофон: проверяется дирижёрская работа сессии, а не распознавание.
"""

from __future__ import annotations

import time

from ui.events import EventBus
from ui.session import QUEUE_MAX, AssistantSession, NullCore
from voice.settings import VoiceSettings


class FakePipeline:
    """Конвейер-заглушка: запоминает вызовы и умеет «отвечать» мгновенно."""

    def __init__(self, *, delay: float = 0.0) -> None:
        self.spoken: list[str] = []
        self.delay = delay
        self.interrupted = 0
        self.stopped = 0
        self.muted = False
        self.ran = False

    def snapshot(self) -> dict:
        """Состояние для окна."""
        return {"state": "idle", "wake_required": True,
                "follow_up_left": 0.0, "muted": self.muted}

    def say(self, text: str):
        """Запоминает фразу; задержка имитирует озвучку."""
        self.spoken.append(text)
        if self.delay:
            time.sleep(self.delay)
        return None

    def run(self) -> None:
        """Голосовой поток в тестах не нужен — сразу выходим."""
        self.ran = True

    def stop(self) -> None:
        """Считает остановки."""
        self.stopped += 1

    def interrupt(self) -> None:
        """Считает прерывания."""
        self.interrupted += 1

    def set_muted(self, muted: bool) -> bool:
        """Запоминает режим озвучки."""
        self.muted = bool(muted)
        return self.muted


def _session(**kwargs) -> tuple[AssistantSession, FakePipeline, EventBus]:
    """Сессия с заглушкой конвейера вместо боевого тракта."""
    bus = EventBus()
    pipeline = FakePipeline(**kwargs)
    session = AssistantSession(
        VoiceSettings(), bus,
        build_pipeline=lambda *_args, **_kwargs: pipeline,
        core_factory=lambda: NullCore(),
        voice=False,
    )
    return session, pipeline, bus


def test_start_publishes_state():
    """После старта окно получает состояние, не дожидаясь первого события."""
    session, pipeline, bus = _session()
    session.start()
    try:
        state = bus.last("state")
        assert state is not None
        assert state["state"] == "idle"
        assert session.status()["core"] is False
    finally:
        session.stop()


def test_text_goes_through_queue():
    """Фраза из окна доходит до конвейера в рабочем потоке."""
    session, pipeline, _bus = _session()
    session.start()
    try:
        assert session.submit_text("который час") is True
        deadline = time.time() + 2.0
        while not pipeline.spoken and time.time() < deadline:
            time.sleep(0.01)
        assert pipeline.spoken == ["который час"]
    finally:
        session.stop()


def test_empty_text_is_rejected():
    """Пустая строка не попадает в очередь."""
    session, pipeline, _bus = _session()
    session.start()
    try:
        assert session.submit_text("   ") is False
        assert pipeline.spoken == []
    finally:
        session.stop()


def test_queue_overflow_reports_busy():
    """Переполненная очередь честно отдаёт «занята», а не копит память.

    Рабочий поток успевает взять одну реплику, поэтому «влезло» не меньше
    размера очереди; важно другое — лишние реплики отклоняются, а не висят.
    """
    session, _pipeline, _bus = _session(delay=1.0)
    session.start()
    try:
        accepted = [session.submit_text(f"фраза {index}") for index in range(QUEUE_MAX + 3)]
        assert accepted.count(True) >= QUEUE_MAX
        assert False in accepted
    finally:
        session.stop()


def test_interrupt_and_reset_reach_pipeline():
    """«Стоп» и «сброс» идут в конвейер и ядро, а сброс виден в окне."""
    session, pipeline, bus = _session()
    session.start()
    try:
        session.interrupt()
        session.reset()
        assert pipeline.interrupted == 1
        assert bus.last("system")["text"] == "Контекст диалога сброшен."
    finally:
        session.stop()


def test_mute_is_forwarded():
    """Кнопка «без звука» переключает озвучку конвейера."""
    session, pipeline, _bus = _session()
    session.start()
    try:
        assert session.set_muted(True) is True
        assert pipeline.muted is True
        assert session.status()["muted"] is True
    finally:
        session.stop()


def test_stop_is_idempotent():
    """Повторная остановка не падает и не трогает конвейер дважды лишний раз."""
    session, pipeline, _bus = _session()
    session.start()
    session.stop()
    session.stop()
    assert pipeline.stopped == 1


def test_core_failure_degrades_to_null_core():
    """Ядро не поднялось — окно работает, но честно сообщает об этом."""
    bus = EventBus()

    def broken_core():
        raise RuntimeError("нет ключа нейросети")

    session = AssistantSession(
        VoiceSettings(), bus,
        build_pipeline=lambda *_args, **_kwargs: FakePipeline(),
        core_factory=broken_core,
        voice=False,
    )
    session.start()
    try:
        assert session.status()["core"] is False
        messages = [event["text"] for event in bus.history(kinds=("system",))]
        assert any("Ядро не на связи" in text for text in messages)
    finally:
        session.stop()


def test_status_reports_follow_up_window():
    """Окно узнаёт длину окна продолжения из статуса (6 секунд из настроек)."""
    session, _pipeline, _bus = _session()
    session.start()
    try:
        assert session.status()["follow_up_sec"] == 6.0
    finally:
        session.stop()
