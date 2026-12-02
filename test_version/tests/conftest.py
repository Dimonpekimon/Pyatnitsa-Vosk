# -*- coding: utf-8 -*-
"""Общие фикстуры тестов тестовой версии.

Пути настраиваются здесь один раз: модули пакета импортируют ``config`` и
``utils`` из ядра, поэтому ``sys.path`` должен быть собран до первого импорта.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import _bootstrap  # noqa: E402,F401  — собирает sys.path

from voice.settings import VoiceSettings  # noqa: E402


def pytest_configure(config):
    """Регистрирует маркер медленных тестов (модели, синтез)."""
    config.addinivalue_line("markers", "slow: тест грузит модели и работает секунды")


@pytest.fixture()
def settings() -> VoiceSettings:
    """Настройки по умолчанию — без чтения файла с диска."""
    return VoiceSettings()


@pytest.fixture()
def silence():
    """Функция тишины нужной длины: экономит повторение в тестах."""
    import numpy as np

    def make(seconds: float, rate: int = 16000):
        return np.zeros(int(seconds * rate), dtype=np.float32)

    return make
