# -*- coding: utf-8 -*-
"""Тестовая версия голосового конвейера Пятницы.

Пакет собирает пять независимых этапов в один конвейер:

    VAD  →  KWS  →  STT  →  NLU  →  TTS
    Silero   zipformer  zipformer  RapidFuzz  банк WAV + Piper

Каждый этап реализует протокол из :mod:`voice.contracts` и не знает о
соседях. Сборка — одна функция :func:`build`, чтобы тесты и приложение
получали одинаковый набор компонентов (и могли подменить любой из них).

Ядро Пятницы 3.7 (команды, нейросеть, действия) подключается снаружи как
``core`` и **не изменяется**: конвейер только спрашивает у него ответ.
"""

from __future__ import annotations

import threading

from _bootstrap import APP_PATH  # noqa: F401  — sys.path до ядра
from voice.contracts import (
    AudioUnavailable,
    EngineUnavailable,
    IntentMatch,
    ModelMissing,
    RecognitionFailed,
    SpeechSegment,
    StageTimings,
    SynthesisFailed,
    Transcript,
    Turn,
    VoiceError,
    WakeEvent,
)
from voice.kws import KeywordSpotter, NullWakeSpotter, TokenEncoder
from voice.models import describe as describe_models
from voice.nlu import CommandMatcher
from voice.pipeline import State, VoicePipeline
from voice.settings import VoiceSettings, ensure_dirs, load
from voice.stt import StreamingRecognizer
from voice.tts import PiperSynthesizer, VoiceBank
from voice.vad import EnergyVadSegmenter, SileroVadSegmenter, build_vad

__all__ = [
    "AudioUnavailable",
    "CommandMatcher",
    "EnergyVadSegmenter",
    "EngineUnavailable",
    "IntentMatch",
    "KeywordSpotter",
    "ModelMissing",
    "NullWakeSpotter",
    "PiperSynthesizer",
    "RecognitionFailed",
    "SileroVadSegmenter",
    "SpeechSegment",
    "StageTimings",
    "State",
    "StreamingRecognizer",
    "SynthesisFailed",
    "TokenEncoder",
    "Transcript",
    "Turn",
    "VoiceBank",
    "VoiceError",
    "VoicePipeline",
    "VoiceSettings",
    "WakeEvent",
    "build",
    "describe_models",
    "load",
]


def build(settings: VoiceSettings | None = None, *, core,
          allow_download: bool = True, force_fallback_vad: bool = False,
          prerender: bool = True, on_event=None) -> VoicePipeline:
    """Собирает конвейер из боевых компонентов.

    ``core`` — экземпляр ``pyatnitsa_core.Pyatnitsa``. Его ``speaker``
    используется как резерв для длинных ответов: штатный движок ядра умеет
    потоковую озвучку, кэш и тембр, и дублировать это в тестовой версии
    незачем.

    Ошибки этапов не валят сборку целиком: без VAD работает энергетический
    детектор, без KWS — оклик через STT. Ассистент обязан запуститься.
    """
    config = settings or load()
    ensure_dirs()

    vad = build_vad(config.vad, allow_download=allow_download,
                    force_fallback=force_fallback_vad)

    kws = _build_kws(config, allow_download=allow_download)

    stt = StreamingRecognizer(config.stt)
    nlu = CommandMatcher(config.nlu)
    tts = VoiceBank(config.tts, fallback=getattr(core, "speaker", None))

    if prerender:
        # Предзапись стандартных фраз — в фоне: 12 фраз по ~0,6 с не должны
        # задерживать старт, но и терять их нельзя (иначе первый «Готово»
        # прозвучит через секунду вместо мгновения).
        threading.Thread(target=_prerender, args=(tts,), name="voice-prerender",
                         daemon=True).start()
        # Модель распознавания грузится лениво (≈2 с на этой машине). Если
        # ждать первой фразы, человек успевает решить, что его не услышали, и
        # повторяет команду — со стороны это выглядит как «надо говорить
        # дважды». Греем её сразу, параллельно с предзаписью.
        threading.Thread(target=_warmup, args=(stt,), name="voice-warmup",
                         daemon=True).start()

    return VoicePipeline(config, vad=vad, kws=kws, stt=stt, nlu=nlu, tts=tts,
                         core=core, on_event=on_event)


def _build_kws(config: VoiceSettings, *, allow_download: bool):
    """Собирает KWS, откатываясь на заглушку при любой причине отказа.

    Модель KWS — это модель распознавания ядра, поэтому «нет интернета» и
    «нет модели» здесь равнозначны: конвейер продолжит работать, но оклик
    будет искаться в тексте.
    """
    if not config.kws.enabled:
        return NullWakeSpotter("отключён в настройках")
    try:
        from voice.settings import KEYWORDS_FILE

        return KeywordSpotter(config.kws, keywords_file=KEYWORDS_FILE)
    except (ModelMissing, EngineUnavailable, OSError) as exc:
        return NullWakeSpotter(str(exc))


def _prerender(tts: VoiceBank) -> None:
    """Фоновая предзапись банка фраз; ошибки уже логируются внутри."""
    try:
        tts.preload()
        tts.prerender()
    except Exception as exc:  # noqa: BLE001 - фон не должен ронять процесс
        from utils import log

        log(f"Предзапись фраз не удалась: {exc}", "warn")


def _warmup(stt: StreamingRecognizer) -> None:
    """Готовит модель распознавания заранее: первая фраза не ждёт загрузки.

    Ошибка прогрева не смертельна: модель загрузится на первой же реплике,
    просто с той самой задержкой, ради устранения которой прогрев и нужен.
    """
    from utils import log

    try:
        stt.warmup()
    except Exception as exc:  # noqa: BLE001 - фон не должен ронять процесс
        log(f"Прогрев распознавания не удался: {exc}", "warn")
