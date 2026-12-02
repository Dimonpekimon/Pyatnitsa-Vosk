# -*- coding: utf-8 -*-
"""Тесты распознавания речи: контракты, звук, модель, движки, текст.

Что проверяется и зачем:

* **текст** — артефакты на тишине не должны доходить до ядра («продолжение
  следует» вместо команды — реальный баг, а не теория);
* **звук** — конвертации на границе диапазона int16, NaN от битых драйверов,
  нечётная длина буфера;
* **модель** — распаковка zip и tar.bz2, вложенная папка, битый архив,
  запрет скачивания, защита от path traversal;
* **фабрика** — выбор движка по имени, резерв при отсутствии библиотеки;
* **движок** — идемпотентная потокобезопасная загрузка (гонка двух потоков),
  сессия, закрытая сессия, пустой звук;
* **интеграция** — настоящая модель на настоящих записях: поток и один проход
  дают одинаковый текст, WER в пределах нормы.

Запуск: ``python test_asr.py``. Интеграционные тесты пропускаются, если
модели нет на диске (CI без модели остаётся зелёным).
"""

from __future__ import annotations

import io
import tarfile
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path

import numpy as np

import asr
import config
from asr.audio import chunks, duration_seconds, pcm16_to_float32, to_pcm16_bytes
from asr.contracts import BaseAsrEngine, EngineUnavailable, ModelNotFound, ModelSpec
from asr.metrics import character_error_rate, word_error_rate
from asr.model_store import ensure_model, model_ready
from asr.text import clean_transcript, is_artifact, is_stutter, join_segments

SHERPA_FILES = ("encoder.int8.onnx", "decoder.onnx", "joiner.int8.onnx", "tokens.txt")


# =====================================================================
#  Вспомогательное
# =====================================================================
def make_spec(root: Path, name: str = "test-model", url: str | None = None) -> ModelSpec:
    """Модель-пустышка в указанной папке: файлы создаёт вызывающий.

    Формат архива выводится из URL, поэтому по умолчанию это tar.bz2 —
    так же, как у настоящей модели Sherpa-ONNX.
    """
    return ModelSpec(name=name, url=url or f"https://example.invalid/{name}.tar.bz2",
                     path=root / name, required_files=SHERPA_FILES)


def write_model_files(directory: Path, payload: bytes = b"onnx") -> None:
    """Создаёт минимальный набор файлов модели."""
    directory.mkdir(parents=True, exist_ok=True)
    for name in SHERPA_FILES:
        (directory / name).write_bytes(payload)


def make_tar(archive: Path, members: dict[str, bytes]) -> None:
    """Собирает tar.bz2 из словаря «путь → содержимое»."""
    with tarfile.open(archive, "w:bz2") as bundle:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            bundle.addfile(info, io.BytesIO(data))


def make_zip(archive: Path, members: dict[str, bytes]) -> None:
    """Собирает zip из словаря «путь → содержимое»."""
    with zipfile.ZipFile(archive, "w") as bundle:
        for name, data in members.items():
            bundle.writestr(name, data)


# =====================================================================
#  Текст
# =====================================================================
class TextTests(unittest.TestCase):
    def test_artifact_is_dropped(self):
        self.assertEqual(clean_transcript("Продолжение следует..."), "")
        self.assertEqual(clean_transcript("редактор субтитров дмитрий"), "")

    def test_stutter_is_dropped(self):
        self.assertEqual(clean_transcript("ну ну ну ну"), "")
        # Три повтора — ещё не залипание: «да да да» человек сказать может.
        self.assertEqual(clean_transcript("да да да"), "да да да")

    def test_short_noise_is_dropped(self):
        self.assertEqual(clean_transcript(""), "")
        self.assertEqual(clean_transcript("  ...  "), "")
        self.assertEqual(clean_transcript("у"), "")

    def test_normal_phrase_survives(self):
        self.assertEqual(clean_transcript("  какая   погода  "), "какая погода")

    def test_artifact_detection_is_case_insensitive(self):
        self.assertTrue(is_artifact("СУБТИТРЫ"))
        self.assertFalse(is_artifact("какая погода"))

    def test_stutter_helper(self):
        self.assertTrue(is_stutter("да да да да"))
        self.assertFalse(is_stutter("да да да"))

    def test_segments_are_joined_and_deduplicated(self):
        self.assertEqual(join_segments(["пятница", "пятница", "который час"]), "пятница который час")
        self.assertEqual(join_segments(["", "  ", None]), "")


# =====================================================================
#  Звук
# =====================================================================
class AudioTests(unittest.TestCase):
    def test_float_is_scaled_and_clipped(self):
        audio = np.array([0.0, 0.5, 2.0, -2.0], dtype=np.float32)
        pcm = np.frombuffer(to_pcm16_bytes(audio), dtype=np.int16)
        self.assertEqual(pcm[0], 0)
        self.assertEqual(pcm[1], 16383)
        # Громче единицы — обрезаем, а не заворачиваем по кругу.
        self.assertEqual(pcm[2], 32767)
        self.assertEqual(pcm[3], -32767)

    def test_nan_and_inf_become_silence(self):
        audio = np.array([np.nan, np.inf, 0.25], dtype=np.float32)
        pcm = np.frombuffer(to_pcm16_bytes(audio), dtype=np.int16)
        self.assertEqual(list(pcm[:2]), [0, 0])
        self.assertGreater(pcm[2], 0)

    def test_int16_passes_through(self):
        audio = np.array([1, -1, 32000], dtype=np.int16)
        self.assertEqual(to_pcm16_bytes(audio), audio.tobytes())

    def test_odd_length_is_trimmed(self):
        self.assertEqual(to_pcm16_bytes(b"\x01\x02\x03"), b"\x01\x02")

    def test_multichannel_keeps_first_channel(self):
        stereo = np.array([[100, 200], [300, 400]], dtype=np.int16)
        pcm = np.frombuffer(to_pcm16_bytes(stereo), dtype=np.int16)
        self.assertEqual(list(pcm), [100, 300])

    def test_none_and_empty(self):
        self.assertEqual(to_pcm16_bytes(None), b"")
        self.assertEqual(to_pcm16_bytes(np.zeros(0, dtype=np.int16)), b"")

    def test_pcm_to_float_range(self):
        pcm = to_pcm16_bytes(np.array([-32768, 0, 32767], dtype=np.int16))
        samples = pcm16_to_float32(pcm)
        self.assertAlmostEqual(float(samples[0]), -1.0, places=4)
        self.assertAlmostEqual(float(samples[1]), 0.0, places=6)
        self.assertAlmostEqual(float(samples[2]), 1.0, places=4)

    def test_chunks_cover_everything(self):
        pcm = b"\x00\x01" * 250
        parts = list(chunks(pcm, 100))
        self.assertEqual(b"".join(parts), pcm)
        self.assertTrue(all(len(part) <= 100 for part in parts))

    def test_chunks_reject_zero_size(self):
        with self.assertRaises(ValueError):
            list(chunks(b"\x00\x00", 0))

    def test_duration(self):
        self.assertAlmostEqual(duration_seconds(b"\x00\x00" * 16000, 16000), 1.0)


# =====================================================================
#  Модель
# =====================================================================
class ModelStoreTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)

    def tearDown(self):
        self._temp.cleanup()

    def test_ready_requires_all_files(self):
        spec = make_spec(self.root)
        spec.path.mkdir(parents=True)
        (spec.path / "tokens.txt").write_text("x")
        self.assertFalse(model_ready(spec))
        write_model_files(spec.path)
        self.assertTrue(model_ready(spec))

    def test_no_download_raises(self):
        spec = make_spec(self.root, url="https://example.invalid/model.tar.bz2")
        with self.assertRaises(ModelNotFound):
            ensure_model(spec, allow_download=False)

    def test_tar_is_unpacked_with_nested_folder(self):
        name = "test-model"
        archive = self.root / f"{name}.tar.bz2"
        make_tar(archive, {f"{name}/{item}": b"data" for item in SHERPA_FILES})
        spec = make_spec(self.root, name=name)
        path = ensure_model(spec, allow_download=False, models_dir=self.root)
        self.assertTrue(model_ready(spec))
        self.assertEqual(path, spec.path)
        # Положенный вручную архив не удаляем: это файл пользователя, он может
        # понадобиться для переустановки на другой машине.
        self.assertTrue(archive.exists())

    def test_zip_with_files_at_root(self):
        name = "test-model"
        make_zip(self.root / f"{name}.zip", {item: b"data" for item in SHERPA_FILES})
        spec = make_spec(self.root, name=name, url=f"https://example.invalid/{name}.zip")
        ensure_model(spec, allow_download=False, models_dir=self.root)
        self.assertTrue(model_ready(spec))

    def test_broken_archive_leaves_no_model(self):
        name = "test-model"
        (self.root / f"{name}.tar.bz2").write_bytes(b"not an archive at all")
        spec = make_spec(self.root, name=name)
        with self.assertRaises(ModelNotFound):
            ensure_model(spec, allow_download=False, models_dir=self.root)
        self.assertFalse(spec.path.exists())

    def test_archive_without_model_files_raises(self):
        name = "test-model"
        make_tar(self.root / f"{name}.tar.bz2", {"readme.txt": b"nothing useful"})
        spec = make_spec(self.root, name=name)
        with self.assertRaises(ModelNotFound):
            ensure_model(spec, allow_download=False, models_dir=self.root)

    def test_path_traversal_is_ignored(self):
        name = "test-model"
        members = {f"{name}/{item}": b"data" for item in SHERPA_FILES}
        members["../escaped.txt"] = b"evil"
        make_tar(self.root / f"{name}.tar.bz2", members)
        spec = make_spec(self.root, name=name)
        ensure_model(spec, allow_download=False, models_dir=self.root)
        self.assertFalse((self.root.parent / "escaped.txt").exists())
        self.assertTrue(model_ready(spec))

    def test_existing_broken_folder_is_replaced(self):
        name = "test-model"
        spec = make_spec(self.root, name=name)
        spec.path.mkdir(parents=True)
        (spec.path / "мусор.txt").write_text("x")
        make_tar(self.root / f"{name}.tar.bz2", {f"{name}/{item}": b"data" for item in SHERPA_FILES})
        ensure_model(spec, allow_download=False, models_dir=self.root)
        self.assertTrue(model_ready(spec))
        self.assertFalse((spec.path / "мусор.txt").exists())

    def test_spec_kind_from_url(self):
        self.assertEqual(ModelSpec("m", "https://x/m.tar.bz2", Path("m"), ()).kind, "tar.bz2")
        self.assertEqual(ModelSpec("m", "https://x/m.zip", Path("m"), ()).kind, "zip")
        self.assertEqual(ModelSpec("m", "https://x/m.tgz", Path("m"), ()).kind, "tar.gz")
        self.assertEqual(ModelSpec("m", "https://x/m", Path("m"), ()).kind, "zip")


# =====================================================================
#  Контракт движка
# =====================================================================
class _SessionStub:
    def __init__(self, text: str):
        self.text = text
        self.chunks = 0
        self.closed = False

    def accept(self, pcm16: bytes) -> str:
        self.chunks += 1
        return ""

    def finalize(self) -> str:
        self.closed = True
        return self.text

    def reset(self) -> None:
        self.closed = False


class _EngineStub(BaseAsrEngine):
    name = "stub"
    title = "Stub"

    def __init__(self, text: str = "привет", delay: float = 0.0):
        super().__init__(ModelSpec("stub", "", Path("stub"), ()), 16000)
        self.text = text
        self.delay = delay
        self.loads = 0
        self.sessions = 0

    def _load(self) -> None:
        self.loads += 1
        time.sleep(self.delay)

    def create_session(self):
        self.sessions += 1
        return _SessionStub(self.text)


class EngineContractTests(unittest.TestCase):
    def test_load_is_idempotent(self):
        engine = _EngineStub()
        engine.load()
        engine.load()
        self.assertEqual(engine.loads, 1)
        self.assertTrue(engine.ready)

    def test_load_survives_concurrent_callers(self):
        """Гонка: восемь потоков тянут модель одновременно — грузим один раз."""
        engine = _EngineStub(delay=0.05)
        errors: list[BaseException] = []

        def worker():
            try:
                engine.load()
            except BaseException as exc:  # noqa: BLE001 - тест должен увидеть всё
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(engine.loads, 1)

    def test_transcribe_uses_one_session(self):
        engine = _EngineStub("какая погода")
        self.assertEqual(engine.transcribe(b"\x00\x00" * 160), "какая погода")
        self.assertEqual(engine.sessions, 1)

    def test_transcribe_empty_is_noop(self):
        engine = _EngineStub("текст")
        self.assertEqual(engine.transcribe(b""), "")
        self.assertEqual(engine.sessions, 0)

    def test_warmup_returns_seconds(self):
        engine = _EngineStub("")
        self.assertGreaterEqual(engine.warmup(), 0.0)

    def test_label_contains_model_name(self):
        self.assertIn("stub", _EngineStub().label())


# =====================================================================
#  Фабрика
# =====================================================================
class FactoryTests(unittest.TestCase):
    def setUp(self):
        self._saved = (config.ASR_ENGINE, config.ASR_FALLBACK)
        self._saved_probe = asr.factory._has_module

    def tearDown(self):
        config.ASR_ENGINE, config.ASR_FALLBACK = self._saved
        asr.factory._has_module = self._saved_probe

    def test_default_engine_is_sherpa(self):
        config.ASR_ENGINE = "sherpa"
        self.assertEqual(asr.build_engine().name, "sherpa")

    def test_vosk_can_be_selected(self):
        """Движок из конфига выбирается без правок кода."""
        config.ASR_ENGINE = "vosk"
        asr.factory._has_module = lambda module: module == "vosk"
        self.assertEqual(asr.build_engine().name, "vosk")

    def test_unknown_engine_raises(self):
        with self.assertRaises(EngineUnavailable):
            asr.build_engine("нечто")

    def test_fallback_when_library_missing(self):
        """Нет sherpa-onnx — берём Vosk, а не остаёмся без слуха."""
        config.ASR_ENGINE = "sherpa"
        asr.factory._has_module = lambda module: module == "vosk"
        engine = asr.build_engine()
        self.assertEqual(engine.name, "vosk")

    def test_no_fallback_raises(self):
        config.ASR_ENGINE = "sherpa"
        asr.factory._has_module = lambda module: False
        with self.assertRaises(EngineUnavailable):
            asr.build_engine(allow_fallback=False)

    def test_registry_is_extensible(self):
        name = "unit-test-engine"
        asr.register_engine(name, "Unit", "sherpa_onnx", _EngineStub)
        config.ASR_FALLBACK = False
        try:
            self.assertIn(name, asr.REGISTRY)
            self.assertEqual(asr.build_engine(name).name, "stub")
        finally:
            asr.REGISTRY.pop(name, None)

    def test_describe_lists_known_engines(self):
        names = [name for name, _title, _ok in asr.describe_engines()]
        self.assertIn("sherpa", names)
        self.assertIn("vosk", names)


class MetricsTests(unittest.TestCase):
    """Метрики не должны штрафовать за пунктуацию и регистр."""

    def test_punctuation_and_case_are_ignored(self):
        self.assertEqual(word_error_rate("Пятница, который час?", "пятница который час"), 0.0)
        self.assertEqual(character_error_rate("Готово!", "готово"), 0.0)

    def test_missing_word_counts(self):
        self.assertAlmostEqual(word_error_rate("открой браузер", "открой"), 0.5)

    def test_empty_reference(self):
        self.assertEqual(word_error_rate("", ""), 0.0)
        self.assertEqual(word_error_rate("", "текст"), 1.0)


# =====================================================================
#  Интеграция с настоящей моделью
# =====================================================================
def _sherpa_available() -> bool:
    return config.FEATURES["sherpa_onnx"] and model_ready(asr.sherpa_spec())


def _read_wav(path: Path) -> bytes:
    """Читает WAV через soundfile и приводит к PCM16 нужной частоты."""
    import soundfile as sf

    data, rate = sf.read(str(path), dtype="float32", always_2d=False)
    samples = np.asarray(data).reshape(-1)
    if rate != config.SAMPLE_RATE:
        samples = _resample(samples, rate, config.SAMPLE_RATE)
    return to_pcm16_bytes(samples)


def _resample(samples: np.ndarray, source: int, target: int) -> np.ndarray:
    """Перересемплинг: soxr, если он есть, иначе линейная интерполяция."""
    try:
        import soxr

        return np.asarray(soxr.resample(samples, source, target), dtype=np.float32)
    except ImportError:
        count = int(round(len(samples) * target / source))
        old_axis = np.arange(len(samples)) / source
        new_axis = np.arange(count) / target
        return np.interp(new_axis, old_axis, samples).astype(np.float32)


@unittest.skipUnless(_sherpa_available(), "модель Sherpa-ONNX не найдена")
class SherpaIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = asr.build_engine("sherpa")
        cls.engine.load()
        cls.model_dir = asr.sherpa_spec().path

    def test_silence_gives_empty_text(self):
        self.assertEqual(self.engine.transcribe(b"\x00\x00" * 16000), "")

    def test_known_recording_is_recognized(self):
        """Реальная запись человека из набора модели: текст должен совпасть."""
        audio = _read_wav(self.model_dir / "test_wavs" / "0.wav")
        self.assertLessEqual(word_error_rate("я тебя люблю", self.engine.transcribe(audio)), 0.34)

    def test_long_recording_is_recognized(self):
        audio = _read_wav(self.model_dir / "test_wavs" / "1.wav")
        text = self.engine.transcribe(audio)
        reference = ("родион потапыч высчитывал каждый новый вершок углубления "
                     "и давно определил")
        self.assertLessEqual(word_error_rate(reference, text), 0.2)

    def test_streaming_matches_one_shot(self):
        audio = _read_wav(self.model_dir / "test_wavs" / "1.wav")
        session = self.engine.create_session()
        for part in chunks(audio, 3200):  # 100 мс — как микрофон
            session.accept(part)
        self.assertEqual(session.finalize(), self.engine.transcribe(audio))

    def test_result_does_not_depend_on_chunk_size(self):
        audio = _read_wav(self.model_dir / "test_wavs" / "1.wav")
        results = set()
        for size in (1600, 3200, 6400):
            session = self.engine.create_session()
            for part in chunks(audio, size):
                session.accept(part)
            results.add(session.finalize())
        self.assertEqual(len(results), 1, f"текст зависит от размера куска: {results}")

    def test_partial_grows_monotonically(self):
        """Промежуточные гипотезы не короче предыдущих — поток работает."""
        audio = _read_wav(self.model_dir / "test_wavs" / "1.wav")
        session = self.engine.create_session()
        lengths = []
        for part in chunks(audio, 3200):
            hypothesis = session.accept(part)
            if hypothesis:
                lengths.append(len(hypothesis))
        self.assertGreaterEqual(len(lengths), 3)
        self.assertGreater(lengths[-1], lengths[0])

    def test_tail_padding_keeps_last_word(self):
        """Регрессия: без добивки тишины трансдьюсер терял последнее слово.

        Запись обрезается ровно по последнему громкому отсчёту — как если бы
        VAD остановился мгновенно. Финализация обязана досыпать тишину, иначе
        «я тебя люблю» превращалось в «я тебя».
        """
        audio = _read_wav(self.model_dir / "test_wavs" / "0.wav")
        samples = np.frombuffer(audio, dtype=np.int16)
        loud = np.flatnonzero(np.abs(samples) > 0.02 * 32767)
        self.assertGreater(loud.size, 0)
        trimmed = samples[: loud[-1] + 1].tobytes()
        self.assertIn("люблю", self.engine.transcribe(trimmed))

    def test_closed_session_rejects_audio(self):
        session = self.engine.create_session()
        session.accept(b"\x00\x00" * 160)
        session.finalize()
        with self.assertRaises(asr.RecognitionError):
            session.accept(b"\x00\x00" * 160)

    def test_endpoint_closes_segment_on_silence(self):
        """После фразы и паузы сегмент закрывается, текст не теряется."""
        audio = _read_wav(self.model_dir / "test_wavs" / "0.wav")
        session = self.engine.create_session()
        for part in chunks(audio, 3200):
            session.accept(part)
        # 2 секунды тишины: rule2 (1.2 с) обязан закрыть сегмент.
        for _ in range(20):
            session.accept(b"\x00\x00" * 3200)
        self.assertIn("люблю", session.finalize())

    def test_listener_wraps_engine(self):
        """Listener работает поверх движка: сбой движка не роняет ассистента."""
        from speech import Listener

        class _Broken(_EngineStub):
            def transcribe(self, pcm16: bytes) -> str:
                raise asr.RecognitionError("сломалось")

        listener = Listener(engine=_Broken())
        self.assertEqual(listener.transcribe(b"\x00\x00" * 160), "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
