# -*- coding: utf-8 -*-
"""Слух Пятницы: микрофон, VAD и потоковое распознавание речи.

Распознавание — локальный **Sherpa-ONNX Zipformer Streaming** (русская
int8-модель, ~25 МБ): трансдьюсер работает на CPU, интернет не нужен, а
главное — он *потоковый*. Пока человек говорит, звук по кускам уходит в
движок и гипотеза обновляется на ходу; к моменту паузы текст уже почти
готов, поэтому задержка после конца фразы измеряется единицами
миллисекунд, а не десятыми секунды, как при распознавании записи целиком.

Что осталось на долю этого модуля (и почему он не «просто обёртка»):

* **захват с VAD** — пишем, пока есть речь, и останавливаемся по тишине;
* **калибровка шума** — порог речи подстраивается под микрофон комнаты;
* **слово-активатор** — обращение ищется и точно, и «на слух» (диффузия
  строк), потому что «пятницу» и «петницу» модель слышит по-разному;
* **фильтрация артефактов** — «продолжение следует» на тишине не команда.

Сам движок подключается через пакет :mod:`asr`: ``config.ASR_ENGINE``
переключает Sherpa-ONNX и Vosk без правок в этом файле.
"""

from __future__ import annotations

import difflib
import threading
from dataclasses import replace
from pathlib import Path
from typing import Callable

import config
from asr import (
    AsrError,
    BaseAsrEngine,
    build_engine,
    clean_transcript,
    ensure_model as ensure_model_impl,
    model_ready as model_ready_impl,
    sherpa_spec,
    vosk_spec,
)
from asr.audio import duration_seconds, to_pcm16_bytes
from events import emit_level
from utils import contains_word, log, normalize_command_text, rms

try:
    import numpy as np

    HAS_NUMPY = True
except ImportError:  # pragma: no cover - numpy обязателен, но не для импорта модуля
    np = None  # type: ignore[assignment]
    HAS_NUMPY = False

try:
    import sounddevice as sd

    HAS_SD = True
except Exception:  # noqa: BLE001
    # PortAudio поднимается при импорте и на Linux без звукового сервера
    # падает с ``PortAudioError``, а не с ImportError: ловим шире, иначе
    # микрофонная часть роняет импорт ядра на headless-машине.
    sd = None  # type: ignore[assignment]
    HAS_SD = False

#: Совместимость: ядро и API ловят ``SpeechError``. Все ошибки распознавания
#: теперь одного типа (:class:`asr.contracts.AsrError`), поэтому имя сохранено
#: псевдонимом, а не вторым классом-пустышкой.
SpeechError = AsrError

#: Сколько ждём речь после включения микрофона по умолчанию, секунды.
DEFAULT_START_TIMEOUT = 5.0
#: Минимальная длительность фразы для команды (обращение может быть короче).
DEFAULT_MIN_SPEECH = 0.3
#: Масштаб уровня микрофона для индикатора: речь даёт rms 0.05-0.2.
_LEVEL_GAIN = 5.0
#: Запас по громкости: тише 80% порога — не распознаём вовсе.
_QUIET_MARGIN = 0.8


# =====================================================================
#  Модель
# =====================================================================
def active_spec():
    """Описание модели активного движка — для диагностики и загрузки."""
    if (getattr(config, "ASR_ENGINE", "sherpa") or "sherpa").lower() == "vosk":
        return vosk_spec()
    return sherpa_spec()


def model_path():
    """Путь к папке активной модели (относительный путь — от папки проекта)."""
    return active_spec().path


def model_ready(path=None) -> bool:
    """Есть ли на диске все файлы модели.

    ``path`` — проверить конкретную папку вместо активной (нужно диагностике
    и установщику зависимостей).
    """
    spec = active_spec()
    if path is None:
        return model_ready_impl(spec)
    target = Path(path)
    return model_ready_impl(replace(spec, path=target, name=target.name))


def ensure_model(path=None, *, allow_download: bool | None = None):
    """Возвращает папку модели, скачивая и распаковывая её при необходимости."""
    spec = active_spec()
    if path is not None:
        target = Path(path)
        spec = replace(spec, path=target, name=target.name)
    return ensure_model_impl(spec, allow_download=allow_download)


def engine_label() -> str:
    """Подпись движка для статуса: «Sherpa-ONNX Zipformer Streaming «модель»»."""
    try:
        return build_engine().label()
    except AsrError as exc:
        return f"недоступно ({exc})"


# =====================================================================
#  Слушатель
# =====================================================================
class Listener:
    """Микрофон + движок распознавания.

    Один экземпляр на процесс: модель грузится лениво и живёт в памяти,
    а сессия распознавания создаётся на каждую фразу.
    """

    def __init__(self, model_path_arg: str | None = None, *, engine: BaseAsrEngine | None = None):
        self._engine = engine or build_engine()
        if model_path_arg:
            target = self._engine.spec.path.__class__(model_path_arg)
            if not target.is_absolute():
                target = config.BASE_DIR / target
            self._engine.spec = replace(self._engine.spec, path=target, name=target.name)
        self.sample_rate = int(self._engine.sample_rate)
        self.noise_floor = 0.015
        # Замок на микрофон: два одновременных InputStream на одном устройстве
        # дают «Device unavailable» у половины драйверов.
        self._busy = threading.Lock()
        #: Последняя промежуточная гипотеза — для логов, тестов и UI.
        self.last_partial = ""

    # ------------------------------------------------------------------
    #  Состояние
    # ------------------------------------------------------------------
    @property
    def engine(self) -> BaseAsrEngine:
        """Активный движок распознавания."""
        return self._engine

    @property
    def model_ready(self) -> bool:
        """Модель уже загружена в память."""
        return self._engine.ready

    @property
    def model_name(self) -> str:
        """Имя папки модели."""
        return self._engine.model_name

    @property
    def engine_name(self) -> str:
        """Имя движка из конфига (``sherpa`` / ``vosk``)."""
        return self._engine.name

    def label(self) -> str:
        """Человеческая подпись для статуса и баннера."""
        return self._engine.label()

    def preload_model(self) -> bool:
        """Грузит модель и прогревает декодер. ``False`` — слуха не будет."""
        if not config.asr_available():
            log("Движок распознавания не установлен: pip install sherpa-onnx", "warn")
            return False
        try:
            self._engine.load()
        except AsrError as exc:
            log(str(exc), "error")
            return False
        except Exception as exc:  # noqa: BLE001 - нативный код бросает что угодно
            log(f"Не удалось загрузить модель распознавания: {exc}", "error")
            return False
        try:
            # Прогрев снимает задержку первой сессии с первой же команды.
            warm = self._engine.warmup()
            log(f"Декодер прогрет за {warm * 1000:.0f} мс.", "debug")
        except AsrError as exc:
            log(f"Прогрев не удался ({exc}) — работаю без него.", "warn")
        return True

    # ------------------------------------------------------------------
    #  Калибровка микрофона
    # ------------------------------------------------------------------
    def calibrate(self, duration: float | None = None) -> float:
        """Измеряет фоновый шум, чтобы порог речи соответствовал комнате."""
        if not HAS_SD:
            return self.noise_floor
        duration = duration or config.MIC_CALIBRATION_SEC
        log(f"Калибровка микрофона: не говорите {duration:.0f} секунды...", "info")
        try:
            frames = int(duration * self.sample_rate)
            with sd.InputStream(samplerate=self.sample_rate, channels=config.CHANNELS,
                                dtype="int16") as stream:
                data, _ = stream.read(frames)
            chunk = data[:, 0] if data.ndim > 1 else data
            measured = rms(chunk)
            # Не даём калибровке уйти в крайности: слишком тихий микрофон
            # сделал бы порог недостижимым, слишком шумный — глухим.
            self.noise_floor = min(max(measured, 0.003), 0.05)
            log(f"Фоновый шум: {self.noise_floor:.4f}", "info")
        except Exception as exc:  # noqa: BLE001
            log(f"Калибровка не удалась ({exc}), беру значение по умолчанию", "warn")
            self.noise_floor = config.VAD_RMS_THRESHOLD
        return self.noise_floor

    # ------------------------------------------------------------------
    #  Запись с VAD
    # ------------------------------------------------------------------
    def _speech_threshold(self) -> float:
        """Порог «это уже речь»: не ниже абсолютного и вдвое выше шума."""
        return max(config.VAD_RMS_THRESHOLD, self.noise_floor * 1.8)

    def _record(
        self,
        *,
        max_sec: float,
        silence_sec: float,
        start_timeout_sec: float,
        min_speech_sec: float,
        on_chunk: Callable[[bytes], None] | None = None,
    ):
        """Пишет звук, пока человек говорит. Возвращает int16-массив или None.

        ``on_chunk`` получает каждый кусок сразу после записи — так потоковое
        распознавание идёт параллельно с речью, а не после неё.
        """
        if not HAS_SD or not HAS_NUMPY:
            raise SpeechError("sounddevice/numpy недоступны — запись невозможна")

        chunk_frames = max(1, int(self.sample_rate * config.CHUNK_MS / 1000))
        max_chunks = max(1, int(max_sec * 1000 / config.CHUNK_MS))
        start_chunks = max(1, int(start_timeout_sec * 1000 / config.CHUNK_MS))
        silence_chunks = max(1, int(silence_sec * 1000 / config.CHUNK_MS))
        threshold = self._speech_threshold()

        collected: list = []
        silent_run = 0
        speech_started = False

        with self._busy:
            with sd.InputStream(samplerate=self.sample_rate, channels=config.CHANNELS,
                                dtype="int16", blocksize=chunk_frames) as stream:
                for index in range(max_chunks):
                    data, _overflowed = stream.read(chunk_frames)
                    chunk = data[:, 0] if data.ndim > 1 else data
                    chunk = chunk.copy()
                    level = rms(chunk)

                    if level >= threshold:
                        speech_started = True
                        silent_run = 0
                    elif speech_started:
                        silent_run += 1

                    # Микрофонный уровень — чтобы интерфейс реагировал на голос.
                    emit_level(min(1.0, level * _LEVEL_GAIN), "mic")

                    collected.append(chunk)
                    if on_chunk is not None:
                        on_chunk(to_pcm16_bytes(chunk))

                    if not speech_started and index >= start_chunks:
                        log("Речь не обнаружена.", "debug")
                        return None
                    if speech_started and silent_run >= silence_chunks:
                        break

        if not speech_started:
            return None

        audio = np.concatenate(collected)
        spoken = duration_seconds(to_pcm16_bytes(audio), self.sample_rate)
        if spoken < min_speech_sec:
            log(f"Слишком короткая фраза ({spoken:.2f} с) — пропускаю.", "debug")
            return None
        return audio

    def record_until_silence(
        self,
        *,
        max_sec: float | None = None,
        silence_sec: float | None = None,
        start_timeout_sec: float = DEFAULT_START_TIMEOUT,
        min_speech_sec: float | None = None,
    ):
        """Только запись, без распознавания. Возвращает int16-массив или None."""
        return self._record(
            max_sec=max_sec or config.MAX_COMMAND_SEC,
            silence_sec=silence_sec if silence_sec is not None else config.SILENCE_SEC,
            start_timeout_sec=start_timeout_sec,
            min_speech_sec=min_speech_sec if min_speech_sec is not None else config.MIN_SPEECH_SEC,
        )

    def _capture(
        self,
        *,
        max_sec: float,
        silence_sec: float,
        start_timeout_sec: float,
        min_speech_sec: float,
        on_partial: Callable[[str], None] | None = None,
    ):
        """Записывает фразу и распознаёт её потоком. Возвращает (звук, текст).

        Распознавание идёт по кускам во время записи: к моменту паузы декодер
        уже обработал всю фразу, поэтому ``finalize`` почти ничего не считает.
        """
        session = self._engine.create_session()
        partial_seen = [""]

        def feed(pcm: bytes) -> None:
            hypothesis = session.accept(pcm)
            if not hypothesis or hypothesis == partial_seen[0]:
                return
            partial_seen[0] = hypothesis
            self.last_partial = hypothesis
            if config.VERBOSE:
                log(f"… {hypothesis}", "debug")
            if on_partial is not None:
                on_partial(hypothesis)

        audio = self._record(
            max_sec=max_sec,
            silence_sec=silence_sec,
            start_timeout_sec=start_timeout_sec,
            min_speech_sec=min_speech_sec,
            on_chunk=feed,
        )
        if audio is None:
            return None, ""
        return audio, session.finalize()

    # ------------------------------------------------------------------
    #  Распознавание
    # ------------------------------------------------------------------
    def transcribe(self, audio) -> str:
        """int16-массив (или байты PCM) → текст. Один проход, без потока."""
        raw = to_pcm16_bytes(audio)
        if not raw:
            return ""
        try:
            text = self._engine.transcribe(raw)
        except AsrError as exc:
            log(f"Распознавание не удалось: {exc}", "error")
            return ""
        except Exception as exc:  # noqa: BLE001 - сбой нативной библиотеки
            log(f"Распознавание не удалось: {exc}", "error")
            return ""
        return self._clean(text)

    @staticmethod
    def _clean(text: str) -> str:
        """Убирает артефакты и залипания распознавания."""
        cleaned = clean_transcript(text)
        if not cleaned and (text or "").strip():
            log(f"Отброшен артефакт распознавания: «{text}»", "debug")
        return cleaned

    # ------------------------------------------------------------------
    #  Wake-word
    # ------------------------------------------------------------------
    def listen_wake(self, on_partial: Callable[[str], None] | None = None) -> str | None:
        """Слушает окно и отдаёт фразу ЦЕЛИКОМ, если в ней прозвучало обращение.

        Возвращает None, если обращения не было. Отдаём всю фразу, а не «да/нет»:
        если пользователь сказал «Пятница, который час» на одном дыхании, команда
        уже внутри — записывать и распознавать её второй раз не нужно.
        """
        try:
            audio, text = self._capture(
                max_sec=config.WAKE_WINDOW_SEC,
                silence_sec=config.WAKE_SILENCE_SEC,
                start_timeout_sec=config.WAKE_WINDOW_SEC,
                min_speech_sec=0.15,
                on_partial=on_partial,
            )
        except SpeechError:
            raise
        except Exception as exc:  # noqa: BLE001
            log(f"Ошибка записи: {exc}", "debug")
            return None

        if audio is None:
            return None
        text = normalize_command_text(self._clean(text))
        if not text:
            return None
        if self.has_wake_word(text):
            log(f"Услышал обращение: «{text}»", "info")
            return text
        return None

    def listen_wake_word(self) -> bool:
        """Короткая форма: прозвучало ли обращение. Подробности — в listen_wake."""
        return self.listen_wake() is not None

    @staticmethod
    def has_wake_word(text: str) -> bool:
        """Есть ли в тексте обращение — точное или похожее на слух."""
        for wake in config.WAKE_WORDS:
            if contains_word(text, wake):
                return True

        # Нечёткое сравнение по отдельным словам — на случай оговорок и
        # вольного произношения окончаний.
        for token in text.split():
            if len(token) < 4:
                continue
            for wake in config.WAKE_WORDS:
                ratio = difflib.SequenceMatcher(None, token, wake).ratio()
                if ratio >= config.WAKE_WORD_CUTOFF:
                    log(f"Похоже на обращение: «{token}» ≈ «{wake}» ({ratio:.2f})", "info")
                    return True
        return False

    # ------------------------------------------------------------------
    #  Команда
    # ------------------------------------------------------------------
    def listen_command(self, start_timeout_sec: float = 6.0) -> str:
        """Записывает и распознаёт команду. Возвращает текст (может быть пустым)."""
        try:
            audio, text = self._capture(
                max_sec=config.MAX_COMMAND_SEC,
                silence_sec=config.SILENCE_SEC,
                start_timeout_sec=start_timeout_sec,
                min_speech_sec=DEFAULT_MIN_SPEECH,
            )
        except SpeechError:
            raise
        except Exception as exc:  # noqa: BLE001
            log(f"Ошибка микрофона: {exc}", "error")
            return ""

        if audio is None:
            return ""

        # Порог проверяем по СЫРОЙ записи: normalize_audio поднимает тишину
        # до 0.85 пика, и после неё проверка громкости теряет смысл.
        if rms(audio) < self._speech_threshold() * _QUIET_MARGIN:
            log("Слишком тихо — не распознаю.", "debug")
            return ""

        cleaned = self._clean(text)
        if cleaned:
            log(f"Распознано: «{cleaned}»", "info")
        return cleaned
