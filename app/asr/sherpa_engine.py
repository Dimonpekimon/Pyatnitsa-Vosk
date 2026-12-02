# -*- coding: utf-8 -*-
"""Движок Sherpa-ONNX: Zipformer Streaming (русский, int8).

Почему он вместо Vosk:

* **потоковое распознавание** — гипотеза обновляется по мере речи, поэтому
  после того как человек замолчал, текст уже почти готов (у Vosk всю фразу
  нужно распознать заново после записи);
* **детектор конца фразы** (endpoint) — движок сам говорит, что фраза
  закрылась, и не приходится угадывать по громкости;
* **одна модель на всё** — encoder/decoder/joiner онnx, без Kaldi-графов;
  int8-квантизация даёт ~25 МБ вместо ~90 МБ при том же качестве на CPU.

Модель: ``sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16``
(обучена на русском, собрана из alphacep/vosk-model-small-streaming-ru).
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from asr.audio import pcm16_to_float32
from asr.contracts import (
    AsrSession,
    BaseAsrEngine,
    EngineUnavailable,
    ModelNotFound,
    ModelSpec,
    RecognitionError,
)
from asr.model_store import model_ready
from asr.text import collapse_spaces, join_segments
from utils import log

#: Имя библиотеки в сообщениях об ошибке и в проверке возможностей.
PACKAGE_NAME = "sherpa-onnx"
#: Имя пакета для pip — в тексте ошибки пользователю.
PIP_HINT = "pip install sherpa-onnx"


@dataclass(frozen=True, slots=True)
class SherpaOptions:
    """Настройки декодера. Значения по умолчанию — из конфига, не из головы.

    Все поля — данные, а не поведение: движок читает их и не меняет, поэтому
    набор настроек можно спокойно передавать между потоками и тестами.
    """

    num_threads: int = 2
    decoding_method: str = "greedy_search"
    max_active_paths: int = 4
    provider: str = "cpu"
    feature_dim: int = 80
    endpoint_detection: bool = True
    rule1_min_trailing_silence: float = 2.4
    rule2_min_trailing_silence: float = 1.2
    rule3_min_utterance_length: float = 20.0
    #: Сколько тишины досыпать в конце фразы перед финализацией, секунды.
    #: Трансдьюсер выдаёт последние слова только по «хвосту» контекста: если
    #: запись обрывается сразу после речи, финальный слог теряется («в журнал»
    #: → «в ж»). 0.4 с закрывают этот случай и стоят 0.4 с задержки, которых
    #: в записи с микрофона всё равно хватает (VAD пишет SILENCE_SEC тишины).
    tail_padding_sec: float = 0.4
    #: Имена файлов внутри папки модели: int8-модель и fp32 отличаются только ими.
    encoder_file: str = "encoder.int8.onnx"
    decoder_file: str = "decoder.onnx"
    joiner_file: str = "joiner.int8.onnx"
    tokens_file: str = "tokens.txt"


class SherpaZipformerEngine(BaseAsrEngine):
    """Обёртка над ``sherpa_onnx.OnlineRecognizer`` (transducer/Zipformer)."""

    name = "sherpa"
    title = "Sherpa-ONNX Zipformer Streaming"

    def __init__(self, spec: ModelSpec, sample_rate: int, options: SherpaOptions | None = None) -> None:
        super().__init__(spec, sample_rate)
        self.options = options or SherpaOptions()
        self._recognizer = None
        # Декодер Sherpa-ONNX не документирован как потокобезопасный при
        # параллельных сессиях. Микрофон и API могут прийти одновременно
        # (голос + команда из окна), поэтому все обращения к декодеру идут
        # через один замок. Декод 100 мс звука занимает единицы миллисекунд —
        # очередь не успевает вырасти, зато гонки нет вовсе.
        self._decode_lock = threading.Lock()

    # ------------------------------------------------------------------
    #  Загрузка
    # ------------------------------------------------------------------
    def _load(self) -> None:
        if not model_ready(self.spec):
            raise ModelNotFound(
                f"Файлы модели «{self.spec.name}» не найдены в {self.spec.path}. "
                f"Скачайте {self.spec.url} и распакуйте в {self.spec.path.parent}."
            )
        try:
            import sherpa_onnx
        except ImportError as exc:  # noqa: BLE001 - текст важнее типа
            raise EngineUnavailable(f"Библиотека {PACKAGE_NAME} не установлена: {PIP_HINT}") from exc

        options = self.options
        log(f"Загружаю {self.title} «{self.spec.name}»...", "info")
        started = time.perf_counter()
        try:
            self._recognizer = sherpa_onnx.OnlineRecognizer.from_transducer(
                tokens=str(self.spec.file(options.tokens_file)),
                encoder=str(self.spec.file(options.encoder_file)),
                decoder=str(self.spec.file(options.decoder_file)),
                joiner=str(self.spec.file(options.joiner_file)),
                num_threads=int(options.num_threads),
                # Именно int: sherpa-onnx 2.x валит конфиг экстрактора на float
                # («incompatible constructor arguments»), хотя float кажется
                # безобидным.
                sample_rate=int(self.sample_rate),
                feature_dim=int(options.feature_dim),
                decoding_method=options.decoding_method,
                max_active_paths=int(options.max_active_paths),
                enable_endpoint_detection=bool(options.endpoint_detection),
                rule1_min_trailing_silence=float(options.rule1_min_trailing_silence),
                rule2_min_trailing_silence=float(options.rule2_min_trailing_silence),
                rule3_min_utterance_length=float(options.rule3_min_utterance_length),
                provider=options.provider,
            )
        except Exception as exc:  # noqa: BLE001 - библиотека бросает RuntimeError с текстом C++
            raise EngineUnavailable(f"Не удалось загрузить модель «{self.spec.name}»: {exc}") from exc
        log(f"{self.title} готов за {time.perf_counter() - started:.2f} с.", "info")

    @property
    def recognizer(self):
        """Загруженный распознаватель (грузит модель при первом обращении)."""
        if self._recognizer is None:
            self.load()
        return self._recognizer

    # ------------------------------------------------------------------
    #  Сессии
    # ------------------------------------------------------------------
    def create_session(self) -> AsrSession:
        """Новый поток распознавания для одной фразы."""
        return _SherpaSession(self)


class _SherpaSession:
    """Одна фраза: куски звука внутрь, текст наружу.

    Реализует :class:`asr.contracts.AsrSession`. Состояние — только поток
    декодера и уже закрытые сегменты, поэтому объект дешёвый и его не жалко
    выбрасывать после каждой реплики.
    """

    def __init__(self, engine: SherpaZipformerEngine) -> None:
        self._engine = engine
        self._recognizer = engine.recognizer
        self._stream = self._recognizer.create_stream()
        self._segments: list[str] = []
        self._closed = False
        self._chunks = 0

    # ------------------------------------------------------------------
    def accept(self, pcm16: bytes) -> str:
        """Подливает звук и возвращает текущую гипотезу (пустая — тишина)."""
        if self._closed:
            raise RecognitionError("сессия уже закрыта: создайте новую для следующей фразы")
        samples = pcm16_to_float32(pcm16) if pcm16 else ()
        if len(samples) == 0:
            return self._current()
        self._chunks += 1
        try:
            with self._engine._decode_lock:
                self._stream.accept_waveform(self._engine.sample_rate, samples)
                self._drain()
                if self._endpoint_reached():
                    self._close_segment()
                return self._current()
        except RecognitionError:
            raise
        except Exception as exc:  # noqa: BLE001 - сбой нативного кода
            raise RecognitionError(f"Сбой распознавания: {exc}") from exc

    def finalize(self) -> str:
        """Закрывает фразу: дочитывает остаток и склеивает сегменты."""
        if self._closed:
            return self._current()
        try:
            with self._engine._decode_lock:
                self._pad_tail()
                self._stream.input_finished()
                self._drain()
                self._close_segment()
                text = self._current()
        except RecognitionError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise RecognitionError(f"Сбой распознавания при завершении фразы: {exc}") from exc
        finally:
            self._closed = True
        return text

    def reset(self) -> None:
        """Забывает всё сказанное: следующая фраза начинается с чистого листа."""
        with self._engine._decode_lock:
            self._recognizer.reset(self._stream)
        self._segments.clear()
        self._chunks = 0
        self._closed = False

    # ------------------------------------------------------------------
    #  Внутреннее
    # ------------------------------------------------------------------
    def _pad_tail(self) -> None:
        """Досыпает тишину в конец фразы, чтобы декодер выдал последние слова."""
        padding = float(self._engine.options.tail_padding_sec)
        if padding <= 0 or not self._chunks:
            return
        silence = b"\x00\x00" * int(self._engine.sample_rate * padding)
        self._stream.accept_waveform(self._engine.sample_rate, pcm16_to_float32(silence))

    def _drain(self) -> None:
        """Декодирует всё, что уже накопилось. Вызывается под замком."""
        while self._recognizer.is_ready(self._stream):
            self._recognizer.decode_stream(self._stream)

    def _endpoint_reached(self) -> bool:
        """Сказал ли движок, что фраза закончилась (пауза или лимит длины)."""
        if not self._engine.options.endpoint_detection:
            return False
        return bool(self._recognizer.is_endpoint(self._stream))

    def _close_segment(self) -> None:
        """Забирает текст текущего сегмента и готовит поток к следующему."""
        piece = collapse_spaces(self._result())
        if piece:
            self._segments.append(piece)
        self._recognizer.reset(self._stream)

    def _result(self) -> str:
        """Текущая гипотеза декодера."""
        try:
            return collapse_spaces(self._recognizer.get_result(self._stream) or "")
        except Exception as exc:  # noqa: BLE001
            raise RecognitionError(f"Не удалось получить текст распознавания: {exc}") from exc

    def _current(self) -> str:
        """Гипотеза с учётом уже закрытых сегментов."""
        pending = self._result()
        if not pending:
            return join_segments(self._segments)
        return join_segments([*self._segments, pending])
