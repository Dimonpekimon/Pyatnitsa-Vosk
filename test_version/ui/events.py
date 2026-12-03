# -*- coding: utf-8 -*-
"""Шина событий: один производитель (конвейер) → много окон (SSE).

Зачем шина, а не прямая запись в сокет: событий два вида — «редкие» (реплики,
состояния) и «частые» (уровень звука, 20 раз в секунду). Окно может
переподключиться в любой момент (перезапуск, обрыв SSE, второе окно), и ему
нужна история реплик, но **не** история уровней: 200 столбиков звука при
подключении — это мусор, который сразу улетает в корзину.

Поэтому история хранит только осмысленные события (:data:`HISTORY_KINDS`), а
уровни идут живьём. Подписчик получает ограниченную очередь: если окно не
успевает читать, событие теряется, но соединение остаётся живым — для
визуализатора это правильный компромисс.
"""

from __future__ import annotations

import itertools
import queue
import threading
import time
from collections import deque
from typing import Any

#: Сколько событий помнить по умолчанию (переопределяется настройкой ui).
DEFAULT_HISTORY = 200
#: Размер очереди подписчика. 512 событий при 20 Гц — 25 секунд запаса:
#: столько окно может «задуматься», не потеряв ни одной реплики.
SUBSCRIBER_QUEUE = 512
#: Типы событий, которые попадают в историю для переподключившегося окна.
HISTORY_KINDS = frozenset({"state", "wake", "listening", "heard", "intent",
                           "answer", "system", "mute"})


class EventBus:
    """Потокобезопасная рассылка событий окнам с историей для переподключения."""

    def __init__(self, history_size: int = DEFAULT_HISTORY) -> None:
        self._lock = threading.Lock()
        self._subscribers: set["queue.Queue[dict[str, Any]]"] = set()
        self._history: deque[dict[str, Any]] = deque(maxlen=max(1, int(history_size)))
        #: Сквозной номер события: окно отбрасывает дубли после переподключения.
        self._sequence = itertools.count(1)

    # ---------------- публикация ----------------
    def publish(self, kind: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """Собирает событие, кладёт его в историю и рассылает подписчикам.

        Возвращает само событие: тестам и логу не нужно лезть в историю, чтобы
        увидеть, что именно ушло окну.
        """
        event: dict[str, Any] = {
            "type": kind,
            "seq": next(self._sequence),
            "ts": round(time.time(), 3),
        }
        if payload:
            event.update(payload)

        with self._lock:
            if kind in HISTORY_KINDS:
                self._history.append(event)
            subscribers = tuple(self._subscribers)

        for channel in subscribers:
            try:
                channel.put_nowait(event)
            except queue.Full:
                # Окно не успевает: свежие события важнее пропущенных, а
                # разрывать соединение из-за отставшего визуализатора нельзя.
                continue
        return event

    # ---------------- подписка ----------------
    def subscribe(self) -> "queue.Queue[dict[str, Any]]":
        """Отдаёт очередь новых событий для одного SSE-соединения."""
        channel: "queue.Queue[dict[str, Any]]" = queue.Queue(maxsize=SUBSCRIBER_QUEUE)
        with self._lock:
            self._subscribers.add(channel)
        return channel

    def unsubscribe(self, channel: "queue.Queue[dict[str, Any]]") -> None:
        """Снимает подписку; повторный вызов безопасен."""
        with self._lock:
            self._subscribers.discard(channel)

    @property
    def subscribers(self) -> int:
        """Сколько окон сейчас слушают."""
        with self._lock:
            return len(self._subscribers)

    # ---------------- история ----------------
    def history(self, kinds: tuple[str, ...] | None = None) -> list[dict[str, Any]]:
        """Копия истории, при желании — только указанных типов."""
        with self._lock:
            events = list(self._history)
        if kinds is None:
            return events
        allowed = set(kinds)
        return [event for event in events if event["type"] in allowed]

    def last(self, kind: str) -> dict[str, Any] | None:
        """Последнее событие указанного типа (``None`` — такого не было)."""
        with self._lock:
            for event in reversed(self._history):
                if event["type"] == kind:
                    return dict(event)
        return None
