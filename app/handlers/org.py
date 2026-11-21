# -*- coding: utf-8 -*-
"""Напоминания, таймеры, переводы, поиск и прочее.

Часть класса ``Pyatnitsa``: методы-обработчики живут здесь, а сам класс
в ``pyatnitsa_core`` остаётся их наследником. Имена и сигнатуры не менялись.
"""

from __future__ import annotations

from actions import CalcError, calculate, parse_duration
from brain import BrainUnavailable
from events import emit_ui
from responses import ResponseBank
from utils import log, normalize_text


class OrgHandlers:
    def _h_joke(self, _raw, _alias) -> str:
        return ResponseBank.get("joke")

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
        return self.actions.find_file(query)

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
    def _h_reminder(self, raw, alias) -> str:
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
