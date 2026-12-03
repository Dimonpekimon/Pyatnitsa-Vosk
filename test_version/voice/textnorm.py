# -*- coding: utf-8 -*-
"""Числа словами — реализация в ядре (``app/textnorm.py``).

Модуль общий: им пользуются и тестовая версия, и сборщик голосового пака,
иначе правила чтения чисел разъехались бы между ними.
"""

from __future__ import annotations

from textnorm import number_to_words, verbalize  # noqa: F401

__all__ = ["number_to_words", "verbalize"]
