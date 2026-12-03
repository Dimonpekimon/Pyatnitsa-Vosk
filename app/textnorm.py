# -*- coding: utf-8 -*-
"""Подготовка текста к синтезу: цифры — словами.

Silero v4_ru **молча выкидывает числа**: на «Сейчас 21:36, если часы не врут»
она произносит «сейчас если часы не врут» — проверено распознаванием. Для
ассистента это катастрофа: время, температура, курс и громкость пропадают
именно там, где они и есть весь смысл ответа.

Поэтому перед синтезом числа разворачиваются в слова. Piper (резерв) умеет
читать цифры сам, но лишняя нормализация ему не вредит: «двадцать один
тридцать шесть» он произнесёт так же.
"""

from __future__ import annotations

import re

_UNITS_M = ("ноль", "один", "два", "три", "четыре", "пять", "шесть", "семь",
            "восемь", "девять")
_UNITS_F = ("ноль", "одна", "две", "три", "четыре", "пять", "шесть", "семь",
            "восемь", "девять")
_TEENS = ("десять", "одиннадцать", "двенадцать", "тринадцать", "четырнадцать",
          "пятнадцать", "шестнадцать", "семнадцать", "восемнадцать",
          "девятнадцать")
_TENS = ("", "", "двадцать", "тридцать", "сорок", "пятьдесят", "шестьдесят",
         "семьдесят", "восемьдесят", "девяносто")
_HUNDREDS = ("", "сто", "двести", "триста", "четыреста", "пятьсот", "шестьсот",
             "семьсот", "восемьсот", "девятьсот")

#: Разряды тысяч: (формы для 1, 2-4, 5+), род — женский.
_THOUSAND_FORMS = ("тысяча", "тысячи", "тысяч")
#: Разряды миллионов — мужской род.
_MILLION_FORMS = ("миллион", "миллиона", "миллионов")


def _plural_index(value: int) -> int:
    """0 — «один», 1 — «два», 2 — «пять»: выбор формы существительного."""
    if value % 100 in (11, 12, 13, 14):
        return 2
    last = value % 10
    if last == 1:
        return 0
    if last in (2, 3, 4):
        return 1
    return 2


def _triad(value: int, gender: str) -> list[str]:
    """Три цифры (0..999) в словах."""
    words: list[str] = []
    hundreds, rest = divmod(value, 100)
    if hundreds:
        words.append(_HUNDREDS[hundreds])
    if 10 <= rest <= 19:
        words.append(_TEENS[rest - 10])
        return words
    tens, unit = divmod(rest, 10)
    if tens:
        words.append(_TENS[tens])
    if unit:
        words.append((_UNITS_F if gender == "f" else _UNITS_M)[unit])
    return words


def number_to_words(value: int) -> str:
    """Целое число словами по-русски (0 … 999 999 999)."""
    value = int(value)
    if value == 0:
        return "ноль"
    if value < 0:
        return "минус " + number_to_words(-value)

    parts: list[str] = []
    millions, rest = divmod(value, 1_000_000)
    thousands, units = divmod(rest, 1000)

    if millions:
        parts.extend(_triad(millions, "m"))
        parts.append(_MILLION_FORMS[_plural_index(millions)])
    if thousands:
        parts.extend(_triad(thousands, "f"))
        parts.append(_THOUSAND_FORMS[_plural_index(thousands)])
    if units:
        parts.extend(_triad(units, "m"))
    return " ".join(part for part in parts if part)


def _time_words(hours: int, minutes: int) -> str:
    """«21:36» → «двадцать один тридцать шесть».

    Ведущий ноль минут произносится: «21:05» — это «двадцать один ноль пять»,
    иначе на слух получается «двадцать один пять».
    """
    head = number_to_words(hours)
    if minutes == 0:
        return f"{head} ноль ноль"
    if minutes < 10:
        return f"{head} ноль {_UNITS_M[minutes]}"
    return f"{head} {number_to_words(minutes)}"


#: Порядковые числительные среднего рода: «первое сентября», «тридцать первое».
_ORDINAL_NEUTER = (
    "", "первое", "второе", "третье", "четвёртое", "пятое", "шестое", "седьмое",
    "восьмое", "девятое", "десятое", "одиннадцатое", "двенадцатое", "тринадцатое",
    "четырнадцатое", "пятнадцатое", "шестнадцатое", "семнадцатое",
    "восемнадцатое", "девятнадцатое", "двадцатое", "двадцать первое",
    "двадцать второе", "двадцать третье", "двадцать четвёртое",
    "двадцать пятое", "двадцать шестое", "двадцать седьмое", "двадцать восьмое",
    "двадцать девятое", "тридцатое", "тридцать первое",
)
_MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля",
           "августа", "сентября", "октября", "ноября", "декабря")
#: Дата: «31 октября» — день читается порядковым, иначе выходит «тридцать один октября».
_DATE_RE = re.compile(r"\b(\d{1,2})\s+(" + "|".join(_MONTHS) + r")\b")
#: Время вида 21:36 / 9:05 — до обработки обычных чисел.
_TIME_RE = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
#: Число с процентом: 45 % / 45%.
_PERCENT_RE = re.compile(r"\b(\d{1,3})\s?%")
#: Символы, которые Silero не произносит вовсе — только выбрасывает.
_SYMBOLS = (
    ("°C", " градусов"), ("°С", " градусов"), ("°", " градусов"),
    ("₽", " рублей"), ("$", " долларов"), ("€", " евро"),
    ("км/ч", " километров в час"), ("м/с", " метров в секунду"),
    ("№", " номер "),
)
#: Обычное целое число.
_NUMBER_RE = re.compile(r"\b\d+\b")


def verbalize(text: str) -> str:
    """Заменяет числа и время словами, не трогая остальной текст."""
    if not text:
        return text

    def percent(match: re.Match) -> str:
        value = int(match.group(1))
        forms = ("процент", "процента", "процентов")
        return f"{number_to_words(value)} {forms[_plural_index(value)]}"

    def date(match: re.Match) -> str:
        day = int(match.group(1))
        month = match.group(2)
        if 1 <= day <= 31:
            return f"{_ORDINAL_NEUTER[day]} {month}"
        return match.group(0)

    result = _DATE_RE.sub(date, text)
    result = _PERCENT_RE.sub(percent, result)
    # Остаток процентов без числа («процентов») и символы: их модель теряет.
    result = result.replace("%", " процентов")
    for symbol, word in _SYMBOLS:
        result = result.replace(symbol, word)
    result = _TIME_RE.sub(lambda m: _time_words(int(m.group(1)), int(m.group(2))), result)
    # Годы и прочие числа: «2026» читается как «две тысячи двадцать шесть».
    result = _NUMBER_RE.sub(lambda m: number_to_words(int(m.group(0))), result)
    # Замены символов добавляют пробел, а он мог уже стоять в тексте.
    return re.sub(r"\s{2,}", " ", result).strip()
