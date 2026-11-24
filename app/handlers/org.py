# -*- coding: utf-8 -*-
"""Напоминания, таймеры, переводы, поиск и прочее.

Часть класса ``Pyatnitsa``: методы-обработчики живут здесь, а сам класс
в ``pyatnitsa_core`` остаётся их наследником. Имена и сигнатуры не менялись.
"""

from __future__ import annotations

import re

import scenarios
import updates
from actions import CalcError, calculate, parse_duration
from brain import BrainUnavailable
from events import emit_ui
from responses import ResponseBank
from utils import log, normalize_text, plural_ru, words_to_number


class OrgHandlers:
    #: Служебные слова, которые не являются темой шутки.
    _JOKE_FILLERS = frozenset({
        "расскажи", "расскажите", "мне", "пожалуйста", "плиз", "сэр", "пожалуй",
        "пятница", "шутку", "шутка", "шутки", "анекдот", "анекдоты", "про",
        "о", "об", "обо", "на", "тему", "что", "нибудь",
    })

    def _h_joke(self, raw, alias) -> str:
        """Шутка: с темой — от нейросети, без темы — из банка реплик.

        Банк хорош тем, что работает без интернета, но на «расскажи шутку про
        кота» он отвечал шуткой про программистов. Поэтому тему отдаём модели,
        а её отказ молча возвращает банк.
        """
        topic = self._joke_topic(raw, alias)
        if topic:
            try:
                return self.brain.ask(
                    f"Расскажи короткий смешной анекдот на русском про {topic}. "
                    "Одно-два предложения, без вступления и без пояснений.",
                    remember=False)
            except BrainUnavailable as exc:
                log(f"Шутка по теме недоступна: {exc}", "warn")
        return ResponseBank.get("joke")

    @classmethod
    def _joke_topic(cls, raw: str, alias: str) -> str:
        """Тема шутки из фразы: «расскажи шутку про кота» -> «кота»."""
        text = normalize_text(raw)
        if alias:
            text = text.replace(normalize_text(alias), " ")
        words = [word for word in text.split() if word not in cls._JOKE_FILLERS]
        return " ".join(words).strip(" ,.-")[:60]

    def _h_status(self, _raw, _alias) -> str:
        return self.status()

    def _h_help(self, _raw, _alias) -> str:
        return self.help_text()

    def _h_reset_dialog(self, _raw, _alias) -> str:
        self._reset_dialog()
        return ResponseBank.get("reset_dialog")

    def _h_exit(self, _raw, _alias) -> str:
        self._running = False
        return ResponseBank.get("exit")

    def _h_show_ui(self, _raw, _alias) -> str:
        """Возвращает развёрнутое окно на экран."""
        emit_ui("dialog")
        return ResponseBank.get("show_ui")

    # ==================================================================
    #  ОБРАБОТЧИКИ: МЕССЕНДЖЕРЫ, СИСТЕМА, НОВЫЕ УТИЛИТЫ
    # ==================================================================
    def _h_telegram(self, _raw, _alias) -> str:
        return self.actions.open_telegram()

    def _h_discord(self, _raw, _alias) -> str:
        return self.actions.open_discord()

    def _h_launch_app(self, raw, _alias) -> str:
        """«Открой приложение телеграм» — запуск любой программы по имени."""
        name = self._strip_aliases(raw, (
            "открой приложение на компьютере", "запусти приложение на компьютере",
            "открой приложение", "запусти приложение", "открой программу",
            "запусти программу", "включи программу", "включи приложение",
            "открой утилиту", "запусти утилиту", "открой прогу", "запусти прогу"))
        if not name:
            return "Какую программу открыть, сэр?"
        return self.actions.open_app(name)

    def _h_settings(self, raw, _alias) -> str:
        return self.actions.open_settings(raw)

    def _h_convert(self, raw, _alias) -> str:
        """Одна команда «переведи»: единицы измерения или перевод текста.

        Различаем по названию языка: «переведи на английский привет» — работа
        для нейросети, «переведи 5 километров в мили» — арифметика, которую
        считаем сами и мгновенно.
        """
        text = normalize_text(raw)
        if "перев" in text or "перевод" in text:
            for key, language in self._TRANSLATE_LANGS:
                if key not in text:
                    continue
                words = [word for word in text.split()
                         if key not in word and word not in self._TRANSLATE_FILLERS]
                phrase = " ".join(words).strip(" ,.-")
                if not phrase:
                    return f"Что перевести на {language}, сэр?"
                try:
                    return self.brain.ask(
                        f"Переведи на {language} и выведи только перевод, "
                        f"без пояснений и кавычек: {phrase}", remember=False)
                except BrainUnavailable as exc:
                    log(f"Перевод недоступен: {exc}", "warn")
                    return "Нейросеть недоступна — перевести не могу, сэр."
        return self.actions.convert_units(raw)

    def _h_days_until(self, raw, _alias) -> str:
        return self.actions.days_until(raw)

    def _h_percent(self, raw, _alias) -> str:
        return self.actions.percent_of(raw)

    def _h_find_file(self, raw, _alias) -> str:
        query = self._strip_aliases(raw, (
            "найди на компьютере файл", "найди файл на компьютере",
            "где находится файл", "где лежит файл", "найди файл", "найди файлы",
            "поищи файл", "поиск файла", "найди папку", "найди документ",
            "где документ", "где файл"))
        answer = self.actions.find_file(query)
        # Запоминаем путь для «отправь файл в телеграм».
        self._last_found_file = getattr(self.actions, "last_found_file", None)
        return answer

    def _h_choose(self, raw, _alias) -> str:
        return self.actions.choose_between(raw)

    def _h_show_desktop(self, _raw, _alias) -> str:
        return self.actions.show_desktop()

    def _h_check_internet(self, _raw, _alias) -> str:
        return self.actions.check_internet()

    def _h_currency(self, raw, _alias) -> str:
        return self.actions.currency_rate(raw)

    # ==================================================================
    #  ОБРАБОТЧИКИ: НАПОМИНАНИЯ И ТАЙМЕРЫ
    # ==================================================================
    #: Дни недели в ISO-нумерации (понедельник — 1). Основа слова, а не полное
    #: название: «каждую пятницу», «по пятницам», «каждый вторник».
    _WEEKDAY_ISO = (("понедельник", 1), ("вторник", 2), ("сред", 3),
                    ("четверг", 4), ("пятниц", 5), ("суббот", 6),
                    ("воскресен", 7))

    _REPEAT_INTERVAL_RE = re.compile(
        r"кажд\w*\s+(\d+|[а-я]+)\s*(минут\w*|час\w*|секунд\w*)")

    _REPEAT_WORDS_RE = re.compile(
        r"\b(?:каждый\s+день|каждое\s+утро|каждый\s+вечер|каждые\s+сутки|"
        r"кажд\w*|ежеднев\w*|каждодневн\w*|по\s+будням|по\s+выходным|"
        r"в\s+будни|в\s+выходные|будни\w*|выходн\w*|напоминай|напоминать|"
        r"понедельник\w*|вторник\w*|сред\w*|четверг\w*|пятниц\w*|суббот\w*|"
        r"воскресен\w*)\b")

    @classmethod
    def _extract_repeat(cls, raw: str):
        """Распознаёт повтор в фразе: daily / weekly / interval. None — нет."""
        text = normalize_text(raw)
        if not any(key in text for key in ("кажд", "ежеднев", "будн", "выходн")):
            return None
        if "по будням" in text or "в будни" in text or "будний день" in text:
            return {"kind": "weekly", "days": [1, 2, 3, 4, 5]}
        if "по выходным" in text or "в выходные" in text or "каждые выходные" in text:
            return {"kind": "weekly", "days": [6, 7]}
        for stem, day in cls._WEEKDAY_ISO:
            if re.search(rf"(?:кажд\w*|по)\s+{stem}", text):
                return {"kind": "weekly", "days": [day]}
        if ("каждый день" in text or "каждые сутки" in text
                or "ежеднев" in text or "каждоднев" in text):
            return {"kind": "daily"}
        if "полчас" in text:
            return {"kind": "interval", "every_sec": 1800}
        match = cls._REPEAT_INTERVAL_RE.search(text)
        if match:
            amount_text, unit = match.group(1), match.group(2)
            if amount_text.isdigit():
                amount = int(amount_text)
            else:
                amount = int(re.sub(r"\D", "", words_to_number(amount_text)) or 0)
            if amount > 0:
                factor = 3600 if unit.startswith("час") else \
                    60 if unit.startswith("минут") else 1
                return {"kind": "interval", "every_sec": amount * factor}
        if "каждый час" in text:
            return {"kind": "interval", "every_sec": 3600}
        return None

    @classmethod
    def _strip_repeat_words(cls, text: str) -> str:
        """Убирает из текста напоминания слова повтора и дни недели."""
        return " ".join(cls._REPEAT_WORDS_RE.sub(" ", text or "").split()).strip(" ,.-")

    def _h_reminder(self, raw, alias) -> str:
        repeat = self._extract_repeat(raw)
        if repeat is not None:
            return self._add_recurring_reminder(raw, repeat)
        seconds = parse_duration(raw)
        clock = None
        if seconds is None:
            # Абсолютное время: «напомни в 18:30», «разбуди в семь утра».
            # Раньше такие фразы понимались только как интервал, и ассистент
            # переспрашивал «через какое время», хотя время уже назвали.
            clock = self._extract_clock_time(raw)
            if clock is not None:
                seconds = self._seconds_until(clock)
        text = self._extract_reminder_text(raw, clock=clock)
        if not text:
            # «Разбуди в 7 утра» и «поставь будильник на 6:45» — время названо,
            # а дела нет: для будильника делом считаем сам подъём.
            speech = normalize_text(raw)
            if "разбуд" in speech or "будильник" in speech:
                text = "подъём"
        if not text:
            return "Что именно напомнить, сэр?"
        if seconds is None:
            return f"Через какое время напомнить: «{text}»?"
        return self.scheduler.add_reminder(seconds, text)

    def _add_recurring_reminder(self, raw: str, repeat: dict) -> str:
        """Повторяющееся напоминание: время, текст и запись в планировщик."""
        clock = None
        if repeat["kind"] in ("daily", "weekly"):
            clock = self._extract_clock_time(raw)
            if clock is None:
                return ("Во сколько напоминать, сэр? Например, "
                        "«напоминай каждый день в 9».")
            repeat["at"] = f"{clock[0]:02d}:{clock[1]:02d}"
        text = self._extract_reminder_text(raw, clock=clock)
        text = self._strip_repeat_words(text)
        if not text:
            return "Что именно напоминать, сэр?"
        return self.scheduler.add_recurring_reminder(text, repeat)

    def _h_timer(self, raw, _alias) -> str:
        seconds = parse_duration(raw)
        if seconds is None:
            return "На сколько поставить таймер, сэр?"
        return self.scheduler.add_timer(seconds)

    def _h_list_tasks(self, _raw, _alias) -> str:
        return self.scheduler.list_items()

    def _h_cancel_tasks(self, _raw, _alias) -> str:
        return self.scheduler.cancel_all()

    # ==================================================================
    #  ОБРАБОТЧИКИ: МАТЕМАТИКА И ПОИСК
    # ==================================================================
    def _h_calc(self, raw, _alias):
        # Проценты считаются отдельно: «сколько будет 15 процентов от 2000»
        # обычный калькулятор не разбирает, а ответ здесь арифметический и
        # точный — незачем отдавать его нейросети.
        text = normalize_text(raw)
        if "%" in (raw or "") or "процент" in text:
            return self.actions.percent_of(raw)
        try:
            result = calculate(raw)
        except CalcError as exc:
            log(f"Калькулятор: {exc} — передаю запрос модели.", "debug")
            return None  # пусть ответит LLM
        return f"Получается {result}."

    def _h_search(self, raw, alias) -> str:
        query = self._strip_aliases(raw, ("поиск в интернете", "найди в интернете",
                                          "поищи в интернете", "найди в сети",
                                          "поищи в сети", "найди информацию",
                                          "поищи информацию", "погугли", "загугли",
                                          "найди", "поищи", "ищи"))
        if not query:
            return "Что именно найти, сэр?"
        return self.actions.web_search(query)

    def _h_repeat(self, _raw, _alias) -> str:
        """Повторяет последний ответ ассистента."""
        if not self.last_response:
            return "Мне пока нечего повторять, сэр."
        return self.last_response

    def _h_what_heard(self, _raw, _alias) -> str:
        """Что услышал микрофон и какой командой это оказалось.

        Три состояния: фраза была и команда нашлась, фраза была и ушла
        нейросети, фразы не было вовсе. Спрашивают всегда про предыдущую
        реплику — текущая команда уже перезаписала бы поля.
        """
        heard = (getattr(self, "_prev_heard", "") or "").strip()
        if not heard:
            return "Пока ничего не слышала, сэр."
        intent_name = (getattr(self, "_prev_intent", "") or "").strip()
        if intent_name:
            return f"Услышала: «{heard}». Команда: {intent_name}."
        return f"Услышала: «{heard}». Команды не нашла, ответила сама."

    def _h_cancel_last_task(self, _raw, _alias) -> str:
        """Отменяет только самую недавно созданную задачу."""
        return self.scheduler.cancel_latest()

    # ==================================================================
    #  СЦЕНАРИИ
    # ==================================================================
    def _h_scenario(self, raw, _alias) -> str:
        """«Режим работа»: выполняет шаги сценария из data/scenarios.json.

        Шаги идут через ``_execute_single``, а не через ``process``: иначе
        каждая часть попала бы в окно отдельной репликой и в журнал как
        самостоятельная команда. Проверка кода (A5) остаётся включённой —
        сценарий с выключением компьютера спросит PIN.
        """
        if getattr(self, "_scenario_depth", 0) > 0:
            # Сценарий внутри сценария запрещён: это не «мощнее», а быстрый
            # способ получить лавину команд из одной фразы.
            return "Сценарий внутри сценария нельзя, сэр."
        try:
            known = scenarios.load()
        except ValueError as exc:
            return (f"Файл сценариев повреждён, сэр. Проверьте {exc} "
                    f"или удалите его — тогда я создам новый.")
        if not known:
            return ("Сценариев пока нет, сэр. Файл "
                    f"{scenarios.scenarios_file()} пуст.")
        name = scenarios.name_from_phrase(raw, known)
        if not name:
            return (f"Такого сценария нет, сэр. Знаю: "
                    f"{', '.join(known)}.")
        steps = known.get(name) or []
        if not steps:
            return f"В сценарии «{name}» нет шагов, сэр."

        self._scenario_depth += 1
        try:
            done, failed = scenarios.run(
                name, self._scenario_step,
                should_stop=lambda: self._pending_guard is not None,
                steps=steps)
        finally:
            self._scenario_depth -= 1
        if self._pending_guard is not None:
            # Шаг попросил код: остальные не выполняем, иначе они съели бы
            # введённый код как команды.
            return f"Назовите код, сэр. Сценарий «{name}» ждёт подтверждения."
        total = len(done) + len(failed)
        if not failed:
            return f"Готово: {total} из {total}."
        missed = ", ".join(f"«{step}»" for step in failed)
        return f"{len(done)} из {total}, не поняла: {missed}"

    def _scenario_step(self, step: str):
        """Один шаг сценария. ``None`` — шаг не выполнен.

        Нераспознанный шаг не уходит нейросети: сценарий — это список команд,
        и «не поняла» здесь честнее, чем ответ модели на опечатку.
        """
        intent, _alias = self.match_intent(step)
        if intent is None:
            log(f"Сценарий: шаг «{step}» не распознан.", "warn")
            return None
        if intent.name in ("scenario", "scenario_list"):
            log(f"Сценарий: вложенный сценарий «{step}» запрещён.", "warn")
            return None
        return self._execute_single(step)

    def _h_scenario_list(self, _raw, _alias) -> str:
        """«Какие есть сценарии»: имена и число шагов."""
        try:
            known = scenarios.load()
        except ValueError as exc:
            return (f"Файл сценариев повреждён, сэр. Проверьте {exc} "
                    f"или удалите его — тогда я создам новый.")
        if not known:
            return ("Сценариев пока нет, сэр. Файл "
                    f"{scenarios.scenarios_file()} пуст.")
        parts = []
        for name, steps in known.items():
            count = len(steps)
            word = plural_ru(count, "шаг", "шага", "шагов")
            parts.append(f"{name} — {count} {word}")
        return (f"Сценарии, сэр: {'; '.join(parts)}. "
                f"Правятся в {scenarios.scenarios_file()}.")

    # ==================================================================
    #  ПРОВЕРКА ОБНОВЛЕНИЙ
    # ==================================================================
    def _h_check_updates(self, _raw, _alias) -> str:
        """«Какая у тебя версия»: текущая, последняя и ссылка на релиз.

        Только информация: ни скачивания, ни самозамены exe. Сеть спрашивается
        с таймаутом 5 секунд и кэшем на сутки — анонимный GitHub API даёт
        60 запросов в час, и повторные вопросы не должны его исчерпывать.
        """
        return updates.check()
