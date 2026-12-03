# -*- coding: utf-8 -*-
"""Разговор: время, дата, погода, приветствия, болтовня.

Часть класса ``Pyatnitsa``: методы-обработчики живут здесь, а сам класс
в ``pyatnitsa_core`` остаётся их наследником. Имена и сигнатуры не менялись.
"""

from __future__ import annotations

from datetime import datetime

import config
from responses import ResponseBank

from .common import _MONTHS_GENITIVE, _WEEKDAYS


class DialogHandlers:
    # ==================================================================
    #  ОБРАБОТЧИКИ: ВРЕМЯ, ПОГОДА, ОБЩЕНИЕ
    # ==================================================================
    def _h_time(self, _raw, _alias) -> str:
        return ResponseBank.get("time", value=datetime.now().strftime("%H:%M"))

    def _h_date(self, _raw, _alias) -> str:
        now = datetime.now()
        value = f"{now.day} {_MONTHS_GENITIVE[now.month - 1]} {now.year} года, {_WEEKDAYS[now.weekday()]}"
        return ResponseBank.get("date", value=value)

    def _h_weather(self, raw, _alias) -> str:
        return self.actions.weather(self._extract_city(raw))

    def _h_briefing(self, _raw, _alias) -> str:
        now = datetime.now()
        parts = [
            ResponseBank.get("briefing_lead"),
            f"Сейчас {now.strftime('%H:%M')}, {now.day} {_MONTHS_GENITIVE[now.month - 1]}.",
            self.actions.weather(None),
        ]
        upcoming = self.scheduler.upcoming()
        if upcoming:
            parts.append("Планы: " + "; ".join(upcoming) + ".")
        else:
            parts.append("Напоминаний на сегодня нет.")
        return " ".join(parts)

    def _h_greeting(self, _raw, _alias) -> str:
        return ResponseBank.get("greeting")

    def _h_how_are_you(self, _raw, _alias) -> str:
        return ResponseBank.get("how_are_you")

    def _h_thanks(self, _raw, _alias) -> str:
        return ResponseBank.get("thanks")

    def _h_praise(self, _raw, _alias) -> str:
        return ResponseBank.get("praise")

    def _h_affection(self, _raw, _alias) -> str:
        return ResponseBank.get("affection")

    def _h_apology(self, _raw, _alias) -> str:
        return ResponseBank.get("apology")

    def _h_who_are_you(self, _raw, _alias) -> str:
        return ResponseBank.get("who_are_you", name=config.ASSISTANT_NAME)

    def _h_good_night(self, _raw, _alias) -> str:
        return ResponseBank.get("good_night")
