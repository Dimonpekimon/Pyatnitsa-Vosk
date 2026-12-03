# -*- coding: utf-8 -*-
"""Обработчики команд Pyatnitsa, разложенные по темам.

Ядро (``pyatnitsa_core``) собирает их в один класс-наследник, поэтому для
вызывающего кода ничего не меняется: ``Pyatnitsa`` умеет всё то же самое.
"""

from __future__ import annotations

from .apps import AppHandlers
from .creative import CreativeHandlers
from .dialog import DialogHandlers
from .media import MediaHandlers
from .org import OrgHandlers
from .system import SystemHandlers

__all__ = ["AppHandlers", "CreativeHandlers", "DialogHandlers", "MediaHandlers",
           "OrgHandlers", "SystemHandlers"]
