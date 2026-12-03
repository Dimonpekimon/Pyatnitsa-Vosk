# -*- coding: utf-8 -*-
"""Тесты доработок конвейера под окно: THINKING, уровень звука, «стоп», оклик.

Заглушки этапов берутся из ``test_pipeline``: там они уже описаны и проверены,
дублировать их ради новых проверок — значит завести две правды об одном.
"""

from __future__ import annotations

import threading
import time
from dataclasses import replace

import numpy as np

from test_pipeline import FRAME, RATE, FakeCore, FakeKws, FakeNlu, FakeStt, FakeTts, FakeVad
from voice.contracts import SpeechSegment
from voice.pipeline import State, VoicePipeline
from voice.settings import VoiceSettings


class LoudSource:
    """Источник кадров с заданной амплитудой: уровень в окне должен быть виден."""

    def __init__(self, frames: int, amplitude: float = 0.2) -> None:
        self._frames = frames
        self._amplitude = amplitude

    def frames(self):
        """Отдаёт кадры постоянной громкости и заканчивается."""
        for _ in range(self._frames):
            yield np.full(FRAME, self._amplitude, dtype=np.float32)

    def close(self) -> None:
        """Закрывать нечего."""


class PrerollVad:
    """VAD, у которого речь закончилась ещё в преролле.

    Так выглядит «Пятница, включи музыку» на одном дыхании: к моменту оклика
    человек уже договорил, и живых кадров речи после оклика не будет.
    """

    def __init__(self) -> None:
        # В ожидании VAD «слышит речь» — иначе гейт KWS не откроется и оклик
        # не сработает. После оклика речь заканчивается.
        self.in_speech = True
        self._armed = False
        self.resets = 0

    def push(self, frame):
        """Сегмент отдаёт ровно один раз — на воспроизведении преролла."""
        if not self._armed:
            return []
        self._armed = False
        self.in_speech = False
        samples = np.zeros(int(1.2 * RATE), dtype=np.float32)
        return [SpeechSegment(start=0.0, end=1.2, samples=samples, sample_rate=RATE)]

    def flush(self):
        """Незавершённых участков нет."""
        return []

    def reset(self) -> None:
        """Взводит детектор: следующий push — это преролл."""
        self._armed = True
        self.resets += 1


def _build(events: list[tuple[str, dict]], *, frames: int = 80,
           follow_up: float = 6.0, amplitude: float = 0.2, wake_at: int = 5):
    """Конвейер на заглушках с записью всех событий наружу."""
    settings = VoiceSettings()
    settings = replace(settings, pipeline=replace(settings.pipeline,
                                                  follow_up_sec=follow_up,
                                                  mic_guard_sec=0.0))
    parts = {
        "kws": FakeKws(wake_at=wake_at),
        "vad": FakeVad(period=10),
        "stt": FakeStt("который час"),
        "nlu": FakeNlu(),
        "tts": FakeTts(),
        "core": FakeCore(),
    }
    pipeline = VoicePipeline(settings, source=LoudSource(frames, amplitude),
                             on_event=lambda kind, payload: events.append((kind, payload)),
                             **parts)
    return pipeline, parts


def test_thinking_state_between_listening_and_speaking():
    """Порядок состояний: жёлтый «думаю» обязан быть между синим и зелёным."""
    events: list[tuple[str, dict]] = []
    pipeline, _parts = _build(events)
    pipeline.run()

    states = [payload["state"] for kind, payload in events if kind == "state"]
    assert "listening" in states
    assert "thinking" in states
    assert states.index("listening") < states.index("thinking")
    assert states.index("thinking") < states.index("speaking")


def test_state_event_carries_wake_and_window():
    """В событии состояния окно получает всё для подсказки и отсчёта."""
    events: list[tuple[str, dict]] = []
    pipeline, _parts = _build(events)
    pipeline.run()

    first = next(payload for kind, payload in events if kind == "state")
    assert set(first) == {"state", "wake_required", "follow_up_left", "muted"}
    assert first["wake_required"] is True


def test_level_events_are_throttled():
    """Уровень приходит, но не на каждый кадр: 31 кадр/с окну не нужен."""
    events: list[tuple[str, dict]] = []
    pipeline, _parts = _build(events, frames=200)
    pipeline.run()

    levels = [payload["level"] for kind, payload in events if kind == "level"]
    assert levels, "окно не получило ни одного уровня звука"
    assert len(levels) < 200
    assert all(0.0 <= value <= 1.0 for value in levels)
    assert max(levels) > 0.0


def test_follow_up_window_is_six_seconds():
    """После ответа окно продолжения — шесть секунд и оклик не нужен."""
    events: list[tuple[str, dict]] = []
    pipeline, _parts = _build(events, frames=1)
    pipeline.process_text("который час")

    snapshot = pipeline.snapshot()
    assert snapshot["follow_up_left"] == 0.0, "текстовый режим окно не открывает"

    # А голосовая реплика — открывает: её завершает _reset_to_idle.
    pipeline, _parts = _build([], frames=1)
    pipeline.say("который час")
    snapshot = pipeline.snapshot()
    assert snapshot["state"] == State.IDLE.value
    assert 5.0 < snapshot["follow_up_left"] <= 6.0
    assert snapshot["wake_required"] is False


def test_say_from_window_goes_through_core_and_tts():
    """Текст из окна обрабатывается тем же путём, что голос, и озвучивается."""
    events: list[tuple[str, dict]] = []
    pipeline, parts = _build(events, frames=1)

    turn = pipeline.say("  который час  ")
    assert turn.heard == "который час"
    assert parts["core"].received == ["который час"]
    assert parts["tts"].spoken == ["Системное время — 17:14."]
    assert pipeline.history()[-1].answer == "Системное время — 17:14."


def test_empty_say_is_rejected():
    """Пустая строка из окна — ошибка вызывающего, а не «тишина в ответ»."""
    pipeline, parts = _build([], frames=1)
    try:
        pipeline.say("   ")
    except ValueError:
        assert parts["tts"].spoken == []
        return
    raise AssertionError("пустая фраза не была отклонена")


def test_mute_blocks_speech_but_keeps_answer():
    """Без звука ответ остаётся в окне, но не произносится."""
    events: list[tuple[str, dict]] = []
    pipeline, parts = _build(events, frames=1)

    assert pipeline.set_muted(True) is True
    turn = pipeline.say("который час")
    assert turn.answer
    assert parts["tts"].spoken == []
    answers = [payload["text"] for kind, payload in events if kind == "answer"]
    assert answers == ["Системное время — 17:14."]


class SlowCore(FakeCore):
    """Ядро с задержкой: даёт время нажать «стоп» посреди реплики."""

    def __init__(self, delay: float = 0.15, answer: str = "Системное время — 17:14."):
        super().__init__(answer)
        self._delay = delay

    def process(self, text, channel=None):
        """Думает, потом отвечает — как настоящая нейросеть."""
        time.sleep(self._delay)
        return super().process(text)


def test_interrupt_prevents_speech():
    """«Стоп» посреди реплики — ответ приходит текстом, но не звучит."""
    events: list[tuple[str, dict]] = []
    pipeline, parts = _build(events, frames=1)
    parts["core"] = SlowCore()
    pipeline._core = parts["core"]  # noqa: SLF001 - подмена ядра в тесте

    turn: list = []
    thread = threading.Thread(target=lambda: turn.append(pipeline.say("который час")))
    thread.start()
    time.sleep(0.05)  # реплика уже идёт, ответа ещё нет
    pipeline.interrupt()
    thread.join(timeout=2.0)

    assert parts["tts"].spoken == []
    assert turn and turn[0].answer


def test_interrupt_flag_does_not_leak_into_next_turn():
    """«Стоп» в простое не запрещает озвучку следующей команде."""
    pipeline, parts = _build([], frames=1)
    pipeline.interrupt()
    pipeline.say("который час")
    pipeline.say("который час")
    assert parts["tts"].spoken == ["Системное время — 17:14.",
                                   "Системное время — 17:14."]


def test_command_said_with_wake_word_is_answered_at_once():
    """«Пятница, включи музыку» одним дыханием: команда уже в преролле.

    Регрессия: после оклика VAD сбрасывался и слышал только тишину, реплика
    висела до предела 15 секунд, и ответ приходил с задержкой в полтаймера.
    """
    events: list[tuple[str, dict]] = []
    parts = {
        # Второй вызов: первый уходит на «догон» преролла при открытии гейта.
        "kws": FakeKws(wake_at=2),
        "vad": PrerollVad(),
        "stt": FakeStt("который час"),
        "nlu": FakeNlu(),
        "tts": FakeTts(),
        "core": FakeCore(),
    }
    settings = VoiceSettings()
    settings = replace(settings, pipeline=replace(settings.pipeline,
                                                  mic_guard_sec=0.0,
                                                  follow_up_sec=0.0))
    pipeline = VoicePipeline(settings, source=LoudSource(3),
                             on_event=lambda kind, payload: events.append((kind, payload)),
                             **parts)

    pipeline.run()

    assert parts["core"].received == ["который час"]
    assert parts["tts"].spoken == ["Системное время — 17:14."]


def test_follow_up_command_is_answered_without_second_phrase():
    """Команда в окне продолжения отвечается сразу, а не копится до следующей.

    Регрессия: участок, уже закрытый VAD, открывал реплику и не закрывал её.
    Ответ прилипал к следующей фразе — со стороны это выглядело как «она
    хранит команды и выдаёт их пачкой через несколько секунд».
    """
    events: list[tuple[str, dict]] = []
    # 12 кадров — ровно один участок речи (VAD закрывает его на 10-м кадре).
    pipeline, parts = _build(events, frames=12, wake_at=999)
    # Окно продолжения открыто (в жизни его открывает предыдущий ответ).
    pipeline._follow_up_until = time.monotonic() + 30  # noqa: SLF001

    pipeline.run()

    assert parts["core"].received == ["который час"]
    assert parts["tts"].spoken == ["Системное время — 17:14."]


def test_follow_up_turn_reopens_the_window():
    """После ответа на продолжение окно открывается снова, а не закрывается."""
    events: list[tuple[str, dict]] = []
    pipeline, _parts = _build(events, frames=12, wake_at=999)
    pipeline._follow_up_until = time.monotonic() + 30  # noqa: SLF001

    pipeline.run()

    idle = [payload for kind, payload in events
            if kind == "state" and payload["state"] == State.IDLE.value]
    assert idle, "после ответа состояние не вернулось в ожидание"
    assert idle[-1]["wake_required"] is False
    assert idle[-1]["follow_up_left"] > 0


def test_disabled_wake_word_reports_no_requirement():
    """С выключенным окликом окно не должно просить «Пятница»."""
    settings = VoiceSettings()
    settings = replace(settings, kws=replace(settings.kws, enabled=False))
    pipeline = VoicePipeline(settings, source=LoudSource(1),
                             vad=FakeVad(), kws=FakeKws(), stt=FakeStt(),
                             nlu=FakeNlu(), tts=FakeTts(), core=FakeCore())
    assert pipeline.snapshot()["wake_required"] is False
