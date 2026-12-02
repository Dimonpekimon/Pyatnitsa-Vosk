# -*- coding: utf-8 -*-
"""Бенчмарк распознавания речи: Vosk против Sherpa-ONNX Zipformer Streaming.

Зачем: «стало лучше» — не аргумент. Скрипт берёт размеченный корпус, прогоняет
его через оба движка и печатает таблицу: WER, CER, скорость (RTF), задержку
после конца фразы и время до первой гипотезы.

Откуда берётся размеченный корпус, если датасета нет:

1. **Кэш озвучки** (``data/tts_cache``) — это настоящие русские фразы
   ассистента, синтезированные Piper. Имя файла — ``sha1`` от текста и
   настроек голоса (см. ``tts._cache_key``), поэтому текст восстанавливается
   перебором строк проекта. Плюс: живая речь, много фраз, ноль ручной работы.
   Минус: это синтез, а не человек — WER на нём оптимистичнее реального.
2. **Записи из набора модели** (``test_wavs``) — живой человеческий голос,
   но всего две фразы.

Запуск::

    python bench_asr.py                 # оба движка, если установлены
    python bench_asr.py --engine sherpa
    python bench_asr.py --json data/bench_asr.json
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

import config
from asr import build_engine
from asr.audio import chunks, to_pcm16_bytes
from asr.model_store import model_ready
from asr.metrics import character_error_rate, word_error_rate

#: Размер куска «микрофона»: 100 мс 16 кГц моно int16.
CHUNK_BYTES = 3200
#: Минимум фраз, при котором корпус из кэша считается пригодным.
MIN_CORPUS = 5


@dataclass
class Sample:
    """Одна фраза: звук PCM16 и эталонный текст."""

    name: str
    pcm: bytes
    reference: str
    source: str


@dataclass
class Result:
    """Итог прогона одного движка по одной фразе."""

    text: str
    wer: float
    cer: float
    decode_ms: float
    finalize_ms: float
    first_partial_ms: float
    audio_sec: float


@dataclass
class Summary:
    """Сводка по движку."""

    engine: str
    model: str
    load_ms: float
    samples: list[Result] = field(default_factory=list)

    @property
    def mean_wer(self) -> float:
        return float(np.mean([item.wer for item in self.samples])) if self.samples else 0.0

    @property
    def mean_cer(self) -> float:
        return float(np.mean([item.cer for item in self.samples])) if self.samples else 0.0

    @property
    def rtf(self) -> float:
        audio = sum(item.audio_sec for item in self.samples)
        return sum(item.decode_ms for item in self.samples) / 1000.0 / audio if audio else 0.0

    @property
    def finalize_ms(self) -> float:
        return float(np.mean([item.finalize_ms for item in self.samples])) if self.samples else 0.0

    @property
    def first_partial_ms(self) -> float:
        values = [item.first_partial_ms for item in self.samples if item.first_partial_ms > 0]
        return float(np.mean(values)) if values else 0.0


# =====================================================================
#  Корпус
# =====================================================================
def _string_literals(root: Path) -> set[str]:
    """Все строковые литералы проекта — кандидаты в тексты озвучки."""
    found: set[str] = set()
    for path in root.glob("*.py"):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and 2 < len(node.value) < 200:
                found.add(node.value)
    return found


def _piper_key(text: str, model: str) -> str:
    """Тот же ключ кэша, что считает tts._speak_piper."""
    parts = ["piper", text, model, str(config.PIPER_SPEED), str(config.PIPER_VOLUME)]
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:20]


def _read_audio(path: Path) -> np.ndarray:
    """Читает WAV в float32 на частоте движка."""
    import soundfile as sf

    data, rate = sf.read(str(path), dtype="float32", always_2d=False)
    samples = np.asarray(data).reshape(-1)
    if rate != config.SAMPLE_RATE:
        samples = _resample(samples, rate, config.SAMPLE_RATE)
    return samples


def _resample(samples: np.ndarray, source: int, target: int) -> np.ndarray:
    """Перересемплинг через soxr (качественно) или линейно (запасной путь)."""
    try:
        import soxr

        return np.asarray(soxr.resample(samples, source, target), dtype=np.float32)
    except ImportError:
        count = int(round(len(samples) * target / source))
        old_axis = np.arange(len(samples)) / source
        new_axis = np.arange(count) / target
        return np.interp(new_axis, old_axis, samples).astype(np.float32)


def corpus_from_dir(directory: Path) -> list[Sample]:
    """Корпус, созданный ``make_asr_corpus.py``: WAV + index.json с текстами."""
    index_path = directory / "index.json"
    if not index_path.exists():
        return []
    try:
        payload = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    samples: list[Sample] = []
    for item in payload.get("phrases", []):
        path = directory / str(item.get("file", ""))
        text = str(item.get("text", "")).strip()
        if not path.exists() or not text:
            continue
        samples.append(Sample(path.name, to_pcm16_bytes(_read_audio(path)), text, "synth"))
    return samples


def corpus_from_cache(root: Path) -> list[Sample]:
    """Восстанавливает тексты кэша озвучки и собирает размеченный корпус."""
    cache = config.CACHE_DIR
    if not cache.exists():
        return []
    try:
        import tts

        model = str(tts.piper_model_path())
    except Exception:  # noqa: BLE001 - без piper кэш не расшифровать
        return []

    lookup = {_piper_key(text, model): text for text in _string_literals(root)}
    samples: list[Sample] = []
    for wav in sorted(cache.glob("*.wav")):
        text = lookup.get(wav.stem)
        if not text:
            continue
        try:
            audio = _read_audio(wav)
        except Exception:  # noqa: BLE001 - битый файл кэша пропускаем
            continue
        if len(audio) < config.SAMPLE_RATE * 0.2:
            continue
        samples.append(Sample(wav.stem, to_pcm16_bytes(audio), text, "tts_cache"))
    return samples


def corpus_from_model(model_dir: Path) -> list[Sample]:
    """Записи человека из набора модели — с известными эталонами."""
    references = {
        "0.wav": "я тебя люблю",
        "1.wav": ("родион потапыч высчитывал каждый новый вершок углубления "
                  "и давно определил"),
    }
    samples: list[Sample] = []
    for name, reference in references.items():
        path = model_dir / "test_wavs" / name
        if not path.exists():
            continue
        samples.append(Sample(f"test_wavs/{name}", to_pcm16_bytes(_read_audio(path)), reference, "human"))
    return samples


# =====================================================================
#  Прогон
# =====================================================================
def run_engine(name: str, samples: list[Sample]) -> Summary:
    """Прогоняет корпус через движок и собирает метрики."""
    engine = build_engine(name)
    started = time.perf_counter()
    engine.load()
    engine.warmup()
    summary = Summary(name, engine.model_name, (time.perf_counter() - started) * 1000.0)

    for sample in samples:
        audio_sec = len(sample.pcm) / 2 / config.SAMPLE_RATE

        started = time.perf_counter()
        text = engine.transcribe(sample.pcm)
        decode_ms = (time.perf_counter() - started) * 1000.0

        # Поток: кормим кусками, как микрофон, и засекаем первую гипотезу.
        session = engine.create_session()
        first_partial = 0.0
        stream_started = time.perf_counter()
        for part in chunks(sample.pcm, CHUNK_BYTES):
            hypothesis = session.accept(part)
            if hypothesis and not first_partial:
                first_partial = (time.perf_counter() - stream_started) * 1000.0
        finalize_started = time.perf_counter()
        streamed = session.finalize()
        finalize_ms = (time.perf_counter() - finalize_started) * 1000.0

        summary.samples.append(Result(
            text=streamed or text,
            wer=word_error_rate(sample.reference, streamed or text),
            cer=character_error_rate(sample.reference, streamed or text),
            decode_ms=decode_ms,
            finalize_ms=finalize_ms,
            first_partial_ms=first_partial,
            audio_sec=audio_sec,
        ))
    return summary


def print_report(summaries: list[Summary], samples: list[Sample]) -> None:
    """Печатает сравнительную таблицу и худшие примеры."""
    print()
    print("| Движок | Модель | WER | CER | RTF | Финализация, мс | Первая гипотеза, мс | Загрузка, мс |")
    print("|---|---|---|---|---|---|---|---|")
    for item in summaries:
        print(f"| {item.engine} | {item.model[:44]} | {item.mean_wer * 100:.1f}% | "
              f"{item.mean_cer * 100:.1f}% | {item.rtf:.3f} | {item.finalize_ms:.1f} | "
              f"{item.first_partial_ms:.0f} | {item.load_ms:.0f} |")

    if len(summaries) < 2:
        return
    baseline, challenger = summaries[0], summaries[1]
    print()
    print(f"Фраз в корпусе: {len(samples)} "
          f"(человеческих: {sum(1 for s in samples if s.source == 'human')}).")
    print(f"WER: {baseline.engine} {baseline.mean_wer * 100:.1f}% → "
          f"{challenger.engine} {challenger.mean_wer * 100:.1f}% "
          f"({(challenger.mean_wer - baseline.mean_wer) * 100:+.1f} п.п.)")
    print(f"Финализация: {baseline.finalize_ms:.0f} мс → {challenger.finalize_ms:.0f} мс "
          f"({challenger.finalize_ms - baseline.finalize_ms:+.0f} мс)")

    print()
    print("Худшие фразы у нового движка:")
    worst = sorted(zip(samples, challenger.samples), key=lambda pair: -pair[1].wer)[:5]
    for sample, result in worst:
        print(f"  эталон: {sample.reference}")
        print(f"  ответ : {result.text}  (WER {result.wer * 100:.0f}%)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Сравнение движков распознавания речи")
    parser.add_argument("--engine", action="append", choices=["sherpa", "vosk"],
                        help="какой движок проверить (можно несколько раз)")
    parser.add_argument("--json", type=Path, help="куда сохранить результаты")
    parser.add_argument("--max", type=int, default=0, help="ограничить число фраз")
    args = parser.parse_args(argv)

    root = Path(__file__).resolve().parent
    # Приоритет: подготовленный корпус → кэш озвучки → записи из набора модели.
    samples = corpus_from_dir(config.DATA_DIR / "asr_corpus")
    if not samples:
        samples = corpus_from_cache(root)
    if len(samples) < MIN_CORPUS:
        print(f"[!] Размеченных фраз мало ({len(samples)}). Соберите корпус: "
              f"python make_asr_corpus.py", file=sys.stderr)
    human = corpus_from_model(asr_model_dir())
    samples.extend(human)
    if args.max:
        samples = samples[:args.max]
    if not samples:
        print("[!] Нет звука для проверки.", file=sys.stderr)
        return 2

    names = args.engine or ["vosk", "sherpa"]
    summaries: list[Summary] = []
    for name in names:
        if name == "vosk" and not model_ready(_vosk_spec()):
            print(f"[i] {name}: модель не найдена, пропускаю.", file=sys.stderr)
            continue
        print(f"[i] {name}: {len(samples)} фраз...", file=sys.stderr)
        summaries.append(run_engine(name, samples))

    print_report(summaries, samples)

    if args.json:
        payload = {
            "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
            "samples": len(samples),
            "engines": [
                {
                    "engine": item.engine,
                    "model": item.model,
                    "wer": round(item.mean_wer, 4),
                    "cer": round(item.mean_cer, 4),
                    "rtf": round(item.rtf, 4),
                    "finalize_ms": round(item.finalize_ms, 2),
                    "first_partial_ms": round(item.first_partial_ms, 2),
                    "load_ms": round(item.load_ms, 1),
                    "phrases": [
                        {"reference": sample.reference, "text": result.text,
                         "wer": round(result.wer, 4)}
                        for sample, result in zip(samples, item.samples)
                    ],
                }
                for item in summaries
            ],
        }
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n[i] Результаты: {args.json}")
    return 0


def asr_model_dir() -> Path:
    """Папка модели Sherpa-ONNX — источник человеческих записей."""
    from asr import sherpa_spec

    return sherpa_spec().path


def _vosk_spec():
    from asr import vosk_spec

    return vosk_spec()


if __name__ == "__main__":
    raise SystemExit(main())
