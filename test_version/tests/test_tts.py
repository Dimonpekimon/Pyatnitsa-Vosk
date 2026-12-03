# -*- coding: utf-8 -*-
"""Тесты озвучки: банк фраз, предзапись, передача длинных ответов ядру."""

from __future__ import annotations

import json

import numpy as np
import pytest

import voice.tts as tts_module
from voice.settings import TtsSettings
from voice.tts import VoiceBank, normalize_phrase


class FakeSynthesizer:
    """Синтезатор-заглушка: пишет вызовы и отдаёт предсказуемый звук."""

    def __init__(self):
        self.calls: list[str] = []

    def synthesize(self, text: str):
        """Возвращает 0,1 с «звука» и запоминает фразу."""
        self.calls.append(text)
        return np.full(1600, 0.1, dtype=np.float32), 16000


class FakeSink:
    """Устройство вывода-заглушка: запоминает, что и на какой частоте играли."""

    def __init__(self):
        self.played: list[tuple[int, int]] = []
        self.stopped = False

    def play(self, samples, rate):
        """Запоминает факт проигрывания."""
        self.played.append((samples.size, rate))

    def stop(self):
        """Фиксирует остановку."""
        self.stopped = True


class FakeSpeaker:
    """Штатный движок ядра-заглушка: сюда уходят длинные ответы."""

    def __init__(self):
        self.said: list[str] = []

    def say(self, text, block=False):
        """Запоминает фразу."""
        self.said.append(text)

    def stop(self):
        """Ничего не делает: у заглушки нет звука."""


@pytest.fixture()
def bank(tmp_path, monkeypatch):
    """Банк с временной папкой: тесты не трогают настоящие файлы фраз."""
    monkeypatch.setattr(tts_module, "PHRASES_DIR", tmp_path)
    monkeypatch.setattr(tts_module, "INDEX_FILE", tmp_path / "index.json")
    synth = FakeSynthesizer()
    sink = FakeSink()
    speaker = FakeSpeaker()
    settings = TtsSettings(phrases=("Готово.", "Выполняю."), wake_ack="Слушаю, сэр.")
    instance = VoiceBank(settings, sink=sink, synthesizer=synth, fallback=speaker)
    return instance, synth, sink, speaker, tmp_path


def test_normalize_phrase_ignores_case_and_punctuation():
    """«Готово.» и «готово» — одна и та же фраза банка."""
    assert normalize_phrase(" Готово. ") == "готово"
    assert normalize_phrase("ВЫПОЛНЯЮ!") == "выполняю"
    assert normalize_phrase("Слушаю,  сэр.") == "слушаю, сэр"
    assert normalize_phrase("") == ""


def test_prerender_creates_files_and_index(bank):
    """Предзапись создаёт WAV на каждую фразу и индекс для чтения глазами."""
    instance, synth, _sink, _speaker, folder = bank
    created = instance.prerender()
    assert created == 2
    assert len(synth.calls) == 2
    assert len(list(folder.glob("*.wav"))) == 2
    index = json.loads((folder / "index.json").read_text(encoding="utf-8"))
    assert set(index) == {"готово", "выполняю"}


def test_prerender_is_idempotent(bank):
    """Повторная предзапись не синтезирует заново — файлы уже есть."""
    instance, synth, _sink, _speaker, _folder = bank
    instance.prerender()
    before = len(synth.calls)
    assert instance.prerender() == 0
    assert len(synth.calls) == before


def test_speak_uses_bank_without_synthesis(bank):
    """Стандартный ответ играется из памяти: синтеза нет вовсе."""
    instance, synth, sink, _speaker, _folder = bank
    instance.prerender()
    synth.calls.clear()
    instance.speak("Готово.")
    assert synth.calls == []
    assert sink.played and sink.played[0][1] == 16000


def test_speak_delegates_unknown_to_core_speaker(bank):
    """Длинный ответ нейросети уходит штатному движку ядра."""
    instance, synth, sink, speaker, _folder = bank
    instance.speak("Сегодня в Москве облачно, плюс три.")
    assert speaker.said == ["Сегодня в Москве облачно, плюс три."]
    assert synth.calls == []
    assert sink.played == []


def test_speak_synthesizes_without_fallback(bank, monkeypatch):
    """Без резервного движка незнакомая фраза синтезируется и кэшируется."""
    instance, synth, sink, _speaker, _folder = bank
    instance._fallback = None
    instance.speak("Добрый вечер.")
    assert synth.calls == ["Добрый вечер."]
    assert sink.played
    instance.speak("Добрый вечер.")
    assert synth.calls == ["Добрый вечер."]


def test_disabled_tts_is_silent(bank):
    """Выключенная озвучка не трогает ни синтез, ни устройство вывода."""
    instance, synth, sink, speaker, _folder = bank
    instance._settings = TtsSettings(enabled=False)
    instance.speak("Готово.")
    assert synth.calls == []
    assert sink.played == []
    assert speaker.said == []


def test_stop_stops_sink(bank):
    """Остановка глушит звук и передаёт сигнал резервному движку."""
    instance, _synth, sink, _speaker, _folder = bank
    instance.stop()
    assert sink.stopped is True


class _FakeTensor:
    """Минимальная замена torch.Tensor: только detach/cpu/numpy."""

    def __init__(self, array):
        self._array = array

    def detach(self):
        return self

    def cpu(self):
        return self

    def numpy(self):
        return self._array


class _FakeSileroModel:
    """Модель Silero-заглушка: пишет вызовы и отдаёт 0,1 с звука."""

    def __init__(self):
        self.calls: list[dict] = []

    def apply_tts(self, **kwargs):
        self.calls.append(kwargs)
        return _FakeTensor(np.full(4800, 0.05, dtype=np.float32))


def test_silero_synthesizer_uses_configured_speaker():
    """Silero отдаёт звук на своей частоте и передаёт голос в модель."""
    from voice.tts import SileroSynthesizer

    model = _FakeSileroModel()
    synth = SileroSynthesizer("xenia", model_factory=lambda: model)
    samples, rate = synth.synthesize("Слушаю, сэр.")
    assert rate == 48000
    assert samples.size == 4800
    assert model.calls[0]["speaker"] == "xenia"
    assert model.calls[0]["put_accent"] is True


def test_silero_synthesizer_reports_failure():
    """Недоступная модель — это SynthesisFailed, а не падение процесса."""
    from voice.contracts import SynthesisFailed
    from voice.tts import SileroSynthesizer

    def broken():
        raise RuntimeError("нет torch")

    synth = SileroSynthesizer("xenia", model_factory=broken)
    with pytest.raises(SynthesisFailed):
        synth.synthesize("Слушаю, сэр.")


def test_bank_picks_silero_engine(monkeypatch):
    """При engine=silero банк берёт Silero, при piper — прежний синтезатор."""
    from voice.tts import PiperSynthesizer, SileroSynthesizer

    bank = VoiceBank(TtsSettings(engine="silero", speaker="kseniya"))
    assert isinstance(bank.synthesizer, SileroSynthesizer)
    assert bank.synthesizer._speaker == "kseniya"

    bank = VoiceBank(TtsSettings(engine="piper", voice="irina"))
    assert isinstance(bank.synthesizer, PiperSynthesizer)


def test_speak_verbalizes_numbers(bank):
    """Числа уходят в синтез словами: Silero иначе их проглатывает."""
    instance, synth, sink, _speaker, _folder = bank
    instance._fallback = None
    instance.speak("Сейчас 21:36.")
    assert synth.calls == ["Сейчас двадцать один тридцать шесть."]
    assert sink.played
