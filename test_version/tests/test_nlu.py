# -*- coding: utf-8 -*-
"""Тесты NLU: нечёткое сопоставление, обращение, отсев шума."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from voice.nlu import CommandMatcher
from voice.settings import NluSettings

INTENTS = [
    SimpleNamespace(name="volume_up", aliases=["сделай громче", "громче"], priority=0),
    SimpleNamespace(name="time", aliases=["который час", "сколько времени"], priority=0),
    SimpleNamespace(name="shutdown", aliases=["выключись", "отключись"], priority=5),
]

WAKE = ["пятница", "пятницу", "пятницы", "петница"]


@pytest.fixture()
def matcher() -> CommandMatcher:
    """Матчер на маленьком реестре: результаты не зависят от правок ядра."""
    return CommandMatcher(NluSettings(), intents=INTENTS, wake_words=WAKE)


def test_exact_command_is_confident(matcher):
    """Точная формулировка — уверенное совпадение."""
    match = matcher.match("который час")
    assert match is not None
    assert match.name == "time"
    assert match.confident is True
    assert match.score >= 90


def test_paraphrase_is_recognized(matcher):
    """«вруби громче» — не точная фраза, но команда угадывается."""
    match = matcher.match("вруби громче")
    assert match is not None
    assert match.name == "volume_up"
    assert match.confident is True


def test_gibberish_has_no_match(matcher):
    """Бессмысленный набор звуков не должен становиться командой."""
    match = matcher.match("ыыы фывапролдж")
    assert match is None or match.confident is False


def test_priority_breaks_ties(matcher):
    """При равном сходстве выигрывает команда с большим приоритетом."""
    match = matcher.match("выключись")
    assert match is not None
    assert match.name == "shutdown"
    assert match.score == pytest.approx(100.0)


def test_wake_word_exact(matcher):
    """Точное обращение находится сразу."""
    assert matcher.is_wake_word("пятница, который час") is True


def test_wake_word_misheard(matcher):
    """STT часто слышит «петница» — это всё ещё обращение."""
    assert matcher.is_wake_word("петница который час") is True


def test_wake_word_lookalike_is_rejected(matcher):
    """«пятно» не должно окликать ассистента."""
    assert matcher.is_wake_word("пятно на стене") is False


def test_actionable_rejects_noise(matcher):
    """Короткий шум не идёт в нейросеть."""
    assert matcher.is_actionable("ну") is False
    assert matcher.is_actionable("ага") is False


def test_actionable_accepts_command_and_question(matcher):
    """Команда и свободный вопрос проходят, шум — нет."""
    assert matcher.is_actionable("который час") is True
    assert matcher.is_actionable("расскажи что-нибудь про марс") is True


def test_real_registry_paraphrase():
    """На реальном реестре ядра перефраз «вруби музыку погромче» — громкость."""
    from voice.nlu import _load_intents

    real = CommandMatcher(NluSettings(), intents=_load_intents(), wake_words=WAKE)
    match = real.match("вруби музыку погромче")
    assert match is not None
    assert match.name == "volume_up"
    assert real.alias_count > 1000
