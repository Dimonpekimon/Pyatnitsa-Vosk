# -*- coding: utf-8 -*-
"""Преобразования звука на границе «микрофон ↔ движок».

Все движки получают звук в одном виде — сырой PCM16 little-endian, моно,
частота движка. Здесь собраны конвертации в обе стороны и нарезка на куски,
чтобы ни один движок не занимался этим сам (DRY): иначе Vosk ждёт ``bytes``,
Sherpa-ONNX — ``float32`` в диапазоне [-1, 1], и каждый модуль начинает
изобретать свою конвертацию с разными ошибками на границах диапазона.
"""

from __future__ import annotations

from array import array
from typing import Iterator

try:
    import numpy as np

    HAS_NUMPY = True
except ImportError:  # pragma: no cover - numpy обязателен в сборке, но не в тестах
    np = None  # type: ignore[assignment]
    HAS_NUMPY = False

#: Максимум амплитуды int16 и множитель перевода float → int16.
INT16_PEAK = 32767.0
#: Один отсчёт PCM16 — два байта; нечётный хвост отбрасываем.
_SAMPLE_BYTES = 2


def to_pcm16_bytes(audio) -> bytes:
    """Приводит любой разумный звук к сырым байтам PCM16 LE.

    Понимает ``bytes``/``bytearray``/``memoryview``, numpy-массив (int16 или
    float в [-1, 1]), список чисел и ``array.array``. Пустое и ``None`` дают
    ``b""`` — вызывающий код не обязан проверять тип.

    Крайние случаи, которые здесь закрыты:

    * float вне диапазона (усиление, клиппинг микрофона) — обрезается, а не
      заворачивается по кругу, иначе громкий звук превращается в треск;
    * нечётная длина буфера — последний неполный отсчёт отбрасывается,
      иначе движок читает мусорный отсчёт из соседнего куска;
    * NaN/inf в float — заменяются нулём: такие значения приходят от битых
      драйверов и валят декодер.
    """
    if audio is None:
        return b""
    if isinstance(audio, (bytes, bytearray, memoryview)):
        return _even(bytes(audio))
    if HAS_NUMPY:
        return _numpy_to_pcm16(audio)
    return _sequence_to_pcm16(audio)


def _even(raw: bytes) -> bytes:
    """Отбрасывает неполный последний отсчёт."""
    return raw if len(raw) % _SAMPLE_BYTES == 0 else raw[: len(raw) - 1]


def _numpy_to_pcm16(audio) -> bytes:
    """numpy → PCM16 без лишних копий там, где это возможно."""
    array_ = np.asarray(audio)
    if array_.size == 0:
        return b""
    if array_.ndim > 1:
        # Многоканальный поток сводим в моно: движки ждут один канал.
        array_ = array_.reshape(array_.shape[0], -1)[:, 0]
    if array_.dtype == np.int16:
        return _even(array_.tobytes())
    if array_.dtype.kind == "f":
        scaled = np.nan_to_num(array_.astype(np.float32, copy=False), nan=0.0, posinf=0.0, neginf=0.0)
        np.clip(scaled, -1.0, 1.0, out=scaled)
        return _even((scaled * INT16_PEAK).astype(np.int16, copy=False).tobytes())
    # Целые других разрядностей: обрезаем по диапазону int16.
    return _even(np.clip(array_, -32768, 32767).astype(np.int16, copy=False).tobytes())


def _sequence_to_pcm16(audio) -> bytes:
    """Список чисел или array.array → PCM16 (запасной путь без numpy)."""
    values = array("h")
    for value in audio:
        try:
            number = float(value)
        except (TypeError, ValueError):
            number = 0.0
        if number != number:  # NaN
            number = 0.0
        values.append(max(-32768, min(32767, int(number))))
    return values.tobytes()


def pcm16_to_float32(pcm16: bytes):
    """PCM16 → float32 в [-1, 1] — формат, который ждёт Sherpa-ONNX.

    Возвращает numpy-массив; без numpy — список float (медленнее, но движок
    всё равно требует numpy, так что путь нужен только для тестов).
    """
    if not pcm16:
        return np.zeros(0, dtype=np.float32) if HAS_NUMPY else []
    if HAS_NUMPY:
        # frombuffer не копирует: 0.03 с звука = 960 отсчётов, копия была бы
        # лишней на каждом куске потока.
        raw = np.frombuffer(pcm16, dtype=np.int16)
        return raw.astype(np.float32) / INT16_PEAK
    values = array("h")
    values.frombytes(pcm16)
    return [sample / INT16_PEAK for sample in values]


def chunks(pcm16: bytes, chunk_bytes: int) -> Iterator[bytes]:
    """Режет PCM на куски фиксированного размера — эмуляция живого потока.

    Нужна тестам (проверить, что результат не зависит от размера куска) и
    бенчмарку (померить задержку первой гипотезы).
    """
    if chunk_bytes <= 0:
        raise ValueError("размер куска должен быть положительным")
    for start in range(0, len(pcm16), chunk_bytes):
        yield pcm16[start:start + chunk_bytes]


def duration_seconds(pcm16: bytes, sample_rate: int) -> float:
    """Длительность PCM в секундах — для логов и метрик."""
    if sample_rate <= 0:
        return 0.0
    return len(pcm16) / _SAMPLE_BYTES / sample_rate
