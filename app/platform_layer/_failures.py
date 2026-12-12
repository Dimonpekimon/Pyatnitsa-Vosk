# -*- coding: utf-8 -*-
"""Счётчик сбоев приложения — общий для всех платформ.

``actions.failures`` зависит только от ``utils``, но и тот тянет ``config``,
который при импорте читает настройки и создаёт папки. Поэтому платформенный
слой импортирует счётчик лениво — как и остальные модули приложения.
"""

from __future__ import annotations


def note_failure(place: str, message: str) -> None:
    """Учитывает сбой в общем счётчике (``status()`` покажет его в отчёте)."""
    from actions.failures import note

    note(place, message)
