# -*- coding: utf-8 -*-
"""Счётчик сбоев: реэкспорт общей реализации.

Файл остался ради совместимости импортов внутри ``windows/``: сама
реализация теперь одна на все платформы — ``platform_layer/_failures.py``.
"""

from __future__ import annotations

from .._failures import note_failure

__all__ = ["note_failure"]
