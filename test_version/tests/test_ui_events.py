# -*- coding: utf-8 -*-
"""Тесты шины событий: подписка, история, переполнение очереди.

Модели и микрофон не нужны — проверяется только транспорт.
"""

from __future__ import annotations

import queue

from ui.events import HISTORY_KINDS, SUBSCRIBER_QUEUE, EventBus


def test_subscriber_gets_event():
    """Подписчик получает событие с типом, номером и полезной нагрузкой."""
    bus = EventBus()
    channel = bus.subscribe()
    bus.publish("answer", {"text": "Готово."})

    event = channel.get(timeout=1.0)
    assert event["type"] == "answer"
    assert event["text"] == "Готово."
    assert event["seq"] == 1
    assert event["ts"] > 0


def test_two_subscribers_both_receive():
    """Два окна видят одно и то же событие."""
    bus = EventBus()
    first, second = bus.subscribe(), bus.subscribe()
    bus.publish("heard", {"text": "который час"})

    assert first.get(timeout=1.0)["text"] == "который час"
    assert second.get(timeout=1.0)["text"] == "который час"
    assert bus.subscribers == 2


def test_unsubscribe_stops_delivery():
    """После отписки событие не приходит, а повторная отписка безопасна."""
    bus = EventBus()
    channel = bus.subscribe()
    bus.unsubscribe(channel)
    bus.unsubscribe(channel)
    bus.publish("answer", {"text": "мимо"})

    try:
        channel.get(timeout=0.05)
    except queue.Empty:
        return
    raise AssertionError("событие пришло после отписки")


def test_history_skips_level_events():
    """Уровень звука не копится в истории: иначе окно получало бы мусор."""
    bus = EventBus(history_size=10)
    for index in range(20):
        bus.publish("level", {"level": index / 20})
    bus.publish("answer", {"text": "Ответ"})

    assert "level" not in HISTORY_KINDS
    history = bus.history()
    assert [event["type"] for event in history] == ["answer"]


def test_history_is_bounded():
    """История не растёт бесконечно: держим только последние N событий."""
    bus = EventBus(history_size=5)
    for index in range(20):
        bus.publish("system", {"text": str(index)})

    history = bus.history()
    assert len(history) == 5
    assert history[-1]["text"] == "19"


def test_history_filters_by_kind():
    """Фильтр по типам: окну нужны только реплики."""
    bus = EventBus()
    bus.publish("system", {"text": "служебное"})
    bus.publish("answer", {"text": "ответ"})

    only_answers = bus.history(kinds=("answer",))
    assert [event["type"] for event in only_answers] == ["answer"]


def test_last_returns_latest_of_kind():
    """``last`` отдаёт последнее событие нужного типа, а не любое."""
    bus = EventBus()
    bus.publish("state", {"state": "idle"})
    bus.publish("state", {"state": "listening"})

    assert bus.last("state")["state"] == "listening"
    assert bus.last("answer") is None


def test_slow_subscriber_does_not_break_publisher():
    """Переполненная очередь окна не должна ронять публикацию."""
    bus = EventBus()
    channel = bus.subscribe()
    for index in range(SUBSCRIBER_QUEUE + 10):
        bus.publish("level", {"level": index % 2})

    assert channel.qsize() == SUBSCRIBER_QUEUE
    # Шина продолжает работать: следующее событие всё равно публикуется.
    event = bus.publish("answer", {"text": "жив"})
    assert event["type"] == "answer"
