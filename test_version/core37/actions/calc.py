# -*- coding: utf-8 -*-
"""Калькулятор и разбор длительности.

Чистые функции без состояния: их вызывает ядро (``calculate``,
``parse_duration``) и тесты. Домен ``Actions`` тут не нужен.
"""

from __future__ import annotations

import re

from utils import CalcError, normalize_text, safe_calculate, words_to_number

# =====================================================================
#  РАЗБОР ДЛИТЕЛЬНОСТИ
# =====================================================================
_DURATION_UNITS = {
    "час": 3600, "часа": 3600, "часов": 3600, "ч": 3600,
    "минут": 60, "минуты": 60, "минуту": 60, "мин": 60, "м": 60,
    "секунд": 1, "секунды": 1, "секунду": 1, "сек": 1, "с": 1,
}


_UNIT_PATTERN = "|".join(sorted(_DURATION_UNITS, key=len, reverse=True))


_DURATION_PART = re.compile(
    rf"(?<![\w.,])([+-]?\d+(?:[.,]\d+)?)\s*({_UNIT_PATTERN})(?!\w)"
)


def extract_duration(text: str) -> tuple[int | None, str]:
    """Разбирает один непрерывный интервал и убирает только его из текста.

    Поддерживает «1 час 30 минут», числа прописью, полчаса и полторы минуты.
    Отдельный предлог «с» и слова «часть/секция» не являются единицами времени.
    """
    normalized = words_to_number(normalize_text(text))
    normalized = re.sub(r"\bполчаса\b", "30 минут", normalized)
    normalized = re.sub(r"\bполтор[аы]\s+(часа?|минуты?|секунды?)\b",
                        r"1.5 \1", normalized)
    normalized = re.sub(r"\b(через|на)\s+(час|минуту|секунду)\b",
                        r"\1 1 \2", normalized)
    if normalized in ("час", "минута", "минуту", "секунда", "секунду"):
        normalized = "1 " + normalized
    first = _DURATION_PART.search(normalized)
    if first is None:
        return None, normalized
    total = 0.0
    end = first.end()
    match = first
    while match:
        amount = float(match.group(1).replace(",", "."))
        if amount <= 0 or amount > 10 * 365 * 24 * 3600:
            return None, normalized
        total += amount * _DURATION_UNITS[match.group(2)]
        end = match.end()
        following = _DURATION_PART.search(normalized, end)
        if following is None or not re.fullmatch(r"\s*(?:и\s+)?", normalized[end:following.start()]):
            break
        match = following
    if total > 10 * 365 * 24 * 3600:
        return None, normalized
    remainder = normalized[:first.start()] + " " + normalized[end:]
    return max(1, int(total)), " ".join(remainder.split())


def parse_duration(text: str) -> int | None:
    """Возвращает длительность в секундах либо None для невалидного интервала."""
    return extract_duration(text)[0]


# =====================================================================
#  КАЛЬКУЛЯТОР
# =====================================================================
_FILLER_PHRASES = [
    "сколько будет", "чему равно", "сколько это", "посчитай пожалуйста",
    "посчитай", "посчитайте", "вычисли", "вычислить", "рассчитай",
    "калькулятор", "сколько", "будет", "равно", "итого", "получится",
]


_OPERATOR_PHRASES = [
    ("умножить на", "*"), ("умнож на", "*"), ("умножить", "*"), ("помножить на", "*"),
    ("помножить", "*"), ("разделить на", "/"), ("разделить", "/"),
    ("поделить на", "/"), ("поделить", "/"), ("делить на", "/"),
    ("в квадрате", "**2"), ("в кубе", "**3"),
    ("квадратный корень из", "sqrt "), ("корень из", "sqrt "),
    ("прибавить", "+"), ("сложить", "+"), ("плюс", "+"),
    ("вычесть", "-"), ("отнять", "-"), ("минус", "-"),
    ("модуль", "abs "),
]


def prepare_expression(raw: str) -> str:
    """Превращает фразу в арифметическое выражение.

    Именно здесь раньше была ошибка: слова-операторы удалялись до замены,
    поэтому «два плюс два» не считалось.
    """
    text = (raw or "").lower().replace("ё", "е")
    text = (text.replace("×", "*").replace("÷", "/").replace("—", "-")
                .replace("–", "-").replace("^", "**").replace(":", "/"))
    text = re.sub(r"\s+", " ", text).strip()

    for filler in _FILLER_PHRASES:
        text = text.replace(filler, " ")

    for phrase, symbol in _OPERATOR_PHRASES:
        text = text.replace(phrase, f" {symbol} ")

    text = words_to_number(text)
    text = normalize_text(text)
    # «sqrt 81» -> «sqrt(81)», иначе выражение не разберётся.
    text = re.sub(r"\b(sqrt|abs|log|log10|exp|sin|cos|tan)\s+(\d+(?:\.\d+)?)",
                  r"\1(\2)", text)
    return text.strip()


def calculate(raw: str):
    """Возвращает число или бросает CalcError."""
    expression = prepare_expression(raw)
    if not expression:
        raise CalcError("в фразе нет выражения")
    return safe_calculate(expression)
