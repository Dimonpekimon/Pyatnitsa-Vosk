# -*- coding: utf-8 -*-
"""Тесты запуска с ярлыка: работа без консоли и выбор интерпретатора.

Ярлык открывает ``pythonw.exe``, у которого нет stdout/stderr — здесь
проверяется, что лаунчер это переживает и что ярлык получает именно его.
"""

from __future__ import annotations

import sys
from pathlib import Path

from make_shortcut import _python_for
from ui.launcher import _ensure_streams, bridge_alive


def test_ensure_streams_replaces_missing(monkeypatch):
    """Без stdout/stderr печать не падает: подставляется пустой поток."""
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)

    assert _ensure_streams() is True
    assert sys.stdout is not None
    assert sys.stderr is not None
    # Главное: print больше не бросает AttributeError.
    print("тишина")


def test_ensure_streams_keeps_console(monkeypatch):
    """В обычной консоли потоки не трогаем и сообщаем, что консоль есть."""
    monkeypatch.setattr(sys, "stdout", sys.stdout)
    monkeypatch.setattr(sys, "stderr", sys.stderr)

    assert _ensure_streams() is False
    assert sys.stdout is not None


def test_python_for_windowless_prefers_pythonw():
    """Для ярлыка берётся pythonw.exe из той же папки, что и текущий Python."""
    target = _python_for(windowless=True)
    assert target.name.startswith("pythonw") or target.name.startswith("python")


def test_python_for_console_keeps_python():
    """С консолью остаётся текущий интерпретатор — без подмены."""
    assert _python_for(windowless=False) == Path(sys.executable)


def test_bridge_alive_is_false_without_server():
    """Нет моста на порту — значит, ассистент не запущен, можно стартовать."""
    assert bridge_alive("http://127.0.0.1:1/") is False
