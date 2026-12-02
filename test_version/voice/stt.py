# -*- coding: utf-8 -*-
"""STT — распознавание речи (sherpa-onnx streaming zipformer, русский int8).

Модуль нарочно тонкий: движок, модель, сессии и постобработка текста уже есть
в пакете ``asr`` ядра 3.7 (там же замеры WER, защита от артефактов и
резервный Vosk). Тестовая версия не переписывает распознавание — она
подключает его к новому конвейеру и добавляет то, чего не было в старом
цикле: хвост тишины, ограничение длительности и замеры.

Хвост тишины — не украшение: streaming-трансдьюсер закрывает слово по
следующему кадру. Если оборвать звук ровно на последнем слоге, он теряется.
0,4 с нулей решают это без потери смысла (проверено регрессионным тестом в
ядре).
"""

from __future__ import annotations

import time

import numpy as np

from _bootstrap import APP_DIR  # noqa: F401  — sys.path до utils
from asr import build_engine, clean_transcript
from asr.contracts import AsrError
from utils import log
from voice.audio import float32_to_pcm16
from voice.contracts import EngineUnavailable, RecognitionFailed, Transcript
from voice.settings import SttSettings

#: Кусок звука, который отдаём декодеру за раз: 100 мс.
#: Меньше — больше накладных расходов, больше — хуже отзывчивость гипотез.
FEED_SEC = 0.1


class StreamingRecognizer:
    """Распознаёт участок речи целиком, но внутри — потоковым движком."""

    def __init__(self, settings: SttSettings, *, engine=None,
                 allow_fallback: bool | None = None):
        self._settings = settings
        try:
            self._engine = engine or build_engine(settings.engine,
                                                 allow_fallback=allow_fallback)
        except AsrError as exc:
            raise EngineUnavailable(f"распознавание недоступно: {exc}") from exc
        self._sample_rate = int(getattr(self._engine, "sample_rate", 16000))

    @property
    def label(self) -> str:
        """Подпись движка для статуса: имя модели и тип."""
        return getattr(self._engine, "label", lambda: "STT")()

    @property
    def ready(self) -> bool:
        """Загружена ли модель в память."""
        return bool(getattr(self._engine, "ready", False))

    def warmup(self) -> float:
        """Готовит модель и буферы; возвращает время прогрева в секундах."""
        started = time.perf_counter()
        try:
            self._engine.load()
            self._engine.warmup()
        except AsrError as exc:
            raise EngineUnavailable(f"модель распознавания не загрузилась: {exc}") from exc
        elapsed = time.perf_counter() - started
        log(f"Распознавание прогрето за {elapsed:.2f} с "
            f"({getattr(self._engine, 'model_name', 'модель')}).", "info")
        return elapsed

    def transcribe(self, samples: np.ndarray) -> Transcript:
        """Распознаёт участок речи и возвращает текст с замером.

        Слишком длинный участок обрезается: одна реплика не может длиться
        минуту, а декодер на длинном куске теряет точность и память.
        """
        audio = np.asarray(samples, dtype=np.float32).reshape(-1)
        limit = int(self._settings.max_utterance_sec * self._sample_rate)
        if audio.size > limit:
            log(f"Реплика {audio.size / self._sample_rate:.1f} с обрезана до "
                f"{self._settings.max_utterance_sec:.0f} с.", "warn")
            audio = audio[:limit]
        if audio.size == 0:
            return Transcript(text="")

        pcm = float32_to_pcm16(audio)
        # Хвост тишины: последний слог иначе остаётся в декодере.
        tail = b"\x00\x00" * int(self._settings.tail_padding_sec * self._sample_rate)
        step = max(2, int(FEED_SEC * self._sample_rate) * 2)

        started = time.perf_counter()
        try:
            self._engine.load()
            session = self._engine.create_session()
            for offset in range(0, len(pcm), step):
                session.accept(pcm[offset:offset + step])
            session.accept(tail)
            text = session.finalize()
        except AsrError as exc:
            raise RecognitionFailed(f"распознавание не удалось: {exc}") from exc

        latency = (time.perf_counter() - started) * 1000.0
        cleaned = clean_transcript(text)
        if cleaned:
            log(f"Распознано за {latency:.0f} мс: «{cleaned}»", "debug")
        return Transcript(text=cleaned, latency_ms=latency)
