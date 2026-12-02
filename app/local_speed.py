# -*- coding: utf-8 -*-
"""Замер скорости локальной модели: сколько ждать до первого слова.

Зачем: «отвечает моментально» — это не про полный ответ, а про время до
первого звука. Пятница говорит по предложениям, поэтому важны две цифры:
загрузка весов, первый кусок текста и общая скорость генерации.

    python local_speed.py                       # модель и адрес из настроек
    python local_speed.py --model qwen2.5:3b    # сравнить с другой моделью
    python local_speed.py --runs 3              # несколько замеров

Печатает таблицу и средние. Первый запрос всегда медленнее: Ollama читает
веса с диска. Это и есть то, что скрывает прогрев при старте Пятницы.
"""

from __future__ import annotations

import argparse
import statistics
import time

import config
from brain import Brain

QUESTIONS = [
    "Почему небо синее?",
    "Сколько будет семнадцать умножить на двадцать три?",
    "Что такое фотосинтез?",
]


def measure(engine: Brain, prompt: str) -> tuple:
    """(время до первого куска, полное время, символов) — в секундах."""
    started = time.monotonic()
    first = None
    answer = ""
    for piece in engine.ask_stream(prompt):
        if first is None:
            first = time.monotonic() - started
        answer += piece
    total = time.monotonic() - started
    return (first if first is not None else total), total, len(answer)


def main() -> int:
    parser = argparse.ArgumentParser(description="Скорость локальной модели")
    parser.add_argument("--model", default=None, help="имя модели в Ollama")
    parser.add_argument("--base", default=None, help="адрес, по умолчанию LLM_LOCAL_BASE")
    parser.add_argument("--runs", type=int, default=2, help="замеров на вопрос")
    parser.add_argument("--no-preload", action="store_true",
                        help="не греть модель (показать холодный старт)")
    args = parser.parse_args()

    model = (args.model or config.LLM_LOCAL_MODEL or "").strip()
    if not model:
        print("Локальная модель не настроена: задайте LLM_LOCAL_MODEL.")
        return 2
    base = (args.base or getattr(config, "LLM_LOCAL_BASE",
                                 "http://127.0.0.1:11434/v1")).rstrip("/")

    engine = Brain(model=model, provider="openai", base=base, key="ollama",
                   fallbacks=[])
    print(f"Модель «{model}» на {base}\n")

    if not args.no_preload:
        started = time.monotonic()
        ok = engine.preload()
        took = time.monotonic() - started
        print(f"Загрузка весов: {took:.1f} с" + ("" if ok else " — не удалась"))
        if not ok:
            return 1
    else:
        print("Без прогрева: первый ответ включает загрузку весов.\n")

    firsts: list = []
    totals: list = []
    rates: list = []
    for run in range(1, args.runs + 1):
        for question in QUESTIONS:
            try:
                first, total, chars = measure(engine, question)
            except Exception as exc:  # noqa: BLE001
                print(f"  {question}: ошибка — {exc}")
                continue
            # Русский текст — примерно 2.5 символа на токен у Qwen.
            rate = (chars / 2.5) / total if total > 0 else 0.0
            firsts.append(first)
            totals.append(total)
            rates.append(rate)
            print(f"  [{run}] {question[:38]:38} "
                  f"первое слово {first:5.2f} с, всего {total:5.2f} с, "
                  f"~{rate:4.1f} ток/с")

    if firsts:
        print(f"\nПервый кусок: медиана {statistics.median(firsts):.2f} с, "
              f"худший {max(firsts):.2f} с")
        print(f"Полный ответ: медиана {statistics.median(totals):.2f} с")
        print(f"Скорость:     медиана {statistics.median(rates):.1f} ток/с")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
