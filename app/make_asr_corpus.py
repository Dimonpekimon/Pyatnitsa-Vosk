# -*- coding: utf-8 -*-
"""Создаёт размеченный корпус для проверки распознавания речи.

Зачем: сравнивать движки «на слух» нельзя, а готового русского тестового
набора под команды ассистента нет. Скрипт синтезирует фразы нейронным голосом
(edge-tts), сохраняет их в 16 кГц моно WAV и рядом кладёт ``index.json`` с
эталонными текстами. Дальше ``bench_asr.py`` считает по нему WER и скорость.

Почему синтез, а не запись с микрофона: нужен воспроизводимый корпус, который
не зависит от комнаты, микрофона и дикции. Это оптимистичная оценка (студийная
речь чище живой), поэтому в отчётности она подписана как «синтез», а рядом
всегда идут человеческие записи из набора модели.

Запуск::

    python make_asr_corpus.py                  # 24 фразы в data/asr_corpus
    python make_asr_corpus.py --count 10
    python make_asr_corpus.py --voice ru-RU-DmitryNeural --out data/asr_corpus_m

Нужен интернет (edge-tts) — один раз, при создании корпуса. Само распознавание
остаётся офлайн.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

import config

#: Фразы корпуса: реальные команды Пятницы плюс связная речь. Короткие и
#: длинные, с числами и именами — так WER показывает не только «повезло с
#: одной фразой».
PHRASES: tuple[str, ...] = (
    "Пятница, который час",
    "Пятница, какая сегодня погода в Минске",
    "Пятница, поставь таймер на десять минут",
    "Пятница, напомни через час позвонить маме",
    "Пятница, сделай громче на двадцать процентов",
    "Пятница, открой браузер",
    "Пятница, включи музыку потише",
    "Пятница, посчитай пятнадцать процентов от двух тысяч",
    "Пятница, какое сегодня число",
    "Пятница, найди в интернете рецепт борща",
    "Пятница, сделай скриншот",
    "Пятница, запиши заметку купить молоко и хлеб",
    "Пятница, сколько осталось места на диске",
    "Пятница, переключи окно",
    "Пятница, закрой окно",
    "Пятница, расскажи интересный факт",
    "Пятница, переведи на английский доброе утро",
    "Пятница, подбрось монетку",
    "Пятница, включи режим работа",
    "Пятница, что ты умеешь",
    "Добрый вечер, сэр. Системы запущены, слушаю вас.",
    "Обрабатываю запрос, одну секунду.",
    "Напоминание на завтра на девять утра.",
    "Готово. Что-нибудь ещё?",
)

#: Частота корпуса: ровно та, на которой работают движки.
TARGET_RATE = 16000


def synthesize(text: str, voice: str) -> np.ndarray:
    """Синтезирует фразу и возвращает float32 на частоте движка."""
    import edge_tts

    async def _render() -> bytes:
        communicate = edge_tts.Communicate(text, voice)
        buffer = io.BytesIO()
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                buffer.write(chunk["data"])
        return buffer.getvalue()

    payload = asyncio.run(_render())
    if not payload:
        raise RuntimeError("edge-tts вернул пустой ответ")
    audio, rate = sf.read(io.BytesIO(payload), dtype="float32", always_2d=False)
    samples = np.asarray(audio).reshape(-1)
    return _resample(samples, rate, TARGET_RATE)


def _resample(samples: np.ndarray, source: int, target: int) -> np.ndarray:
    """Перересемплинг: soxr (качественно) или линейная интерполяция."""
    if source == target:
        return samples
    try:
        import soxr

        return np.asarray(soxr.resample(samples, source, target), dtype=np.float32)
    except ImportError:
        count = int(round(len(samples) * target / source))
        old_axis = np.arange(len(samples)) / source
        new_axis = np.arange(count) / target
        return np.interp(new_axis, old_axis, samples).astype(np.float32)


def build(out_dir: Path, phrases: tuple[str, ...], voice: str) -> int:
    """Синтезирует фразы в ``out_dir`` и пишет ``index.json``."""
    out_dir.mkdir(parents=True, exist_ok=True)
    index: list[dict] = []
    for number, text in enumerate(phrases):
        name = f"{number:03d}.wav"
        target = out_dir / name
        if not target.exists():
            try:
                audio = synthesize(text, voice)
            except Exception as exc:  # noqa: BLE001 - сеть может отвалиться
                print(f"  [!] «{text}»: {exc}", file=sys.stderr)
                continue
            sf.write(str(target), audio, TARGET_RATE, subtype="PCM_16")
        index.append({"file": name, "text": text, "voice": voice})
        print(f"  {name}  {text}")

    (out_dir / "index.json").write_text(
        json.dumps({"voice": voice, "rate": TARGET_RATE, "phrases": index},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return len(index)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Корпус для проверки распознавания речи")
    parser.add_argument("--out", type=Path, default=config.DATA_DIR / "asr_corpus",
                        help="папка корпуса (по умолчанию data/asr_corpus)")
    parser.add_argument("--voice", default="ru-RU-SvetlanaNeural", help="голос edge-tts")
    parser.add_argument("--count", type=int, default=0, help="ограничить число фраз")
    args = parser.parse_args(argv)

    phrases = PHRASES[:args.count] if args.count else PHRASES
    print(f"Синтезирую {len(phrases)} фраз голосом {args.voice}...")
    made = build(args.out, phrases, args.voice)
    print(f"Готово: {made} фраз в {args.out}")
    return 0 if made else 2


if __name__ == "__main__":
    raise SystemExit(main())
