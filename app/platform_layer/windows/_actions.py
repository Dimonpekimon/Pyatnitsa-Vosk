# -*- coding: utf-8 -*-
"""Один экземпляр ``Actions`` на весь платформенный слой.

Адаптеры не создают свой ``Actions``: у него есть кэш COM-интерфейса
громкости (``self._volume``), и второй экземпляр означал бы вторую
инициализацию COM и потерянный кэш.

Импорт ``actions`` — внутри функции: пакет тянет за собой ``config``,
который при импорте читает настройки и создаёт папки. Платформенный слой
не должен делать этого только потому, что его импортировали.
"""

from __future__ import annotations

import threading

_actions = None
_lock = threading.Lock()


def get_actions():
    """Общий экземпляр ``Actions``. Создаётся при первом обращении."""
    global _actions
    if _actions is not None:
        return _actions
    with _lock:
        if _actions is None:
            from actions import Actions

            _actions = Actions()
        return _actions
