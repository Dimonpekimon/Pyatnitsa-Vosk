# -*- coding: utf-8 -*-
"""Тесты KWS: кодирование слова в токены, файл ключей, срабатывание на звуке."""

from __future__ import annotations

from pathlib import Path

import pytest

from voice.kws import TokenEncoder, write_keywords_file
from voice.settings import KwsSettings, KEYWORDS_FILE

PROBE = Path(__file__).resolve().parent / "data" / "pyatnitsa.wav"


def _tokens_file() -> Path:
    """Словарь русской модели ядра — основа и для KWS."""
    return Path(KwsSettings().model_dir) / "tokens.txt"


@pytest.mark.skipif(not _tokens_file().exists(), reason="нет модели распознавания")
def test_encoder_encodes_wake_word():
    """«Пятница» кодируется токенами модели и начинается с границы слова."""
    encoder = TokenEncoder(_tokens_file())
    tokens = encoder.encode("пятница")
    assert tokens, "слово должно кодироваться"
    assert tokens[0].startswith("▁")
    assert "".join(tokens).lstrip("▁") == "пятница"


@pytest.mark.skipif(not _tokens_file().exists(), reason="нет модели распознавания")
def test_encoder_rejects_unknown_word():
    """Слово из символов вне словаря не кодируется — его нельзя искать."""
    encoder = TokenEncoder(_tokens_file())
    assert encoder.encode("zzzzqqq") is None
    assert encoder.can_encode("джарвис") is True


def test_keywords_file_format(tmp_path):
    """Формат файла ключей: токены, вес, порог и подпись."""
    path = write_keywords_file(tmp_path / "kw.txt",
                               [("пятница", ["▁п", "ят", "ни", "ца"])],
                               score=2.0, threshold=0.25)
    line = path.read_text(encoding="utf-8").strip()
    assert line == "▁п ят ни ца :2.00 #0.25 @ПЯТНИЦА"


@pytest.mark.skipif(not PROBE.exists(), reason="нет тестового WAV")
@pytest.mark.skipif(not _tokens_file().exists(), reason="нет модели распознавания")
def test_spotter_detects_word_in_stream():
    """Поток кадрами по 512 отсчётов: «пятница» находится без полного STT."""
    from voice.audio import read_wav
    from voice.kws import KeywordSpotter

    spotter = KeywordSpotter(KwsSettings(), keywords_file=KEYWORDS_FILE)
    if not spotter.available:
        pytest.skip(f"KWS недоступен: {spotter.error}")

    samples, rate = read_wav(PROBE)
    assert rate == 16000
    hits = []
    for index in range(0, samples.size - 512, 512):
        event = spotter.accept(samples[index:index + 512])
        if event is not None:
            hits.append(event.keyword)
    assert hits == ["ПЯТНИЦА"]


@pytest.mark.skipif(not _tokens_file().exists(), reason="нет модели распознавания")
def test_debounce_blocks_double_trigger():
    """Два кадра подряд не дают двух окликов: дребезг отсекается."""
    from voice.kws import KeywordSpotter

    spotter = KeywordSpotter(KwsSettings(debounce_sec=5.0), keywords_file=KEYWORDS_FILE)
    if not spotter.available:
        pytest.skip(f"KWS недоступен: {spotter.error}")
    first = spotter._event("ПЯТНИЦА")
    second = spotter._event("ПЯТНИЦА")
    assert first is not None
    assert second is None
