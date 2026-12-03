# -*- coding: utf-8 -*-
"""Паритет с рабочей версией: столько же команд, формулировок и ответов.

Тестовая сборка — отдельная копия ядра, а не общая папка. Отдельная копия
имеет неприятное свойство: она тихо расходится с оригиналом. Этот файл
фиксирует числа, которые обязаны совпадать с рабочей 3.7 (111 команд, 1846
формулировок, 33 набора ответов, 458 реплик), и падает, если копию правили
вручную или недокопировали.

Здесь же — проверка лечения самой частой ошибки распознавания: «включи»
приходит из STT как «ключи», и без правки фраза уходила в нейросеть вместо
выполнения команды.
"""

from __future__ import annotations

from pyatnitsa_core import INTENTS
from responses import ResponseBank
from utils import normalize_command_text

#: Числа рабочей версии 3.7 на момент отделения тестовой сборки.
REFERENCE_INTENTS = 111
REFERENCE_ALIASES = 1846
REFERENCE_RESPONSE_SETS = 33
REFERENCE_RESPONSE_PHRASES = 458


def test_intent_count_matches_reference():
    """Команд ровно столько же, сколько в рабочей версии."""
    assert len(INTENTS) == REFERENCE_INTENTS


def test_alias_count_matches_reference():
    """Формулировок ровно столько же: копия не потеряла и не добавила слов."""
    assert sum(len(intent.aliases) for intent in INTENTS) == REFERENCE_ALIASES


def test_every_intent_has_alias_and_handler():
    """У каждой команды есть чем её позвать и чем выполнить."""
    empty = [intent.name for intent in INTENTS if not intent.aliases]
    assert not empty, f"команды без формулировок: {empty}"
    without_handler = [intent.name for intent in INTENTS if not intent.handler]
    assert not without_handler, f"команды без обработчика: {without_handler}"


def test_unique_intent_names():
    """Имена команд уникальны: дубль молча затирал бы соседа в индексе NLU."""
    names = [intent.name for intent in INTENTS]
    assert len(set(names)) == len(names)


def test_response_bank_matches_reference():
    """Банк ответов тот же: те же наборы и то же число реплик в них."""
    sets = ResponseBank._responses
    assert len(sets) == REFERENCE_RESPONSE_SETS
    phrases = sum(len(value) if isinstance(value, list) else 1
                  for value in sets.values())
    assert phrases == REFERENCE_RESPONSE_PHRASES


def test_every_response_set_is_filled():
    """Пустой набор ответов — это молчание вместо ответа."""
    empty = [key for key, value in ResponseBank._responses.items()
             if isinstance(value, list) and not value]
    assert not empty, f"пустые наборы ответов: {empty}"


# =====================================================================
#  «ВКЛЮЧИ», УСЛЫШАННОЕ КАК «КЛЮЧИ»
# =====================================================================
def test_leading_klyuchi_becomes_vklyuchi():
    """Приставка «в-» теряется в распознавании — возвращаем её на место."""
    assert normalize_command_text("ключи музыку") == "включи музыку"
    assert normalize_command_text("Ключи, звук.") == "включи звук"
    assert normalize_command_text("в ключи громче") == "включи громче"
    assert normalize_command_text("ключите музыку") == "включите музыку"


def test_klyuchi_inside_phrase_is_untouched():
    """«Где ключи» — это вопрос про ключи, а не команда «включи»."""
    assert normalize_command_text("где ключи") == "где ключи"
    assert normalize_command_text("я забыл ключи дома") == "я забыл ключи дома"


def test_klyuchi_reaches_music_without_ai():
    """«Ключи <трек>» — это включение музыки, а не запрос к нейросети."""
    from handlers.creative import CreativeHandlers

    assert CreativeHandlers.bare_music_query("ключи ду хаст") == "ду хаст"
    assert CreativeHandlers.bare_music_query("ключи свет") == ""


def test_klyuchi_matches_commands():
    """Команды с «включи» срабатывают и на «ключи»."""
    from pyatnitsa_core import Pyatnitsa

    core = Pyatnitsa(mode="text", enable_tts=False, wake_required=False,
                     background=False)
    try:
        cases = {
            "ключи музыку": "media_play",
            "ключи звук": "volume_unmute",
            "ключи громче": "volume_up",
        }
        for phrase, expected in cases.items():
            intent, _alias = core.match_intent(phrase)
            assert intent is not None, phrase
            assert intent.name == expected, f"{phrase} -> {intent.name}"
    finally:
        core.shutdown()
