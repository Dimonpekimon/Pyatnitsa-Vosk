# -*- coding: utf-8 -*-
"""Распознавание речи Пятницы: движки, модели, постобработка текста.

Пакет отвечает только за «звук → текст». Микрофон, VAD и логика ассистента
живут выше, в :mod:`speech` и :mod:`pyatnitsa_core`, и обращаются сюда через
один интерфейс:

    from asr import build_engine

    engine = build_engine()            # движок из config.ASR_ENGINE
    session = engine.create_session()  # одна фраза
    session.accept(pcm_chunk)          # звук по кускам
    text = session.finalize()          # готовый текст

Состав пакета:

* :mod:`asr.contracts` — интерфейсы и ошибки (единственное, что видно снаружи);
* :mod:`asr.audio` — приведение звука к PCM16 и обратно;
* :mod:`asr.model_store` — скачивание и распаковка моделей;
* :mod:`asr.text` — фильтрация артефактов и склейка сегментов;
* :mod:`asr.sherpa_engine` — Sherpa-ONNX Zipformer Streaming (основной);
* :mod:`asr.vosk_engine` — Vosk (резерв и база для сравнения);
* :mod:`asr.factory` — реестр движков и сборка по имени из настроек.
"""

from __future__ import annotations

from asr.contracts import (
    AsrError,
    AsrSession,
    BaseAsrEngine,
    EngineUnavailable,
    ModelNotFound,
    ModelSpec,
    RecognitionError,
    Transcript,
)
from asr.factory import (
    REGISTRY,
    available_engines,
    build_engine,
    describe_engines,
    register_engine,
    sherpa_spec,
    vosk_spec,
)
from asr.model_store import ensure_model, model_ready
from asr.text import ARTIFACTS, clean_transcript, join_segments

__all__ = [
    "ARTIFACTS",
    "REGISTRY",
    "AsrError",
    "AsrSession",
    "BaseAsrEngine",
    "EngineUnavailable",
    "ModelNotFound",
    "ModelSpec",
    "RecognitionError",
    "Transcript",
    "available_engines",
    "build_engine",
    "clean_transcript",
    "describe_engines",
    "ensure_model",
    "join_segments",
    "model_ready",
    "register_engine",
    "sherpa_spec",
    "vosk_spec",
]
