# -*- coding: utf-8 -*-
"""Тесты VAD: Silero на реальном звуке и энергетический резерв."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from voice.settings import VadSettings
from voice.vad import EnergyVadSegmenter, SileroVadSegmenter, build_vad

PROBE = Path(__file__).resolve().parent / "data" / "pyatnitsa.wav"
MODEL = Path(__file__).resolve().parents[1] / "data" / "models" / "silero_vad.onnx"


def _feed(segmenter, samples: np.ndarray, frame: int = 512):
    """Кормит детектор кадрами и собирает все найденные участки."""
    found = []
    for index in range(0, samples.size - frame + 1, frame):
        found.extend(segmenter.push(samples[index:index + frame]))
    found.extend(segmenter.flush())
    return found


@pytest.mark.skipif(not (PROBE.exists() and MODEL.exists()), reason="нет модели VAD или WAV")
def test_silero_finds_word():
    """Silero выделяет слово «пятница» одним участком нужной длины."""
    from voice.audio import read_wav

    samples, rate = read_wav(PROBE)
    segmenter = SileroVadSegmenter(VadSettings(), model_path=MODEL)
    segments = _feed(segmenter, samples)
    assert len(segments) == 1
    segment = segments[0]
    assert segment.duration == pytest.approx(0.5, abs=0.35)
    assert segment.sample_rate == 16000
    assert rate == 16000


@pytest.mark.skipif(not (PROBE.exists() and MODEL.exists()), reason="нет модели VAD или WAV")
def test_silero_ignores_silence(silence):
    """Тишина не даёт ни одного участка — иначе ассистент отвечал бы на воздух."""
    segmenter = SileroVadSegmenter(VadSettings(), model_path=MODEL)
    assert _feed(segmenter, silence(2.0)) == []


@pytest.mark.skipif(not MODEL.exists(), reason="нет модели VAD")
def test_silero_reports_speech_state():
    """Во время слова детектор сообщает «речь идёт»."""
    from voice.audio import read_wav

    samples, _ = read_wav(PROBE)
    segmenter = SileroVadSegmenter(VadSettings(), model_path=MODEL)
    states = []
    for index in range(0, samples.size - 512, 512):
        segmenter.push(samples[index:index + 512])
        states.append(segmenter.in_speech)
    assert any(states)


def test_energy_vad_finds_burst():
    """Энергетический резерв находит громкий участок между тишиной."""
    rate = 16000
    segmenter = EnergyVadSegmenter(VadSettings(), sample_rate=rate,
                                   speech_rms=0.02, silence_rms=0.01)
    silence = np.zeros(rate // 2, dtype=np.float32)
    tone = (0.3 * np.sin(2 * np.pi * 220 * np.arange(rate // 2) / rate)).astype(np.float32)
    segments = _feed(segmenter, np.concatenate((silence, tone, silence)))
    assert len(segments) == 1
    assert segments[0].duration >= 0.4


def test_energy_vad_ignores_short_blip():
    """Короткий щелчок не считается речью."""
    rate = 16000
    segmenter = EnergyVadSegmenter(VadSettings(), sample_rate=rate,
                                   speech_rms=0.02, silence_rms=0.01)
    blip = np.full(320, 0.5, dtype=np.float32)
    segments = _feed(segmenter, np.concatenate((np.zeros(rate // 2, np.float32), blip,
                                                np.zeros(rate // 2, np.float32))))
    assert segments == []


def test_build_vad_falls_back_without_model(tmp_path):
    """Нет модели — конвейер всё равно получает детектор (энергетический)."""
    segmenter = build_vad(VadSettings(model_file="нет-такой.onnx"),
                          allow_download=False, force_fallback=True)
    assert isinstance(segmenter, EnergyVadSegmenter)
