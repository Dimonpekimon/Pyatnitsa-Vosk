# -*- coding: utf-8 -*-
"""Тесты конечного автомата: оклик, реплика, ответ, окно продолжения.

Все этапы заменены заглушками: проверяется логика переходов, а не модели.
Именно поэтому тесты быстрые и не зависят от микрофона.
"""

from __future__ import annotations

import numpy as np

from voice.contracts import IntentMatch, SpeechSegment, Transcript, WakeEvent
from voice.pipeline import State, VoicePipeline
from voice.settings import VoiceSettings

FRAME = 512
RATE = 16000


class FakeSource:
    """Источник кадров из заранее заданного списка."""

    def __init__(self, frames: int):
        self._frames = frames
        self.closed = False

    def frames(self):
        """Отдаёт нужное число кадров тишины и заканчивается."""
        for _ in range(self._frames):
            yield np.zeros(FRAME, dtype=np.float32)

    def close(self):
        """Фиксирует закрытие источника."""
        self.closed = True


class FakeKws:
    """Оклик на заданном по счёту кадре."""

    available = True

    def __init__(self, wake_at: int = 5):
        self._wake_at = wake_at
        self._seen = 0
        self.resets = 0

    def accept(self, frame):
        """Возвращает событие ровно один раз."""
        self._seen += 1
        if self._seen == self._wake_at:
            return WakeEvent(keyword="ПЯТНИЦА", score=1.0, at=0.0)
        return None

    def reset(self):
        """Считает сбросы: после оклика декодер обязан очищаться."""
        self.resets += 1


class FakeVad:
    """Закрывает участок речи каждые ``period`` кадров."""

    def __init__(self, period: int = 10, duration: float = 0.5):
        self.period = period
        self.duration = duration
        self.calls = 0
        self.resets = 0

    @property
    def in_speech(self) -> bool:
        """«Речь идёт» — как в момент, когда человек говорит: KWS включён."""
        return True

    def push(self, frame):
        """Раз в период отдаёт участок нужной длительности."""
        self.calls += 1
        if self.calls % self.period != 0:
            return []
        size = int(self.duration * RATE)
        return [SpeechSegment(start=0.0, end=self.duration,
                              samples=np.zeros(size, dtype=np.float32), sample_rate=RATE)]

    def flush(self):
        """Незавершённых участков нет."""
        return []

    def reset(self):
        """Считает сбросы состояния."""
        self.resets += 1


class FakeStt:
    """Распознавание-заглушка с фиксированным текстом."""

    def __init__(self, text: str = "который час"):
        self.text = text
        self.calls = 0

    def transcribe(self, samples):
        """Возвращает заданный текст."""
        self.calls += 1
        return Transcript(text=self.text, latency_ms=1.0)


class FakeNlu:
    """NLU-заглушка: всё похоже на команду ``time``."""

    def __init__(self, actionable: bool = True):
        self.actionable = actionable
        self.matches = 0

    def match(self, text):
        """Возвращает уверенное совпадение с командой времени."""
        self.matches += 1
        return IntentMatch(name="time", alias="который час", score=100.0, confident=True)

    def is_wake_word(self, text):
        """Обращение ищется только по слову «пятница»."""
        return "пятница" in text.lower()

    def is_actionable(self, text):
        """Управляется флагом теста."""
        return self.actionable


class FakeTts:
    """Озвучка-заглушка: запоминает фразы."""

    def __init__(self):
        self.spoken: list[str] = []
        self.stopped = False

    def speak(self, text):
        """Запоминает произнесённое."""
        self.spoken.append(text)

    def prerender(self, phrases):
        """Ничего не делает."""
        return 0

    def stop(self):
        """Фиксирует остановку."""
        self.stopped = True


class FakeCore:
    """Ядро-заглушка: возвращает ответ и запоминает вопросы."""

    def __init__(self, answer: str = "Системное время — 17:14."):
        self.answer = answer
        self.received: list[str] = []

    def process(self, text, channel=None):
        """Запоминает фразу и отдаёт готовый ответ."""
        self.received.append(text)
        return self.answer


def _pipeline(settings: VoiceSettings | None = None, *, frames: int = 80,
              wake_at: int = 5, vad_period: int = 10, stt_text: str = "который час",
              actionable: bool = True, follow_up: float = 0.0):
    """Собирает конвейер из заглушек и возвращает его части.

    Окно продолжения по умолчанию выключено: большинство тестов проверяют
    ровно одну реплику, и лишние переходы делали бы их нечитаемыми.
    """
    from dataclasses import replace

    config = settings or VoiceSettings()
    # Защита микрофона от эха в тестах не нужна: заглушка озвучки не звучит,
    # а пауза 0,35 с съела бы все кадры теста.
    config = replace(config, pipeline=replace(config.pipeline, follow_up_sec=follow_up,
                                              mic_guard_sec=0.0))
    parts = {
        "kws": FakeKws(wake_at),
        "vad": FakeVad(vad_period),
        "stt": FakeStt(stt_text),
        "nlu": FakeNlu(actionable),
        "tts": FakeTts(),
        "core": FakeCore(),
    }
    pipeline = VoicePipeline(config, source=FakeSource(frames), **parts)
    return pipeline, parts


def test_wake_listen_answer_cycle():
    """Полный цикл: оклик → речь → распознавание → ответ → ожидание."""
    pipeline, parts = _pipeline()
    pipeline.run()

    assert parts["core"].received == ["который час"]
    assert parts["tts"].spoken == ["Системное время — 17:14."]
    assert parts["stt"].calls == 1
    assert pipeline.state is State.STOPPED
    assert pipeline.history()[0].heard == "который час"
    assert pipeline.history()[0].intent.name == "time"


def test_kws_reset_after_wake():
    """После оклика декодер сбрасывается, иначе слово сработает дважды."""
    pipeline, parts = _pipeline()
    pipeline.run()
    assert parts["kws"].resets >= 1


def test_noise_does_not_reach_core():
    """Фраза, не похожая на команду, не уходит в нейросеть."""
    pipeline, parts = _pipeline(actionable=False)
    pipeline.run()
    assert parts["core"].received == []
    assert parts["tts"].spoken == []


def test_empty_transcript_is_ignored():
    """Пустое распознавание не рождает ответа."""
    pipeline, parts = _pipeline(stt_text="")
    pipeline.run()
    assert parts["core"].received == []
    assert parts["tts"].spoken == []


def test_follow_up_without_wake_word():
    """После ответа продолжение принимается без повторного оклика."""
    pipeline, parts = _pipeline(frames=120, follow_up=30.0)
    pipeline.run()
    turns = pipeline.history()
    # Первая реплика по оклику плюс продолжения, но не больше лимита из настроек.
    assert 2 <= len(parts["core"].received) <= 1 + VoiceSettings().pipeline.follow_up_turns
    assert turns[0].woke is True
    assert turns[1].woke is False


def test_stale_frames_are_dropped():
    """Кадры старше порога не обрабатываются: это звук из прошлого."""
    from dataclasses import replace

    settings = VoiceSettings()
    settings = replace(settings, audio=replace(settings.audio, max_frame_age_sec=0.0))
    pipeline, parts = _pipeline(settings)
    pipeline.run()
    assert parts["core"].received == []
    assert pipeline.history() == []


def test_stop_is_idempotent():
    """Повторная остановка не падает и глушит звук."""
    pipeline, parts = _pipeline(frames=1)
    pipeline.stop()
    pipeline.stop()
    assert parts["tts"].stopped is True


def test_process_text_bypasses_microphone():
    """Текстовый режим идёт тем же путём NLU → ядро, но без звука."""
    pipeline, parts = _pipeline(frames=1)
    turn = pipeline.process_text("который час")
    assert turn.answer == "Системное время — 17:14."
    assert parts["core"].received == ["который час"]
    assert parts["stt"].calls == 0


def test_stats_average_is_reported():
    """Статистика считает средние по этапам, а не сумму последней реплики."""
    pipeline, _parts = _pipeline(frames=1)
    pipeline.process_text("который час")
    stats = pipeline.stats()
    assert stats["turns"] == 1
    assert "think_ms" in stats
    assert stats["total_ms"] >= stats["nlu_ms"]
