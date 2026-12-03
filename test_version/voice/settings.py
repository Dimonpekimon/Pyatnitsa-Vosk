# -*- coding: utf-8 -*-
"""Настройки тестовой версии: типизированный снимок ``settings.json``.

Все числа конвейера живут здесь и только здесь — ни в одном модуле нет
«магической» длительности или порога. Значения по умолчанию подобраны под
русскую речь на настольном микрофоне и проверены замерами (см. README).

Загрузка нарочно строгая: неизвестный ключ — предупреждение в лог (опечатка
в JSON иначе молча игнорируется), неверный тип — понятная ошибка с именем
поля, а не падение где-то в глубине конвейера.
"""

from __future__ import annotations

import json
from dataclasses import MISSING, asdict, dataclass, field, fields
from pathlib import Path

from _bootstrap import BASE_DIR

# =====================================================================
#  КОНСТАНТЫ ПУТЕЙ
# =====================================================================
#: Папка данных тестовой версии: модели, предзаписанные фразы, логи.
DATA_DIR = BASE_DIR / "data"
#: Куда скачиваются модели конвейера (VAD, TTS).
MODELS_DIR = DATA_DIR / "models"
#: Готовые аудиофайлы стандартных ответов.
PHRASES_DIR = DATA_DIR / "phrases"
#: Сгенерированный файл ключевых слов для KWS.
KEYWORDS_FILE = DATA_DIR / "keywords.txt"
#: Файл настроек по умолчанию.
SETTINGS_FILE = BASE_DIR / "settings.json"
#: Модель распознавания — своя копия в данных тестовой версии, а не из ``app``:
#: сборка самостоятельная, чужих папок в путях быть не должно.
ASR_MODEL_DIR = MODELS_DIR / "sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16"

#: Допустимые частоты микрофона: 16 кГц — родная для всех моделей, остальные
#: нужны как резерв, если устройство не умеет 16 кГц.
SUPPORTED_RATES = (16000, 48000, 44100)
#: Размер кадра Silero VAD при 16 кГц: 512 отсчётов = 32 мс (требование модели).
VAD_FRAME_SAMPLES = 512


# =====================================================================
#  БЛОКИ НАСТРОЕК
# =====================================================================
@dataclass(frozen=True, slots=True)
class AudioSettings:
    """Захват звука."""

    sample_rate: int = 16000
    #: Размер кадра, который ждут VAD и KWS (32 мс при 16 кГц).
    frame_samples: int = VAD_FRAME_SAMPLES
    channels: int = 1
    #: Сколько секунд звука держим ДО оклика: «Пятница, который час» на одном
    #: дыхании не должно терять команду.
    preroll_sec: float = 1.2
    #: Предпочитаемая частота устройства; при отказе берём из SUPPORTED_RATES.
    preferred_rates: tuple[int, ...] = SUPPORTED_RATES
    #: Сколько кадров может накопиться в очереди, прежде чем считаем, что
    #: обработка не успевает, и чистим очередь (иначе — рост памяти).
    max_queued_frames: int = 200
    #: Кадр старше этого возраста выбрасывается: пока ядро думало или
    #: говорило, микрофон записал комнату, и отвечать на это не нужно.
    max_frame_age_sec: float = 0.75


@dataclass(frozen=True, slots=True)
class VadSettings:
    """Silero VAD."""

    enabled: bool = True
    model_file: str = "silero_vad.onnx"
    threshold: float = 0.5
    #: Тишина, закрывающая фразу, секунды.
    min_silence_sec: float = 0.45
    #: Слишком короткие всхлипы не считаем речью.
    min_speech_sec: float = 0.2
    #: Окно буфера детектора, секунды (должно быть больше max_utterance_sec).
    buffer_sec: float = 40.0
    #: Сколько секунд ждём речь после оклика, прежде чем попрощаться.
    start_timeout_sec: float = 5.0


@dataclass(frozen=True, slots=True)
class KwsSettings:
    """Keyword Spotting — слово-активатор по звуку."""

    enabled: bool = True
    #: Модель-трансдьюсер. Русская streaming-модель ядра подходит: у неё есть
    #: кириллические BPE-токены, а KWS в sherpa-onnx — это constrained decoding
    #: по тем же encoder/decoder/joiner.
    model_dir: str = str(ASR_MODEL_DIR)
    encoder: str = "encoder.int8.onnx"
    decoder: str = "decoder.onnx"
    joiner: str = "joiner.int8.onnx"
    tokens: str = "tokens.txt"
    #: Ищем обращение и в именительном, и в звательном виде: «пятница», «джарвис».
    keywords: tuple[str, ...] = ("пятница", "джарвис")
    #: Вес ключевого слова: больше — охотнее срабатывает на похожее.
    score: float = 2.0
    #: Порог срабатывания (0..1). Ниже — больше ложных окликов.
    threshold: float = 0.25
    #: Сколько потоков отдать декодеру. Один: второй на такой маленькой модели
    #: не ускоряет, а крутится вхолостую — замер дал 3,9 % против 19 % CPU.
    num_threads: int = 1
    #: Пауза после срабатывания, чтобы одно «пятница» не дало два события.
    debounce_sec: float = 0.8
    #: Включать декодер только когда VAD слышит речь. В тишине это разница
    #: между 1,6 % и 5,5 % ядра — ровно то, ради чего в требованиях стоит 1–2 %.
    gated: bool = True
    #: Сколько секунд декодер остаётся включённым после всплеска речи.
    gate_sec: float = 3.0
    #: Сколько звука «догонять» при включении: VAD замечает речь не мгновенно,
    #: и без этого начало слова «пятница» осталось бы позади.
    replay_sec: float = 0.6


@dataclass(frozen=True, slots=True)
class SttSettings:
    """Распознавание речи (движок ядра 3.7)."""

    #: Имя движка из реестра ``asr``: sherpa | vosk.
    engine: str = "sherpa"
    #: Сколько секунд максимум распознаём одну реплику.
    max_utterance_sec: float = 15.0
    #: Хвост тишины после речи: без него трансдьюсер теряет последний слог.
    tail_padding_sec: float = 0.4


@dataclass(frozen=True, slots=True)
class NluSettings:
    """Понимание команд без нейросети (RapidFuzz)."""

    enabled: bool = True
    #: Порог уверенности 0..100: ниже — фраза уходит в нейросеть.
    threshold: float = 82.0
    #: Совсем короткие реплики («ну», «да») не команда.
    min_chars: int = 3
    #: Фраза такой длины уже считается свободным вопросом, даже если не
    #: совпала с реестром: её отдаём нейросети, а не выбрасываем как шум.
    free_form_min_chars: int = 12
    #: Начала фраз, которые считаем вопросом даже без совпадения с реестром.
    question_prefixes: tuple[str, ...] = (
        "что", "кто", "где", "когда", "почему", "зачем", "как", "сколько",
        "какой", "какая", "какое", "какие", "можно", "расскажи", "объясни",
        "напиши", "сочини", "придумай", "переведи", "посчитай", "найди",
    )


@dataclass(frozen=True, slots=True)
class TtsSettings:
    """Голос ассистента: банк предзаписанных фраз + синтез на промахе."""

    enabled: bool = True
    #: Голос Piper: irina | dmitri | ruslan | denis.
    voice: str = "irina"
    #: Движок синтеза для фраз вне банка: silero (голос пака) | piper.
    engine: str = "silero"
    #: Голос Silero: baya | kseniya | xenia.
    speaker: str = "xenia"
    #: Сколько фраз держим в памяти (готовые WAV грузятся целиком).
    cache_size: int = 64
    #: Стандартные ответы, которые обязаны звучать мгновенно.
    phrases: tuple[str, ...] = (
        "Слушаю, сэр.",
        "Выполняю.",
        "Готово.",
        "Не расслышала, сэр.",
        "Уже выключаюсь.",
        "Добрый день, сэр.",
        "Добрый вечер, сэр.",
        "Доброе утро, сэр.",
        "Да, сэр.",
        "Нет, сэр.",
        "Сию минуту.",
        "Поняла, сэр.",
    )
    #: Отклик на обращение. Пустая строка — не откликаться голосом.
    wake_ack: str = "Слушаю, сэр."
    #: Если фразы нет в банке — отдать её штатному движку ядра (Piper/edge).
    delegate_unknown: bool = True


@dataclass(frozen=True, slots=True)
class PipelineSettings:
    """Поведение конечного автомата."""

    #: Окно продолжения разговора без повторного оклика, секунды (0 — выкл).
    #: Шесть секунд — требование заказчика: после ответа ассистент ещё слушает
    #: и выполняет услышанное, не заставляя повторять «Пятница».
    follow_up_sec: float = 6.0
    #: Сколько продолжений подряд разрешаем в одном диалоге.
    follow_up_turns: int = 4
    #: Фразы, которыми разговор заканчивают.
    end_phrases: tuple[str, ...] = ("хватит", "стоп", "пока", "отбой", "спасибо, всё")
    #: Пауза после озвучки перед возвратом к прослушиванию: микрофон не должен
    #: услышать собственный голос.
    mic_guard_sec: float = 0.35
    #: Сколько ждать речь после оклика, прежде чем ответить «Слушаю»: если
    #: человек сказал только «Пятница», отклик уместен, если сразу продолжил —
    #: он бы его перебил.
    ack_delay_sec: float = 0.8
    #: Сколько реплик помнить в статистике замеров.
    history_size: int = 50
    #: Как часто отдавать в окно уровень звука (столбики визуализатора), Гц.
    #: 20 Гц — вдвое больше кадров анимации: между кадрами значение не «прыгает».
    level_hz: float = 20.0
    #: Во сколько раз усилить RMS кадра, чтобы тихая речь давала заметные
    #: столбики: RMS живой речи 0,02…0,15, а шкала визуализатора 0…1.
    level_gain: float = 6.0


@dataclass(frozen=True, slots=True)
class UiSettings:
    """Настольное окно и мост событий (интерфейс, перенесённый от «матери»).

    Отдельный блок, потому что это единственные настройки, которые нужны
    интерфейсу, а не голосовому тракту: порт моста и размеры окна.
    """

    #: Адрес моста. Только петля: окно локальное, наружу порт не смотрит.
    host: str = "127.0.0.1"
    #: Порт моста. 8766 — рядом с портом ядра 3.7 (8765), чтобы не столкнуться.
    port: int = 8766
    #: Сколько событий помнить для окна, подключившегося позже (перезапуск,
    #: переподключение SSE): история реплик восстанавливается без потерь.
    event_history: int = 200
    #: Открывать окно при запуске. `false` — только мост (для отладки и тестов).
    open_window: bool = True


@dataclass(frozen=True, slots=True)
class VoiceSettings:
    """Полный снимок настроек тестовой версии."""

    audio: AudioSettings = field(default_factory=AudioSettings)
    vad: VadSettings = field(default_factory=VadSettings)
    kws: KwsSettings = field(default_factory=KwsSettings)
    stt: SttSettings = field(default_factory=SttSettings)
    nlu: NluSettings = field(default_factory=NluSettings)
    tts: TtsSettings = field(default_factory=TtsSettings)
    pipeline: PipelineSettings = field(default_factory=PipelineSettings)
    ui: UiSettings = field(default_factory=UiSettings)

    def as_dict(self) -> dict:
        """Снимок для диагностики и лога запуска."""
        return asdict(self)


# =====================================================================
#  ЗАГРУЗКА
# =====================================================================
#: Блоки настроек: имя в JSON → класс. Порядок задаёт порядок разбора.
_BLOCKS: dict[str, type] = {
    "audio": AudioSettings,
    "vad": VadSettings,
    "kws": KwsSettings,
    "stt": SttSettings,
    "nlu": NluSettings,
    "tts": TtsSettings,
    "pipeline": PipelineSettings,
    "ui": UiSettings,
}

#: Поля, которые в JSON приходят списками, а в dataclass — кортежами.
_TUPLE_FIELDS = {"preferred_rates", "keywords", "phrases", "question_prefixes",
                 "end_phrases"}


def _coerce(name: str, value, default):
    """Приводит значение из JSON к типу поля, не глотая ошибки.

    ``bool`` проверяется раньше ``int``: в Python ``True`` — это ``int``,
    и без явной ветки флаг ``enabled: true`` стал бы числом 1.
    """
    if isinstance(default, bool):
        if not isinstance(value, bool):
            raise ValueError(f"{name}: ожидалось true/false, получено {value!r}")
        return value
    if isinstance(default, (int, float)):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{name}: ожидалось число, получено {value!r}")
        return type(default)(value)
    if isinstance(default, tuple):
        if not isinstance(value, (list, tuple)):
            raise ValueError(f"{name}: ожидался список, получено {value!r}")
        return tuple(value)
    if isinstance(default, str):
        if not isinstance(value, str):
            raise ValueError(f"{name}: ожидалась строка, получено {value!r}")
        return value
    return value


def _build_block(block_name: str, cls: type, payload: dict):
    """Собирает один блок настроек, проверяя имена и типы полей."""
    known = {item.name: item for item in fields(cls)}
    unknown = set(payload) - set(known)
    if unknown:
        from utils import log
        log(f"settings.json: неизвестные ключи в «{block_name}»: "
            f"{', '.join(sorted(unknown))} — пропущены.", "warn")
    values = {}
    for name, spec in known.items():
        if name not in payload:
            continue
        # MISSING бывает только у полей без значения по умолчанию; у нас
        # такие есть, поэтому тип определяем по аннотации, а не по значению.
        if spec.default is not MISSING:
            default = spec.default
        elif spec.default_factory is not MISSING:  # type: ignore[misc]
            default = spec.default_factory()  # type: ignore[misc]
        else:
            default = None
        values[name] = _coerce(f"{block_name}.{name}", payload[name], default)
    return cls(**values)


def load(path: Path | None = None) -> VoiceSettings:
    """Читает ``settings.json`` и возвращает проверенный снимок настроек.

    Файла нет — работаем на значениях по умолчанию (тестовая версия должна
    запускаться сразу после распаковки). Файл битый — ошибка с указанием
    места, а не тихое «взял defaults»: иначе настройки «не применяются»
    без единого сообщения.
    """
    target = Path(path) if path else SETTINGS_FILE
    if not target.exists():
        return VoiceSettings()

    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{target.name}: некорректный JSON — {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"{target.name}: ожидался объект верхнего уровня")

    unknown = set(raw) - set(_BLOCKS)
    if unknown:
        from utils import log
        log(f"settings.json: неизвестные блоки: {', '.join(sorted(unknown))} — пропущены.", "warn")

    blocks = {}
    for block_name, cls in _BLOCKS.items():
        payload = raw.get(block_name, {})
        if not isinstance(payload, dict):
            raise ValueError(f"{target.name}: блок «{block_name}» должен быть объектом")
        blocks[block_name] = _build_block(block_name, cls, payload)

    return VoiceSettings(**blocks)


def ensure_dirs() -> None:
    """Создаёт папки данных, если их нет (идемпотентно)."""
    for directory in (DATA_DIR, MODELS_DIR, PHRASES_DIR):
        directory.mkdir(parents=True, exist_ok=True)
