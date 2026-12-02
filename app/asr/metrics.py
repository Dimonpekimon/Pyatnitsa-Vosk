# -*- coding: utf-8 -*-
"""Метрики качества распознавания: WER и CER.

Нужны тестам (порог «модель ещё работает») и бенчмарку (сравнение движков).
Держим их рядом с движками, а не в тестах, чтобы оба места считали одинаково:
две реализации WER почти всегда расходятся на нормализации регистра и
пунктуации, и сравнение теряет смысл.
"""

from __future__ import annotations

import re
from typing import Sequence

#: Пунктуация и служебные знаки: распознаватель их не выдаёт, и без чистки
#: запятая в эталоне («Пятница, который час») считалась бы лишним словом —
#: на коротких командах это давало 30% «ошибок» на ровном месте.
_NOISE = re.compile(r"[^\w\s]", re.UNICODE)


def edit_distance(reference: Sequence, hypothesis: Sequence) -> int:
    """Расстояние Левенштейна между двумя последовательностями.

    Работает и по словам, и по символам. Память — O(min(n, m)): держим две
    строки матрицы, а не всю. Для фраз ассистента этого более чем достаточно.
    """
    if len(reference) < len(hypothesis):
        reference, hypothesis = hypothesis, reference
    previous = list(range(len(hypothesis) + 1))
    for i, ref_item in enumerate(reference, start=1):
        current = [i]
        for j, hyp_item in enumerate(hypothesis, start=1):
            cost = 0 if ref_item == hyp_item else 1
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + cost))
        previous = current
    return previous[-1]


def _words(text: str) -> list[str]:
    """Нормализация перед сравнением: регистр, пунктуация, лишние пробелы."""
    return _NOISE.sub(" ", (text or "").lower()).split()


def word_error_rate(reference: str, hypothesis: str) -> float:
    """Доля ошибочных слов: 0.0 — идеально, 1.0 — всё неверно."""
    ref = _words(reference)
    hyp = _words(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    return edit_distance(ref, hyp) / len(ref)


def character_error_rate(reference: str, hypothesis: str) -> float:
    """Доля ошибочных символов — чувствительнее WER на коротких командах."""
    ref = list("".join(_words(reference)))
    hyp = list("".join(_words(hypothesis)))
    if not ref:
        return 0.0 if not hyp else 1.0
    return edit_distance(ref, hyp) / len(ref)
