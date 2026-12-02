# -*- coding: utf-8 -*-
"""Контракты голосового конвейера: типы данных, ошибки и протоколы.

Модуль — единственное, что видят соседние компоненты. Каждый этап конвейера
(VAD, KWS, STT, NLU, TTS) реализует свой протокол и ничего не знает о
внутренностях остальных: замена движка не выходит за границы одного файла.

Соглашения, общие для всех этапов:

* звук внутри конвейера — **моно PCM16, 16 кГц** (``bytes`` между модулями,
  ``numpy.float32`` внутри вычислений);
* время — секунды ``float`` от начала utterance, а не epoch;
* ни один этап не печатает в консоль: всё через :func:`utils.log`;
* ошибки — наследники :class:`VoiceError`, чтобы вызывающий код мог отличить
  «модель не скачана» от «микрофон занят».
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol, Sequence, runtime_checkable

if TYPE_CHECKING:  # pragma: no cover - нужно только для аннотаций
    import numpy as np

# =====================================================================
#  ОШИБКИ
# =====================================================================
class VoiceError(RuntimeError):
    """Базовая ошибка голосового конвейера."""


class AudioUnavailable(VoiceError):
    """Микрофон недоступен: нет устройства, занят или нет sounddevice."""


class ModelMissing(VoiceError):
    """Файлы модели отсутствуют на диске и скачивание запрещено."""


class EngineUnavailable(VoiceError):
    """Движок не смог инициализироваться (битая модель, нет onnxruntime)."""


class RecognitionFailed(VoiceError):
    """Распознавание упало на конкретной фразе."""


class SynthesisFailed(VoiceError):
    """Синтез речи не дал звука."""


# =====================================================================
#  ДАННЫЕ
# =====================================================================
@dataclass(frozen=True, slots=True)
class SpeechSegment:
    """Участок речи, выделенный VAD.

    ``start``/``end`` — секунды от начала поданного потока; ``samples`` —
    моно float32 в диапазоне [-1, 1] с частотой ``sample_rate``.
    """

    start: float
    end: float
    samples: "np.ndarray"
    sample_rate: int

    @property
    def duration(self) -> float:
        """Длительность участка в секундах."""
        return self.end - self.start


@dataclass(frozen=True, slots=True)
class WakeEvent:
    """Слово-активатор услышано.

    ``keyword`` — то, что искали («ПЯТНИЦА»), ``score`` — уверенность модели,
    ``at`` — момент обнаружения в секундах от старта потока.
    """

    keyword: str
    score: float
    at: float


@dataclass(frozen=True, slots=True)
class Transcript:
    """Результат распознавания фразы."""

    text: str
    #: Куски, закрытые детектором конца фразы (человек мог говорить с паузами).
    segments: tuple[str, ...] = ()
    #: Сколько миллисекунд заняла финализация — для замеров, не для логики.
    latency_ms: float = 0.0

    def __bool__(self) -> bool:
        return bool(self.text.strip())


@dataclass(frozen=True, slots=True)
class IntentMatch:
    """Сопоставление фразы с командой из реестра ядра.

    ``confident`` — прошло ли совпадение порог: только уверенные совпадения
    считаются командой. Всё остальное уходит в нейросеть, как и раньше.
    """

    name: str
    alias: str
    score: float
    confident: bool


@dataclass(slots=True)
class StageTimings:
    """Замеры этапов одной реплики, миллисекунды.

    Изменяемые намеренно: этапы заполняют свои поля по мере работы, а
    ``frozen`` заставлял бы каждый раз собирать новый объект и терять уже
    посчитанные значения.
    """

    vad_ms: float = 0.0
    kws_ms: float = 0.0
    stt_ms: float = 0.0
    nlu_ms: float = 0.0
    think_ms: float = 0.0
    tts_ms: float = 0.0

    def total(self) -> float:
        """Суммарное время обработки реплики."""
        return (self.vad_ms + self.kws_ms + self.stt_ms + self.nlu_ms
                + self.think_ms + self.tts_ms)

    def as_dict(self) -> dict[str, float]:
        """Представление для лога и JSON-отчёта."""
        data = {
            "vad_ms": self.vad_ms,
            "kws_ms": self.kws_ms,
            "stt_ms": self.stt_ms,
            "nlu_ms": self.nlu_ms,
            "think_ms": self.think_ms,
            "tts_ms": self.tts_ms,
        }
        data["total_ms"] = self.total()
        return data


@dataclass(slots=True)
class Turn:
    """Одна реплика целиком: что услышали, как поняли, что ответили.

    Собирается конвейером и отдаётся наружу (лог, отчёт, тесты), чтобы не
    тащить пять отдельных переменных через состояния.
    """

    heard: str = ""
    intent: IntentMatch | None = None
    answer: str = ""
    timings: StageTimings = field(default_factory=StageTimings)
    woke: bool = False
    #: Откуда пришла реплика: голос после оклика или продолжение диалога.
    source: str = "wake"


# =====================================================================
#  ПРОТОКОЛЫ ЭТАПОВ
# =====================================================================
@runtime_checkable
class VadBackend(Protocol):
    """Детектор речи: режет поток на участки со словами."""

    def push(self, frame: "np.ndarray") -> Sequence[SpeechSegment]:
        """Подаёт кадр и возвращает участки, закрытые на этом кадре."""

    def flush(self) -> Sequence[SpeechSegment]:
        """Закрывает незавершённый участок в конце потока."""

    def reset(self) -> None:
        """Сбрасывает состояние перед новой фразой."""

    @property
    def in_speech(self) -> bool:
        """Идёт ли речь прямо сейчас."""


@runtime_checkable
class WakeBackend(Protocol):
    """Слово-активатор: слушает поток и замечает обращение."""

    def accept(self, frame: "np.ndarray") -> WakeEvent | None:
        """Подаёт кадр; возвращает событие, если обращение прозвучало."""

    def reset(self) -> None:
        """Сбрасывает декодер после срабатывания."""

    @property
    def available(self) -> bool:
        """Готов ли движок (модель загружена)."""


@runtime_checkable
class SttBackend(Protocol):
    """Распознавание речи: звук одной фразы → текст."""

    def transcribe(self, samples: "np.ndarray") -> Transcript:
        """Распознаёт участок целиком."""

    def warmup(self) -> None:
        """Готовит модель заранее, чтобы первая фраза не ждала загрузки."""


@runtime_checkable
class NluBackend(Protocol):
    """Понимание команд без нейросети."""

    def match(self, text: str) -> IntentMatch | None:
        """Ищет команду в реестре ядра по нечёткому сходству."""

    def is_wake_word(self, text: str) -> bool:
        """Прозвучало ли обращение (резервный путь, когда KWS недоступен)."""

    def is_actionable(self, text: str) -> bool:
        """Стоит ли вообще отдавать фразу ядру (отсекает шум)."""


@runtime_checkable
class TtsBackend(Protocol):
    """Озвучка ответа."""

    def speak(self, text: str) -> None:
        """Произносит фразу и возвращается после её окончания."""

    def prerender(self, phrases: Sequence[str]) -> int:
        """Готовит предзаписанные файлы; возвращает число созданных."""

    def stop(self) -> None:
        """Прерывает текущую озвучку."""
