# -*- coding: utf-8 -*-
"""VAD — детектор голоса на Silero (``silero_vad.onnx``).

Задача этапа ровно одна: мгновенно отсечь тишину и понять, что фраза
закончилась. Раньше в ядре 3.7 это делал порог по громкости: он не отличает
дверь от речи и не умеет «дотягивать» конец слова — отсюда лишние доли
секунды на каждой реплике.

Silero работает по кадрам 512 отсчётов (32 мс при 16 кГц) и отдаёт готовые
участки речи с точными границами. Конвейер получает уже нарезанный звук и не
занимается арифметикой порогов.

Резервный :class:`EnergyVadSegmenter` остаётся для двух случаев: модель не
скачана (нет интернета) и unit-тесты, где onnx не нужен вовсе.
"""

from __future__ import annotations

import numpy as np

from _bootstrap import APP_DIR  # noqa: F401  — sys.path до utils
from utils import log
from voice.contracts import EngineUnavailable, ModelMissing, SpeechSegment
from voice.models import ensure_vad_model
from voice.settings import VadSettings

#: Кадр Silero VAD при 16 кГц — 512 отсчётов (32 мс). Значение задано моделью.
SILERO_WINDOW = 512


class SileroVadSegmenter:
    """Обёртка над ``sherpa_onnx.VoiceActivityDetector``.

    Держит счётчик поданных отсчётов: детектор сообщает начало сегмента в
    отсчётах от начала потока, а конвейеру нужны секунды от начала реплики.
    """

    def __init__(self, settings: VadSettings, *, model_path=None,
                 allow_download: bool = True):
        self._settings = settings
        self._sample_rate = 16000
        self._fed = 0
        self._buffer = np.zeros(0, dtype=np.float32)
        self._detector = self._build(model_path, allow_download)

    def _build(self, model_path, allow_download: bool):
        """Создаёт детектор; любая причина отказа превращается в понятную ошибку."""
        import sherpa_onnx

        try:
            path = model_path or ensure_vad_model(self._settings.model_file,
                                                  allow_download=allow_download)
        except ModelMissing:
            raise
        config = sherpa_onnx.VadModelConfig()
        config.silero_vad.model = str(path)
        config.silero_vad.threshold = float(self._settings.threshold)
        config.silero_vad.min_silence_duration = float(self._settings.min_silence_sec)
        config.silero_vad.min_speech_duration = float(self._settings.min_speech_sec)
        # Окно модели фиксировано: 512 отсчётов при 16 кГц.
        config.silero_vad.window_size = SILERO_WINDOW
        config.sample_rate = self._sample_rate
        try:
            return sherpa_onnx.VoiceActivityDetector(
                config, buffer_size_in_seconds=float(self._settings.buffer_sec))
        except Exception as exc:  # noqa: BLE001 - onnxruntime отдаёт разные типы
            raise EngineUnavailable(f"Silero VAD не загрузился: {exc}") from exc

    @property
    def in_speech(self) -> bool:
        """Идёт ли речь прямо сейчас (по мнению детектора)."""
        try:
            return bool(self._detector.is_speech_detected())
        except Exception:  # noqa: BLE001 - старые сборки без метода
            return False

    def push(self, frame: np.ndarray) -> list[SpeechSegment]:
        """Подаёт кадр и возвращает участки, закрытые именно на нём.

        Кадр может быть любого размера: остаток копится, детектору отдаются
        строго окна по 512 отсчётов — иначе он падает на неверной длине.
        """
        chunk = np.asarray(frame, dtype=np.float32).reshape(-1)
        if chunk.size:
            self._buffer = np.concatenate((self._buffer, chunk))
        segments: list[SpeechSegment] = []
        while self._buffer.size >= SILERO_WINDOW:
            window = self._buffer[:SILERO_WINDOW]
            self._buffer = self._buffer[SILERO_WINDOW:]
            self._detector.accept_waveform(window)
            self._fed += SILERO_WINDOW
            segments.extend(self._drain())
        return segments

    def _drain(self) -> list[SpeechSegment]:
        """Забирает все готовые сегменты из очереди детектора."""
        result: list[SpeechSegment] = []
        while not self._detector.empty():
            segment = self._detector.front
            samples = np.asarray(segment.samples, dtype=np.float32)
            start = float(segment.start) / self._sample_rate
            result.append(SpeechSegment(
                start=start,
                end=start + samples.size / self._sample_rate,
                samples=samples,
                sample_rate=self._sample_rate,
            ))
            self._detector.pop()
        return result

    def flush(self) -> list[SpeechSegment]:
        """Закрывает последний участок, если поток закончился на речи."""
        try:
            self._detector.flush()
        except Exception as exc:  # noqa: BLE001
            log(f"VAD: flush не удался ({exc})", "debug")
        segments = self._drain()
        self._buffer = np.zeros(0, dtype=np.float32)
        return segments

    def reset(self) -> None:
        """Сбрасывает состояние перед следующей фразой."""
        try:
            self._detector.reset()
        except Exception as exc:  # noqa: BLE001
            log(f"VAD: reset не удался ({exc})", "debug")
        self._buffer = np.zeros(0, dtype=np.float32)
        self._fed = 0


class EnergyVadSegmenter:
    """Резервный VAD по громкости — без модели и без onnx.

    Нужен, когда модель не скачана, и в тестах. Уступает Silero на тихой речи
    и шуме, поэтому включается только как запасной путь.
    """

    def __init__(self, settings: VadSettings, *, sample_rate: int = 16000,
                 speech_rms: float = 0.012, silence_rms: float = 0.008):
        self._settings = settings
        self._rate = sample_rate
        self._speech_rms = speech_rms
        self._silence_rms = silence_rms
        self._fed = 0
        self._speech_start: int | None = None
        self._silence_run = 0
        self._collected: list[np.ndarray] = []
        self._voiced_samples = 0
        self._last_voice_index = 0
        self._in_speech = False

    @property
    def in_speech(self) -> bool:
        """Идёт ли речь по энергетическому правилу."""
        return self._in_speech

    def push(self, frame: np.ndarray) -> list[SpeechSegment]:
        """Копит речь и закрывает участок после достаточной тишины."""
        chunk = np.asarray(frame, dtype=np.float32).reshape(-1)
        if chunk.size == 0:
            return []
        level = float(np.sqrt(np.mean(np.square(chunk, dtype=np.float64))))
        self._fed += chunk.size
        segments: list[SpeechSegment] = []

        if level >= self._speech_rms:
            if not self._in_speech:
                self._in_speech = True
                self._speech_start = self._fed - chunk.size
                self._collected = []
                self._voiced_samples = 0
                self._last_voice_index = 0
            self._silence_run = 0
        elif self._in_speech and level < self._silence_rms:
            self._silence_run += chunk.size

        if self._in_speech:
            self._collected.append(chunk)
            if level >= self._speech_rms:
                self._voiced_samples += chunk.size
                self._last_voice_index = len(self._collected)

        silence_needed = int(self._settings.min_silence_sec * self._rate)
        if self._in_speech and self._silence_run >= silence_needed:
            segment = self._close()
            if segment is not None:
                segments.append(segment)
        return segments

    def _close(self) -> SpeechSegment | None:
        """Собирает участок без хвостовой тишины и сбрасывает состояние.

        Хвост отрезается по последнему громкому кадру: иначе «щелчок + пауза»
        давал бы участок длиной в целую секунду, и такой «речи» хватало бы
        для прохождения проверки минимальной длительности.
        """
        chunks = self._collected[:max(1, self._last_voice_index)]
        samples = np.concatenate(chunks) if chunks else np.zeros(0, np.float32)
        start = (self._speech_start or 0) / self._rate
        voiced = self._voiced_samples / self._rate
        self._in_speech = False
        self._silence_run = 0
        self._collected = []
        self._voiced_samples = 0
        self._last_voice_index = 0
        self._speech_start = None
        if voiced < self._settings.min_speech_sec:
            return None
        return SpeechSegment(start=start, end=start + samples.size / self._rate,
                             samples=samples, sample_rate=self._rate)

    def flush(self) -> list[SpeechSegment]:
        """Закрывает участок на конце потока."""
        if not self._in_speech:
            return []
        segment = self._close()
        return [segment] if segment else []

    def reset(self) -> None:
        """Полный сброс состояния."""
        self._fed = 0
        self._speech_start = None
        self._silence_run = 0
        self._collected = []
        self._voiced_samples = 0
        self._last_voice_index = 0
        self._in_speech = False


def build_vad(settings: VadSettings, *, allow_download: bool = True,
              force_fallback: bool = False) -> object:
    """Собирает лучший доступный VAD: Silero, иначе энергетический.

    Падение Silero не должно убивать ассистента: тестовая версия обязана
    запуститься даже без интернета и без модели.
    """
    if settings.enabled and not force_fallback:
        try:
            return SileroVadSegmenter(settings, allow_download=allow_download)
        except (EngineUnavailable, ModelMissing) as exc:
            log(f"Silero VAD недоступен ({exc}) — работаю по громкости.", "warn")
    return EnergyVadSegmenter(settings)
