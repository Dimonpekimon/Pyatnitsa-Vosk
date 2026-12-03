# -*- coding: utf-8 -*-
"""Фабрика движков: имя из конфига → готовый объект распознавания.

Паттерн «Фабрика» здесь оправдан: тип движка задаётся строкой в настройках
(``"ASR_ENGINE": "sherpa"``), и вызывающий код не должен знать ни имён
классов, ни их конструкторов. Реестр движков — словарь, поэтому новый движок
добавляется одной функцией :func:`register_engine`, без правок в ``speech.py``.

Резервный движок (``ASR_FALLBACK``) — не «на всякий случай», а конкретный
сценарий: пользователь обновился, sherpa-onnx не встал (нет колеса под его
Python), а модель Vosk у него уже лежит. Молча остаться без слуха хуже, чем
откатиться на прежний движок и сказать об этом в лог.
"""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import config
from asr.contracts import BaseAsrEngine, EngineUnavailable, ModelSpec
from asr.sherpa_engine import SherpaOptions, SherpaZipformerEngine
from asr.vosk_engine import VoskEngine
from utils import log


@dataclass(frozen=True, slots=True)
class EngineEntry:
    """Запись реестра: чем проверить доступность и как создать движок."""

    name: str
    title: str
    #: Имя импортируемого пакета — единственная дешёвая проверка доступности.
    module: str
    builder: Callable[[], BaseAsrEngine]


def _has_module(name: str) -> bool:
    """Установлен ли пакет (без импорта — импорт модели стоит секунды)."""
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _path(value, fallback: Path) -> Path:
    """Приводит путь из настроек к абсолютному (относительный — от папки проекта)."""
    if not value:
        return fallback
    path = Path(value)
    return path if path.is_absolute() else config.BASE_DIR / path


# =====================================================================
#  Описания моделей
# =====================================================================
def sherpa_spec() -> ModelSpec:
    """Модель Sherpa-ONNX Zipformer Streaming из настроек."""
    name = getattr(config, "SHERPA_MODEL_NAME", "sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16")
    path = _path(getattr(config, "SHERPA_MODEL_PATH", None), config.MODELS_DIR / name)
    files = (
        getattr(config, "SHERPA_ENCODER", "encoder.int8.onnx"),
        getattr(config, "SHERPA_DECODER", "decoder.onnx"),
        getattr(config, "SHERPA_JOINER", "joiner.int8.onnx"),
        getattr(config, "SHERPA_TOKENS", "tokens.txt"),
    )
    return ModelSpec(
        name=path.name,
        url=str(getattr(config, "SHERPA_MODEL_URL", "")),
        path=path,
        required_files=files,
        auto_download=bool(getattr(config, "SHERPA_AUTO_DOWNLOAD", True)),
    )


def vosk_spec() -> ModelSpec:
    """Модель Vosk из настроек (оставлена для резерва и сравнения)."""
    name = getattr(config, "VOSK_MODEL_NAME", "vosk-model-small-ru-0.22")
    path = _path(getattr(config, "VOSK_MODEL_PATH", None), config.MODELS_DIR / name)
    return ModelSpec(
        name=path.name,
        url=str(getattr(config, "VOSK_MODEL_URL", "")),
        path=path,
        required_files=("conf/model.conf",),
        auto_download=bool(getattr(config, "VOSK_AUTO_DOWNLOAD", True)),
    )


# =====================================================================
#  Реестр
# =====================================================================
def _build_sherpa() -> BaseAsrEngine:
    """Собирает движок Sherpa-ONNX из конфига."""
    options = SherpaOptions(
        num_threads=int(getattr(config, "SHERPA_NUM_THREADS", 2)),
        decoding_method=str(getattr(config, "SHERPA_DECODING_METHOD", "greedy_search")),
        max_active_paths=int(getattr(config, "SHERPA_MAX_ACTIVE_PATHS", 4)),
        provider=str(getattr(config, "SHERPA_PROVIDER", "cpu")),
        feature_dim=int(getattr(config, "SHERPA_FEATURE_DIM", 80)),
        endpoint_detection=bool(getattr(config, "SHERPA_ENDPOINT_DETECTION", True)),
        rule1_min_trailing_silence=float(getattr(config, "SHERPA_RULE1_SILENCE", 2.4)),
        rule2_min_trailing_silence=float(getattr(config, "SHERPA_RULE2_SILENCE", 1.2)),
        rule3_min_utterance_length=float(getattr(config, "SHERPA_RULE3_UTTERANCE", 20.0)),
        tail_padding_sec=float(getattr(config, "SHERPA_TAIL_PADDING", 0.4)),
        encoder_file=str(getattr(config, "SHERPA_ENCODER", "encoder.int8.onnx")),
        decoder_file=str(getattr(config, "SHERPA_DECODER", "decoder.onnx")),
        joiner_file=str(getattr(config, "SHERPA_JOINER", "joiner.int8.onnx")),
        tokens_file=str(getattr(config, "SHERPA_TOKENS", "tokens.txt")),
    )
    return SherpaZipformerEngine(sherpa_spec(), int(getattr(config, "ASR_SAMPLE_RATE", config.SAMPLE_RATE)),
                                 options)


def _build_vosk() -> BaseAsrEngine:
    """Собирает движок Vosk из конфига."""
    return VoskEngine(
        vosk_spec(),
        int(getattr(config, "VOSK_SAMPLE_RATE", config.SAMPLE_RATE)),
        words=bool(getattr(config, "VOSK_WORDS", True)),
    )


#: Порядок важен: первый доступный движок становится резервом по умолчанию.
REGISTRY: dict[str, EngineEntry] = {
    "sherpa": EngineEntry("sherpa", "Sherpa-ONNX Zipformer Streaming", "sherpa_onnx", _build_sherpa),
    "vosk": EngineEntry("vosk", "Vosk", "vosk", _build_vosk),
}


def register_engine(name: str, title: str, module: str, builder: Callable[[], BaseAsrEngine]) -> None:
    """Добавляет движок в реестр (точка расширения без правок существующего кода)."""
    REGISTRY[name] = EngineEntry(name, title, module, builder)


def available_engines() -> list[str]:
    """Имена движков, чьи библиотеки установлены."""
    return [name for name, entry in REGISTRY.items() if _has_module(entry.module)]


def describe_engines() -> list[tuple[str, str, bool]]:
    """Список (имя, название, доступен) — для ``--check`` и статуса."""
    return [(entry.name, entry.title, _has_module(entry.module)) for entry in REGISTRY.values()]


def build_engine(name: str | None = None, *, allow_fallback: bool | None = None) -> BaseAsrEngine:
    """Создаёт движок по имени (по умолчанию — из ``config.ASR_ENGINE``).

    Модель здесь **не** загружается: конструктор дешёвый, загрузка — по
    первому обращению. Это позволяет поднять ассистента, даже если модель
    ещё качается.
    """
    requested = (name or getattr(config, "ASR_ENGINE", "sherpa") or "sherpa").strip().lower()
    fallback = getattr(config, "ASR_FALLBACK", True) if allow_fallback is None else allow_fallback

    entry = REGISTRY.get(requested)
    if entry is None:
        raise EngineUnavailable(
            f"Неизвестный движок распознавания «{requested}». Доступны: {', '.join(REGISTRY)}."
        )
    if _has_module(entry.module):
        return entry.builder()

    if not fallback:
        raise EngineUnavailable(f"Движок «{entry.title}» недоступен: библиотека {entry.module} не установлена.")

    for candidate in REGISTRY.values():
        if candidate.name == entry.name or not _has_module(candidate.module):
            continue
        log(f"Движок «{entry.title}» недоступен (нет {entry.module}) — беру «{candidate.title}».", "warn")
        return candidate.builder()
    raise EngineUnavailable(
        f"Ни один движок распознавания не доступен: нужен {entry.module} или альтернатива."
    )
