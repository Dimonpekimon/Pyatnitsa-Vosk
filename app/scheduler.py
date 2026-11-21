# -*- coding: utf-8 -*-
"""Таймеры и напоминания Пятницы с сохранением между запусками.

Раньше напоминания жили только в памяти и терялись при перезапуске.
Теперь они пишутся в ``data/reminders.json`` и восстанавливаются при старте.

Все изменения состояния (создание, отмена, сохранение и планирование
таймеров) выполняются под одним ``RLock``: без этого отмена могла гоняться
с созданием, а ``_save`` читал общий словарь, пока другой поток его менял.
"""

from __future__ import annotations

import math
import threading
import time
from datetime import datetime, timedelta

import config
from utils import human_duration, log, plural_ru, read_json, write_json


class Scheduler:
    #: Допустимые виды задач.
    _VALID_KINDS = ("timer", "reminder")
    #: Нижняя граница задержки планировщика (секунды).
    _MIN_DELAY = 0.1
    #: Верхняя граница задержки — защита от абсурдных/переполняющих значений (~10 лет).
    _MAX_DELAY = 10 * 365 * 24 * 60 * 60

    def __init__(self, speak_fn=None, notify_fn=None):
        self._speak = speak_fn
        self._notify = notify_fn
        self._items: dict = {}
        self._timers: dict = {}
        # RLock, а не Lock: _save_locked вызывается из методов, уже держащих
        # блокировку, и не должен упираться в самого себя.
        self._lock = threading.RLock()
        self._counter = 0
        self._token_seq = 0
        # После stop_all новые задачи не планируются, а «застрявшие» таймеры
        # не проговаривают уведомления.
        self._closed = False

    # ------------------------------------------------------------------
    #  Внутреннее
    #  Методы с суффиксом _locked вызываются только с удержанием self._lock.
    # ------------------------------------------------------------------
    def _new_id(self, kind: str) -> str:
        self._counter += 1
        return f"{kind}-{int(time.time())}-{self._counter}"

    @staticmethod
    def _coerce_seconds(seconds) -> float | None:
        """Преобразует пользовательскую задержку в конечное положительное число."""
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
            return None
        value = float(seconds)
        if not math.isfinite(value) or value <= 0:
            return None
        return value

    @classmethod
    def _clamp_delay(cls, delay) -> float:
        """Ограничивает задержку конечным положительным значением в допустимых рамках."""
        try:
            value = float(delay)
        except (TypeError, ValueError):
            return cls._MIN_DELAY
        if not math.isfinite(value) or value < cls._MIN_DELAY:
            return cls._MIN_DELAY
        if value > cls._MAX_DELAY:
            return cls._MAX_DELAY
        return value

    @staticmethod
    def _finite(value, default=None):
        """Возвращает конечное число или ``default`` для мусора/NaN/inf."""
        try:
            result = float(value)
        except (TypeError, ValueError):
            return default
        if not math.isfinite(result):
            return default
        return result

    def _save_locked(self) -> bool:
        """Пишет состояние на диск. Возвращает True только при реальной записи."""
        data = [
            {
                "id": item_id,
                "kind": item["kind"],
                "text": item["text"],
                "label": item.get("label"),
                "due_at": item["due_at"],
                "created_at": item["created_at"],
                "repeat": item.get("repeat"),
            }
            for item_id, item in self._items.items()
        ]
        return bool(write_json(config.REMINDERS_FILE, data))

    def _save(self) -> bool:
        """Потокобезопасная обёртка над :meth:`_save_locked`."""
        with self._lock:
            return self._save_locked()

    def _schedule_locked(self, item_id: str, delay) -> bool:
        """Планирует срабатывание. Возвращает False, если планировщик закрыт."""
        if self._closed:
            return False
        delay = self._clamp_delay(delay)
        self._token_seq += 1
        token = self._token_seq
        timer = threading.Timer(delay, self._fire, args=(item_id, token))
        timer.daemon = True
        self._timers[item_id] = timer
        item = self._items.get(item_id)
        if item is not None:
            item["_token"] = token
        timer.start()
        return True

    def _cancel_locked(self, item_id: str) -> None:
        timer = self._timers.pop(item_id, None)
        if timer is not None:
            timer.cancel()
        self._items.pop(item_id, None)

    # ------------------------------------------------------------------
    #  Повторяющиеся напоминания
    # ------------------------------------------------------------------
    @staticmethod
    def _parse_clock(value) -> tuple | None:
        """«09:00» -> (9, 0). None — значение битое."""
        try:
            hour_text, minute_text = str(value or "").split(":", 1)
            hour, minute = int(hour_text), int(minute_text)
        except (ValueError, TypeError):
            return None
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return None
        return hour, minute

    @classmethod
    def _normalize_repeat(cls, repeat) -> dict | None:
        """Проверяет и чистит описание повтора. None — повтор не задан/битый."""
        if not isinstance(repeat, dict):
            return None
        kind = str(repeat.get("kind") or "").strip().lower()
        if kind == "interval":
            every = cls._coerce_seconds(repeat.get("every_sec"))
            if every is None:
                return None
            return {"kind": "interval", "every_sec": every}
        if kind not in ("daily", "weekly"):
            return None
        clock = cls._parse_clock(repeat.get("at"))
        if clock is None:
            return None
        result = {"kind": kind, "at": f"{clock[0]:02d}:{clock[1]:02d}"}
        if kind == "weekly":
            days = []
            for value in repeat.get("days") or []:
                try:
                    day = int(value)
                except (TypeError, ValueError):
                    continue
                if 1 <= day <= 7 and day not in days:
                    days.append(day)
            if not days:
                return None
            result["days"] = sorted(days)
        return result

    @classmethod
    def _repeat_next(cls, repeat, now_ts: float | None = None) -> float | None:
        """Когда сработает в следующий раз. None — описание не разобралось.

        Считается по локальному времени через ``datetime``: при переводе часов
        «завтра в 09:00» остаётся девятью часами, а не сдвигается на час.
        """
        repeat = cls._normalize_repeat(repeat)
        if repeat is None:
            return None
        moment = time.time() if now_ts is None else float(now_ts)
        if repeat["kind"] == "interval":
            return moment + float(repeat["every_sec"])
        hour, minute = cls._parse_clock(repeat["at"])
        now = datetime.fromtimestamp(moment)
        if repeat["kind"] == "daily":
            candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if candidate.timestamp() <= moment:
                candidate += timedelta(days=1)
            return candidate.timestamp()
        days = set(repeat.get("days") or [])
        for offset in range(0, 8):
            candidate = (now + timedelta(days=offset)).replace(
                hour=hour, minute=minute, second=0, microsecond=0)
            if candidate.timestamp() <= moment:
                continue
            if candidate.isoweekday() in days:
                return candidate.timestamp()
        return None

    @staticmethod
    def _repeat_interval_label(seconds: float) -> str:
        """«каждые 30 минут», «каждый час», «каждую минуту»."""
        seconds = int(round(seconds))
        if seconds % 3600 == 0:
            hours = seconds // 3600
            return ("каждый час" if hours == 1
                    else f"каждые {hours} {plural_ru(hours, 'час', 'часа', 'часов')}")
        if seconds % 60 == 0:
            minutes = seconds // 60
            return ("каждую минуту" if minutes == 1
                    else f"каждые {minutes} {plural_ru(minutes, 'минуту', 'минуты', 'минут')}")
        return f"каждые {seconds} {plural_ru(seconds, 'секунду', 'секунды', 'секунд')}"

    #: Названия дней в том виде, в каком они звучат в «каждую пятницу».
    _WEEKDAY_LABELS = {
        1: "каждый понедельник", 2: "каждый вторник", 3: "каждую среду",
        4: "каждый четверг", 5: "каждую пятницу", 6: "каждую субботу",
        7: "каждое воскресенье",
    }

    @classmethod
    def _repeat_label(cls, repeat) -> str:
        """Человеческое описание повтора для списка задач."""
        repeat = cls._normalize_repeat(repeat)
        if repeat is None:
            return ""
        if repeat["kind"] == "interval":
            return cls._repeat_interval_label(repeat["every_sec"])
        at = repeat["at"]
        if repeat["kind"] == "daily":
            return f"каждый день в {at}"
        days = repeat.get("days") or []
        if days == [1, 2, 3, 4, 5]:
            return f"по будням в {at}"
        if days == [6, 7]:
            return f"по выходным в {at}"
        if len(days) == 1:
            return f"{cls._WEEKDAY_LABELS.get(days[0], 'каждый день')} в {at}"
        return f"по дням {', '.join(str(day) for day in days)} в {at}"

    def _fire(self, item_id: str, token: int) -> None:
        with self._lock:
            # Закрытый планировщик и устаревшие таймеры (отменённые или
            # перепланированные) не должны ничего проговаривать.
            if self._closed:
                return
            item = self._items.get(item_id)
            if item is None or item.get("_token") != token:
                return
            repeat = self._normalize_repeat(item.get("repeat"))
            if repeat is not None:
                # Повторяющаяся задача остаётся в списке: считаем следующий
                # момент и взводим таймер заново. Считать по локальному
                # времени, а не «+86400 секунд»: иначе перевод часов сдвигал
                # бы напоминание.
                item["repeat"] = repeat
                due_at = self._repeat_next(repeat)
                if due_at is None:
                    self._items.pop(item_id, None)
                    self._timers.pop(item_id, None)
                    self._save_locked()
                else:
                    item["due_at"] = due_at
                    self._schedule_locked(item_id, due_at - time.time())
                    if not self._save_locked():
                        log("Не удалось сохранить повторяющееся напоминание.", "warn")
            else:
                self._items.pop(item_id, None)
                self._timers.pop(item_id, None)
                if not self._save_locked():
                    log("Не удалось сохранить состояние после срабатывания задачи.", "warn")

        if item["kind"] == "timer":
            phrase = item.get("label") or "Сэр, время вышло."
        else:
            phrase = f"Сэр, напоминаю: {item['text']}"
        log(phrase, "info")
        if callable(self._notify):
            try:
                self._notify(config.ASSISTANT_NAME, phrase)
            except Exception:  # noqa: BLE001
                pass
        if callable(self._speak):
            try:
                self._speak(phrase)
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------
    #  Публичный API
    # ------------------------------------------------------------------
    @property
    def count(self) -> int:
        """Полное число активных задач (таймеры + напоминания)."""
        with self._lock:
            return len(self._items)

    def add_timer(self, seconds: int, label: str | None = None) -> str:
        delay = self._coerce_seconds(seconds)
        if delay is None:
            return "Не понял, на сколько поставить таймер, сэр."
        delay = min(delay, self._MAX_DELAY)
        label = (label or "").strip() or None
        with self._lock:
            if self._closed:
                return f"{config.ASSISTANT_NAME} уже выключается — новый таймер не ставлю, сэр."
            item_id = self._new_id("timer")
            now = time.time()
            self._items[item_id] = {
                "kind": "timer",
                "text": label or "таймер",
                "label": label,
                "due_at": now + delay,
                "created_at": now,
            }
            self._schedule_locked(item_id, delay)
            if not self._save_locked():
                # Не выдаём «установлен», если на диск ничего не легло.
                self._cancel_locked(item_id)
                return "Не удалось сохранить таймер, сэр."
        log(f"Таймер на {human_duration(delay)} установлен.", "info")
        return f"Таймер на {human_duration(delay)} установлен."

    def add_reminder(self, seconds: int, text: str) -> str:
        delay = self._coerce_seconds(seconds)
        text = (text or "").strip() or "напоминание"
        if delay is None:
            return "Не понял, через какое время напомнить, сэр."
        delay = min(delay, self._MAX_DELAY)
        with self._lock:
            if self._closed:
                return (f"{config.ASSISTANT_NAME} уже выключается — "
                        "напоминание не записываю, сэр.")
            item_id = self._new_id("reminder")
            now = time.time()
            self._items[item_id] = {
                "kind": "reminder",
                "text": text,
                "label": None,
                "due_at": now + delay,
                "created_at": now,
            }
            self._schedule_locked(item_id, delay)
            if not self._save_locked():
                self._cancel_locked(item_id)
                return "Не удалось сохранить напоминание, сэр."
        log(f"Напоминание «{text}» через {human_duration(delay)}.", "info")
        return f"Записал. Напомню через {human_duration(delay)}: {text}."

    def add_recurring_reminder(self, text: str, repeat: dict) -> str:
        """Повторяющееся напоминание: «каждый день в 9», «каждые 30 минут».

        Задача остаётся в списке после срабатывания: ``_fire`` пересчитывает
        момент и взводит таймер заново. Держать один таймер на сутки вперёд
        не нужно — планируем только до ближайшего срабатывания.
        """
        normalized = self._normalize_repeat(repeat)
        if normalized is None:
            return "Не понял, как часто напоминать, сэр."
        text = (text or "").strip() or "напоминание"
        with self._lock:
            if self._closed:
                return (f"{config.ASSISTANT_NAME} уже выключается — "
                        "напоминание не записываю, сэр.")
            due_at = self._repeat_next(normalized)
            if due_at is None:
                return "Не понял, когда напоминать, сэр."
            item_id = self._new_id("reminder")
            now = time.time()
            self._items[item_id] = {
                "kind": "reminder",
                "text": text,
                "label": None,
                "due_at": due_at,
                "created_at": now,
                "repeat": normalized,
            }
            self._schedule_locked(item_id, due_at - now)
            if not self._save_locked():
                self._cancel_locked(item_id)
                return "Не удалось сохранить напоминание, сэр."
        label = self._repeat_label(normalized)
        log(f"Повторяющееся напоминание «{text}» {label}.", "info")
        return f"Записал. Напомню {label}: {text}."

    def list_items(self) -> str:
        with self._lock:
            items = list(self._items.values())
        if not items:
            return "Активных напоминаний и таймеров нет, сэр."
        items.sort(key=lambda item: item["due_at"])
        parts = []
        for item in items:
            prefix = "таймер" if item["kind"] == "timer" else "напоминание"
            label = self._repeat_label(item.get("repeat"))
            if label:
                # У повторяющейся задачи важнее ритм, чем остаток до первого
                # срабатывания: «каждый день в 09:00» понятнее, чем «через 14 часов».
                parts.append(f"{prefix} «{item['text']}» — {label}")
                continue
            remaining = max(0, item["due_at"] - time.time())
            parts.append(f"{prefix} «{item['text']}» через {human_duration(remaining)}")
        return "Активные задачи: " + "; ".join(parts) + "."

    def cancel_all(self) -> str:
        with self._lock:
            count = len(self._items)
            for timer in self._timers.values():
                timer.cancel()
            self._timers.clear()
            self._items.clear()
            saved = self._save_locked() if count else True
        if not count:
            return "Нечего отменять, сэр."
        message = f"Отменил {count} задач."
        if not saved:
            message += " Но сохранить изменения не удалось."
        return message

    def cancel_kind(self, kind: str) -> str:
        """Отменяет только таймеры либо только напоминания."""
        kind = (kind or "").strip().lower()
        if kind not in self._VALID_KINDS:
            return "Не понял, что отменить: таймеры или напоминания, сэр."
        with self._lock:
            matched = [item_id for item_id, item in self._items.items()
                       if item["kind"] == kind]
            for item_id in matched:
                self._cancel_locked(item_id)
            saved = self._save_locked() if matched else True
        word = "таймеров" if kind == "timer" else "напоминаний"
        if not matched:
            return f"Активных {word} нет, сэр."
        message = f"Отменил {len(matched)} {word}."
        if not saved:
            message += " Но сохранить изменения не удалось."
        return message

    def cancel_latest(self, kind: str | None = None) -> str:
        """Отменяет только самую недавно созданную задачу (при желании — заданного вида)."""
        if kind is not None:
            kind = str(kind).strip().lower()
            if kind not in self._VALID_KINDS:
                return "Не понял, что отменить: таймеры или напоминания, сэр."
        with self._lock:
            best_id = None
            best_key = None
            for index, (item_id, item) in enumerate(self._items.items()):
                if kind is not None and item["kind"] != kind:
                    continue
                # created_at — основной критерий, порядок вставки — тай-брейк.
                key = (self._finite(item.get("created_at"), 0.0), index)
                if best_key is None or key > best_key:
                    best_key = key
                    best_id = item_id
            if best_id is None:
                return "Нечего отменять, сэр."
            item = self._items[best_id]
            self._cancel_locked(best_id)
            saved = self._save_locked()
        if item["kind"] == "timer":
            message = f"Отменил последний таймер «{item['text']}»."
        else:
            message = f"Отменил последнее напоминание «{item['text']}»."
        if not saved:
            message += " Но сохранить изменения не удалось."
        return message

    def cancel_matching(self, text: str) -> str:
        """Отменяет задачи, в тексте которых есть указанное слово.

        Пустой запрос больше НЕ отменяет всё подряд — иначе случайная пустая
        строка из распознавания речи стирала бы все напоминания.
        """
        needle = (text or "").strip().lower()
        if not needle:
            return "Уточните, что именно отменить, сэр."
        with self._lock:
            matched = [item_id for item_id, item in self._items.items()
                       if needle in item["text"].lower()]
            for item_id in matched:
                self._cancel_locked(item_id)
            saved = self._save_locked() if matched else True
        if not matched:
            return "Не нашёл такое напоминание, сэр."
        message = f"Отменил {len(matched)} напоминаний."
        if not saved:
            message += " Но сохранить изменения не удалось."
        return message

    def stop_all(self) -> None:
        """Останавливает планировщик: таймеры гасятся, новые задачи не создаются."""
        with self._lock:
            self._closed = True
            for timer in self._timers.values():
                timer.cancel()
            self._timers.clear()

    # ------------------------------------------------------------------
    #  Восстановление после перезапуска
    # ------------------------------------------------------------------
    def restore(self) -> int:
        data = read_json(config.REMINDERS_FILE, default=[])
        if not isinstance(data, list):
            return 0
        restored = 0
        missed: list = []
        with self._lock:
            now = time.time()
            for entry in data:
                # Каждая запись проверяется отдельно: битая не должна ронять
                # восстановление остальных.
                if not isinstance(entry, dict):
                    continue
                item_id = entry.get("id")
                if not isinstance(item_id, str) or not item_id.strip():
                    continue
                if item_id in self._items:
                    # Повторное восстановление (или дубликат id в файле) идемпотентно.
                    continue
                kind = entry.get("kind", "reminder")
                if kind not in self._VALID_KINDS:
                    continue
                due_at = self._finite(entry.get("due_at"))
                repeat = self._normalize_repeat(entry.get("repeat"))
                if repeat is None and due_at is None:
                    continue
                created_at = self._finite(entry.get("created_at"), now)
                raw_text = entry.get("text")
                text = raw_text.strip() if isinstance(raw_text, str) and raw_text.strip() \
                    else "напоминание"
                raw_label = entry.get("label")
                label = raw_label.strip() if isinstance(raw_label, str) and raw_label.strip() \
                    else None
                if repeat is not None:
                    # Повторяющуюся задачу не «догоняем» пачкой: считаем
                    # следующий момент, а пропущенное один раз называем вслух.
                    next_due = self._repeat_next(repeat, now)
                    if next_due is None:
                        continue
                    if due_at is not None and due_at <= now:
                        missed.append(text)
                    due_at = next_due
                self._items[item_id] = {
                    "kind": kind,
                    "text": text,
                    "label": label,
                    "due_at": due_at,
                    "created_at": created_at,
                    "repeat": repeat,
                }
                delay = due_at - now
                if delay <= 0:
                    # Просроченное проговариваем сразу — прежняя семантика сохранена.
                    delay = 1.0
                self._schedule_locked(item_id, delay)
                restored += 1
        if missed:
            self._report_missed(missed)
        if restored:
            log(f"Восстановлено напоминаний: {restored}.", "info")
        return restored

    def _report_missed(self, missed: list) -> None:
        """Один короткий доклад о пропущенном, а не пачка срабатываний."""
        listed = "; ".join(missed[:3])
        phrase = f"Пока я спала, пропустила: {listed}."
        log(phrase, "info")
        if callable(self._notify):
            try:
                self._notify(config.ASSISTANT_NAME, phrase)
            except Exception:  # noqa: BLE001
                pass
        if callable(self._speak):
            try:
                self._speak(phrase)
            except Exception:  # noqa: BLE001
                pass

    def upcoming(self, limit: int = 3) -> list:
        """Ближайшие задачи — для утреннего брифинга."""
        with self._lock:
            items = sorted(self._items.values(), key=lambda item: item["due_at"])
        result = []
        for item in items[:limit]:
            remaining = max(0, item["due_at"] - time.time())
            result.append(f"{item['text']} через {human_duration(remaining)}")
        return result

    @staticmethod
    def now_text() -> str:
        return datetime.now().strftime("%H:%M")
