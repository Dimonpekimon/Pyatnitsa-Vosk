# -*- coding: utf-8 -*-
"""Движок Vosk — прежний распознаватель Пятницы, оставленный как резерв.

Зачем он ещё здесь:

* **сравнение** — на одном и том же звуке можно честно померить, что даёт
  переход на Sherpa-ONNX (см. ``bench_asr.py`` и отчёт);
* **совместимость** — у пользователя с уже скачанной моделью Vosk ассистент
  продолжит слышать, даже если sherpa-onnx не установится;
* **проверка архитектуры** — если второй движок встаёт в тот же интерфейс
  без правок в ``speech.py``, значит контракт выбран верно.

Включается настройкой ``"ASR_ENGINE": "vosk"``.
"""

from __future__ import annotations

import json
import threading
import time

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

#: Пакет для pip — попадает в текст ошибки.
PIP_HINT = "pip install vosk"


class VoskEngine(BaseAsrEngine):
    """Обёртка над ``vosk.KaldiRecognizer`` в терминах общего контракта."""

    name = "vosk"
    title = "Vosk"

    def __init__(self, spec: ModelSpec, sample_rate: int, *, words: bool = True, quiet: bool = True) -> None:
        super().__init__(spec, sample_rate)
        self.words = bool(words)
        self.quiet = bool(quiet)
        self._model = None
        self._vosk = None
        # KaldiRecognizer не потокобезопасен и не переносим между потоками;
        # модель Vosk — переносима, но создание распознавателя дешевле
        # сериализовать, чем ловить падения нативного кода.
        self._create_lock = threading.Lock()

    # ------------------------------------------------------------------
    #  Загрузка
    # ------------------------------------------------------------------
    def _load(self) -> None:
        if not model_ready(self.spec):
            raise ModelNotFound(
                f"Модель Vosk «{self.spec.name}» не найдена: {self.spec.path}. "
                f"Скачайте {self.spec.url} и распакуйте в {self.spec.path.parent}."
            )
        try:
            import vosk
        except ImportError as exc:  # noqa: BLE001
            raise EngineUnavailable(f"Библиотека vosk не установлена: {PIP_HINT}") from exc

        log(f"Загружаю Vosk «{self.spec.name}»...", "info")
        started = time.perf_counter()
        if self.quiet:
            # Kaldi пишет в stderr служебные простыни — в консоли они лишние.
            vosk.SetLogLevel(-1)
        try:
            self._vosk = vosk
            self._model = vosk.Model(str(self.spec.path))
        except Exception as exc:  # noqa: BLE001
            raise EngineUnavailable(f"Не удалось загрузить модель Vosk: {exc}") from exc
        log(f"Vosk готов за {time.perf_counter() - started:.2f} с.", "info")

    # ------------------------------------------------------------------
    #  Сессии
    # ------------------------------------------------------------------
    def create_session(self) -> AsrSession:
        """Новый распознаватель на одну фразу (у Vosk это единственный режим)."""
        if self._model is None:
            self.load()
        with self._create_lock:
            try:
                recognizer = self._vosk.KaldiRecognizer(self._model, self.sample_rate)
            except Exception as exc:  # noqa: BLE001
                raise EngineUnavailable(f"Не удалось создать распознаватель Vosk: {exc}") from exc
        if self.words:
            recognizer.SetWords(True)
        return _VoskSession(recognizer)


class _VoskSession:
    """Одна фраза на ``KaldiRecognizer``: тот же контракт, что у Sherpa."""

    def __init__(self, recognizer) -> None:
        self._recognizer = recognizer
        self._closed = False
        #: Сегменты, которые Vosk уже закрыл сам. Без этого длинная реплика
        #: с паузой теряла начало: AcceptWaveform при закрытии сегмента
        #: очищает буфер, и FinalResult отдаёт только последний кусок.
        self._segments: list[str] = []

    def accept(self, pcm16: bytes) -> str:
        """Подливает звук; возвращает накопленную гипотезу Vosk."""
        if self._closed:
            raise RecognitionError("сессия уже закрыта: создайте новую для следующей фразы")
        if not pcm16:
            return join_segments(self._segments)
        try:
            if self._recognizer.AcceptWaveform(pcm16):
                # True — Vosk закрыл сегмент и сбросил буфер: забираем текст.
                piece = self._parse(self._recognizer.Result())
                if piece:
                    self._segments.append(piece)
                return join_segments(self._segments)
            return join_segments([*self._segments, self._parse(self._recognizer.PartialResult())])
        except Exception as exc:  # noqa: BLE001
            raise RecognitionError(f"Сбой распознавания Vosk: {exc}") from exc

    def finalize(self) -> str:
        """Закрывает фразу и отдаёт окончательный текст."""
        if self._closed:
            return join_segments(self._segments)
        try:
            piece = self._parse(self._recognizer.FinalResult())
            if piece:
                self._segments.append(piece)
            return join_segments(self._segments)
        except Exception as exc:  # noqa: BLE001
            raise RecognitionError(f"Сбой распознавания Vosk при завершении фразы: {exc}") from exc
        finally:
            self._closed = True

    def reset(self) -> None:
        """Vosk не умеет чистить состояние — начинаем с нового распознавателя."""
        self._closed = True

    @staticmethod
    def _parse(raw: str) -> str:
        """Разбирает JSON Vosk, не падая на неожиданном ответе."""
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return ""
        if not isinstance(data, dict):
            return ""
        return collapse_spaces(str(data.get("text") or data.get("partial") or ""))
