# -*- coding: utf-8 -*-
"""Системные действия Пятницы.

Каждый метод возвращает строку-ответ (её озвучит ядро) либо None.
Все операции защищены проверками: если нужной библиотеки нет, ассистент
скажет об этом, а не упадёт.

Класс ``Actions`` — фасад: сам он ничего не делает, а собирает домены
(``system``, ``apps``, ``media``, ``info``) в один объект с прежними именами
методов. Для вызывающего кода ничего не изменилось::

    from actions import Actions, CalcError, calculate, parse_duration
"""

from __future__ import annotations

from utils import CalcError, log

from . import failures as failure_log
from .apps import AppsMixin
from .calc import calculate, extract_duration, parse_duration, prepare_expression
from .info import (
    InfoMixin,
    _city_alias,
    _city_candidates,
    _city_stem,
    _strip_preposition,
)
from .media import SCREENSHOT_TIMEOUT_SEC, MediaMixin
from .music import MusicMixin
from .system import SystemMixin

__all__ = [
    "Actions",
    "CalcError",
    "calculate",
    "extract_duration",
    "parse_duration",
    "prepare_expression",
    # Внутренние помощники геокодера: их проверяет selftest.py.
    "_city_alias",
    "_city_candidates",
    "_city_stem",
    "_strip_preposition",
    # Реэкспорт для тестов: test_screen_report подменяет таймаут и логгер
    # на уровне пакета, поэтому оба имени обязаны здесь быть.
    "SCREENSHOT_TIMEOUT_SEC",
    "log",
]


class Actions(SystemMixin, AppsMixin, MediaMixin, InfoMixin, MusicMixin):
    """Фасад над доменами. Порядок наследования задаёт поиск метода."""

    def __init__(self):
        self._volume = None
        self._city_cache: dict = {}
        # Путь последнего найденного файла: его отправляет «отправь файл
        # в телеграм». None — поиска ещё не было или он ничего не нашёл.
        self.last_found_file = None

    # ---------------- СБОИ ----------------
    # Сами сбои считает actions/failures.py: часть перехватов стоит в
    # @staticmethod-помощниках, где self недоступен, а счётчик нужен общий.
    @property
    def failures(self) -> dict:
        """Копия счётчика сбоев: имя места → число сбоев."""
        return failure_log.snapshot()

    def failure_report(self) -> str:
        """Строка для ``status()``; пустая, если сбоев не было."""
        return failure_log.report()
