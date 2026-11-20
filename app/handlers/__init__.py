# -*- coding: utf-8 -*-
"""Обработчики команд Pyatnitsa, разложенные по темам.

Ядро (``pyatnitsa_core``) собирает их в один класс-наследник, поэтому для
вызывающего кода ничего не меняется: ``Pyatnitsa`` умеет всё то же самое.
"""

from __future__ import annotations

from .dialog import DialogHandlers

__all__ = ["DialogHandlers"]
