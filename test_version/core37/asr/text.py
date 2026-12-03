# -*- coding: utf-8 -*-
"""Постобработка текста распознавания.

Движки отдают то, что услышали, — включая то, чего человек не говорил.
На тишине и шуме распознаватель уверенно выдаёт «продолжение следует»,
«субтитры», «спасибо за просмотр»: это не галлюцинация модели, а след
обучающих данных (ролики с субтитрами). Такие фразы нельзя пускать в ядро —
иначе ассистент отвечает на несуществующую команду.

Здесь же склейка сегментов потокового распознавания: при паузе движок
закрывает фразу и начинает новую, а пользователю нужен один текст.
"""

from __future__ import annotations

import re

#: Фразы-артефакты: распознаватель выдаёт их на тишине и фоновом шуме.
#: Сравнение идёт по вхождению в нижнем регистре — «редактор субтитров
#: Дмитрий» тоже артефакт.
ARTIFACTS: tuple[str, ...] = (
    "продолжение следует",
    "субтитры",
    "редактор субтитров",
    "корректор",
    "спасибо за просмотр",
    "подпишитесь на канал",
    "ставьте лайк",
    "не забудьте подписаться",
    "продолжение в следующей серии",
    "транскрипция",
    "www",
)

#: Короче двух символов осмысленной команды не бывает: это «а», «у», «ы».
MIN_CHARS = 2
#: Сколько одинаковых слов подряд считаем залипанием распознавателя.
REPEAT_MIN_WORDS = 4
#: Пунктуация, которая в конце фразы ничего не значит.
_EDGE_PUNCTUATION = " .,!?-…"
_WHITESPACE = re.compile(r"\s+")


def collapse_spaces(text: str) -> str:
    """Схлопывает любые пробелы и обрезает края — безопасно для ``None``."""
    return _WHITESPACE.sub(" ", text or "").strip()


def is_artifact(text: str) -> bool:
    """Похоже ли распознанное на служебную вставку вместо речи."""
    lowered = collapse_spaces(text).lower().strip(_EDGE_PUNCTUATION)
    return any(bad in lowered for bad in ARTIFACTS)


def is_stutter(text: str) -> bool:
    """Залипание: одно и то же слово четыре и более раз подряд."""
    words = collapse_spaces(text).lower().split()
    return len(words) >= REPEAT_MIN_WORDS and len(set(words)) == 1


def clean_transcript(text: str) -> str:
    """Готовит текст распознавания к передаче в ядро.

    Пустая строка означает «ничего осмысленного не услышано» — вызывающий
    код в этом случае просто продолжает слушать.
    """
    cleaned = collapse_spaces(text)
    if not cleaned:
        return ""
    if len(cleaned.lower().strip(_EDGE_PUNCTUATION)) < MIN_CHARS:
        return ""
    if is_artifact(cleaned):
        return ""
    if is_stutter(cleaned):
        return ""
    return cleaned


def join_segments(segments) -> str:
    """Склеивает сегменты потокового распознавания в одну строку.

    Соседние повторы отбрасываются: на стыке двух сегментов движок иногда
    повторяет последнее слово предыдущего («какая погода погода»).
    """
    result: list[str] = []
    for raw in segments:
        piece = collapse_spaces(raw)
        if not piece:
            continue
        if result and result[-1].lower() == piece.lower():
            continue
        result.append(piece)
    return collapse_spaces(" ".join(result))
