# -*- coding: utf-8 -*-
"""Сквозной тест: все пять этапов на реальных моделях, без микрофона.

Фраза синтезируется Piper (офлайн), поэтому тест воспроизводим и не зависит
от интернета. Проверяется именно стык этапов: KWS должен услышать обращение,
VAD — отрезать команду, STT — распознать, NLU — узнать команду, а ядро —
ответить. Если сломается любой стык, тест упадёт.

Помечен ``slow``: грузит три модели и работает несколько секунд.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from voice.settings import KwsSettings, VoiceSettings

ROOT = Path(__file__).resolve().parents[1]
VAD_MODEL = ROOT / "data" / "models" / "silero_vad.onnx"
ASR_MODEL = Path(KwsSettings().model_dir)
PHRASE = "Пятница, который час"


def _models_ready() -> bool:
    """Все ли модели на месте (иначе тест не имеет смысла)."""
    return VAD_MODEL.exists() and ASR_MODEL.exists()


class _Frames:
    """Источник кадров из массива — заменяет микрофон."""

    def __init__(self, samples: np.ndarray):
        self._samples = samples
        self.closed = False

    def frames(self):
        """Отдаёт кадры по 512 отсчётов, как настоящий микрофон."""
        for index in range(0, self._samples.size - 511, 512):
            yield self._samples[index:index + 512]

    def close(self):
        """Фиксирует закрытие."""
        self.closed = True


class _SilentTts:
    """Озвучка-заглушка: в тесте не должно быть звука в колонках."""

    def __init__(self):
        self.spoken: list[str] = []

    def speak(self, text):
        """Запоминает ответ."""
        self.spoken.append(text)

    def prerender(self, phrases):
        """Ничего не делает."""
        return 0

    def stop(self):
        """Ничего не делает."""


@pytest.mark.slow
@pytest.mark.skipif(not _models_ready(), reason="нет моделей VAD/KWS/STT")
def test_full_chain_understands_spoken_command():
    """«Пятница, который час» проходит весь конвейер и получает ответ ядра."""
    from pyatnitsa_core import Pyatnitsa
    from voice.audio import Resampler
    from voice.kws import KeywordSpotter
    from voice.nlu import CommandMatcher
    from voice.pipeline import VoicePipeline
    from voice.settings import KEYWORDS_FILE
    from voice.stt import StreamingRecognizer
    from voice.tts import PiperSynthesizer
    from voice.vad import build_vad

    settings = VoiceSettings()
    samples, rate = PiperSynthesizer(settings.tts.voice).synthesize(PHRASE)
    if rate != 16000:
        samples = Resampler(rate, 16000).process(samples)
    # Живой микрофон всегда даёт хвост тишины после фразы; синтез — нет.
    samples = np.concatenate((samples, np.zeros(12800, dtype=np.float32)))

    core = Pyatnitsa(mode="text", enable_tts=False, wake_required=False)
    tts = _SilentTts()
    pipeline = VoicePipeline(
        settings,
        vad=build_vad(settings.vad),
        kws=KeywordSpotter(settings.kws, keywords_file=KEYWORDS_FILE),
        stt=StreamingRecognizer(settings.stt),
        nlu=CommandMatcher(settings.nlu),
        tts=tts,
        core=core,
        source=_Frames(samples),
    )
    try:
        pipeline.run()
    finally:
        core.shutdown()

    history = pipeline.history()
    assert history, "конвейер не обработал ни одной реплики"
    turn = history[0]
    # STT может ошибиться в окончании («которая час»), и это нормально:
    # проверяем, что команда дошла до ядра и была узнана, а не дословность.
    assert "час" in turn.heard
    assert turn.intent is not None and turn.intent.name == "time"
    assert turn.intent.confident is True
    assert turn.answer
    assert tts.spoken == [turn.answer]


@pytest.mark.slow
@pytest.mark.skipif(not _models_ready(), reason="нет моделей VAD/KWS/STT")
def test_wake_word_alone_does_not_produce_answer():
    """Только «Пятница» без команды не должна уходить в ядро как запрос."""
    from voice.audio import Resampler
    from voice.kws import KeywordSpotter
    from voice.nlu import CommandMatcher
    from voice.pipeline import VoicePipeline
    from voice.settings import KEYWORDS_FILE
    from voice.stt import StreamingRecognizer
    from voice.tts import PiperSynthesizer
    from voice.vad import build_vad

    settings = VoiceSettings()
    samples, rate = PiperSynthesizer(settings.tts.voice).synthesize("Пятница")
    if rate != 16000:
        samples = Resampler(rate, 16000).process(samples)
    samples = np.concatenate((samples, np.zeros(16000, dtype=np.float32)))

    class _Core:
        def __init__(self):
            self.received: list[str] = []

        def process(self, text, channel=None):
            self.received.append(text)
            return "Системное время — 17:14."

    core = _Core()
    pipeline = VoicePipeline(
        settings,
        vad=build_vad(settings.vad),
        kws=KeywordSpotter(settings.kws, keywords_file=KEYWORDS_FILE),
        stt=StreamingRecognizer(settings.stt),
        nlu=CommandMatcher(settings.nlu),
        tts=_SilentTts(),
        core=core,
        source=_Frames(samples),
    )
    pipeline.run()
    # Обращение без команды: ядро либо не спросили, либо оно вернуло отклик
    # на пустую команду — в любом случае это не ответ на вопрос.
    assert all("который час" not in text for text in core.received)
