# -*- coding: utf-8 -*-
"""Голос ассистента: банк готовых фраз и синтез на промахе.

Идея проста и взята из требований: стандартные ответы («Слушаю», «Готово»,
«Выполняю») звучат десятки раз в день и не должны ждать синтеза. Поэтому при
первом запуске они один раз синтезируются в WAV и дальше лежат в памяти —
проигрывание занимает единицы миллисекунд.

Всё, что в банк не попало (ответ нейросети, погода, произвольный текст),
уходит либо в штатный движок ядра 3.7 (``delegate_unknown``), либо в Piper —
уже без предзаписи. Так «не трогаем ИИ» соблюдается буквально: генерация
ответа остаётся за ядром, а тестовая версия отвечает только за звук.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Callable, Sequence

import numpy as np

from _bootstrap import APP_DIR  # noqa: F401  — sys.path до utils
from utils import log
from voice.audio import AudioSink, read_wav, write_wav
from voice.contracts import SynthesisFailed
from voice.models import TtsModel, ensure_tts_model
from voice.settings import PHRASES_DIR, TtsSettings
from voice.textnorm import verbalize

#: Индекс банка: нормализованная фраза → имя файла. Нужен, чтобы папку
#: ``phrases`` можно было читать глазами, а не только хешами.
INDEX_FILE = PHRASES_DIR / "index.json"
#: Знаки, которые не влияют на смысл фразы при сопоставлении.
_STRIP_CHARS = " \t\r\n.,!?;:—–-…\"'«»()"


def normalize_phrase(text: str) -> str:
    """Приводит фразу к виду, по которому ищется в банке.

    Регистр, ё и пунктуация не должны решать, попадёт фраза в банк или нет:
    ядро может вернуть «Готово.» и «готово» — это одна и та же запись.
    """
    lowered = (text or "").strip().lower().replace("ё", "е")
    return " ".join(lowered.strip(_STRIP_CHARS).split())


def _phrase_file(text: str) -> Path:
    """Имя файла для фразы: короткий хеш, стабильный между запусками."""
    digest = hashlib.sha1(normalize_phrase(text).encode("utf-8")).hexdigest()[:16]
    return PHRASES_DIR / f"{digest}.wav"


class PiperSynthesizer:
    """Синтез через Piper (русские голоса ru_RU-*).

    Модель грузится лениво: 18 МБ onnx и 2 секунды инициализации не должны
    задерживать старт, если человек ещё не сказал ни слова.
    """

    def __init__(self, voice: str = "irina", *, allow_download: bool = True,
                 voice_factory: Callable[[Path], object] | None = None):
        self._voice_name = voice
        self._allow_download = allow_download
        self._voice_factory = voice_factory or _default_voice_factory
        self._voice = None
        self._model: TtsModel | None = None
        self._lock = threading.Lock()
        self._failed: str | None = None

    @property
    def available(self) -> bool:
        """Удалось ли загрузить голос (после первой попытки)."""
        return self._voice is not None

    @property
    def sample_rate(self) -> int:
        """Частота синтеза; до загрузки — значение по умолчанию для Piper."""
        return self._model.sample_rate if self._model else 22050

    def _ensure_voice(self):
        """Загружает голос один раз; ошибка запоминается, а не повторяется."""
        if self._voice is not None:
            return self._voice
        if self._failed is not None:
            raise SynthesisFailed(self._failed)
        with self._lock:
            if self._voice is not None:
                return self._voice
            try:
                self._model = ensure_tts_model(self._voice_name,
                                               allow_download=self._allow_download)
                started = time.perf_counter()
                self._voice = self._voice_factory(self._model.model)
                log(f"Голос Piper «{self._voice_name}» готов за "
                    f"{time.perf_counter() - started:.1f} с.", "info")
            except Exception as exc:  # noqa: BLE001 - причина может быть любой
                self._failed = f"голос «{self._voice_name}» недоступен: {exc}"
                raise SynthesisFailed(self._failed) from exc
        return self._voice

    def synthesize(self, text: str) -> tuple[np.ndarray, int]:
        """Синтезирует фразу в память: (float32 отсчёты, частота)."""
        if not normalize_phrase(text):
            raise SynthesisFailed("пустая фраза")
        voice = self._ensure_voice()
        try:
            chunks = list(voice.synthesize(text))
        except Exception as exc:  # noqa: BLE001
            raise SynthesisFailed(f"Piper не смог произнести фразу: {exc}") from exc
        if not chunks:
            raise SynthesisFailed("Piper вернул пустой звук")
        # AudioChunk отдаёт сырой PCM16: склеиваем и приводим к float32.
        raw = b"".join(bytes(chunk.audio_int16_bytes) for chunk in chunks)
        if not raw:
            raise SynthesisFailed("Piper вернул пустой звук")
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        rate = int(getattr(chunks[0], "sample_rate", 0) or self.sample_rate)
        return samples, rate


def _default_voice_factory(model_path: Path):
    """Загрузчик Piper по умолчанию: отдельная функция ради подмены в тестах."""
    from piper import PiperVoice

    return PiperVoice.load(str(model_path))


class SileroSynthesizer:
    """Синтез через Silero v4_ru — тот же движок, что и в голосовом паке.

    Нужен для фраз, которых нет в банке: без него промах звучал бы другим
    голосом (Piper «Ирина» или движок ядра), и Пятница «переобувалась» бы
    посреди разговора. Модель грузится лениво: torch и 60 МБ весов не должны
    задерживать старт, если все ответы берутся из банка.
    """

    def __init__(self, speaker: str = "xenia", sample_rate: int = 48000,
                 model_factory: Callable[[], object] | None = None):
        self._speaker = speaker
        self._rate = int(sample_rate)
        self._factory = model_factory or _default_silero_factory
        self._model = None
        self._lock = threading.Lock()
        self._failed: str | None = None

    @property
    def available(self) -> bool:
        """Загружена ли модель (до первой попытки — False)."""
        return self._model is not None

    @property
    def sample_rate(self) -> int:
        """Частота синтеза Silero v4_ru."""
        return self._rate

    def _ensure_model(self):
        """Загружает модель один раз; ошибка запоминается, а не повторяется."""
        if self._model is not None:
            return self._model
        if self._failed is not None:
            raise SynthesisFailed(self._failed)
        with self._lock:
            if self._model is None:
                try:
                    started = time.perf_counter()
                    self._model = self._factory()
                    log(f"Голос Silero «{self._speaker}» готов за "
                        f"{time.perf_counter() - started:.1f} с.", "info")
                except Exception as exc:  # noqa: BLE001 - причина может быть любой
                    self._failed = f"Silero недоступен: {exc}"
                    raise SynthesisFailed(self._failed) from exc
        return self._model

    def synthesize(self, text: str) -> tuple[np.ndarray, int]:
        """Синтезирует фразу в память: (float32 отсчёты, частота)."""
        if not normalize_phrase(text):
            raise SynthesisFailed("пустая фраза")
        model = self._ensure_model()
        try:
            # put_accent/put_yo: модель сама ставит ударения и различает ё.
            audio = model.apply_tts(text=text, speaker=self._speaker,
                                    sample_rate=self._rate,
                                    put_accent=True, put_yo=True)
        except Exception as exc:  # noqa: BLE001
            raise SynthesisFailed(f"Silero не смог произнести фразу: {exc}") from exc
        samples = np.asarray(audio.detach().cpu().numpy(), dtype=np.float32)
        if samples.size == 0:
            raise SynthesisFailed("Silero вернул пустой звук")
        return samples, self._rate


def _default_silero_factory():
    """Загрузчик Silero по умолчанию: отдельная функция ради подмены в тестах."""
    import torch

    model, _ = torch.hub.load("snakers4/silero-models", "silero_tts",
                              language="ru", speaker="v4_ru", trust_repo=True)
    return model


class VoiceBank:
    """Реализация :class:`voice.contracts.TtsBackend`.

    Порядок принятия решения — от самого дешёвого к самому дорогому:

    1. фраза есть в памяти → проиграть сразу;
    2. фраза есть в файлах банка → прочитать и запомнить;
    3. ``delegate_unknown`` и есть штатный движок ядра → отдать ему;
    4. иначе — синтез Piper и проигрывание.
    """

    def __init__(self, settings: TtsSettings, *,
                 sink: AudioSink | None = None,
                 synthesizer: PiperSynthesizer | None = None,
                 fallback: object | None = None):
        self._settings = settings
        self._sink = sink
        self._synth = synthesizer
        self._fallback = fallback
        self._cache: "OrderedDict[str, tuple[np.ndarray, int]]" = OrderedDict()
        self._lock = threading.Lock()
        self._index = self._load_index()
        self._preloaded = False

    # ---------------- банк ----------------
    @property
    def sink(self) -> AudioSink:
        """Устройство вывода; создаётся при первом обращении."""
        if self._sink is None:
            self._sink = AudioSink()
        return self._sink

    @property
    def synthesizer(self) -> PiperSynthesizer:
        """Синтезатор; создаётся при первом обращении."""
        if self._synth is None:
            self._synth = self._make_synthesizer()
        return self._synth

    def _make_synthesizer(self):
        """Выбирает движок синтеза по настройке ``engine``.

        ``silero`` — голос пака (xenia и родня), ``piper`` — прежний путь.
        Неизвестное значение не ломает запуск: остаётся Piper.
        """
        engine = str(getattr(self._settings, "engine", "piper") or "piper").lower()
        if engine == "silero":
            speaker = getattr(self._settings, "speaker", "xenia")
            log(f"Синтез промахов: Silero, голос «{speaker}».", "info")
            return SileroSynthesizer(speaker)
        return PiperSynthesizer(self._settings.voice)

    @staticmethod
    def _load_index() -> dict[str, str]:
        """Читает индекс банка; битый индекс не должен ронять запуск."""
        if not INDEX_FILE.exists():
            return {}
        try:
            data = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            log(f"Индекс фраз повреждён ({exc}) — банк будет собран заново.", "warn")
            return {}
        return {key: value for key, value in data.items() if isinstance(value, str)}

    def _save_index(self) -> None:
        """Пишет индекс атомарно: недописанный JSON ломал бы банк при старте."""
        PHRASES_DIR.mkdir(parents=True, exist_ok=True)
        partial = INDEX_FILE.with_suffix(".part")
        partial.write_text(json.dumps(self._index, ensure_ascii=False, indent=2),
                           encoding="utf-8")
        partial.replace(INDEX_FILE)

    def _remember(self, key: str, samples: np.ndarray, rate: int) -> None:
        """Кладёт фразу в память, вытесняя самую старую при переполнении."""
        with self._lock:
            self._cache[key] = (samples, rate)
            self._cache.move_to_end(key)
            while len(self._cache) > max(1, self._settings.cache_size):
                self._cache.popitem(last=False)

    def _from_memory(self, key: str) -> tuple[np.ndarray, int] | None:
        """Достаёт фразу из памяти и обновляет порядок вытеснения."""
        with self._lock:
            item = self._cache.get(key)
            if item is None:
                return None
            self._cache.move_to_end(key)
            return item

    def _from_disk(self, key: str) -> tuple[np.ndarray, int] | None:
        """Читает предзаписанный WAV по индексу банка."""
        name = self._index.get(key)
        if not name:
            return None
        path = PHRASES_DIR / name
        if not path.exists():
            log(f"Фраза «{key}» есть в индексе, но файла {name} нет — перезапишу.", "debug")
            return None
        try:
            return read_wav(path)
        except Exception as exc:  # noqa: BLE001
            log(f"Не читается {path.name}: {exc}", "warn")
            return None

    def prerender(self, phrases: Sequence[str] | None = None) -> int:
        """Готовит WAV для стандартных фраз; возвращает число новых файлов.

        Вызывается один раз на старте (в фоне): 12 фраз × ~0,6 с синтеза —
        это несколько секунд, которые нельзя тратить на пути к первому ответу.
        """
        targets = phrases if phrases is not None else self._settings.phrases
        created = 0
        for phrase in targets:
            key = normalize_phrase(phrase)
            if not key or key in self._index and (PHRASES_DIR / self._index[key]).exists():
                continue
            try:
                samples, rate = self.synthesizer.synthesize(phrase)
            except SynthesisFailed as exc:
                log(f"Не удалось предзаписать «{phrase}»: {exc}", "warn")
                continue
            path = _phrase_file(phrase)
            write_wav(path, samples, rate)
            self._index[key] = path.name
            self._remember(key, samples, rate)
            created += 1
        if created:
            self._save_index()
            log(f"Банк фраз: добавлено {created}, всего {len(self._index)}.", "info")
        self._preloaded = True
        return created

    def preload(self) -> None:
        """Загружает в память уже существующие файлы банка (без синтеза)."""
        if self._preloaded:
            return
        for key, name in self._index.items():
            path = PHRASES_DIR / name
            if not path.exists():
                continue
            try:
                self._remember(key, *read_wav(path))
            except Exception as exc:  # noqa: BLE001
                log(f"Пропускаю {name}: {exc}", "debug")
        self._preloaded = True

    # ---------------- озвучка ----------------
    def speak(self, text: str) -> None:
        """Произносит фразу и возвращается после окончания звука."""
        if not self._settings.enabled:
            return
        key = normalize_phrase(text)
        if not key:
            return

        cached = self._from_memory(key) or self._from_disk(key)
        if cached is not None:
            samples, rate = cached
            self._remember(key, samples, rate)
            self.sink.play(samples, rate)
            return

        if self._settings.delegate_unknown and self._fallback is not None:
            # Штатный движок ядра умеет потоковую озвучку длинных ответов,
            # кэш и тембр — дублировать это в тестовой версии незачем.
            self._fallback.say(text, block=True)
            return

        samples, rate = self._synthesize_with_fallback(text)
        self._remember(key, samples, rate)
        self.sink.play(samples, rate)

    def _synthesize_with_fallback(self, text: str) -> tuple[np.ndarray, int]:
        """Синтез с аварийным переходом на Piper.

        Числа разворачиваются в слова до синтеза: Silero молча выкидывает
        цифры, и «Сейчас 21:36» звучало бы как «Сейчас». Piper читает цифры
        сам, но и ему слова не мешают.

        Если Silero не поднялся (нет torch, битые веса), Пятница должна
        ответить хоть каким-то голосом, а не молчанием. Piper остаётся
        резервом ровно для этого случая.
        """
        spoken = verbalize(text)
        try:
            return self.synthesizer.synthesize(spoken)
        except SynthesisFailed:
            if not isinstance(self.synthesizer, SileroSynthesizer):
                raise
            log("Silero не смог озвучить — перехожу на Piper.", "warn")
            self._synth = PiperSynthesizer(self._settings.voice)
            return self._synth.synthesize(spoken)

    def stop(self) -> None:
        """Обрывает звук: новая команда важнее прошлого ответа."""
        if self._sink is not None:
            self._sink.stop()
        if self._fallback is not None and hasattr(self._fallback, "stop"):
            self._fallback.stop()

    @property
    def bank_size(self) -> int:
        """Сколько фраз в банке (для диагностики)."""
        return len(self._index)
