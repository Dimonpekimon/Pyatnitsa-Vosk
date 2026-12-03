# -*- coding: utf-8 -*-
"""Интерфейс Пятницы: окно «от матери», перенесённое на конвейер тестовой версии.

Пакет повторяет архитектуру настольного окна рабочей Пятницы 3.7, но источник
событий другой — не ядро 3.7, а конвейер ``voice``:

    конвейер (поток микрофона) ──► EventBus ──► SSE ──► окно (HTML/CSS/JS)
                                     ▲
    окно (текст, стоп, сброс) ──► AssistantSession ──► конвейер

Три модуля и одна ответственность у каждого:

* :mod:`ui.events` — шина: подписчики и короткая история для переподключения;
* :mod:`ui.session` — владелец ядра и конвейера, единственная точка правды;
* :mod:`ui.server` — HTTP/SSE-мост и раздача статики окна.

Запуск — :mod:`ui.launcher` (мост + окно Electron, либо браузер как резерв).
"""

from __future__ import annotations

__all__ = ["AssistantSession", "EventBus", "UiServer"]


def __getattr__(name: str):
    """Ленивые реэкспорты: импорт пакета не тянет ядро Пятницы.

    ``ui.session`` поднимает ``pyatnitsa_core`` (а с ним модели и звук). Тестам
    шины и сервера это не нужно — поэтому тяжёлые модули подгружаются только
    при фактическом обращении к их именам.
    """
    if name == "EventBus":
        from ui.events import EventBus

        return EventBus
    if name == "AssistantSession":
        from ui.session import AssistantSession

        return AssistantSession
    if name == "UiServer":
        from ui.server import UiServer

        return UiServer
    raise AttributeError(f"module 'ui' has no attribute {name!r}")
