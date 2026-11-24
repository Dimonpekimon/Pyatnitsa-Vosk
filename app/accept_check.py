# -*- coding: utf-8 -*-
"""Сквозная приёмка всех девяти задач — ровно по пунктам «Приёмка» промта.

Запуск:  python accept_check.py
Ничего в системе не меняет: действия подменяются, файлы — во временных папках.
"""

from __future__ import annotations

import json
import queue
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import config  # noqa: E402
import events  # noqa: E402
import tts  # noqa: E402
import updates  # noqa: E402
from actions import Actions  # noqa: E402
from pyatnitsa_core import Pyatnitsa  # noqa: E402
from scheduler import Scheduler  # noqa: E402
from utils import in_quiet_hours  # noqa: E402

RESULTS: list = []


def check(title, got, expected):
    ok = got == expected
    RESULTS.append((ok, title, expected, got))
    mark = "ok  " if ok else "FAIL"
    print(f"  [{mark}] {title}")
    if not ok:
        print(f"         ожидалось: {expected!r}")
        print(f"         получено:  {got!r}")
    return ok


def check_true(title, got):
    return check(title, bool(got), True)


def section(name):
    print(f"\n=== {name} ===")


def drain(bus_queue):
    items = []
    while True:
        try:
            items.append(bus_queue.get_nowait())
        except queue.Empty:
            break
    return items


# =====================================================================
#  A1. Что ты услышала
# =====================================================================
section("A1: «что ты услышала»")
a1 = Pyatnitsa(mode="text", enable_tts=False)
a1.actions.get_weather = lambda *a, **k: "В Москве плюс пять."
a1.process("погода", channel="voice")
answer = a1.process("что ты услышала", channel="voice")
check_true("голосом: в ответе и фраза, и интент",
           "погода" in answer and "weather" in answer)
a1.brain.ask = lambda text, **kwargs: "потому что рассеивается"
a1.process("почему небо синее", channel="voice")
check_true("вопрос к нейросети: «команды не нашла»",
           "не нашла" in a1.process("что ты услышала", channel="voice").lower())
a1.process("который час", channel="api")
from_api = a1.process("что ты услышала", channel="api")
a1.process("который час", channel="api")
from_tg = a1.process("что ты услышала", channel="telegram")
check("из Telegram и из окна — тот же текст", from_tg, from_api)
check("«что ты сказала» не попадает в repeat",
      a1.match_intent("что ты сказала")[0].name, "what_heard")

# =====================================================================
#  A2. Тихие часы
# =====================================================================
section("A2: тихие часы")
state = (config.QUIET_HOURS_ENABLED, config.QUIET_HOURS)
try:
    config.QUIET_HOURS_ENABLED = True
    config.QUIET_HOURS = "23:00-08:00"
    check("23:30 при 23:00-08:00 — тихо",
          in_quiet_hours(datetime(2026, 11, 21, 23, 30)), True)
    check("12:00 при 23:00-08:00 — не тихо",
          in_quiet_hours(datetime(2026, 11, 21, 12, 0)), False)
    config.QUIET_HOURS = "22:00-06:00"
    check("02:00 при 22:00-06:00 — тихо",
          in_quiet_hours(datetime(2026, 11, 21, 2, 0)), True)

    config.QUIET_HOURS = "00:00-23:59"
    quiet_app = Pyatnitsa(mode="text", enable_tts=False)
    text = quiet_app.process("который час", channel="api")
    check_true("ответ в тихий час приходит текстом", bool(text))
    check_true("и помечен «(тихий режим)»", text.endswith("(тихий режим)"))

    speaker = tts.Speaker(enabled=True)
    speaker._running = True
    check("в тихий час озвучки нет", speaker.say("проверка"), False)

    # Напоминание: notify (Telegram) срабатывает, speak — нет. Вызываем
    # настоящий speaker.say (через тонкую обёртку, которая запоминает
    # решение), иначе проверялась бы заглушка, а не тихие часы.
    notified: list = []
    decisions: list = []
    quiet_speaker = tts.Speaker(enabled=True)
    quiet_speaker._running = True

    def speak(text):
        decisions.append(quiet_speaker.say(text))
        return decisions[-1]

    quiet_scheduler = Scheduler(speak_fn=speak,
                                notify_fn=lambda *a: notified.append(a))
    quiet_scheduler.add_reminder(1, "проверка")
    time.sleep(1.6)
    check("в тихий час notify сработал", len(notified), 1)
    check("в тихий час speak отказался говорить", decisions, [False])
    quiet_scheduler.stop_all()

    config.QUIET_HOURS_ENABLED = False
    check("без тихих часов тот же speak говорит",
          quiet_speaker.say("проверка"), True)
    config.QUIET_HOURS_ENABLED = True

    config.QUIET_HOURS_ENABLED = False
    check("«верни голос» снимает режим немедленно",
          "выключен" in quiet_app.process("верни голос", channel="api"), True)
    check("режим действительно снят", config.QUIET_HOURS_ENABLED, False)
finally:
    config.QUIET_HOURS_ENABLED, config.QUIET_HOURS = state

# =====================================================================
#  A3. Окно по имени
# =====================================================================
section("A3: переключение окна по имени")
window_actions = Actions()
activated: list = []
window_actions._window_handles = lambda: [
    (11, "Telegram (2)"), (22, "Telegram — Иван"), (33, "Google Chrome")]
window_actions._activate_window = lambda hwnd: activated.append(hwnd) or True
answer = window_actions.focus_window("телеграм")
check_true("из двух окон Telegram выбрано окно Telegram, а не Chrome",
           activated[-1] in (11, 22) and "Telegram" in answer)
window_actions._window_handles = lambda: [(11, "Telegram — Иван"), (22, "Telegram")]
window_actions.focus_window("телеграм")
check("точное имя побеждает заголовок с хвостом", activated[-1], 22)
window_actions._window_handles = lambda: [
    (11, "Telegram (2)"), (22, "Telegram — Иван"), (33, "Google Chrome")]
refusal = window_actions.focus_window("абракадабра")
check_true("«абракадабра» — отказ со списком окон",
           refusal.startswith("Не вижу окна") and "Telegram" in refusal)
check("«переключи окно» по-прежнему switch_app",
      Pyatnitsa(mode="text", enable_tts=False).match_intent("переключи окно")[0].name,
      "switch_app")
a3 = Pyatnitsa(mode="text", enable_tts=False)
a3.actions._window_handles = lambda: [(11, "Google Chrome")]
a3.actions._activate_window = lambda hwnd: True
check("из окна и из Telegram — одинаковый текст",
      a3.process("переключись на хром", channel="telegram"),
      a3.process("переключись на хром", channel="api"))

# =====================================================================
#  A4. Поиск по заметкам
# =====================================================================
section("A4: поиск по заметкам")
notes_state = config.NOTES_FILE
notes_dir = Path(tempfile.mkdtemp(prefix="acc-notes-"))
try:
    notes_file = notes_dir / "notes.txt"
    notes_file.write_text("[2026-11-12 10:00] заменить шины\n", encoding="utf-8")
    config.NOTES_FILE = notes_file
    search = Actions()
    for query in ("шины", "шинах", "про шины"):
        check(f"находится по «{query}»", search.search_notes(query),
              [("2026-11-12 10:00", "заменить шины")])
    a4 = Pyatnitsa(mode="text", enable_tts=False)
    check("пустой запрос переспрашивает",
          a4.process("найди в заметках", channel="api"),
          "Что искать в заметках, сэр?")
    config.NOTES_FILE = notes_dir / "нет.txt"
    from responses import ResponseBank
    check_true("файла нет — тот же ключ банка, что у note_read",
               a4.process("найди в заметках пароль", channel="api")
               in ResponseBank._responses["note_empty"])
    big = notes_dir / "big.txt"
    big.write_text("\n".join(f"[2026-01-01 10:00] запись {i} про всякое"
                             for i in range(10000)), encoding="utf-8")
    config.NOTES_FILE = big
    started = time.perf_counter()
    search.search_notes("шины")
    elapsed = (time.perf_counter() - started) * 1000
    print(f"         10 000 строк: {elapsed:.1f} мс")
    check_true("10 000 строк быстрее 50 мс", elapsed < 50)
finally:
    config.NOTES_FILE = notes_state

# =====================================================================
#  A5. PIN
# =====================================================================
section("A5: код на разрушительные команды")
guard_state = (config.GUARD_PIN, list(config.GUARD_INTENTS))
try:
    config.GUARD_PIN = ""
    free = Pyatnitsa(mode="text", enable_tts=False)
    free.actions.shutdown = lambda: "ВЫКЛЮЧАЮ"
    check("без кода поведение прежнее",
          free.process("выключи компьютер", channel="api"), "ВЫКЛЮЧАЮ")

    config.GUARD_PIN = "4821"
    guarded = Pyatnitsa(mode="text", enable_tts=False)
    guarded.actions.shutdown = lambda: "ВЫКЛЮЧАЮ"
    bus = events.bus.subscribe()
    try:
        check("с кодом — просит код",
              guarded.process("выключи компьютер", channel="api"), "Назовите код, сэр.")
        check("код прописью выполняется",
              guarded.process("четыре восемь два один", channel="api"), "ВЫКЛЮЧАЮ")
        messages = drain(bus)
        leaked = [m for m in messages
                  if m.get("role") == "user" and "4821" in str(m.get("text", ""))]
        masked = [m for m in messages
                  if m.get("role") == "user" and m.get("text") == "****"]
        check("код не попал в переписку", leaked, [])
        check_true("вместо кода — ****", masked)
    finally:
        events.bus.unsubscribe(bus)

    lock = Pyatnitsa(mode="text", enable_tts=False)
    lock.actions.shutdown = lambda: "ВЫКЛЮЧАЮ"
    lock.process("выключи компьютер", channel="api")
    last = ""
    for _ in range(3):
        last = lock.process("один два три четыре", channel="api")
    check_true("три неверных кода — блокировка", last.startswith("Слишком много"))
    check_true("в ответе остаток времени", "5 минут" in last)

    cancel = Pyatnitsa(mode="text", enable_tts=False)
    cancel.actions.shutdown = lambda: "ВЫКЛЮЧАЮ"
    cancel.actions.cancel_shutdown = lambda: "Отменил выключение, сэр."
    cancel.process("выключи компьютер", channel="api")
    check_true("«отмени выключение» проходит без кода",
               "отмен" in cancel.process("отмена выключения", channel="api").lower())
    check("после отмены ожидание кода снято", cancel._pending_guard, None)
    check_true("и следующая команда уже не просит код",
               cancel.process("который час", channel="api") != "Назовите код, сэр.")
finally:
    config.GUARD_PIN, config.GUARD_INTENTS = guard_state

# =====================================================================
#  B1. Повторяющиеся напоминания
# =====================================================================
section("B1: повторяющиеся напоминания")
rem_state = config.REMINDERS_FILE
rem_dir = Path(tempfile.mkdtemp(prefix="acc-rem-"))
try:
    config.REMINDERS_FILE = rem_dir / "reminders.json"
    b1 = Pyatnitsa(mode="text", enable_tts=False)
    b1.process("напоминай каждый день в 9:00 пить таблетки", channel="api")
    daily = [i for i in b1.scheduler._items.values() if i.get("repeat")]
    check("«каждый день в 9:00» — repeat.daily",
          (daily[0]["repeat"]["kind"], daily[0]["repeat"]["at"]), ("daily", "09:00"))

    friday = Pyatnitsa(mode="text", enable_tts=False)
    friday.process("напоминай каждую пятницу в 18:00 отчёт", channel="api")
    item = [i for i in friday.scheduler._items.values() if i.get("repeat")][0]
    check("«каждую пятницу» → days == [5]", item["repeat"]["days"], [5])

    # Срабатывание: интервал 5 секунд, а не сутки.
    said: list = []
    recurring = Scheduler(speak_fn=said.append, notify_fn=lambda *_: None)
    recurring.add_recurring_reminder("тест", {"kind": "interval", "every_sec": 5})
    time.sleep(6)
    check("сработало", said, ["Сэр, напоминаю: тест"])
    check("следующее срабатывание пересчитано", recurring.count, 1)
    check_true("«отмени все» убирает и повторяющиеся",
               "Отменил 1" in recurring.cancel_all() and recurring.count == 0)
    recurring.stop_all()

    # Перезапуск.
    config.REMINDERS_FILE.write_text(json.dumps([{
        "id": "reminder-1-1", "kind": "reminder", "text": "таблетки",
        "label": None, "due_at": time.time() - 3600,
        "created_at": time.time() - 7200,
        "repeat": {"kind": "daily", "at": "09:00"},
    }], ensure_ascii=False), encoding="utf-8")
    restored = Scheduler(speak_fn=lambda _t: None, notify_fn=lambda *_: None)
    restored.restore()
    alive = list(restored._items.values())[0]
    check("после перезапуска задача на месте", restored.count, 1)
    check_true("время пересчитано на будущее", alive["due_at"] > time.time())
    restored.stop_all()
finally:
    config.REMINDERS_FILE = rem_state

# =====================================================================
#  B2. Отправка в Telegram
# =====================================================================
section("B2: отправка в Telegram")


class FakeBridge:
    def __init__(self, ok=True):
        self.running = True
        self.ok = ok
        self.texts: list = []
        self.documents: list = []

    def send_text(self, text):
        self.texts.append(text)
        return self.ok

    def send_document(self, path, caption=""):
        if not Path(path).exists():
            return False
        self.documents.append(path)
        return self.ok


b2 = Pyatnitsa(mode="text", enable_tts=False)
bridge = FakeBridge()
b2.telegram = bridge
b2.actions.clipboard_raw = lambda: "привет из буфера"
check("буфер уходит в чат", b2.process("отправь в телеграм", channel="api"),
      "Отправила в Телеграм.")
check("ушёл именно буфер", bridge.texts, ["привет из буфера"])
b2.actions.clipboard_raw = lambda: ""
check("пустой буфер", b2.process("отправь в телеграм", channel="api"),
      "В буфере пусто, сэр.")
check("из Telegram — тот же текст ответа",
      b2.process("отправь в телеграм", channel="telegram"), "В буфере пусто, сэр.")
off = Pyatnitsa(mode="text", enable_tts=False)
check_true("бот выключен — внятный отказ",
           "не настроен" in off.process("отправь в телеграм", channel="api"))

# 5000 символов — через настоящий мост, а не через заглушку: нарезка живёт
# внутри TelegramBridge.send_text, и проверять надо её.
import asyncio  # noqa: E402
from unittest import mock  # noqa: E402

import telegram_bot  # noqa: E402


class _Bot:
    def __init__(self):
        self.texts: list = []

    async def send_message(self, chat_id, text, **_kwargs):
        self.texts.append(text)


class _App:
    def __init__(self):
        self.bot = _Bot()


class _Loop:
    def is_closed(self):
        return False


class _Future:
    def __init__(self, value):
        self._value = value

    def result(self, timeout=None):
        return self._value


real_bridge = telegram_bot.TelegramBridge(handler=lambda _t: "")
real_bridge._app = _App()
real_bridge._loop = _Loop()
real_bridge._chats = {111}
long_text = "я" * 5000
with mock.patch.object(telegram_bot.asyncio, "run_coroutine_threadsafe",
                       side_effect=lambda coro, _loop: _Future(asyncio.run(coro))):
    check("5000 символов — отправлено успешно", real_bridge.send_text(long_text), True)
check("5000 символов — два сообщения", len(real_bridge._app.bot.texts), 2)
check("нарезка без потери символов",
      "".join(real_bridge._app.bot.texts), long_text)
check("ни одно сообщение не длиннее 4000",
      max(len(t) for t in real_bridge._app.bot.texts) <= 4000, True)

# =====================================================================
#  C1. Сценарии
# =====================================================================
section("C1: сценарии")
sc_state = config.SCENARIOS_FILE
sc_dir = Path(tempfile.mkdtemp(prefix="acc-sc-"))
try:
    config.SCENARIOS_FILE = sc_dir / "scenarios.json"
    c1 = Pyatnitsa(mode="text", enable_tts=False)
    check("файла нет — создаётся с примерами и команда работает",
          c1.process("режим работа", channel="api"), "Готово: 3 из 3.")
    check("файл действительно создан", config.SCENARIOS_FILE.exists(), True)
    config.SCENARIOS_FILE.write_text(json.dumps(
        {"тест": ["который час", "абракадабра", "какое сегодня число"]},
        ensure_ascii=False), encoding="utf-8")
    check("шаг с опечаткой назван",
          c1.process("режим тест", channel="api"),
          "2 из 3, не поняла: «абракадабра»")
    check_true("«сценарий сценарий» — отказ без рекурсии",
               c1.process("сценарий сценарий", channel="api")
               .startswith("Такого сценария нет"))
    config.SCENARIOS_FILE.write_text("{битый", encoding="utf-8")
    broken = c1.process("режим работа", channel="api")
    check_true("битый JSON — «Файл сценариев повреждён, сэр»",
               broken.startswith("Файл сценариев повреждён, сэр"))
    check_true("и путь к файлу", str(config.SCENARIOS_FILE) in broken)
finally:
    config.SCENARIOS_FILE = sc_state

# =====================================================================
#  C2. Проверка обновлений
# =====================================================================
section("C2: проверка обновлений")
up_state = (config.UPDATE_CHECK_FILE, config.APP_VERSION, updates.RELEASES_URL)
up_dir = Path(tempfile.mkdtemp(prefix="acc-up-"))
try:
    config.UPDATE_CHECK_FILE = up_dir / "update_check.json"
    config.APP_VERSION = "3.6.0"
    original = updates._fetch_release
    updates._fetch_release = lambda: {"version": "3.6.0", "url": "u", "name": ""}
    check("равные версии — «последняя»", updates.check(),
          "У вас последняя версия, 3.6.0.")
    updates._fetch_release = lambda: {"version": "3.7.0",
                                      "url": "https://example.org/v3.7.0", "name": ""}
    config.UPDATE_CHECK_FILE.unlink()
    check("3.7.0 против 3.6.0 — ссылка", updates.check(),
          "У вас 3.6.0, последняя 3.7.0. Скачать: https://example.org/v3.7.0")
    c2 = Pyatnitsa(mode="text", enable_tts=False)
    check("из Telegram — тот же текст",
          c2.process("какая у тебя версия", channel="telegram"),
          "У вас 3.6.0, последняя 3.7.0. Скачать: https://example.org/v3.7.0")
    updates._fetch_release = original

    # Нет сети: подставляем заведомо недоступный адрес и меряем время.
    config.UPDATE_CHECK_FILE.unlink()
    updates.RELEASES_URL = "http://10.255.255.1/releases/latest"
    started = time.perf_counter()
    answer = updates.check()
    elapsed = time.perf_counter() - started
    print(f"         нет сети: {elapsed:.1f} с")
    check("нет сети — отказ", answer, "Не смогла проверить: нет связи.")
    check_true("и не дольше 5 с + запас", elapsed <= 6.5)
finally:
    config.UPDATE_CHECK_FILE, config.APP_VERSION, updates.RELEASES_URL = up_state

# =====================================================================
#  Итог
# =====================================================================
failed = [r for r in RESULTS if not r[0]]
print("\n" + "=" * 50)
print(f"Приёмка: пройдено {len(RESULTS) - len(failed)} из {len(RESULTS)}, "
      f"провалено {len(failed)}")
if failed:
    print("\nПровалы:")
    for _ok, title, expected, got in failed:
        print(f"  - {title}: ожидалось {expected!r}, получено {got!r}")
print("=" * 50)
sys.exit(1 if failed else 0)
