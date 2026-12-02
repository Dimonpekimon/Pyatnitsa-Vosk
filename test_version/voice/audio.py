# -*- coding: utf-8 -*-
"""Звук: преобразования, буфер преролла, ресемплинг, ввод и вывод.

Все этапы конвейера работают с одним форматом — моно, 16 кГц, float32 в
диапазоне [-1, 1]. Приведение делает этот модуль, чтобы ни VAD, ни KWS, ни
STT не занимались арифметикой над звуком.

Ресемплер нужен не «на всякий случай»: часть USB-микрофонов и виртуальных
устройств не отдают 16 кГц, и PortAudio молча включает свою конвертацию не
всегда. Тогда поток открывается на родной частоте, а понижение делает
:class:`Resampler` — с фильтром низких частот, иначе при 48→16 кГц высокие
частоты «складываются» в слышимый свист и портят распознавание.
"""

from __future__ import annotations

import math
import threading
import wave
from math import gcd
from pathlib import Path
from typing import Iterator

import numpy as np

from _bootstrap import APP_DIR  # noqa: F401  — гарантирует sys.path до utils
from voice.contracts import AudioUnavailable

try:
    import sounddevice as sd

    HAS_SOUNDDEVICE = True
except (ImportError, OSError):  # pragma: no cover - зависит от машины
    sd = None  # type: ignore[assignment]
    HAS_SOUNDDEVICE = False

#: Целевая частота конвейера: её ждут Silero VAD, KWS и STT.
TARGET_RATE = 16000
#: Длина FIR-фильтра при понижении частоты: 63 отсчёта — компромисс между
#: подавлением зеркальных частот и задержкой (меньше 2 мс при 48 кГц).
_FIR_TAPS = 63
#: Срез фильтра относительно новой частоты Найквиста.
_FIR_CUTOFF = 0.45


# =====================================================================
#  ПРЕОБРАЗОВАНИЯ
# =====================================================================
def pcm16_to_float32(pcm: bytes | np.ndarray) -> np.ndarray:
    """Сырой PCM16 LE → float32 [-1, 1].

    Принимает и ``bytes``, и массив int16: sounddevice отдаёт второе, а из
    сокета/файла приходит первое.
    """
    if isinstance(pcm, (bytes, bytearray, memoryview)):
        data = np.frombuffer(pcm, dtype=np.int16)
    else:
        data = np.asarray(pcm, dtype=np.int16)
    # 32768.0 — не магическое число: это половина диапазона int16.
    return data.astype(np.float32) / 32768.0


def float32_to_pcm16(samples: np.ndarray) -> bytes:
    """float32 [-1, 1] → сырой PCM16 LE.

    Клиппинг обязателен: синтез и фильтры могут дать 1.02, и без ограничения
    ``astype(int16)`` завернёт громкий звук в треск.
    """
    clipped = np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0)
    return (clipped * 32767.0).astype(np.int16).tobytes()


def rms(samples: np.ndarray) -> float:
    """Среднеквадратичная громкость участка — для индикатора и проверок."""
    if samples.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))


def frame_count(seconds: float, rate: int = TARGET_RATE) -> int:
    """Сколько отсчётов в указанном интервале времени."""
    return max(1, int(round(seconds * rate)))


# =====================================================================
#  БУФЕР ПРЕРОЛЛА
# =====================================================================
class RingBuffer:
    """Кольцевой буфер последних отсчётов.

    Нужен ровно для одного: к моменту, когда KWS услышал «пятница», первые
    слова команды уже в прошлом. Держим последние ``seconds`` звука и
    подклеиваем их перед распознаванием, иначе «Пятница, который час» на
    одном дыхании теряло бы «который час».
    """

    def __init__(self, seconds: float, rate: int = TARGET_RATE):
        self._size = max(1, frame_count(seconds, rate))
        self._data = np.zeros(self._size, dtype=np.float32)
        self._filled = 0
        self._head = 0
        self._lock = threading.Lock()

    def extend(self, samples: np.ndarray) -> None:
        """Дописывает отсчёты, вытесняя самые старые."""
        chunk = np.asarray(samples, dtype=np.float32).reshape(-1)
        if chunk.size == 0:
            return
        with self._lock:
            # Длинный кусок (больше буфера) целиком заменяет содержимое.
            if chunk.size >= self._size:
                self._data[:] = chunk[-self._size:]
                self._filled = self._size
                self._head = 0
                return
            first = min(chunk.size, self._size - self._head)
            self._data[self._head:self._head + first] = chunk[:first]
            rest = chunk.size - first
            if rest:
                self._data[:rest] = chunk[first:]
            self._head = (self._head + chunk.size) % self._size
            self._filled = min(self._size, self._filled + chunk.size)

    def snapshot(self) -> np.ndarray:
        """Копия содержимого в хронологическом порядке."""
        with self._lock:
            if self._filled < self._size:
                return self._data[:self._filled].copy()
            return np.concatenate((self._data[self._head:], self._data[:self._head]))

    def clear(self) -> None:
        """Забывает накопленное (после оклика буфер больше не нужен)."""
        with self._lock:
            self._filled = 0
            self._head = 0

    def __len__(self) -> int:
        return self._filled


# =====================================================================
#  РЕСЕМПЛИНГ
# =====================================================================
def _lowpass(ratio: float) -> np.ndarray:
    """Окно-фильтр низких частот для понижения в ``ratio`` раз.

    ``ratio`` — отношение новых частот к старым (``dst/src``), а не
    знаменатель дроби: для 22,05→16 кГц это 0,726, а не 441. Ошибка здесь
    стоила дорого: фильтр срезал весь спектр, и распознавание слышало
    «турец» вместо «который час».

    Окно Хэмминга и sinc: без фильтра понижение 48→16 кГц заворачивает всё
    выше 8 кГц в речевой диапазон, и STT начинает слышать шипение.
    """
    taps = _FIR_TAPS
    n = np.arange(taps, dtype=np.float64) - (taps - 1) / 2.0
    cutoff = _FIR_CUTOFF * ratio
    kernel = np.sinc(2.0 * cutoff * n) * np.hamming(taps)
    return (kernel / np.sum(kernel)).astype(np.float32)


class Resampler:
    """Понижение частоты потока с сохранением состояния между кадрами.

    Схема: FIR-фильтр (состояние — хвост прошлого кадра) → линейная
    интерполяция по дробному шагу. Для речи этого достаточно, а стоимость —
    единицы микросекунд на кадр.
    """

    def __init__(self, src_rate: int, dst_rate: int = TARGET_RATE):
        if src_rate <= 0 or dst_rate <= 0:
            raise ValueError("частоты должны быть положительными")
        self.src_rate = int(src_rate)
        self.dst_rate = int(dst_rate)
        divisor = gcd(self.src_rate, self.dst_rate)
        self._up = self.dst_rate // divisor
        self._down = self.src_rate // divisor
        # Отношение частот — то, что нужно фильтру (0,726 для 22,05→16 кГц).
        self._ratio = self.dst_rate / self.src_rate
        # Фильтр нужен только при понижении: при повышении его роль играет
        # сама интерполяция.
        self._kernel = _lowpass(self._ratio) if self._ratio < 1.0 else None
        self._tail = np.zeros(_FIR_TAPS - 1, dtype=np.float32)
        self._pending = np.zeros(0, dtype=np.float32)
        self._phase = 0.0

    @property
    def passthrough(self) -> bool:
        """Частоты совпадают — преобразование не нужно."""
        return self.src_rate == self.dst_rate

    def process(self, samples: np.ndarray) -> np.ndarray:
        """Преобразует очередной кусок и возвращает готовые отсчёты."""
        chunk = np.asarray(samples, dtype=np.float32).reshape(-1)
        if self.passthrough:
            return chunk
        if chunk.size == 0:
            return chunk
        if self._kernel is not None:
            padded = np.concatenate((self._tail, chunk))
            filtered = np.convolve(padded, self._kernel, mode="valid").astype(np.float32)
            self._tail = padded[-(_FIR_TAPS - 1):]
        else:
            filtered = chunk
        return self._interpolate(filtered)

    def _interpolate(self, filtered: np.ndarray) -> np.ndarray:
        """Линейная интерполяция по шагу ``src/dst`` с переносом фазы."""
        step = self.src_rate / self.dst_rate
        data = np.concatenate((self._pending, filtered))
        # Сколько выходных отсчётов помещается в буфере целиком.
        available = int(math.floor((data.size - 1 - self._phase) / step)) + 1
        if available <= 0:
            self._pending = data
            return np.zeros(0, dtype=np.float32)
        positions = self._phase + step * np.arange(available, dtype=np.float64)
        out = np.interp(positions, np.arange(data.size, dtype=np.float64), data).astype(np.float32)
        consumed = positions[-1]
        # Остаток переносим в следующий кадр; фаза — дробная часть позиции.
        self._phase = consumed - math.floor(consumed)
        self._pending = data[int(math.floor(consumed)):]
        return out


# =====================================================================
#  ФАЙЛЫ
# =====================================================================
def read_wav(path: Path) -> tuple[np.ndarray, int]:
    """Читает WAV как моно float32 и частоту дискретизации.

    Многоканальный файл сводится в моно: TTS-движки иногда пишут стерео.
    """
    with wave.open(str(path), "rb") as handle:
        channels = handle.getnchannels()
        rate = handle.getframerate()
        width = handle.getsampwidth()
        raw = handle.readframes(handle.getnframes())
    if width != 2:
        raise AudioUnavailable(f"{Path(path).name}: поддерживается только 16-битный WAV")
    samples = pcm16_to_float32(raw)
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1).astype(np.float32)
    return samples, rate


def write_wav(path: Path, samples: np.ndarray, rate: int) -> None:
    """Пишет моно PCM16 WAV, создавая папку при необходимости."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(target), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(int(rate))
        handle.writeframes(float32_to_pcm16(samples))


# =====================================================================
#  ВВОД
# =====================================================================
class AudioSource:
    """Поток с микрофона, всегда отдающий кадры 16 кГц нужного размера.

    Частота выбирается при открытии: сначала 16 кГц (PortAudio обычно умеет
    конвертировать сам), затем 48 и 44,1 кГц с собственным ресемплером.
    """

    def __init__(self, sample_rate: int = TARGET_RATE, frame_samples: int = 512,
                 preferred_rates: tuple[int, ...] = (16000, 48000, 44100)):
        if not HAS_SOUNDDEVICE:
            raise AudioUnavailable("sounddevice не установлен — микрофон недоступен")
        self.sample_rate = sample_rate
        self.frame_samples = frame_samples
        # 16 кГц всегда первым, даже если в настройках порядок другой.
        rates = [rate for rate in dict.fromkeys((sample_rate, *preferred_rates)) if rate > 0]
        self._rates = rates
        self._stream = None
        self._device_rate = sample_rate
        self._resampler: Resampler | None = None
        self._leftover = np.zeros(0, dtype=np.float32)
        self._lock = threading.Lock()

    @property
    def device_rate(self) -> int:
        """Частота, на которой реально открыт поток."""
        return self._device_rate

    def open(self) -> None:
        """Открывает поток, перебирая допустимые частоты."""
        errors: list[str] = []
        for rate in self._rates:
            try:
                stream = sd.InputStream(samplerate=rate, channels=1, dtype="int16",
                                        blocksize=self._read_size(rate))
                stream.start()
            except Exception as exc:  # noqa: BLE001 - причина зависит от драйвера
                errors.append(f"{rate} Гц: {exc}")
                continue
            self._stream = stream
            self._device_rate = rate
            self._resampler = None if rate == self.sample_rate else Resampler(rate, self.sample_rate)
            if rate != self.sample_rate:
                from utils import log
                log(f"Микрофон не отдал {self.sample_rate} Гц — открыт на {rate} Гц "
                    f"с ресемплингом.", "warn")
            return
        raise AudioUnavailable("не удалось открыть микрофон: " + "; ".join(errors))

    def _read_size(self, rate: int) -> int:
        """Сколько отсчётов читать за раз, чтобы после ресемплинга вышел кадр."""
        return max(1, int(round(self.frame_samples * rate / self.sample_rate)))

    def frames(self) -> Iterator[np.ndarray]:
        """Бесконечный генератор кадров float32 длиной ``frame_samples``."""
        if self._stream is None:
            self.open()
        assert self._stream is not None
        while True:
            try:
                data, overflowed = self._stream.read(self._read_size(self._device_rate))
            except Exception as exc:  # noqa: BLE001 - устройство могли выдернуть
                raise AudioUnavailable(f"сбой чтения микрофона: {exc}") from exc
            if overflowed:
                from utils import log
                log("Переполнение буфера микрофона: кадр потерян.", "debug")
            mono = data[:, 0] if data.ndim > 1 else data
            samples = pcm16_to_float32(mono)
            if self._resampler is not None:
                samples = self._resampler.process(samples)
            self._leftover = np.concatenate((self._leftover, samples))
            while self._leftover.size >= self.frame_samples:
                frame = self._leftover[:self.frame_samples]
                self._leftover = self._leftover[self.frame_samples:]
                yield frame

    def close(self) -> None:
        """Закрывает поток; повторный вызов безопасен."""
        with self._lock:
            stream, self._stream = self._stream, None
        if stream is None:
            return
        try:
            stream.stop()
            stream.close()
        except Exception as exc:  # noqa: BLE001
            from utils import log
            log(f"Микрофон закрылся с ошибкой: {exc}", "debug")


# =====================================================================
#  ВЫВОД
# =====================================================================
class AudioSink:
    """Проигрывание готовых отсчётов с возможностью прервать."""

    def __init__(self) -> None:
        if not HAS_SOUNDDEVICE:
            raise AudioUnavailable("sounddevice не установлен — озвучка недоступна")
        self._lock = threading.Lock()
        self._playing = threading.Event()

    @property
    def playing(self) -> bool:
        """Идёт ли воспроизведение прямо сейчас."""
        return self._playing.is_set()

    def play(self, samples: np.ndarray, rate: int) -> None:
        """Проигрывает участок и ждёт окончания.

        Воспроизведение идёт в отдельном потоке sounddevice, но ``wait``
        держит вызывающий: конвейеру нужно знать, когда микрофон снова чист.
        """
        data = np.asarray(samples, dtype=np.float32).reshape(-1)
        if data.size == 0:
            return
        with self._lock:
            self._playing.set()
            try:
                sd.play(data, int(rate), blocking=True)
            finally:
                self._playing.clear()

    def stop(self) -> None:
        """Обрывает воспроизведение (новая команда важнее прошлого ответа)."""
        if not HAS_SOUNDDEVICE:
            return
        try:
            sd.stop()
        except Exception as exc:  # noqa: BLE001
            from utils import log
            log(f"Не удалось остановить озвучку: {exc}", "debug")
