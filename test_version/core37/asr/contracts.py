# -*- coding: utf-8 -*-
"""Контракты подсистемы распознавания речи.

Зачем отдельный слой: движок распознавания — единственная часть ассистента,
которую хочется менять чаще всего (Vosk → Sherpa-ONNX → что-нибудь следующее).
Поэтому весь остальной код — :class:`speech.Listener`, ядро, тесты — работает
не с библиотекой, а с этими интерфейсами. Новый движок добавляется одним
модулем и одной строкой регистрации в :mod:`asr.factory`; ни ``speech.py``,
ни ``pyatnitsa_core.py`` при этом не меняются (принцип открытости/закрытости).

Термины:

* **движок** (:class:`BaseAsrEngine`) — тяжёлый объект с моделью внутри,
  создаётся один раз на процесс;
* **сессия** (:class:`AsrSession`) — состояние одной фразы: поток
  распознавания, в который по кускам подливается звук.

Разделение важно: модель на 25 МБ нельзя пересоздавать на каждую реплику,
а поток распознавания обязан быть свежим для каждой фразы.
"""

from __future__ import annotations

import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

#: Служебные имена файлов модели по умолчанию живут в конфиге, а не здесь:
#: это данные конкретной модели, а не часть контракта.


# =====================================================================
#  ОШИБКИ
# =====================================================================
class AsrError(RuntimeError):
    """Общая проблема распознавания: сообщение показывается пользователю."""


class EngineUnavailable(AsrError):
    """Движок не может работать: нет библиотеки, нет модели, нет микрофона."""


class ModelNotFound(AsrError):
    """Файлов модели нет на диске, а скачивать запрещено."""


class RecognitionError(AsrError):
    """Движок упал уже во время распознавания (битый звук, сбой библиотеки)."""


# =====================================================================
#  ДАННЫЕ
# =====================================================================
@dataclass(frozen=True, slots=True)
class ModelSpec:
    """Описание модели: где лежит, откуда брать, чем проверять готовность.

    ``required_files`` — единственный надёжный признак «модель распакована»:
    у Vosk это ``conf/model.conf``, у Sherpa-ONNX — четыре файла онnx и словарь.
    Проверять один каталог недостаточно: недокачанный архив распаковывается
    в пустую папку, и приложение потом падает на загрузке модели.
    """

    name: str
    url: str
    path: Path
    required_files: tuple[str, ...]
    auto_download: bool = True
    #: Пустая строка — вывести формат из URL (``.zip`` / ``.tar.bz2``).
    archive_kind: str = ""
    #: Таймаут одного сетевого чтения, секунды.
    download_timeout: int = 60

    def file(self, name: str) -> Path:
        """Путь к файлу модели по имени."""
        return self.path / name

    @property
    def kind(self) -> str:
        """Формат архива: ``zip`` или ``tar.bz2``."""
        if self.archive_kind:
            return self.archive_kind
        lowered = self.url.lower()
        if lowered.endswith(".tar.bz2"):
            return "tar.bz2"
        if lowered.endswith(".tar.gz") or lowered.endswith(".tgz"):
            return "tar.gz"
        return "zip"

    @property
    def archive_name(self) -> str:
        """Имя файла архива: по нему же называется распакованная папка."""
        suffix = ".tar.bz2" if self.kind == "tar.bz2" else (".tar.gz" if self.kind == "tar.gz" else ".zip")
        return f"{self.name}{suffix}"


@dataclass(frozen=True, slots=True)
class Transcript:
    """Результат распознавания одной фразы.

    ``segments`` — куски, закрытые детектором конца фразы (движок может
    отдать их несколько, если человек говорил с паузами). ``text`` — то,
    что нужно ассистенту: сегменты, склеенные через пробел.
    """

    text: str
    segments: tuple[str, ...] = ()
    #: Гипотеза промежуточная (ещё не финал) — используется для логов и UI.
    partial: bool = False

    def __bool__(self) -> bool:
        return bool(self.text.strip())


# =====================================================================
#  ИНТЕРФЕЙСЫ
# =====================================================================
@runtime_checkable
class AsrSession(Protocol):
    """Одна фраза: звук подаётся кусками, текст забирается в конце.

    Все методы принимают/возвращают только ``bytes`` с сырым PCM16 LE моно
    на частоте движка: так сессию можно гонять из тестов без numpy и без
    микрофона.
    """

    def accept(self, pcm16: bytes) -> str:
        """Подливает кусок звука и возвращает текущую гипотезу (может быть пустой)."""

    def finalize(self) -> str:
        """Закрывает фразу и возвращает финальный текст."""

    def reset(self) -> None:
        """Сбрасывает состояние, чтобы начать новую фразу."""


class BaseAsrEngine(ABC):
    """База для движков: ленивая загрузка, потокобезопасность, один проход.

    Наследник реализует только ``_load`` и ``create_session``; всё остальное —
    здесь, чтобы движки не расходились в поведении (DRY).
    """

    #: Имя для конфига (``ASR_ENGINE``) и логов.
    name: str = "base"
    #: Человеческое название для статуса и диагностики.
    title: str = "Распознавание речи"

    def __init__(self, spec: ModelSpec, sample_rate: int) -> None:
        self.spec = spec
        self.sample_rate = int(sample_rate)
        # Замок на загрузку: два потока (микрофон и прогрев ядра) могут
        # прийти одновременно. Двойная проверка внутри замка превращает
        # гонку в один лишний if, а не в две модели в памяти.
        self._load_lock = threading.Lock()
        self._loaded = False
        self._load_seconds = 0.0

    # ------------------------------------------------------------------
    #  Состояние
    # ------------------------------------------------------------------
    @property
    def ready(self) -> bool:
        """Модель уже загружена в память."""
        return self._loaded

    @property
    def model_name(self) -> str:
        """Имя папки модели — для логов и диагностики."""
        return self.spec.name

    @property
    def load_seconds(self) -> float:
        """Сколько заняла последняя загрузка модели (0 — ещё не грузили)."""
        return self._load_seconds

    def label(self) -> str:
        """Подпись для статуса: «Sherpa-ONNX Zipformer Streaming «модель»»."""
        return f"{self.title} «{self.model_name}»"

    # ------------------------------------------------------------------
    #  Загрузка
    # ------------------------------------------------------------------
    def load(self) -> None:
        """Грузит модель ровно один раз. Идемпотентно и потокобезопасно."""
        if self._loaded:
            return
        with self._load_lock:
            if self._loaded:
                return
            started = time.perf_counter()
            self._load()
            self._load_seconds = time.perf_counter() - started
            self._loaded = True

    @abstractmethod
    def _load(self) -> None:
        """Создаёт тяжёлые объекты движка. Вызывается под замком, один раз."""

    @abstractmethod
    def create_session(self) -> AsrSession:
        """Новая сессия распознавания одной фразы."""

    # ------------------------------------------------------------------
    #  Готовые сценарии (шаблонный метод)
    # ------------------------------------------------------------------
    def transcribe(self, pcm16: bytes) -> str:
        """Распознаёт готовый кусок звука целиком — без потока.

        Нужен для API, тестов и повторного разбора сохранённого WAV.
        Внутри — та же сессия, что и в потоке, поэтому поведение совпадает.
        """
        if not pcm16:
            return ""
        session = self.create_session()
        session.accept(pcm16)
        return session.finalize()

    def warmup(self) -> float:
        """Прогрев: короткая тишина через полный тракт распознавания.

        Первая сессия Sherpa-ONNX выделяет буферы и заметно медленнее
        последующих; прогрев снимает эту задержку с первой команды
        пользователя. Возвращает время прогрева в секундах.
        """
        self.load()
        # 0.3 с тишины: достаточно, чтобы прошли все аллокации, и дешевле,
        # чем любая настоящая фраза.
        silence = b"\x00\x00" * int(self.sample_rate * 0.3)
        started = time.perf_counter()
        self.transcribe(silence)
        return time.perf_counter() - started
