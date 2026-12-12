# -*- coding: utf-8 -*-
"""Быстрые проверки логики Пятницы без микрофона и без нейросети.

Запуск:  python selftest.py
"""

from __future__ import annotations

import inspect
import json
import os
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

import numpy as np

import actions
import asr
import brain
import config
import events
import pyatnitsa_core
import make_commands_list
import make_shortcut
import music
from scheduler import Scheduler
import scenarios
import speech
import telegram_bot
import tone
import tts
import updates
import voices
import api
from platform_layer.windows import apps as windows_apps
from actions import (
    _city_alias,
    _city_candidates,
    _city_stem,
    _strip_preposition,
    calculate,
    parse_duration,
    prepare_expression,
)
from pyatnitsa_core import INTENTS, Pyatnitsa
from responses import ResponseBank
from speech import Listener
from utils import (CalcError, in_quiet_hours, normalize_command_text,
                   parse_quiet_span, plural_ru, safe_calculate,
                   stem_matches, stem_ru)

PASSED = 0
FAILED = 0


def check(label: str, got, expected) -> None:
    global PASSED, FAILED
    if got == expected:
        PASSED += 1
        print(f"  [ok]   {label}")
    else:
        FAILED += 1
        print(f"  [FAIL] {label}\n         ожидалось: {expected!r}\n         получено:  {got!r}")


def section(title: str) -> None:
    print(f"\n=== {title} ===")


def main() -> int:
    print(f"Проверка {config.ASSISTANT_NAME} v{config.APP_VERSION}")

    # Проверки должны быть герметичными: подставной мозг в тестах
    # (tricks.brain.ask = ...) работает только когда ядро ходит в self.brain.
    # Локальная Ollama — отдельный движок, и с ней вместо заглушки отвечала бы
    # настоящая модель. Поэтому на время проверки локальный движок выключаем.
    config.LLM_LOCAL_MODEL = ""
    config.LLM_LOCAL_ONLY = False
    # Заглушки в тестах подменяют brain.ask, поэтому поток (ask_stream) тоже
    # выключаем — иначе проверка уходит в настоящую сеть.
    config.LLM_STREAMING = False

    # ---------------- Калькулятор ----------------
    section("Калькулятор (главный исправленный баг)")
    cases = [
        ("сколько будет 2 плюс 2", 4),
        ("2 плюс 2", 4),
        ("посчитай 10 минус 3", 7),
        ("5 умножить на 6", 30),
        ("100 разделить на 4", 25),
        ("два плюс два", 4),
        ("двадцать пять умножить на четыре", 100),
        ("2 + 2 * 2", 6),
        ("корень из 81", 9),
        ("2 в квадрате", 4),
    ]
    for phrase, expected in cases:
        try:
            check(phrase, calculate(phrase), expected)
        except CalcError as exc:
            check(phrase, f"CalcError: {exc}", expected)

    section("Калькулятор: защита от опасных выражений")
    for bad in ["__import__('os').system('dir')", "9**9**9", "open('x')", "1/0"]:
        try:
            result = safe_calculate(bad)
            check(f"отклонено: {bad}", f"ВЫПОЛНЕНО ({result})", "исключение")
        except (CalcError, ZeroDivisionError):
            check(f"отклонено: {bad}", "исключение", "исключение")

    check("prepare: 'сколько будет 2 плюс 2'", prepare_expression("сколько будет 2 плюс 2"), "2 + 2")

    # ---------------- Разбор длительности ----------------
    section("Разбор длительности (исправлен баг с секундами)")
    duration_cases = [
        ("напомни через 5 минут", 300),
        ("таймер на 30 секунд", 30),
        ("через 10 секунд", 10),
        ("через час", 3600),
        ("через 2 часа", 7200),
        ("через полчаса", 1800),
        ("через полтора часа", 5400),
        ("через минуту", 60),
        ("поставь таймер на 90 секунд", 90),
    ]
    for phrase, expected in duration_cases:
        check(phrase, parse_duration(phrase), expected)

    # ---------------- Роутинг команд ----------------
    section("Роутинг команд (исправлен приоритет)")
    pyatnitsa = Pyatnitsa(mode="text", enable_tts=False)

    routing_cases = [
        # Главный баг: «выключи компьютер» уходило в громкость.
        ("выключи компьютер", "shutdown"),
        ("выключи звук", "volume_mute"),
        ("сделай громче", "volume_up"),
        ("сделай тише", "volume_down"),
        ("включи звук", "volume_unmute"),
        # «час» не должен перехватывать напоминания.
        ("напомни через час позвонить маме", "reminder"),
        ("который час", "time"),
        # «сейчас» содержит «час», но это не время.
        ("посчитай два плюс два", "calc"),
        ("какая погода в Москве", "weather"),
        ("погода", "weather"),
        ("перезагрузи компьютер", "reboot"),
        ("заблокируй экран", "lock"),
        ("закрой окно", "close_window"),
        ("сверни окно", "minimize"),
        ("сделай скриншот", "screenshot"),
        # «Скинь» и «сделай» — разные команды: отправить и снять.
        ("сделай скрин", "screenshot"),
        ("скинь скрин", "screenshot_send"),
        ("скинь скриншот", "screenshot_send"),
        ("отправь на телефон", "screenshot_send"),
        # Что запущено и что происходит — с телефона это главный вопрос.
        ("что сейчас запущено", "running_apps"),
        ("что у меня запущено", "running_apps"),
        ("какие процессы запущены", "running_apps"),
        ("что происходит на компьютере", "screen_report"),
        ("что там у меня на компьютере", "screen_report"),
        ("какие окна открыты", "list_windows"),
        ("расскажи шутку", "joke"),
        ("выключись", "exit"),
        ("стоп", "media_pause"),
        ("следующий трек", "media_next"),
        ("что ты умеешь", "help"),
        ("привет", "greeting"),
        ("очисти корзину", "trash"),
        ("какое сегодня число", "date"),
        ("мои заметки", "note_read"),
        ("прочитай заметки", "note_read"),
        ("найди в интернете курс доллара", "search"),
        ("открой ютуб", "youtube"),
        ("открой терминал", "terminal"),
        ("яркость на 70", "brightness_set"),
        ("таймер на 5 минут", "timer"),
        ("брифинг", "briefing"),
        # Выключение ассистента. «Отключи» без уточнения — это про саму Пятницу,
        # а «отключи звук» по-прежнему про звук: совпадение длиннее, значит точнее.
        ("выключайся", "exit"),
        ("выключись", "exit"),
        ("отключайся", "exit"),
        ("отключись", "exit"),
        ("выключи", "exit"),
        ("отключи", "exit"),
        # ...но уточнение важнее короткого слова:
        ("выключи компьютер", "shutdown"),
        ("выключи звук", "volume_mute"),
        ("выключи интерфейс", "exit"),
        ("отключи интерфейсы", "exit"),
        ("выключи ассистента", "exit"),
        ("завершение работы", "shutdown"),
        ("заверши работу ассистента", "exit"),
        ("отмена выключения", "cancel_shutdown"),
        # Roblox Player и Roblox Studio — разные программы, команды тоже разные.
        ("запусти роблокс", "roblox"),
        ("открой роблокс", "roblox"),
        ("роблокс", "roblox"),
        ("запусти роблокс студио", "roblox_studio"),
        ("роблокс студио", "roblox_studio"),
        ("запусти стим", "steam"),
        # Утилиты о компьютере и мелкие помощники.
        ("повтори ответ", "repeat"),
        ("отмени последнюю задачу", "cancel_last_task"),
        ("сколько места на диске", "disk_space"),
        ("заряд батареи", "battery"),
        ("какой у меня ip", "ip_address"),
        ("сколько работает компьютер", "uptime"),
        ("сколько оперативной памяти", "memory"),
        ("выключи монитор", "monitor_off"),
        ("спящий режим", "sleep_mode"),
        ("подбрось монетку", "random_choice"),
        ("сгенерируй пароль", "password"),
        ("открой загрузки", "open_folder"),
        ("сведения о системе", "system_info"),
    ]
    for phrase, expected_intent in routing_cases:
        intent, alias = pyatnitsa.match_intent(phrase)
        got = intent.name if intent else None
        check(f"«{phrase}»", got, expected_intent)

    # ---------------- Падежи и окончания ----------------
    # Распознавание речи отдаёт фразу в произнесённой форме, а реестр хранит
    # один канонический вид. Раньше «закрой окна» и «выключи интерфейса»
    # уходили нейросети — со стороны это выглядело как «не понял простую
    # команду». Теперь слова сравниваются по основе (utils.stem_ru).
    section("Падежи и окончания")
    check("основа «окна»", stem_ru("окна"), "окн")
    check("основа «окно»", stem_ru("окно"), "окн")
    check("основа «закрой»", stem_ru("закрой"), stem_ru("закрою"))
    check("основа «громкости»", stem_ru("громкости"), stem_ru("громкость"))
    check("основа «интерфейса»", stem_ru("интерфейса"), stem_ru("интерфейс"))
    check("основа короткого слова не режется", stem_ru("час"), "час")
    check("«пока» не совпадает с «показать»",
          stem_matches(stem_ru("пока"), stem_ru("показать")), False)
    check("«время» совпадает с «времени»",
          stem_matches(stem_ru("время"), stem_ru("времени")), True)

    inflection_cases = [
        ("закрой окна", "close_window"),
        ("закрой все окна", "close_window"),
        ("закрой, пожалуйста, все окна", "close_window"),
        ("закрою окна", "close_window"),
        ("выключи интерфейса", "exit"),
        ("закрой интерфейс", "exit"),
        ("отключайся", "exit"),
        ("вырубайся", "exit"),
        ("прибавь громкости", "volume_up"),
        ("убавь громкости", "volume_down"),
        ("сделай погромче", "volume_up"),
        ("запусти роблокс студию", "roblox_studio"),
        ("выключи музыку", "media_pause"),
        ("сколько на часах", "time"),
        ("погаси дисплей", "monitor_off"),
        ("разбуди через 10 минут", "reminder"),
        # Фраза не должна «притягиваться» за уши к похожей команде.
        ("закрой дверь", None),
        ("включи свет", None),
        ("открой холодильник", None),
        ("сколько стоит билет", None),
        ("что такое квантовая физика", None),
    ]
    for phrase, expected_intent in inflection_cases:
        intent, _alias = pyatnitsa.match_intent(phrase)
        check(f"«{phrase}»", intent.name if intent else None, expected_intent)

    # ---------------- Прощания совпадают только целиком ----------------
    # «хорошо спать» однажды выключило ассистента: короткий синоним «спать»
    # находился внутри обычного предложения, и разговор обрывался. Теперь
    # «пока», «спать», «бай» понимаются только как целая фраза
    # (см. WEAK_FAREWELLS), а живая речь покрыта длинными формами.
    section("Прощания не выключают посреди фразы")
    farewell_phrases = ["спать", "пока", "бай", "иди спать", "бай бай",
                        "ну пока", "ладно пока", "пока пока"]
    for phrase in farewell_phrases:
        intent, _alias = pyatnitsa.match_intent(phrase)
        check(f"«{phrase}» выключает", intent.name if intent else None, "exit")

    not_farewell = ["хорошо спать", "я хочу спать", "мне пора спать",
                    "во сколько мне спать", "пока не знаю", "пока что подожди",
                    "я не хочу спать"]
    for phrase in not_farewell:
        intent, _alias = pyatnitsa.match_intent(phrase)
        check(f"«{phrase}» не выключает", intent.name if intent else None, None)

    # ---------------- Чужая раскладка ----------------
    # Частая беда: забыли переключить язык и набрали «gjrf» вместо «пока».
    # Пользователь на этом уже спотыкался: фраза уходила в нейросеть.
    section("Команда, набранная в английской раскладке")
    layout_cases = [
        ("gjrf", "пока", "exit"),
        ("rjnjhsq xfc", "который час", "time"),
        ("pfvjkxb", "замолчи", "volume_mute"),
        ("uhjvxt", "громче", "volume_up"),
        ("gjujlf", "погода", "weather"),
    ]
    for typed, meant, expected in layout_cases:
        intent, _alias = pyatnitsa.match_intent(typed)
        check(f"«{typed}» = «{meant}»", intent.name if intent else None, expected)

    intent, _alias = pyatnitsa.match_intent("open chrome")
    check("английское название программы не ломается",
          intent.name if intent else None, "browser")
    check("бессмыслица латиницей остаётся без команды",
          pyatnitsa.match_intent("hello")[0], None)

    # ---------------- Обработчики команд ----------------
    # Каждая команда из реестра обязана иметь метод-обработчик: без него фраза
    # молча уходит в LLM. Именно так «повтори ответ» и «отмени последнюю задачу»
    # однажды перестали работать — реестр их знал, а обработчиков не было.
    section("У каждой команды реестра есть обработчик")
    missing_handlers = [
        intent.name for intent in pyatnitsa_core.INTENTS
        if not callable(getattr(Pyatnitsa, intent.handler, None))
    ]
    check("все обработчики из INTENTS существуют", missing_handlers, [])
    check("у каждой команды есть хотя бы один синоним",
          all(intent.aliases for intent in pyatnitsa_core.INTENTS), True)
    check("имена команд в реестре уникальны",
          len({intent.name for intent in pyatnitsa_core.INTENTS}), len(pyatnitsa_core.INTENTS))

    # ---------------- Коллизии фраз ----------------
    # Главный сторож реестра: каждая формулировка обязана попадать в СВОЮ
    # команду. Проверка ловит и новую фразу, которая перехватила старую, и
    # старую, которую переписали «чтобы убрать коллизию». Виновата всегда
    # новая фраза, поэтому чинят её, а не соседей.
    section("Фразы не перехватывают друг друга")
    collisions = {phrase: intent.name
                  for intent in INTENTS for phrase in intent.aliases
                  if pyatnitsa.match_intent(phrase)[0] is not intent}
    check("фразы не перехватывают друг друга", collisions, {})
    phrase_total = sum(len(intent.aliases) for intent in INTENTS)
    check("реестр не потерял старые формулировки", phrase_total >= 1633, True)

    # ---------------- Музыка по названию ----------------
    # Поиск трека проверяется без сети: страница подменяется строкой, а
    # загрузка — функцией. Иначе тест зависел бы от YouTube и от интернета.
    section("Музыка по названию")
    check("запрос кодируется в адресе поиска",
          "search_query=%D0%B4%D1%83+%D1%85%D0%B0%D1%81%D1%82" in music.search_url("ду хаст"),
          True)
    check("кавычки и вежливость из названия убраны",
          music.clean_query("«Ду хаст», пожалуйста"), "Ду хаст")
    page = ('<script>var ytInitialData = {"contents":[{"videoRenderer":{'
            '"videoId":"W3q8Od5qJio","title":{"runs":[{"text":'
            '"Rammstein - Du Hast (Official 4K Video)"}]}}}]};</script>')
    track = music.parse_track(page)
    check("первый трек разобран",
          (track.video_id, track.title) if track else None,
          ("W3q8Od5qJio", "Rammstein - Du Hast (Official 4K Video)"))
    check("ссылка ведёт на ролик",
          track.url if track else None,
          "https://www.youtube.com/watch?v=W3q8Od5qJio")
    check("пустая страница — трека нет", music.parse_track("<html></html>"), None)
    music.reset_cache()
    check("сеть молчит — трек не найден",
          music.resolve("что угодно", fetch=lambda url, timeout: ""), None)
    music.reset_cache()
    found = music.resolve("ду хаст", fetch=lambda url, timeout: page)
    check("поиск можно подменить в тесте",
          found.video_id if found else None, "W3q8Od5qJio")
    # Кэш уже заполнен предыдущей проверкой — play_url не пойдёт в сеть.
    play_url, play_title = music.play_url("ду хаст")
    check("трек открывается сразу играющим", play_url.endswith("&autoplay=1"), True)
    check("название трека известно", play_title.startswith("Rammstein"), True)
    check("длинное название укорачивается для голоса",
          music.short_title("Rammstein - Du Hast (Official 4K Video)"),
          "Rammstein - Du Hast")
    yandex_url, yandex_title = music.play_url("молчат дома", service="yandex")
    check("Яндекс.Музыка открывает поиск",
          yandex_url.startswith("https://music.yandex.ru/search?text="), True)
    check("у поиска нет названия трека", yandex_title, "")
    music.reset_cache()

    section("Музыка и нейрофишки: команды")
    tricks = Pyatnitsa(mode="text", enable_tts=False)
    played: list = []
    tricks.actions.play_music = (lambda query, reason="":
                                 played.append(query) or "[музыка]")
    tricks.actions.media_key = lambda code: played.append("клавиша")
    tricks.process("включи песню ду хаст", channel="api")
    check("название песни доходит до браузера", played[-1], "ду хаст")
    tricks.process("включи песню группы рамштайн", channel="api")
    check("слово «группы» в название не попадает", played[-1], "рамштайн")
    tricks.process("включи музыку", channel="api")
    check("«включи музыку» — это клавиша play, а не поиск", played[-1], "клавиша")
    tricks.process("включи музыку рамштайн", channel="api")
    check("название после «включи музыку» тоже играет", played[-1], "рамштайн")
    tricks.process("включи эси диси", channel="api")
    check("«включи <исполнитель>» без слова «песня» играет", played[-1], "эси диси")
    tricks.brain.ask = lambda text, **kwargs: "[модель]"
    check("«включи свет» не превращается в песню",
          tricks.process("включи свет", channel="api"), "[модель]")
    tricks.brain.ask = lambda text, **kwargs: "Rammstein — Du Hast"
    tricks.process("включи что-нибудь", channel="api")
    check("под настроение играет выбор модели", played[-1], "Rammstein — Du Hast")
    tricks.brain.ask = lambda text, **kwargs: "Извините, не могу подобрать"
    tricks.process("включи что-нибудь", channel="api")
    check("отговорка модели заменяется готовым запросом",
          "playlist" in played[-1] or "lofi" in played[-1], True)

    tricks.brain.ask = lambda text, **kwargs: "Он висит на стене.\nОтвет: часы"
    check("загадка читается без ответа",
          tricks.process("загадай загадку", channel="api"), "Он висит на стене.")
    check("ответ выдаётся отдельной командой",
          tricks.process("скажи ответ", channel="api"), "Ответ: часы.")
    tricks.brain.ask = lambda text, **kwargs: "Что это? Ответ: гроб"
    check("ответ в той же строке тоже прячется",
          tricks.process("загадай загадку", channel="api"), "Что это?")
    check("и выдаётся по команде",
          tricks.process("скажи ответ", channel="api"), "Ответ: гроб.")
    tricks.brain.ask = lambda text, **kwargs: "Просто загадка без ответа."
    tricks.process("загадай загадку", channel="api")
    check("загадка без ответа — честный отказ",
          tricks.process("скажи ответ", channel="api"),
          "Ответа у меня нет, сэр: эта загадка пришла без ответа.")
    prompts: list = []
    tricks.brain.ask = lambda text, **kwargs: prompts.append(text) or "готово"
    tricks.process("сочини стих про осень", channel="api")
    check("тема стиха попадает в промпт", "Тема: осень." in prompts[-1], True)
    tricks.process("расскажи шутку про кота", channel="api")
    check("шутка с темой уходит модели", "про кота" in prompts[-1], True)
    tricks.brain.ask = lambda text, **kwargs: "Кот и программист"
    check("шутка без темы остаётся из банка",
          tricks.process("расскажи шутку", channel="api") in ResponseBank._responses["joke"],
          True)
    check("промпт запрещает врать о действиях",
          "не говори, что уже включила" in config.LLM_SYSTEM_PROMPT, True)
    check("загадка без вопроса об ответе не выдумывает ответ",
          Pyatnitsa(mode="text", enable_tts=False).process("скажи ответ", channel="api"),
          "Я ещё не загадывала загадку, сэр. Скажите «загадай загадку» — "
          "и я спрячу ответ.")

    # ---------------- A1: «что ты услышала» ----------------
    section("A1: что ты услышала")
    heard_assistant = Pyatnitsa(mode="text", enable_tts=False)
    check("без реплик отвечает честно",
          heard_assistant.process("что ты услышала", channel="api"),
          "Пока ничего не слышала, сэр.")
    heard_assistant.process("который час", channel="api")
    check("называет фразу и команду",
          heard_assistant.process("что ты услышала", channel="api"),
          "Услышала: «который час». Команда: time.")
    heard_assistant.brain.ask = lambda text, **kwargs: "потому что рассеивается"
    heard_assistant.process("почему небо синее", channel="api")
    check("без команды говорит, что ответила сама",
          heard_assistant.process("что ты услышала", channel="api"),
          "Услышала: «почему небо синее». Команды не нашла, ответила сама.")
    check("«что ты сказала» не уходит в повтор ответа",
          pyatnitsa.match_intent("что ты сказала")[0].name, "what_heard")

    # ---------------- A2: тихие часы ----------------
    section("A2: тихие часы")
    check("интервал через полночь разобран",
          parse_quiet_span("23:00-08:00"), ((23, 0), (8, 0)))
    check("битый интервал не разбирается", parse_quiet_span("23-8"), None)
    check("битый интервал не глушит ассистента",
          parse_quiet_span("битое"), None)
    quiet_state = (config.QUIET_HOURS_ENABLED, config.QUIET_HOURS)
    try:
        config.QUIET_HOURS_ENABLED = True
        config.QUIET_HOURS = "23:00-08:00"
        check("23:30 — тихо", in_quiet_hours(datetime(2026, 11, 21, 23, 30)), True)
        check("12:00 — не тихо", in_quiet_hours(datetime(2026, 11, 21, 12, 0)), False)
        config.QUIET_HOURS = "22:00-06:00"
        check("02:00 при интервале 22:00-06:00 — тихо",
              in_quiet_hours(datetime(2026, 11, 21, 2, 0)), True)
        config.QUIET_HOURS = "08:00-08:00"
        check("пустой интервал не глушит",
              in_quiet_hours(datetime(2026, 11, 21, 8, 0)), False)
        config.QUIET_HOURS = "23:00-08:00"
        # Для проверок «прямо сейчас» нужен интервал, накрывающий текущее
        # время: тест не должен зависеть от того, когда его запустили.
        config.QUIET_HOURS = "00:00-23:59"
        quiet_reply = pyatnitsa.process("который час", channel="api")
        check("в тихий час ответ помечен", quiet_reply.endswith("(тихий режим)"), True)
        # Поток озвучки намеренно не поднимаем (_running=True): проверяем
        # только решение say, а не звук в колонках.
        quiet_speaker = tts.Speaker(enabled=True)
        quiet_speaker._running = True
        check("в тихий час озвучка подавлена",
              quiet_speaker.say("проверка"), False)
        check("озвучку можно вернуть принудительно",
              quiet_speaker.say("проверка", force=True), True)
    finally:
        config.QUIET_HOURS_ENABLED, config.QUIET_HOURS = quiet_state
    check("тихий режим выключен по умолчанию", quiet_state[0], False)
    quiet_assistant = Pyatnitsa(mode="text", enable_tts=False)
    check("«верни голос» снимает режим",
          "выключен" in quiet_assistant.process("верни голос", channel="api"), True)
    check("режим действительно снят", config.QUIET_HOURS_ENABLED, False)
    check("«тихий режим» включает режим",
          "включён" in quiet_assistant.process("тихий режим", channel="api"), True)
    config.QUIET_HOURS_ENABLED = False

    # ---------------- A3: окно по имени ----------------
    section("A3: переключение окна по имени")
    window_actions = actions.Actions()
    fake_windows = [(11, "Google Chrome"), (22, "Telegram — Иван"),
                    (33, "Новая вкладка - Google Chrome")]
    activated: list = []
    window_actions._window_handles = lambda: fake_windows
    window_actions._activate_window = lambda hwnd: activated.append(hwnd) or True
    check("«хром» находит окно Chrome",
          window_actions.focus_window("хром"), "Вывела вперёд: «Google Chrome».")
    check("активировано именно найденное окно", activated, [11])
    check("«телеграм» находит окно Telegram",
          window_actions.focus_window("телеграм"), "Вывела вперёд: «Telegram — Иван».")
    refusal = window_actions.focus_window("абракадабра")
    check("неизвестное имя — отказ, а не Alt-Tab",
          refusal.startswith("Не вижу окна с «абракадабра»"), True)
    check("в отказе перечислены открытые окна", "Telegram — Иван" in refusal, True)
    window_actions._activate_window = lambda hwnd: False
    check("отказ Windows не выдаётся за успех",
          window_actions.focus_window("хром").startswith("Не смогла вывести окно"), True)
    check("«переключи окно» остаётся Alt-Tab",
          pyatnitsa.match_intent("переключи окно")[0].name, "switch_app")

    # ---------------- A4: поиск по заметкам ----------------
    section("A4: поиск по заметкам")
    notes_state = config.NOTES_FILE
    notes_dir = Path(tempfile.mkdtemp(prefix="pyatnitsa-notes-"))
    try:
        notes_file = notes_dir / "notes.txt"
        notes_file.write_text(
            "[2026-11-12 10:00] заменить шины\n"
            "[2026-11-03 09:00] купить хлеб\n"
            "[2026-11-15 10:00] помыть машину\n",
            encoding="utf-8")
        config.NOTES_FILE = notes_file
        search = actions.Actions()
        check("заметка находится по «шины»",
              search.search_notes("шины"), [("2026-11-12 10:00", "заменить шины")])
        check("падеж «шинах» тоже находится",
              search.search_notes("шинах"), [("2026-11-12 10:00", "заменить шины")])
        check("«про шины» не мешает поиску",
              search.search_notes("про шины"), [("2026-11-12 10:00", "заменить шины")])
        check("«машина» не путается с «шинами»",
              search.search_notes("машина"), [("2026-11-15 10:00", "помыть машину")])
        check("пустой запрос ничего не находит", search.search_notes(""), [])
        check("пустой запрос переспрашивает",
              pyatnitsa.process("найди в заметках", channel="api"),
              "Что искать в заметках, сэр?")
        check("поиск отвечает по-русски",
              pyatnitsa.process("что я записывал про шины", channel="api"),
              "Нашла 1 заметку: 12 ноября — заменить шины.")
        check("«что я записывал» остаётся чтением заметок",
              pyatnitsa.match_intent("что я записывал")[0].name, "note_read")
        big_notes = notes_dir / "big.txt"
        big_notes.write_text(
            "\n".join(f"[2026-01-01 10:00] запись номер {i} про всякое разное"
                      for i in range(10000)), encoding="utf-8")
        config.NOTES_FILE = big_notes
        started = time.perf_counter()
        search.search_notes("шины")
        elapsed_ms = (time.perf_counter() - started) * 1000
        print(f"         10 000 строк заметок: поиск {elapsed_ms:.1f} мс")
        check("10 000 строк ищутся быстрее 50 мс", elapsed_ms < 50, True)
        config.NOTES_FILE = notes_dir / "нет-такого.txt"
        check("без файла — та же реплика, что у чтения заметок",
              pyatnitsa.process("найди в заметках пароль", channel="api")
              in ResponseBank._responses["note_empty"], True)
    finally:
        config.NOTES_FILE = notes_state

    # ---------------- A5: PIN на разрушительные команды ----------------
    section("A5: код на разрушительные команды")
    guard_state = (config.GUARD_PIN, list(config.GUARD_INTENTS))
    try:
        check("код прописью разбирается",
              Pyatnitsa._pin_digits("четыре восемь два один"), "4821")
        check("код десятками разбирается",
              Pyatnitsa._pin_digits("сорок восемь двадцать один"), "4821")
        check("код цифрами разбирается", Pyatnitsa._pin_digits("код 4821"), "4821")
        # Пустой код — защиты нет: поведение обязано остаться прежним.
        config.GUARD_PIN = ""
        free = Pyatnitsa(mode="text", enable_tts=False)
        free.actions.shutdown = lambda: "ВЫКЛЮЧАЮ"
        check("без кода команда выполняется сразу",
              free.process("выключи компьютер", channel="api"), "ВЫКЛЮЧАЮ")

        config.GUARD_PIN = "4821"
        guarded = Pyatnitsa(mode="text", enable_tts=False)
        guarded.actions.shutdown = lambda: "ВЫКЛЮЧАЮ"
        guarded.actions.empty_trash = lambda: "КОРЗИНА"
        check("с кодом команда ждёт подтверждения",
              guarded.process("выключи компьютер", channel="api"), "Назовите код, сэр.")
        check("неверный код считается",
              guarded.process("один два три четыре", channel="api"),
              "Неверный код, сэр. Осталось 2 попытки.")
        check("верный код выполняет отложенную команду",
              guarded.process("четыре восемь два один", channel="api"), "ВЫКЛЮЧАЮ")
        check("после выполнения ожидание снято", guarded._pending_guard, None)
        check("код не попал в «что ты услышала»",
              "4821" in (guarded._last_heard or ""), False)
        check("«отмени выключение» проходит без кода",
              "отмен" in guarded.process("отмена выключения", channel="api").lower(), True)

        lock = Pyatnitsa(mode="text", enable_tts=False)
        lock.actions.shutdown = lambda: "ВЫКЛЮЧАЮ"
        lock.process("выключи компьютер", channel="api")
        for _attempt in range(3):
            last = lock.process("один два", channel="api")
        check("три неверных кода — блокировка",
              last.startswith("Слишком много неверных попыток"), True)
        check("блокировка называет срок", "5 минут" in last, True)
        blocked = lock.process("выключи компьютер", channel="api")
        check("в блокировке команда не выполняется",
              blocked.startswith("Подтверждение заблокировано"), True)

        compound = Pyatnitsa(mode="text", enable_tts=False)
        compound.actions.shutdown = lambda: "ВЫКЛЮЧАЮ"
        compound.actions.empty_trash = lambda: "КОРЗИНА"
        check("составная команда просит код один раз",
              compound.process("выключи компьютер и почисти корзину", channel="api"),
              "Назовите код, сэр.")
        check("после кода выполняются все части",
              compound.process("4821", channel="api"), "ВЫКЛЮЧАЮ КОРЗИНА")
    finally:
        config.GUARD_PIN, config.GUARD_INTENTS = guard_state

    # ---------------- B1: повторяющиеся напоминания ----------------
    section("B1: повторяющиеся напоминания")
    reminders_state = config.REMINDERS_FILE
    reminders_dir = Path(tempfile.mkdtemp(prefix="pyatnitsa-reminders-"))
    try:
        config.REMINDERS_FILE = reminders_dir / "reminders.json"
        repeat_assistant = Pyatnitsa(mode="text", enable_tts=False)
        check("«каждый день в 9» — daily",
              repeat_assistant.process("напоминай каждый день в 9:00 пить таблетки",
                                       channel="api").startswith("Записал"), True)
        daily = [item for item in repeat_assistant.scheduler._items.values()
                 if item.get("repeat")]
        check("время и вид повтора разобраны",
              (daily[0]["repeat"]["kind"], daily[0]["repeat"]["at"]), ("daily", "09:00"))
        check("текст напоминания очищен от служебных слов",
              daily[0]["text"], "пить таблетки")

        friday_assistant = Pyatnitsa(mode="text", enable_tts=False)
        friday_assistant.process("напоминай каждую пятницу в 18:00 отчёт", channel="api")
        friday = [item for item in friday_assistant.scheduler._items.values()
                  if item.get("repeat")]
        check("«каждую пятницу» — день 5", friday[0]["repeat"]["days"], [5])
        check("«пятница» внутри фразы не съедается как обращение",
              "пятниц" in friday_assistant.scheduler.list_items(), True)

        weekday_assistant = Pyatnitsa(mode="text", enable_tts=False)
        weekday_assistant.process("напоминай по будням в 8:30 зарядка", channel="api")
        weekday = [item for item in weekday_assistant.scheduler._items.values()
                   if item.get("repeat")]
        check("«по будням» — пять дней", weekday[0]["repeat"]["days"], [1, 2, 3, 4, 5])

        interval_assistant = Pyatnitsa(mode="text", enable_tts=False)
        interval_assistant.process("напоминай каждые 30 минут пить воду", channel="api")
        interval = [item for item in interval_assistant.scheduler._items.values()
                    if item.get("repeat")]
        check("«каждые 30 минут» — интервал", interval[0]["repeat"]["every_sec"], 1800.0)

        # Срабатывание проверяем на пятисекундном интервале, а не на сутках.
        said: list = []
        recurring = Scheduler(speak_fn=said.append, notify_fn=lambda *_: None)
        recurring.add_recurring_reminder("тест", {"kind": "interval", "every_sec": 5})
        time.sleep(6)
        check("повтор сработал", said, ["Сэр, напоминаю: тест"])
        check("задача осталась в списке", recurring.count, 1)
        left = list(recurring._items.values())[0]["due_at"] - time.time()
        check("следующее срабатывание пересчитано", 0 < left <= 5.5, True)
        check("в списке виден ритм", "каждые 5 секунд" in recurring.list_items(), True)
        check("«отмени все» убирает и повторяющиеся",
              "Отменил 1" in recurring.cancel_all() and recurring.count == 0, True)
        recurring.stop_all()

        config.REMINDERS_FILE.write_text(json.dumps([{
            "id": "reminder-1-1", "kind": "reminder", "text": "таблетки",
            "label": None, "due_at": time.time() - 3600,
            "created_at": time.time() - 7200,
            "repeat": {"kind": "daily", "at": "09:00"},
        }], ensure_ascii=False), encoding="utf-8")
        after_restart: list = []
        restored_scheduler = Scheduler(speak_fn=after_restart.append,
                                       notify_fn=lambda *_: None)
        check("после перезапуска задача на месте", restored_scheduler.restore(), 1)
        check("пропущенное названо один раз",
              after_restart, ["Пока я спала, пропустила: таблетки."])
        item = list(restored_scheduler._items.values())[0]
        check("время пересчитано на будущее", item["due_at"] > time.time(), True)
        check("повтор сохранился", item["repeat"]["kind"], "daily")
        restored_scheduler.stop_all()
    finally:
        config.REMINDERS_FILE = reminders_state

    # ---------------- B2: отправка в Telegram ----------------
    section("B2: отправка в Telegram")
    # Длинный текст Telegram не принимает целиком: проверяем нарезку, а не
    # живой чат — сеть в самопроверке недоступна.
    long_text = "а" * 9000
    chunks = telegram_bot.split_message(long_text)
    check("длинный текст режется на части", len(chunks) >= 3, True)
    check("каждая часть влезает в лимит",
          max(len(part) for part in chunks) <= telegram_bot.TELEGRAM_MAX_MESSAGE_LEN, True)
    check("нарезка не теряет символы", "".join(chunks), long_text)
    check("пустой текст не отправляется",
          telegram_bot.TelegramBridge(handler=lambda _t: "").send_text("   "), False)
    check("несуществующий файл не отправляется",
          telegram_bot.TelegramBridge(handler=lambda _t: "").send_document(
              "нет-такого-файла.txt"), False)

    class _FakeBridge:
        """Мост-заглушка: запоминает отправленное и не трогает сеть."""

        def __init__(self, ok=True):
            self.running = True
            self.ok = ok
            self.texts: list = []
            self.documents: list = []

        def send_text(self, text):
            self.texts.append(text)
            return self.ok

        def send_document(self, path, caption=""):
            # Как настоящий мост: пропавший файл не отправляется.
            if not Path(path).exists():
                return False
            self.documents.append(path)
            return self.ok

    offline = Pyatnitsa(mode="text", enable_tts=False)
    check("без токена честно говорит, что не настроен",
          offline.process("отправь в телеграм", channel="api"),
          "Телеграм не настроен, сэр: нет токена или списка пользователей.")

    sender = Pyatnitsa(mode="text", enable_tts=False)
    bridge = _FakeBridge()
    sender.telegram = bridge
    sender.actions.clipboard_raw = lambda: ""
    check("пустой буфер не отправляется",
          sender.process("отправь в телеграм", channel="api"),
          "В буфере пусто, сэр.")
    sender.actions.clipboard_raw = lambda: "текст из буфера"
    check("буфер уходит в телеграм",
          sender.process("отправь в телеграм", channel="api"),
          "Отправила в Телеграм.")
    check("отправлен именно буфер", bridge.texts, ["текст из буфера"])

    notes_state = config.NOTES_FILE
    notes_dir = Path(tempfile.mkdtemp(prefix="pyatnitsa-tg-"))
    try:
        notes_file = notes_dir / "notes.txt"
        notes_file.write_text(
            "\n".join(f"[2026-11-{i:02d} 10:00] заметка {i}" for i in range(1, 26)),
            encoding="utf-8")
        config.NOTES_FILE = notes_file
        bridge.texts.clear()
        check("заметки уходят в телеграм",
              sender.process("отправь заметки в телеграм", channel="api"),
              "Отправила в Телеграм 20 последних заметок.")
        check("ушли только последние двадцать",
              len(bridge.texts[0].splitlines()), 20)
        check("самая свежая заметка в отправленном", "заметка 25" in bridge.texts[0], True)
        notes_file.write_text("   \n\n", encoding="utf-8")
        check("пустые заметки — та же реплика, что у чтения",
              sender.process("отправь заметки в телеграм", channel="api")
              in ResponseBank._responses["note_empty"], True)
        config.NOTES_FILE = notes_dir / "нет-такого.txt"
        check("без файла заметок тоже честный ответ",
              sender.process("отправь заметки в телеграм", channel="api")
              in ResponseBank._responses["note_empty"], True)
    finally:
        config.NOTES_FILE = notes_state

    check("без найденного файла переспрашивает",
          sender.process("отправь файл в телеграм", channel="api").startswith(
              "Какой файл отправить, сэр?"), True)
    sent_file = notes_dir / "отчёт.txt"
    sent_file.write_text("данные", encoding="utf-8")
    sender._last_found_file = sent_file
    check("найденный файл уходит в телеграм",
          sender.process("отправь файл в телеграм", channel="api"),
          "Отправила файл в Телеграм.")
    check("отправлен именно найденный файл", bridge.documents, [sent_file])
    sender._last_found_file = notes_dir / "исчез.txt"
    check("пропавший файл не выдаётся за отправленный",
          sender.process("отправь файл в телеграм", channel="api").startswith(
              "Не смогла отправить файл"), True)

    silent = Pyatnitsa(mode="text", enable_tts=False)
    silent.telegram = _FakeBridge(ok=False)
    silent.actions.clipboard_raw = lambda: "текст"
    check("неудачная отправка не выдаётся за успех",
          silent.process("отправь в телеграм", channel="api"),
          "Мне ещё никто не писал в Телеграм — отправлять некуда.")
    check("путь последнего файла живёт в actions",
          hasattr(actions.Actions(), "last_found_file"), True)
    check("«скинь скрин» остаётся снимком экрана",
          pyatnitsa.match_intent("скинь скрин")[0].name, "screenshot_send")

    # ---------------- C1: сценарии ----------------
    section("C1: сценарии")
    scenarios_state = config.SCENARIOS_FILE
    scenarios_dir = Path(tempfile.mkdtemp(prefix="pyatnitsa-scenarios-"))
    try:
        config.SCENARIOS_FILE = scenarios_dir / "scenarios.json"
        check("файла сценариев ещё нет", config.SCENARIOS_FILE.exists(), False)
        check("примеры совпадают с обещанными в файле настроек",
              scenarios.DEFAULT_SCENARIOS,
              {"работа": ["открой вскод", "открой телеграм", "громкость на 40"],
               "кино": ["громкость на 70", "выключи монитор"]})
        check("файл создаётся при первом обращении",
              sorted(scenarios.load()), ["кино", "работа"])
        check("созданный файл на месте", config.SCENARIOS_FILE.exists(), True)
        check("сценарий не может длиться больше минуты",
              scenarios.SCENARIO_TIME_LIMIT_SEC, 60.0)

        # Имена разбираются до падежа: «работы», «рабочий режим» и «рабочее
        # место» — один и тот же сценарий.
        names = scenarios.load()
        for phrase, expected in (("режим работа", "работа"),
                                 ("включи режим работы", "работа"),
                                 ("собери рабочее место", "работа"),
                                 ("включи рабочий режим", "работа"),
                                 ("настройся на работу", "работа"),
                                 ("сценарий кино", "кино"),
                                 ("переключись в режим кино", "кино"),
                                 ("собери кино", "кино")):
            check(f"«{phrase}» — сценарий {expected}",
                  scenarios.name_from_phrase(phrase, names), expected)
        check("неизвестное имя не выдумывается",
              scenarios.name_from_phrase("режим учебы", names), "")
        check("служебные слова не становятся именем",
              scenarios.name_from_phrase("запусти сценарий", names), "")

        # Шаги сценария подменяем на безобидные: самопроверка не должна
        # открывать программы и крутить громкость на машине владельца.
        config.SCENARIOS_FILE.write_text(json.dumps({
            "работа": ["который час", "какое сегодня число", "который час"],
            "кино": ["который час", "абракадабра"],
            "вложенный": ["режим работа", "который час"],
        }, ensure_ascii=False), encoding="utf-8")
        scenario_assistant = Pyatnitsa(mode="text", enable_tts=False)
        check("все шаги выполнены",
              scenario_assistant.process("режим работа", channel="api"),
              "Готово: 3 из 3.")
        check("шаг с опечаткой назван честно",
              scenario_assistant.process("сценарий кино", channel="api"),
              "1 из 2, не поняла: «абракадабра»")
        check("вложенный сценарий не выполняется",
              scenario_assistant.process("режим вложенный", channel="api"),
              "1 из 2, не поняла: «режим работа»")
        check("«сценарий сценарий» — отказ без рекурсии",
              scenario_assistant.process("сценарий сценарий", channel="api")
              .startswith("Такого сценария нет"), True)
        check("чужое имя не запускает первый попавшийся сценарий",
              scenario_assistant.process("режим учебы", channel="api"),
              "Такого сценария нет, сэр. Знаю: работа, кино, вложенный.")
        check("список сценариев называет шаги",
              scenario_assistant.process("какие есть сценарии", channel="api")
              .startswith("Сценарии, сэр: работа — 3 шага; кино — 2 шага"), True)

        # Ограничение по времени проверяем нулевым лимитом, а не ожиданием
        # минуты: важно, что оставшиеся шаги не выполняются.
        limit_state = scenarios.SCENARIO_TIME_LIMIT_SEC
        try:
            scenarios.SCENARIO_TIME_LIMIT_SEC = 0.0
            done, failed = scenarios.run(
                "работа", lambda step: f"[{step}]",
                steps=["который час", "какое сегодня число"])
            check("просроченный сценарий ничего не выполняет", done, [])
            check("просроченные шаги попадают в «не выполнено»",
                  failed, ["который час", "какое сегодня число"])
        finally:
            scenarios.SCENARIO_TIME_LIMIT_SEC = limit_state

        # Шаг, требующий PIN, останавливает сценарий: иначе следующие
        # команды съели бы введённый код.
        guard_state = (config.GUARD_PIN, list(config.GUARD_INTENTS))
        try:
            config.SCENARIOS_FILE.write_text(json.dumps(
                {"опасный": ["выключи компьютер", "который час"]},
                ensure_ascii=False), encoding="utf-8")
            config.GUARD_PIN = "4821"
            guarded_scenario = Pyatnitsa(mode="text", enable_tts=False)
            guarded_scenario.actions.shutdown = lambda: "ВЫКЛЮЧАЮ"
            check("сценарий с выключением просит код",
                  guarded_scenario.process("режим опасный", channel="api"),
                  "Назовите код, сэр. Сценарий «опасный» ждёт подтверждения.")
            check("код подтверждает только опасный шаг",
                  guarded_scenario.process("4821", channel="api"), "ВЫКЛЮЧАЮ")
        finally:
            config.GUARD_PIN, config.GUARD_INTENTS = guard_state

        config.SCENARIOS_FILE.write_text("{битый", encoding="utf-8")
        broken = scenario_assistant.process("режим работа", channel="api")
        check("битый файл назван битым",
              broken.startswith("Файл сценариев повреждён, сэр"), True)
        check("в отказе есть путь к файлу",
              str(config.SCENARIOS_FILE) in broken, True)
        check("битый файл не ломает список",
              scenario_assistant.process("какие есть сценарии", channel="api")
              .startswith("Файл сценариев повреждён, сэр"), True)

        config.SCENARIOS_FILE.write_text(json.dumps(
            {"пустой": [], "нормальный": ["который час"]}, ensure_ascii=False),
            encoding="utf-8")
        check("сценарий без шагов не считается рабочим",
              "пустой" in scenario_assistant.process("какие есть сценарии",
                                                    channel="api"), False)
        check("пустой файл не притворяется поломкой",
              scenario_assistant.process("режим нормальный", channel="api"),
              "Готово: 1 из 1.")
        config.SCENARIOS_FILE.write_text("{}", encoding="utf-8")
        check("пустой словарь — это «сценариев нет»",
              scenario_assistant.process("режим работа", channel="api"),
              f"Сценариев пока нет, сэр. Файл {config.SCENARIOS_FILE} пуст.")
    finally:
        config.SCENARIOS_FILE = scenarios_state

    # ---------------- C2: проверка обновлений ----------------
    section("C2: проверка обновлений")
    check("версия сравнивается по числам, а не по строкам",
          updates.compare_versions("3.10.0", "3.9.0"), 1)
    check("старая версия младше", updates.compare_versions("3.6.0", "3.7.0"), -1)
    check("хвостовой ноль не делает версию новее",
          updates.compare_versions("3.6", "3.6.0"), 0)
    check("префикс «v» не мешает", updates.compare_versions("v3.7.0", "3.6.0"), 1)
    check("версия раскладывается на числа",
          updates.version_tuple("v3.7.1"), (3, 7, 1))
    check("мусор не ломает сравнение", updates.compare_versions("", "3.7.0"), 0)

    update_state = (config.UPDATE_CHECK_FILE, config.APP_VERSION)
    update_dir = Path(tempfile.mkdtemp(prefix="pyatnitsa-updates-"))
    try:
        config.UPDATE_CHECK_FILE = update_dir / "update_check.json"
        config.APP_VERSION = "3.6.0"
        calls: list = []
        original_fetch = updates._fetch_release

        def fake_fetch(release):
            def fetch():
                calls.append(release)
                return release
            return fetch

        # Сеть в самопроверке недоступна и непредсказуема — подменяем запрос.
        updates._fetch_release = fake_fetch(
            {"version": "3.7.0", "url": "https://example.org/v3.7.0", "name": ""})
        check("новая версия — со ссылкой",
              updates.check(),
              "У вас 3.6.0, последняя 3.7.0. "
              "Скачать: https://example.org/v3.7.0")
        check("ответ лёг в кэш", config.UPDATE_CHECK_FILE.exists(), True)
        check("повторный вопрос не идёт в сеть", len(calls), 1)
        updates._fetch_release = fake_fetch(
            {"version": "3.6.0", "url": "https://example.org/v3.6.0", "name": ""})
        check("кэш перебивает сеть", updates.check(),
              "У вас 3.6.0, последняя 3.7.0. "
              "Скачать: https://example.org/v3.7.0")
        check("force спрашивает сеть заново",
              updates.latest_release(force=True)["version"], "3.6.0")
        check("равные версии — «последняя»", updates.check(),
              "У вас последняя версия, 3.6.0.")

        # Протухший кэш обязан перечитаться: сутки прошли.
        config.UPDATE_CHECK_FILE.write_text(json.dumps({
            "checked_at": time.time() - updates.CACHE_TTL_SEC - 60,
            "release": {"version": "9.9.9", "url": "u", "name": ""},
        }, ensure_ascii=False), encoding="utf-8")
        calls.clear()
        check("протухший кэш не используется", updates.latest_release()["version"],
              "3.6.0")
        check("протухший кэш перечитан из сети", len(calls), 1)

        updates._fetch_release = fake_fetch(None)
        config.UPDATE_CHECK_FILE.unlink()
        check("нет сети — честный отказ", updates.check(),
              "Не смогла проверить: нет связи.")
        check("ошибка сети не кэшируется", config.UPDATE_CHECK_FILE.exists(), False)

        updates._fetch_release = fake_fetch(
            {"version": "3.7.0", "url": "https://example.org/v3.7.0", "name": ""})
        check("команда отвечает тем же текстом",
              pyatnitsa.process("какая у тебя версия", channel="api"),
              "У вас 3.6.0, последняя 3.7.0. "
              "Скачать: https://example.org/v3.7.0")
        check("«проверь обновления» остаётся настройками Windows",
              pyatnitsa.match_intent("проверь обновления")[0].name, "settings")
        # Никакого автообновления: только чтение релиза и ссылка.
        source = inspect.getsource(updates)
        check("обновление не скачивается само",
              "urlretrieve" not in source and "subprocess" not in source, True)
        updates._fetch_release = original_fetch
    finally:
        config.UPDATE_CHECK_FILE, config.APP_VERSION = update_state

    # ---------------- Новые утилиты ----------------
    section("Утилиты: компьютер и мелочи")
    check("есть сведения о системе", hasattr(actions.Actions, "system_info"), True)
    check("есть свободное место на диске", hasattr(actions.Actions, "disk_space"), True)
    check("есть заряд батареи", hasattr(actions.Actions, "battery"), True)
    check("есть аптайм", hasattr(actions.Actions, "uptime"), True)
    check("есть локальный IP", hasattr(actions.Actions, "ip_address"), True)
    check("есть выключение монитора", hasattr(actions.Actions, "monitor_off"), True)
    check("есть спящий режим", hasattr(actions.Actions, "sleep_mode"), True)
    check("есть генератор пароля", hasattr(actions.Actions, "generate_password"), True)
    check("есть случайный выбор", hasattr(actions.Actions, "random_choice"), True)
    check("есть открытие папки", hasattr(actions.Actions, "open_common_folder"), True)

    # Случайный выбор и пароль считаются без обращения к системе — проверяем сами.
    check("монетка отвечает орлом или решкой",
          actions.Actions.random_choice("подбрось монетку") in ("Орёл!", "Решка!"), True)
    check("кубик даёт 1..6",
          actions.Actions.random_choice("брось кубик").startswith("Выпало "), True)
    check("число из диапазона",
          actions.Actions.random_choice("случайное число от 1 до 1"), "Случайное число: 1.")
    password = actions.Actions.generate_password()
    check("пароль длиной 16", len(password), 16)
    check("пароль без похожих символов",
          any(ch in password for ch in "lI1O0"), False)
    check("пароль заданной длины", len(actions.Actions.generate_password(24)), 24)
    check("длина пароля зажата снизу", len(actions.Actions.generate_password(2)), 8)
    check("место на диске непустое", bool(actions.Actions().disk_space()), True)
    check("память сообщает проценты", "процент" in actions.Actions.memory(), True)
    check("аптайм сообщает время", "работ" in actions.Actions.uptime(), True)
    check("локальный IP распознан", "IP-адрес" in actions.Actions.ip_address(), True)
    check("сводка о системе собирается", len(actions.Actions().system_info()) > 60, True)
    check("заряд батареи без отрицательных значений",
          "-1 " not in actions.Actions.battery(), True)

    # Русское склонение числительных — иначе ассистент говорит «51 процентов».
    section("Склонение числительных")
    check("1 процент", plural_ru(1, "процент", "процента", "процентов"), "процент")
    check("2 процента", plural_ru(2, "процент", "процента", "процентов"), "процента")
    check("4 процента", plural_ru(4, "процент", "процента", "процентов"), "процента")
    check("5 процентов", plural_ru(5, "процент", "процента", "процентов"), "процентов")
    check("11 процентов", plural_ru(11, "процент", "процента", "процентов"), "процентов")
    check("21 процент", plural_ru(21, "процент", "процента", "процентов"), "процент")
    check("51 процент", plural_ru(51, "процент", "процента", "процентов"), "процент")
    check("ноль процентов", plural_ru(0, "процент", "процента", "процентов"), "процентов")

    # ---------------- Новые команды ----------------
    # Мессенджеры, настройки, перевод единиц, проценты, даты, файлы и прочее.
    section("Новые команды: мессенджеры и система")
    check("есть запуск Telegram", hasattr(actions.Actions, "open_telegram"), True)
    check("есть запуск Discord", hasattr(actions.Actions, "open_discord"), True)
    check("есть поиск ярлыка в «Пуске»", hasattr(actions.Actions, "find_shortcut"), True)
    check("русское имя Telegram известно словарю",
          "телеграм" in actions.Actions.APP_SYNONYMS, True)
    check("ярлык ищется без исключения",
          actions.Actions.find_shortcut("телеграм") is None
          or actions.Actions.find_shortcut("телеграм").exists(), True)
    check("есть открытие настроек Windows", hasattr(actions.Actions, "open_settings"), True)
    check("настройки Bluetooth — отдельная страница",
          any(page == "ms-settings:bluetooth"
              for _keys, page, _name in windows_apps.SETTINGS_PAGES), True)
    check("есть сворачивание всех окон", hasattr(actions.Actions, "show_desktop"), True)
    check("есть проверка интернета", hasattr(actions.Actions, "check_internet"), True)
    check("проверка интернета отвечает строкой",
          isinstance(actions.Actions.check_internet(), str), True)

    section("Железо: процессор и батарея")
    # Односложные формы Vosk слышит чисто, а реестр их не знал: фраза
    # уходила в нейросеть вместо ответа.
    check("«батарея» — это battery",
          pyatnitsa.match_intent("батарея")[0].name, "battery")
    check("«зарядка» — это battery",
          pyatnitsa.match_intent("зарядка")[0].name, "battery")
    check("«какая зарядка батареи» — battery",
          pyatnitsa.match_intent("какая зарядка батареи")[0].name, "battery")
    check("«какой у меня процессор» — system_info",
          pyatnitsa.match_intent("какой у меня процессор")[0].name, "system_info")
    check("«сколько ядер» — system_info",
          pyatnitsa.match_intent("сколько ядер")[0].name, "system_info")
    check("в сводке о железе есть процессор",
          "ядер" in actions.Actions().processor(), True)

    section("Перевод единиц и проценты")
    converter = actions.Actions()
    check("километры в мили",
          "3,11" in converter.convert_units("переведи 5 километров в мили"), True)
    check("метры из километров",
          "3000" in converter.convert_units("сколько метров в 3 километрах"), True)
    check("килограммы в фунты",
          "22,05" in converter.convert_units("переведи 10 кг в фунты"), True)
    check("Цельсий в Фаренгейт",
          "68" in converter.convert_units("переведи 20 градусов в фаренгейты"), True)
    check("Фаренгейт в Цельсий",
          "20 градусов по Цельсию"
          in converter.convert_units("переведи 68 градусов фаренгейта в цельсий"), True)
    check("без чисел — подсказка",
          "Назовите число" in converter.convert_units("переведи"), True)

    # Валюты: раньше «переведи 10 долларов в рубли» попадало в конвертер
    # единиц и получало «назовите число и единицы», хотя и то и другое названо.
    check("доллар распознан", actions.Actions._currency_code("долларов"), "USD")
    check("рубль распознан", actions.Actions._currency_code("рублях"), "RUB")
    check("фунты без второй валюты — это единицы массы",
          converter._convert_money("10 фунтов в килограммы"), None)
    real_rates = converter._cbr_rates
    converter._cbr_rates = lambda: {"RUB": 1.0, "USD": 80.0, "EUR": 90.0}
    try:
        money = converter.convert_units("переведи 10 долларов в рубли")
        check("доллары в рубли по курсу", "800" in money and "рубл" in money, True)
        check("рубли в евро по курсу",
              "евро" in converter.convert_units("переведи 900 рублей в евро"), True)
        check("физические единицы не сломались",
              "3,11" in converter.convert_units("переведи 5 километров в мили"), True)
    finally:
        converter._cbr_rates = real_rates
    check("15 процентов от 2000",
          converter.percent_of("сколько будет 15 процентов от 2000").endswith("это 300."), True)
    check("скидка считается",
          "1700" in converter.percent_of("2000 минус 15 процентов"), True)
    check("проценты со знаком",
          "это 100." in converter.percent_of("20% от 500"), True)
    check("без процентов — подсказка",
          "Сколько процентов" in converter.percent_of("посчитай скидку"), True)

    section("Даты, файлы и выбор")
    check("дни до нового года считаются",
          "01.01" in converter.days_until("сколько дней до нового года"), True)
    check("дни до даты считаются",
          "08.03" in converter.days_until("сколько дней до 8 марта"), True)
    check("без даты — подсказка",
          "До чего считать" in converter.days_until("сколько дней осталось"), True)
    choice = converter.choose_between("выбери между пиццей и суши")
    check("выбор из двух вариантов",
          choice in ("Я бы выбрал «пиццей», сэр.", "Я бы выбрал «суши», сэр."), True)
    check("без вариантов — подсказка",
          "Назовите варианты" in converter.choose_between("выбери"), True)
    check("поиск файла отвечает строкой",
          isinstance(converter.find_file("договор"), str), True)

    section("Напоминание на конкретное время")
    check("время из «18:30»",
          Pyatnitsa._extract_clock_time("напомни в 18:30 позвонить"), (18, 30))
    check("время из «в 7 утра»",
          Pyatnitsa._extract_clock_time("разбуди в 7 утра"), (7, 0))
    check("вечер переводится в 24 часа",
          Pyatnitsa._extract_clock_time("напомни в 9 вечера"), (21, 0))
    check("интервал — не время суток",
          Pyatnitsa._extract_clock_time("напомни через 10 минут"), None)
    check("ожидание до завтра положительное",
          Pyatnitsa._seconds_until((23, 59)) > 0, True)

    section("Установка зависимостей")
    check("скрипт установки на месте",
          (config.BASE_DIR / "install_dependencies.py").exists(), True)
    check("ярлык установки на месте", (config.BASE_DIR / "install.bat").exists(), True)
    check("requirements упоминает wikipedia",
          "wikipedia" in (config.BASE_DIR / "requirements.txt").read_text("utf-8"), True)

    # ---------------- Составные команды ----------------
    section("Составные команды")
    compound_cases = [
        ("сделай громче и напомни через 5 минут позвонить маме", 2),
        ("какая погода и который час", 2),
        ("сверни окно и выключи звук", 2),
        ("таймер на 5 минут и расскажи шутку", 2),
        # Не должно делиться: вторая часть не является командой.
        ("включи музыку и танцуй", 0),
        ("объясни разницу между и или", 0),
        ("найди в интернете курс доллара и евро", 0),
        # «и» здесь часть самой команды выбора, а не разделитель команд —
        # иначе «дискордом» уехало бы в запуск Discord.
        ("выбери между телеграмом и дискордом", 0),
        # Обычная одиночная команда.
        ("который час", 0),
    ]
    for phrase, expected_parts in compound_cases:
        check(f"«{phrase}»", len(pyatnitsa._split_compound(phrase)), expected_parts)

    # ---------------- Извлечение города ----------------
    section("Извлечение города из фразы")
    city_cases = [
        ("какая погода в Москве", "москве"),
        ("погода в санкт-петербурге", "санкт-петербурге"),
        ("погода", ""),
        ("погода.", ""),
        ("погода в Минске.", "минске"),
        ("какая погода", ""),
        ("погода Москва", "москва"),
    ]
    for phrase, expected in city_cases:
        check(f"«{phrase}»", Pyatnitsa._extract_city(phrase), expected)

    # ---------------- Нормализация названия города ----------------
    # Геокодер не понимает падежи, а «Питер» трактует буквально
    # (находит деревню в Пермском крае). Проверяем обе ловушки.
    section("Нормализация города для геокодера")
    prep_cases = [
        ("в Москве", "москве"),
        ("на Кубе", "кубе"),
        ("Москва", "москва"),
        ("Набережные", "набережные"),   # «на» — часть названия, не предлог
        ("", ""),
    ]
    for phrase, expected in prep_cases:
        check(f"снять предлог «{phrase}»", _strip_preposition(phrase), expected)

    stem_cases = [
        ("москве", ("москв", "е")),
        ("казани", ("казан", "и")),
        ("питере", ("питер", "е")),
        ("москва", ("москва", None)),
    ]
    for phrase, expected in stem_cases:
        check(f"основа «{phrase}»", _city_stem(phrase), expected)

    alias_cases = [
        ("в Питере", "Санкт-Петербург"),
        ("питер", "Санкт-Петербург"),
        ("спб", "Санкт-Петербург"),
        ("в Санкт-Петербурге", "Санкт-Петербург"),
        ("мск", "Москва"),
        ("в Нижнем Новгороде", "Нижний Новгород"),
        ("в Ростове-на-Дону", "Ростов-на-Дону"),
        ("в Набережных Челнах", "Набережные Челны"),
        ("в Москве", None),
        ("в Казани", None),
    ]
    for phrase, expected in alias_cases:
        check(f"разговорное «{phrase}»", _city_alias(phrase), expected)

    # Ключевое правило: для разговорного названия канонический город идёт первым,
    # иначе при сетевой осечке «Питер» деградирует до деревни в Пермском крае.
    check("«в Питере»: канон первым",
          _city_candidates("в Питере")[0], "Санкт-Петербург")
    check("«в Москве»: без предлога",
          _city_candidates("в Москве")[0], "москве")
    check("«в Москве»: есть форма «москва»",
          "москва" in _city_candidates("в Москве"), True)

    # Сетевая осечка не должна «залипать» в кэше городов: иначе «Питер» до
    # перезапуска отвечал «не нашёл город», хотя сеть уже вернулась.
    geocoder = actions.Actions()
    lookups = []

    def _failing_lookup(name, *_args, **_kwargs):
        lookups.append(name)
        return None

    geocoder._lookup = _failing_lookup
    geocoder._geocode("Питер")
    geocoder._geocode("Питер")
    check("неудачный геокодер не кэширует город навсегда", len(lookups), 2)

    # ---------------- Текст напоминания ----------------
    section("Извлечение текста напоминания")
    reminder_cases = [
        ("напомни через 10 минут позвонить маме", "позвонить маме"),
        ("напомни через 5 минут выключить чайник", "выключить чайник"),
        ("напомни мне через 2 часа проверить почту", "проверить почту"),
    ]
    for phrase, expected in reminder_cases:
        check(f"«{phrase}»", pyatnitsa._extract_reminder_text(phrase), expected)

    # ---------------- Фильтрация распознавания (Sherpa-ONNX) ----------------
    section("Распознавание: артефакты, повторы и движок")

    class _SessionStub:
        """Сессия-заглушка: микрофон и модель не нужны, текст задан заранее."""

        def __init__(self, text):
            self.text = text

        def accept(self, _pcm):
            return ""

        def finalize(self):
            return self.text

        def reset(self):
            pass

    class _EngineStub(asr.BaseAsrEngine):
        """Движок-заглушка в общем контракте: проверяем Listener, а не модель."""

        name = "stub"
        title = "Stub"

        def __init__(self, text):
            super().__init__(_stub_spec(), 16000)
            self.text = text

        def _load(self):
            pass

        def create_session(self):
            return _SessionStub(self.text)

    def _stub_spec():
        return asr.ModelSpec(name="stub", url="", path=config.MODELS_DIR, required_files=())

    listener = Listener(engine=_EngineStub("какая погода"))
    check("достоверная речь проходит",
          listener.transcribe(np.array([1, 2], dtype=np.int16)), "какая погода")

    listener = Listener(engine=_EngineStub(""))
    check("тишина даёт пустую строку",
          listener.transcribe(np.array([0], dtype=np.int16)), "")

    check("артефакт «продолжение следует» отброшен",
          Listener._clean("продолжение следует"), "")
    check("повтор одного слова отброшен", Listener._clean("ну ну ну ну"), "")
    check("обычная фраза сохраняется", Listener._clean("какая погода"), "какая погода")
    check("модель распознавания распакована", isinstance(speech.model_ready(), bool), True)
    check("движок собирается по конфигу", isinstance(speech.engine_label(), str), True)
    check("пунктуация удаляется только для команд", normalize_command_text("погода в Минске."),
          "погода в минске")

    # ---------------- Снятие слова-активатора ----------------
    section("Снятие слова-активатора")
    check("пятница, какая погода", Pyatnitsa._strip_wake_word("пятница, какая погода"), "какая погода")
    check("Пятница который час", Pyatnitsa._strip_wake_word("Пятница который час"), "который час")
    check("какая погода", Pyatnitsa._strip_wake_word("какая погода"), "какая погода")
    # Обращение ловится в любом месте фразы, а не только в начале.
    check("обращение в конце снимается",
          Pyatnitsa._strip_wake_word("который час пятница"), "который час")
    check("падеж вне списка: «пятнице»",
          Pyatnitsa._strip_wake_word("пятнице который час"), "который час")
    check("оглушённое «пятницо»", Pyatnitsa._strip_wake_word("пятницо время"), "время")
    check("двойное обращение снимается",
          Pyatnitsa._strip_wake_word("пятница пятница время"), "время")
    check("«пятно» не считается обращением",
          Pyatnitsa._strip_wake_word("пятно на стене"), "пятно на стене")
    check("окно присоединения не короче секунды", config.WAKE_JOIN_SEC >= 1.0, True)
    check("одно слово после обращения — команда",
          pyatnitsa._is_single_word_request("погромче"), True)
    check("«ну» — не команда одним словом",
          pyatnitsa._is_single_word_request("ну"), False)
    check("слово-активатор — «пятница»", "пятница" in config.WAKE_WORDS, True)
    check("имя ассистента в промпте", config.ASSISTANT_NAME in config.LLM_SYSTEM_PROMPT, True)

    # ---------------- Голосовой цикл ----------------
    # Первая команда — по обращению. Проверяем оба пути: когда команда
    # прозвучала вместе с обращением и когда было сказано только «Пятница».
    section("Голосовой цикл: первая команда по обращению")

    class FakePyatnitsa(Pyatnitsa):
        """Ассистент с подменённым слухом: микрофон и Vosk не нужны."""

        def __init__(self, heard: str, command: str = "", no_pause: bool = False):
            super().__init__(mode="voice", enable_tts=False)
            self._heard = heard
            self._command = command
            self._no_pause = no_pause
            self.command_calls = 0
            self.acks = 0

        def _voice_available(self):
            return True

        def _listen_for_wake(self):
            return self._heard

        def _listen_command(self, *args, **kwargs):
            self.command_calls += 1
            # Запрос с коротким таймаутом — это окно присоединения после
            # обращения. Человек без паузы говорит сразу, с паузой — молчит.
            join = float(getattr(config, "WAKE_JOIN_SEC", 0.0) or 0.0)
            timeout = kwargs.get("start_timeout_sec", 6.0)
            if join > 0 and timeout <= join and not self._no_pause:
                return ""
            return self._command

        def _acknowledge_wake(self):
            self.acks += 1

        def _wait_mic_clear(self):
            pass

    one_breath = FakePyatnitsa("пятница который час")
    check("команда вместе с обращением идёт сразу",
          one_breath._next_utterance(), "который час")
    check("...без второй записи", one_breath.command_calls, 0)
    check("...без отклика", one_breath.acks, 0)

    bare = FakePyatnitsa("пятница", "который час")
    check("одинокое «Пятница» ждёт команду", bare._next_utterance(), "который час")
    check("...отклик прозвучал один раз", bare.acks, 1)
    check("...команда записана один раз", bare.command_calls, 2)

    # Окно присоединения: команда сразу после обращения, без паузы.
    # Раньше отклик звучал поверх первых слов и их приходилось повторять.
    no_pause = FakePyatnitsa("пятница", "который час", no_pause=True)
    check("команда без паузы после «Пятница» идёт сразу",
          no_pause._next_utterance(), "который час")
    check("...отклика нет", no_pause.acks, 0)
    check("...лишней записи нет", no_pause.command_calls, 1)

    no_pause_free = FakePyatnitsa("пятница", "подбрось кости", no_pause=True)
    check("незнакомая команда без паузы тоже не теряется",
          no_pause_free._next_utterance(), "подбрось кости")
    check("...и не переспрашивает", no_pause_free.acks, 0)

    silent = FakePyatnitsa("")
    check("без обращения команды нет", silent._next_utterance(), "")
    check("...и ничего не записывается", silent.command_calls, 0)

    noise = FakePyatnitsa("пятница", "ну")
    check("шум вместо команды отброшен", noise._next_utterance(), "")
    check("...но ассистент переспросил", noise.acks, 1)

    # Регрессия: после отклика команда приходила вместе со словом-активатором
    # и не совпадала с реестром — ассистент отвечал «не расслышал».
    dice = FakePyatnitsa("пятница подбрось кости")
    check("«кости» понимаются сразу, без отклика",
          dice._next_utterance(), "подбрось кости")
    check("...отклик не звучит", dice.acks, 0)

    # «Пятница, погромче» — одно слово, которого может не быть в реестре.
    # Раньше такая фраза терялась, и ассистент переспрашивал.
    one_word = FakePyatnitsa("пятница погромче")
    check("одно слово вместе с обращением идёт сразу",
          one_word._next_utterance(), "погромче")
    check("...без отклика", one_word.acks, 0)

    one_word_join = FakePyatnitsa("пятница", "погромче", no_pause=True)
    check("одно слово без паузы тоже команда",
          one_word_join._next_utterance(), "погромче")
    check("...и отклик не нужен", one_word_join.acks, 0)

    dice_after_ack = FakePyatnitsa("пятница", "пятница подбрось кости")
    check("повтор команды с обращением очищается",
          dice_after_ack._next_utterance(), "подбрось кости")
    check("...прозвучал один отклик", dice_after_ack.acks, 1)

    unknown = FakePyatnitsa("пятница включи музыку")
    check("незнакомая просьба уходит нейросети",
          unknown._next_utterance(), "включи музыку")
    check("...без лишнего отклика", unknown.acks, 0)
    check("«кости» — известная команда",
          pyatnitsa.match_intent("подбрось кости")[0].name, "random_choice")

    follow_unknown = FakePyatnitsa("пятница", "включи музыку")
    check("просьба после отклика не теряется",
          follow_unknown._next_utterance(), "включи музыку")

    short_noise = FakePyatnitsa("пятница", "ну да")
    check("короткий шум после отклика отброшен",
          short_noise._next_utterance(), "")

    # ---------------- Диалог без повторного обращения ----------------
    # После ответа окно диалога открыто: продолжение принимается молча.
    section("Диалог без повторного обращения")

    class DialogPyatnitsa(FakePyatnitsa):
        """Слух с очередью реплик: сначала обращение, потом продолжения."""

        def __init__(self, heard: str, replies):
            super().__init__(heard)
            self._queue = list(replies)

        def _listen_command(self, *args, **kwargs):
            self.command_calls += 1
            return self._queue.pop(0) if self._queue else ""

    check("диалог включён по умолчанию", config.DIALOG_MODE, True)
    check("окно продолжения задано", config.DIALOG_FOLLOW_UP_SEC >= 5, True)
    check("«хватит» — конец диалога", Pyatnitsa._is_dialog_end("хватит"), True)
    check("«пока» не закрывает диалог", Pyatnitsa._is_dialog_end("пока"), False)
    check("«а завтра?» — продолжение", pyatnitsa._looks_like_follow_up("а завтра"), True)
    check("«мне нужно в магазин» — не продолжение",
          pyatnitsa._looks_like_follow_up("мне нужно в магазин"), False)

    talk = DialogPyatnitsa("пятница который час", ["а завтра", "хватит"])
    check("первая реплика — по обращению", talk._next_utterance(), "который час")
    talk._open_dialog()
    check("окно диалога открылось", talk._dialog_open(), True)
    check("продолжение понято без оклика", talk._next_utterance(), "а завтра")
    check("...отклика на обращение не было", talk.acks, 0)
    check("«хватит» закрывает разговор", talk._next_utterance(), "")
    check("...окно диалога закрыто", talk._dialog_open(), False)

    quiet = DialogPyatnitsa("пятница который час", [""])
    quiet._next_utterance()
    quiet._open_dialog()
    check("тишина закрывает разговор", quiet._next_utterance(), "")
    check("...окно диалога закрыто", quiet._dialog_open(), False)

    room = DialogPyatnitsa("пятница который час", ["мне нужно в магазин"])
    room._next_utterance()
    room._open_dialog()
    check("посторонний разговор не считается продолжением",
          room._next_utterance(), "")
    check("...и окно закрывается", room._dialog_open(), False)

    back_to_wake = DialogPyatnitsa("пятница который час", [])
    back_to_wake._next_utterance()
    back_to_wake._open_dialog()
    back_to_wake._next_utterance()
    check("после тишины снова нужно обращение",
          back_to_wake._next_utterance(), "который час")

    off = config.DIALOG_MODE
    config.DIALOG_MODE = False
    try:
        disabled = DialogPyatnitsa("пятница который час", [])
        disabled._next_utterance()
        disabled._open_dialog()
        check("DIALOG_MODE=False отключает окно", disabled._dialog_open(), False)
    finally:
        config.DIALOG_MODE = off

    check("отклик есть в банке реплик", ResponseBank.has("wake_ack"), True)
    check("отклик непустой", bool(ResponseBank.get("wake_ack")), True)
    # Правило банка: реплик у интента столько же, сколько у него фраз-триггеров.
    # Иначе ассистент повторяется чаще, чем пользователь: фраз двадцать, а
    # ответ один и тот же.
    phrase_counts = {intent.name: len(intent.aliases) for intent in INTENTS}
    gaps = {key: (len(variants), phrase_counts[key])
            for key, variants in ResponseBank._responses.items()
            if key in phrase_counts and len(variants) != phrase_counts[key]}
    check("реплик столько же, сколько фраз", gaps, {})
    check("в банке больше четырёхсот реплик",
          sum(len(v) for v in ResponseBank._responses.values()) >= 400, True)
    check("«ну» — не команда", pyatnitsa._looks_like_command("ну"), False)
    check("«грам» — не команда", pyatnitsa._looks_like_command("грам"), False)
    check("«погода» — команда", pyatnitsa._looks_like_command("погода"), True)
    check("свободный вопрос допускается", pyatnitsa._looks_like_command("почему небо синее"), True)
    check("отклик включается настройкой", config.WAKE_ACK_ENABLED, True)
    check("тишина в конце фразы укорочена", config.SILENCE_SEC <= 0.6, True)
    check("пауза после озвучки задана", config.MIC_CLEAR_GUARD > 0, True)
    check("долгие команды помечены для отбивки",
          sorted(Pyatnitsa._SLOW_INTENTS),
          ["ai_compliment", "ai_fact", "ai_poem", "ai_riddle", "ai_toast",
           "analyze_screen", "briefing", "convert", "currency", "find_file",
           "music_mood", "music_play", "read_screen", "search", "weather"])
    check("у оратора общий пульс громкости",
          hasattr(tts.Speaker(enabled=False), "_emit_level"), True)
    check("piper не ищет несуществующий атрибут",
          hasattr(tts.Speaker(enabled=False), "_on_level"), False)
    check("слушатель отдаёт фразу целиком", hasattr(Listener, "listen_wake"), True)
    check("фоновый режим по умолчанию выключен", config.BACKGROUND_MODE, False)
    check("лимит на поиск города задан", config.WEATHER_DEADLINE <= 10, True)
    # Распознаватель поднимается заранее — до первого обращения к OCR экрана.
    check("чтение экрана поднимает распознаватель заранее",
          "_warm_recognizer" in inspect.getsource(Pyatnitsa._h_read_screen), True)
    check("анализ экрана поднимает распознаватель заранее",
          "_warm_recognizer" in inspect.getsource(Pyatnitsa._h_analyze_screen), True)

    # ---------------- Что запущено и снимок экрана в Telegram ----------------
    section("Что запущено: отчёт и снимок экрана в Telegram")
    report = pyatnitsa.actions.running_report()
    check("отчёт о запущенном непустой", bool(report), True)
    check("в отчёте есть счётчик процессов или честная ошибка",
          ("Всего процессов" in report) or ("Не удалось" in report), True)
    check("разбор tasklist не зависит от локали",
          actions.Actions.parse_tasklist(
              '"chrome.exe","1","Console","1","1 234 567 КБ"\n'
              '"chrome.exe","2","Console","1","100 000 КБ"'),
          [("chrome.exe", 2, 1334567)])
    check("незнакомая программа не переименовывается",
          actions.Actions._process_label("Trdo.exe"), "Trdo")
    check("ядро отдаёт снимок файлом", hasattr(Pyatnitsa, "process_telegram"), True)
    check("обработчик скриншота копит вложения",
          "_attachments.append" in inspect.getsource(Pyatnitsa._h_screenshot), True)
    new_intents = {"running_apps": "_h_running_apps",
                   "screen_report": "_h_screen_report",
                   "screenshot_send": "_h_screenshot_send"}
    check("у новых намерений есть обработчики",
          sorted(name for name, handler in new_intents.items()
                 if callable(getattr(Pyatnitsa, handler, None))),
          sorted(new_intents))
    check("у новых намерений не меньше пятнадцати фраз",
          all(len(intent.aliases) >= 15 for intent in INTENTS
              if intent.name in new_intents), True)
    # Канал запроса: от него зависит форма ответа, а не только текст.
    check("каналы запроса объявлены",
          (pyatnitsa_core.CHANNEL_VOICE, pyatnitsa_core.CHANNEL_API,
           pyatnitsa_core.CHANNEL_TELEGRAM), ("voice", "api", "telegram"))
    check("process принимает канал",
          "channel" in inspect.signature(Pyatnitsa.process).parameters, True)
    check("handle принимает канал",
          "channel" in inspect.signature(Pyatnitsa.handle).parameters, True)
    check("окно передаёт свой канал",
          'channel="api"' in (config.BASE_DIR / "api.py").read_text("utf-8"), True)
    check("скриншот выбирает форму по каналу",
          "CHANNEL_TELEGRAM" in inspect.getsource(Pyatnitsa._h_screenshot), True)
    check("«скинь скрин» умеет отправить снимок сам",
          "send_photo" in inspect.getsource(Pyatnitsa._h_screenshot_send), True)
    check("отчёт умеет короткую версию",
          "brief" in inspect.signature(actions.Actions.running_report).parameters, True)

    check("мост отправляет снимок сам",
          hasattr(telegram_bot.TelegramBridge, "send_photo"), True)
    check("мост умеет отправлять фотографии",
          hasattr(telegram_bot.TelegramBridge, "_send_photos"), True)
    check("подпись к фото в пределах лимита Telegram",
          telegram_bot.TELEGRAM_MAX_CAPTION_LEN <= 1024, True)
    check("крупный снимок сжимается под лимит Telegram",
          telegram_bot.TELEGRAM_PHOTO_SOFT_LIMIT < telegram_bot.TELEGRAM_PHOTO_LIMIT_BYTES, True)
    check("сжатие снимка есть в мосте",
          hasattr(telegram_bot, "prepare_photo"), True)
    check("ответ «текст + файлы» разбирается",
          telegram_bot.normalize_result(("текст", ["C:/tmp/s.png"]))[1][0].name, "s.png")
    check("простой ответ остаётся текстом",
          telegram_bot.normalize_result("готово"), ("готово", []))

    # Счётчик задач в «/status»: раньше он считал len(upcoming(limit=2)) и
    # при пяти напоминаниях честно докладывал «Активных задач: 2».
    class _StatusBrain:
        @staticmethod
        def check():
            return True, "готово"

    class _StatusScheduler:
        count = 5

        @staticmethod
        def upcoming(limit=3):
            return ["первое", "второе"]

    status_stub = Pyatnitsa.__new__(Pyatnitsa)
    status_stub.listener = None
    status_stub.brain = _StatusBrain()
    status_stub.scheduler = _StatusScheduler()
    status_stub.mode = "text"
    status_stub.background = False
    status_stub.telegram = type("_Telegram", (), {"running": False})()
    check("статус показывает все активные задачи, а не первые две",
          "Активных задач: 5" in status_stub.status(), True)

    # ---------------- Приветствие по времени суток ----------------
    # Ассистент здоровается при запуске по-разному: утром, днём, вечером и ночью.
    section("Приветствие при запуске зависит от времени суток")
    check("в 7 утра — утро", ResponseBank.part_of_day(7), "morning")
    check("в 5 утра — уже утро", ResponseBank.part_of_day(5), "morning")
    check("в 11 — ещё утро", ResponseBank.part_of_day(11), "morning")
    check("в 12 — день", ResponseBank.part_of_day(12), "day")
    check("в 17 — день", ResponseBank.part_of_day(17), "day")
    check("в 18 — вечер", ResponseBank.part_of_day(18), "evening")
    check("в 22 — вечер", ResponseBank.part_of_day(22), "evening")
    check("в 23 — ночь", ResponseBank.part_of_day(23), "night")
    check("в 2 ночи — ночь", ResponseBank.part_of_day(2), "night")
    check("в 0 — ночь", ResponseBank.part_of_day(0), "night")
    # 25 часов — это 1:00 следующих суток (ночь), 29 — 5:00 (уже утро).
    check("час за пределами суток приводится к суткам",
          ResponseBank.part_of_day(25), "night")
    check("...и граница утра считается верно", ResponseBank.part_of_day(29), "morning")
    check("утром — «Доброе утро»",
          ResponseBank.startup_greeting(7).startswith("Доброе утро"), True)
    check("днём — «Добрый день»",
          ResponseBank.startup_greeting(14).startswith("Добрый день"), True)
    check("вечером — «Добрый вечер»",
          ResponseBank.startup_greeting(20).startswith("Добрый вечер"), True)
    check("ночью — «Доброй ночи»",
          ResponseBank.startup_greeting(3).startswith("Доброй ночи"), True)
    check("приветствие всегда непустое",
          all(ResponseBank.startup_greeting(hour) for hour in range(24)), True)
    check("запуск здоровается по времени суток",
          "startup_greeting" in inspect.getsource(Pyatnitsa.run), True)

    # ---------------- Roblox ----------------
    section("Roblox: версии меняются, имя папки не зашито")
    check("у действий есть запуск Roblox", hasattr(actions.Actions, "open_roblox"), True)
    check("есть обработчик Roblox", hasattr(Pyatnitsa, "_h_roblox"), True)
    check("есть обработчик Roblox Studio", hasattr(Pyatnitsa, "_h_roblox_studio"), True)
    check("студийный обработчик просит именно Studio",
          "studio=True" in inspect.getsource(Pyatnitsa._h_roblox_studio), True)

    # Roblox при каждом обновлении создаёт новую папку version-<hex>, старые
    # остаются. Проверяем на поддельном LOCALAPPDATA, что берём свежую версию:
    # папка version-aaa старше, но её имя «больше» — сортировка по имени
    # выбрала бы именно её, и это была бы ошибка.
    with tempfile.TemporaryDirectory() as tmp:
        versions = Path(tmp) / "Roblox" / "Versions"
        for name, age in (("version-aaa", 500), ("version-bbb", 10)):
            folder = versions / name
            folder.mkdir(parents=True)
            (folder / "RobloxPlayerBeta.exe").write_bytes(b"x")
            (folder / "RobloxStudioBeta.exe").write_bytes(b"x")
            stamp = time.time() - age
            os.utime(folder, (stamp, stamp))

        saved = os.environ.get("LOCALAPPDATA")
        os.environ["LOCALAPPDATA"] = tmp
        try:
            player = actions.Actions()._roblox_candidates("RobloxPlayerBeta.exe")
            studio = actions.Actions()._roblox_candidates("RobloxStudioBeta.exe")
        finally:
            if saved is None:
                os.environ.pop("LOCALAPPDATA", None)
            else:
                os.environ["LOCALAPPDATA"] = saved

    check("нашлись обе версии", len(player), 2)
    check("свежая версия идёт первой", player[0].parent.name, "version-bbb")
    check("старая версия остаётся в списке", player[-1].parent.name, "version-aaa")
    check("имя файла не подменяется",
          [item.name for item in player], ["RobloxPlayerBeta.exe"] * 2)
    check("Studio ищется отдельным файлом",
          [item.name for item in studio], ["RobloxStudioBeta.exe"] * 2)

    # ---------------- Список команд для пользователя ----------------
    section("Список команд в Документах")
    documented = {name for _group, name, _phrase, _text in make_commands_list.COMMANDS
                  if name}
    from_source = set(make_commands_list.intents_from_source())
    check("все команды из кода описаны", sorted(from_source - documented), [])
    check("в списке нет лишних команд", sorted(documented - from_source), [])
    check("команд в списке столько же, сколько в коде",
          len(documented), len(from_source))
    guide = make_commands_list.build_text()
    check("список не пустой", len(guide) > 2000, True)
    check("разговор без оклика объяснён",
          "БЕЗ ПОВТОРНОГО ОКЛИКА" in guide, True)
    check("папка скриншотов указана", "Скриншоты Пятницы" in guide, True)
    check("по одной фразе на команду",
          all(guide.count(phrase) >= 1 for _g, _n, phrase, _d in make_commands_list.COMMANDS
              if phrase), True)
    check("файл списка лежит в Документах",
          config.COMMANDS_FILE.name, "Пятница — команды.txt")
    check("файл списка создан", config.COMMANDS_FILE.exists(), True)

    # ---------------- Имя процесса ----------------
    section("Имя процесса в диспетчере задач")
    check("имя задано в настройках", config.PROCESS_TITLE, "Пятница")
    check("есть функция установки заголовка", hasattr(Pyatnitsa, "_set_process_title"), True)
    check("заголовок ставится при запуске",
          "_set_process_title" in inspect.getsource(Pyatnitsa.run), True)
    check("ярлык готовит копию интерпретатора",
          hasattr(make_shortcut, "pyatnitsa_exe"), True)
    check("имя копии — «Пятница.exe»", make_shortcut.PYATNITSA_EXE_NAME, "Пятница.exe")
    check("копия интерпретатора сделана",
          (make_shortcut.BASE_DIR / make_shortcut.PYATNITSA_EXE_NAME).exists(), True)

    # ---------------- Интерфейс: шина событий ----------------
    section("Интерфейс: шина событий")
    check("состояние по умолчанию",
          events.current_state() in ("idle", "loading", "listening", "thinking", "speaking"),
          True)

    channel = events.bus.subscribe()
    events.emit_state("speaking")
    events.emit_level(0.5, "tts")
    events.emit_message("user", "  привет   мир ")
    check("состояние доехало", channel.get_nowait().get("value"), "speaking")
    check("громкость доехала", channel.get_nowait().get("value"), 0.5)
    tail = channel.get_nowait()
    check("текст нормализован", tail.get("text"), "привет мир")
    check("роль реплики", tail.get("role"), "user")

    events.emit_level(4.0)
    check("громкость зажата в 0..1", channel.get_nowait().get("value"), 1.0)
    events.emit_message("user", "   ")
    check("пустая реплика не публикуется", channel.empty(), True)

    events.bus.unsubscribe(channel)
    events.emit_state("idle")
    check("после отписки событий нет", channel.empty(), True)
    check("состояние помнится и без подписчиков", events.current_state(), "idle")

    # ---------------- API ядра: единственный канал окна ----------------
    section("API ядра (канал настольного окна)")
    # Веб-версии больше нет: страницу рисует Electron, а Python отдаёт только API.
    check("веб-страницы в проекте нет", (config.BASE_DIR / "web").exists(), False)
    check("адрес API локальный",
          config.API_HOST in ("127.0.0.1", "localhost"), True)
    check("порт API задан",
          isinstance(config.API_PORT, int) and config.API_PORT > 0, True)
    check("класс API на месте", callable(api.CoreAPI), True)
    check("версия API объявлена",
          isinstance(api.VERSION, str) and api.VERSION.count(".") == 1, True)
    check("нет раздачи статики",
          hasattr(api, "resolve_static") or hasattr(api, "INDEX_FILE"), False)
    check("main.py знает флаг --no-desktop",
          '"--no-desktop"' in (config.BASE_DIR / "main.py").read_text("utf-8"), True)
    check("состояния интерфейса перечислены",
          sorted([events.STATE_IDLE, events.STATE_LISTENING, events.STATE_THINKING,
                  events.STATE_SPEAKING, events.STATE_LOADING]),
          ["idle", "listening", "loading", "speaking", "thinking"])

    # ---------------- Конфигурация ----------------
    section("Конфигурация и файлы")
    check("data-папка создана", config.DATA_DIR.exists(), True)
    check("папка моделей создана", config.MODELS_DIR.exists(), True)
    check("numpy доступен", config.FEATURES["numpy"], True)
    check("движок распознавания доступен", config.asr_available(), True)
    check("edge-tts доступен", config.FEATURES["edge_tts"], True)
    check("версия совпадает с __init__.py",
          f'__version__ = "{config.APP_VERSION}"' in
          (config.BASE_DIR / "__init__.py").read_text("utf-8"), True)
    # Шлюз (LLM_PROVIDER="openai") берёт модель из LLM_MODEL, прямой Gemini —
    # из GEMINI_MODEL. У шлюза имя модели идёт с префиксом провайдера
    # («ag/gemini-3.8-flash-low»), поэтому «начинается с gemini» — не критерий:
    # проверяем, что модель вообще задана.
    active_model = (config.LLM_MODEL
                    if getattr(config, "LLM_PROVIDER", "gemini") == "openai"
                    else config.GEMINI_MODEL)
    check("мозг настроен на модель", bool(active_model), True)
    check("поле ключа Gemini задано", isinstance(config.GEMINI_API_KEY, str), True)
    check("есть запасная модель", bool(config.GEMINI_FALLBACK_MODELS), True)
    check("markdown вычищается из ответа", brain.plain_text("**привет**, сэр"), "привет, сэр")

    # ---------------- Обход выключенного прокси ----------------
    section("Мозг: выключенный прокси не блокирует шлюз")

    class _StubResponse:
        status_code = 200

        def json(self):
            return {}

    class _StubSession:
        def __init__(self):
            self.calls = 0

        def request(self, *args, **kwargs):
            self.calls += 1
            return _StubResponse()

    def dead_proxy(*args, **kwargs):
        raise brain.requests.exceptions.ProxyError("прокси не отвечает")

    probe = brain.Brain()
    probe._session.request = dead_proxy
    stub = _StubSession()
    probe._direct = stub
    answer = probe._send("POST", "https://example.invalid/v1/chat/completions")
    check("при мёртвом прокси запрос повторяется напрямую", answer.status_code, 200)
    check("...напрямую сходили ровно один раз", stub.calls, 1)

    fresh = brain.Brain()
    check("при живом прокси запасной сеанс не создаётся", fresh._direct, None)

    # ---------------- Озвучка Piper ----------------
    section("Озвучка: Piper основной")
    check("движок по умолчанию — piper", config.TTS_ENGINE, "piper")
    check("модель Piper на месте", tts.piper_model_ready(), True)
    # length_scale — обратная скорость, умноженная на подъём тона профиля.
    # Считаем ожидание из настроек и каталога, иначе тест ломается при смене
    # темпа или профиля голоса.
    expected_length = round(voices.length_scale(speed=tts.piper_speed()), 3)
    check("скорость Piper переводится в length_scale",
          round(tts.Speaker._piper_config().length_scale, 3), expected_length)
    check("темп в разумных пределах", 0.5 <= tts.piper_speed() <= 2.0, True)
    silent_speaker = tts.Speaker(enabled=False, engine="auto")
    check("auto начинает с Piper", silent_speaker._engine_order()[0], "piper")
    check("резерв edge и sapi сохранён",
          silent_speaker._engine_order()[1:], ["edge", "sapi"])
    check("путь к модели скачивается при отсутствии",
          hasattr(tts, "ensure_piper_model"), True)

    # ---------------- Голос: каталог и переключение ----------------
    section("Голос Пятницы: каталог и переключение")

    check("каталог не пуст", len(voices.VOICE_CATALOG) >= 4, True)
    check("голос по умолчанию — женский",
          voices.VOICE_CATALOG[voices.DEFAULT_VOICE]["gender"], "female")
    check("активный голос есть в каталоге",
          voices.active_name() in voices.VOICE_CATALOG, True)
    check("у каждого голоса есть обязательные поля",
          [k for k in voices.VOICE_CATALOG
           if not {"title", "gender", "file", "speed"} <= set(voices.VOICE_CATALOG[k])],
          [])
    check("путь выводится из имени голоса",
          voices.model_path("irina").name, "ru_RU-irina-medium.onnx")
    check("темп голоса в разумных пределах",
          all(0.5 <= info["speed"] <= 2.0 for info in voices.VOICE_CATALOG.values()), True)
    # Голос в проекте настраивается (PIPER_VOICE), поэтому проверяем не
    # конкретный «irina», а сам факт: хоть один женский голос скачан.
    check("женский голос скачан",
          any(voices.is_installed(k) for k, info in voices.VOICE_CATALOG.items()
              if info["gender"] == "female"), True)
    check("голос по умолчанию скачан",
          voices.is_installed(voices.DEFAULT_VOICE), True)
    check("у каждого голоса есть адрес загрузки",
          [k for k in voices.VOICE_CATALOG
           if not voices.remote_url(k).startswith("https://")], [])
    check("имя файла выводится из ключа, а не из репозитория",
          voices.model_path("mari").name, "ru_RU-mari-medium.onnx")
    check("описание показывает пол",
          "женский" in voices.describe("irina"), True)

    # Смена голоса меняет путь — иначе переключатель был бы бутафорией.
    saved_voice, saved_model = config.PIPER_VOICE, config.PIPER_MODEL
    try:
        config.PIPER_VOICE, config.PIPER_MODEL = "irina", None
        irina_path = voices.active_path()
        config.PIPER_VOICE = "dmitri"
        dmitri_path = voices.active_path()
        check("смена голоса меняет файл модели",
              irina_path.name != dmitri_path.name, True)
        check("путь ведёт в папку голосов",
              irina_path.parent.name, "voices")
        # Старые настройки: PIPER_MODEL указывает на конкретный файл, а
        # PIPER_VOICE ещё не было — голос должен угадаться по имени файла.
        config.PIPER_VOICE = ""
        config.PIPER_MODEL = dmitri_path
        check("старый PIPER_MODEL угадывает голос", voices.active_name(), "dmitri")
        # Пустая строка и «.» не должны подменять голос текущим каталогом.
        config.PIPER_MODEL = Path(".")
        check("пустой путь не ломает выбор",
              voices.active_path().name, voices.model_path(voices.DEFAULT_VOICE).name)
    finally:
        config.PIPER_VOICE, config.PIPER_MODEL = saved_voice, saved_model

    # ---------------- Тембр: обработка после синтеза ----------------
    section("Тембр: профили обработки")

    check("есть профиль «без обработки»", tone.get("off"), {})
    check("неизвестный профиль не ломает голос", tone.get("нет-такого"), {})
    check("у «уверенного» профиля есть компрессор",
          "compress" in tone.get("confident"), True)
    check("профиль «мягкий» без компрессора",
          "compress" in tone.get("soft"), False)
    check("«бодрый» профиль поднимает тон",
          tone.get("brisk").get("pitch", 1.0) > 1.0, True)
    check("«Мари» звучит бодрее без правки настроек",
          voices.tone_name("mari"), "brisk")
    check("у голосов без записи обработки нет",
          voices.tone_profile("irina"), {})

    # Подъём тона и темп независимы: синтез растягивается на столько же,
    # на сколько пересчёт отсчётов его укорачивает. Ожидаемое значение берём из
    # самого профиля: прошитая константа «1.10» расходилась с каталогом (1.18)
    # и краснела, хотя голос работал правильно.
    brisk_pitch = round(float(tone.PROFILES["brisk"]["pitch"]), 2)
    check("тон голоса берётся из профиля",
          round(voices.tone_pitch("mari"), 2), brisk_pitch)
    check("у голоса без профиля тон не меняется",
          voices.tone_pitch("irina"), 1.0)
    check("length_scale компенсирует подъём тона",
          round(voices.length_scale("mari", 1.35), 4), round(brisk_pitch / 1.35, 4))
    check("length_scale без профиля — просто обратный темп",
          round(voices.length_scale("irina", 1.2), 4), round(1 / 1.2, 4))
    # За пределами 0.8..1.35 голос звучит «из бочки» или по-мультяшному.
    saved_brisk = tone.PROFILES["brisk"]
    tone.PROFILES["brisk"] = {"pitch": 5.0}
    try:
        check("тон ограничен сверху", voices.tone_pitch("mari"), 1.35)
    finally:
        tone.PROFILES["brisk"] = saved_brisk

    # Явная настройка сильнее каталога — иначе нельзя сравнить варианты.
    saved_tone = getattr(config, "PIPER_TONE", "")
    try:
        config.PIPER_TONE = "off"
        check("PIPER_TONE отключает обработку у «Мари»",
              voices.tone_profile("mari"), {})
        config.PIPER_TONE = "soft"
        check("PIPER_TONE перекрывает каталог",
              voices.tone_name("mari"), "soft")
        config.PIPER_TONE = "чепуха"
        check("опечатка в PIPER_TONE возвращает каталожный профиль",
              voices.tone_name("mari"), "brisk")
    finally:
        config.PIPER_TONE = saved_tone

    # Фильтры проверяем на сигнале: пик не должен вырасти, громкость — упасть.
    if tone.np is not None:
        import wave as _wave
        import tempfile as _tempfile

        rate = 22050
        samples = (0.3 * tone.np.sin(2 * tone.np.pi * 220
                                     * tone.np.arange(rate) / rate)).astype("float32")
        shaped = tone.apply(samples, rate, tone.get("confident"))
        source_rms = float(tone.np.sqrt(tone.np.mean(samples ** 2)))
        shaped_rms = float(tone.np.sqrt(tone.np.mean(shaped ** 2)))
        check("компрессор не поднимает пик",
              float(tone.np.max(tone.np.abs(shaped))) <= 0.3 + 1e-3, True)
        check("компрессор осаживает ровный тон", shaped_rms < source_rms, True)

        # Подъём тона — пересчёт отсчётов: короче ровно во столько же раз.
        shifted = tone.apply(samples, rate, {"pitch": 1.1})
        check("подъём тона укорачивает звук пропорционально",
              abs(shifted.size - samples.size / 1.1) <= 2, True)
        check("подъём тона не трогает уровень",
              abs(float(tone.np.max(tone.np.abs(shifted))) - 0.3) < 0.02, True)

        with _tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "tone.wav"
            with _wave.open(str(wav_path), "wb") as handle:
                handle.setnchannels(1)
                handle.setsampwidth(2)
                handle.setframerate(rate)
                handle.writeframes((samples * 32767).astype("int16").tobytes())
            changed = tone.apply_to_wav(wav_path, tone.get("confident"))
            with _wave.open(str(wav_path), "rb") as handle:
                result = tone.np.frombuffer(handle.readframes(handle.getnframes()),
                                            dtype="int16") / 32768.0
            check("обработка меняет файл", changed, True)
            check("громкость файла сохраняется по RMS",
                  abs(float(tone.np.sqrt(tone.np.mean(result ** 2))) - source_rms) < 0.02,
                  True)
            check("без профиля файл не трогается",
                  tone.apply_to_wav(wav_path, {}), False)

    # Подпись профиля — по ней tts понимает, что кэш устарел.
    check("подпись профиля различает варианты",
          tone.signature(tone.get("soft")) != tone.signature(tone.get("confident")),
          True)
    check("подпись пустого профиля", tone.signature({}), "off")

    # ---------------- Выключение ассистента ----------------
    # Идёт последним: shutdown() глушит общий динамик, после него проверять
    # озвучку уже нечего.
    section("Выключение: «выключайся» гасит и интерфейс")
    check("есть подписка на выключение", hasattr(Pyatnitsa, "add_shutdown_hook"), True)
    check("main.py подписывает интерфейс",
          "add_shutdown_hook(ui.stop)" in (config.BASE_DIR / "main.py").read_text("utf-8"),
          True)

    quitting = Pyatnitsa(mode="text", enable_tts=False)
    seen = []
    quitting.add_shutdown_hook(lambda: seen.append("ui"))
    quitting.shutdown()
    check("подписчик вызван", seen, ["ui"])
    check("главный цикл остановлен", quitting._running, False)
    quitting.shutdown()
    check("повторное выключение безвредно", seen, ["ui"])
    check("подписка на None не ломает",
          quitting.add_shutdown_hook(None) is None, True)

    section("Настольный оверлей (--desktop)")
    import overlay

    info = overlay.status()
    check("desktop/ на месте", overlay.DESKTOP_DIR.exists(), True)
    check("status() отдаёт ключи",
          set(info) >= {"node", "npm", "electron", "deps", "built", "stale"}, True)
    check("проверка сборки не падает", isinstance(overlay.needs_rebuild(), bool), True)
    check("main.py знает флаг --desktop",
          '"--desktop"' in (config.BASE_DIR / "main.py").read_text("utf-8"), True)
    # Сборка без исходников бессмысленна: если dist нет, needs_rebuild обязан
    # вернуть True, иначе оверлей запустится с пустой папкой.
    check("без сборки needs_rebuild = True",
          overlay.needs_rebuild() or overlay.is_built(), True)
    check("путь к Electron не выдумывается",
          overlay.electron_path() is None or overlay.electron_path().exists(), True)

    print("\n" + "=" * 50)
    print(f"Пройдено: {PASSED}   Провалено: {FAILED}")
    print("=" * 50)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
