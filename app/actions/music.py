# -*- coding: utf-8 -*-
"""Музыка в браузере: трек по названию.

Часть класса ``Actions`` (см. ``actions/__init__.py``): метод живёт здесь, а
сам класс остаётся фасадом с прежними именами. Поиск трека — в модуле
:mod:`music`, здесь только запуск браузера и человеческая реплика.
"""

from __future__ import annotations

import webbrowser

import music

from .failures import note as _fail


class MusicMixin:
    def play_music(self, query: str, reason: str = "") -> str:
        """Открывает трек (или поиск) в браузере. Возвращает реплику.

        Ответ всегда говорит, что именно произошло: нашлась песня — её
        название, не нашлась — что открыт поиск и трек надо выбрать самому.
        Иначе «включила» без звука выглядит как поломка. ``reason`` —
        приставка вроде «Подобрала под вечер.»: её передаёт подбор музыки,
        чтобы не склеивать два ответа в один кривой.
        """
        cleaned = music.clean_query(query)
        if not cleaned:
            return "Не расслышала название песни, сэр. Повторите."
        url, title = music.play_url(cleaned)
        if not url:
            return "Не поняла, что включить, сэр."
        try:
            webbrowser.open(url)
        except Exception as exc:  # noqa: BLE001 — браузера может не быть вовсе
            _fail("музыка", f"Не удалось открыть браузер с музыкой: {exc}")
            return "Не удалось открыть браузер, сэр."
        lead = f"{reason} " if reason else ""
        if title:
            return f"{lead}Включаю «{music.short_title(title)}» в браузере, сэр."
        return (f"{lead}Точного совпадения не нашла — открыла поиск «{cleaned}» "
                "в браузере, сэр. Выберите трек.")
