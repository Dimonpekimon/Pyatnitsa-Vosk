# -*- coding: utf-8 -*-
"""Тесты звукового слоя: преобразования, буфер преролла, ресемплер, WAV."""

from __future__ import annotations

import numpy as np
import pytest

from voice.audio import (
    Resampler,
    RingBuffer,
    float32_to_pcm16,
    pcm16_to_float32,
    read_wav,
    rms,
    write_wav,
)


def test_pcm_roundtrip_keeps_amplitude():
    """PCM16 → float32 → PCM16 не должен менять отсчёты."""
    original = np.array([0, 16384, -16384, 32767, -32768], dtype=np.int16)
    restored = np.frombuffer(float32_to_pcm16(pcm16_to_float32(original)), dtype=np.int16)
    # 32767 против 32768 — округление при делении, допускаем один шаг.
    assert np.max(np.abs(restored.astype(int) - original.astype(int))) <= 1


def test_float_to_pcm_clips_loud_signal():
    """Громче единицы не должно быть: иначе амплитуда заворачивается в треск."""
    loud = np.array([1.5, -1.5], dtype=np.float32)
    restored = np.frombuffer(float32_to_pcm16(loud), dtype=np.int16)
    assert list(restored) == [32767, -32767]


def test_rms_of_silence_is_zero(silence):
    """Тишина даёт нулевую громкость — база для порогов."""
    assert rms(silence(0.1)) == 0.0
    assert rms(np.zeros(0, dtype=np.float32)) == 0.0


def test_ring_buffer_keeps_last_seconds():
    """Буфер отдаёт ровно последние N отсчётов в правильном порядке."""
    ring = RingBuffer(seconds=0.1, rate=16000)  # 1600 отсчётов
    for value in range(1, 6):
        ring.extend(np.full(500, value, dtype=np.float32))
    snapshot = ring.snapshot()
    assert snapshot.size == 1600
    # Первые 900 отсчётов вытеснены: осталось 100 из «2» и всё «3»..«5».
    assert snapshot[0] == 2.0
    assert snapshot[-1] == 5.0
    assert len(ring) == 1600


def test_ring_buffer_long_chunk_replaces_content():
    """Кусок длиннее буфера целиком заменяет содержимое, а не обрезается."""
    ring = RingBuffer(seconds=0.01, rate=16000)  # 160 отсчётов
    ring.extend(np.ones(50, dtype=np.float32))
    ring.extend(np.arange(400, dtype=np.float32))
    assert ring.snapshot().tolist() == list(range(240, 400))


def test_resampler_preserves_tone_frequency():
    """48 → 16 кГц: тон 440 Гц должен остаться тоном 440 Гц, а не зеркалом."""
    rate = 48000
    t = np.arange(rate, dtype=np.float32) / rate
    tone = np.sin(2 * np.pi * 440 * t).astype(np.float32)
    resampler = Resampler(rate, 16000)
    out = np.concatenate([resampler.process(tone[i:i + 480])
                          for i in range(0, tone.size, 480)])
    assert out.size == pytest.approx(16000, rel=0.01)
    spectrum = np.abs(np.fft.rfft(out))
    peak = np.argmax(spectrum) * 16000 / out.size
    assert peak == pytest.approx(440, abs=15)


def test_resampler_passthrough_is_identity():
    """Совпадающие частоты не должны ничего менять."""
    resampler = Resampler(16000, 16000)
    data = np.linspace(-0.5, 0.5, 320, dtype=np.float32)
    assert resampler.process(data).tolist() == data.tolist()


def test_wav_roundtrip(tmp_path):
    """Запись и чтение WAV сохраняют звук и частоту."""
    samples = np.linspace(-0.9, 0.9, 22050, dtype=np.float32)
    path = tmp_path / "probe.wav"
    write_wav(path, samples, 22050)
    restored, rate = read_wav(path)
    assert rate == 22050
    assert restored.size == samples.size
    assert np.max(np.abs(restored - samples)) < 1e-3
