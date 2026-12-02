# -*- coding: utf-8 -*-
"""Тесты настроек: значения по умолчанию, переопределения, ошибки."""

from __future__ import annotations

import json

import pytest

from voice.settings import NluSettings, VadSettings, VoiceSettings, load


def test_defaults_are_complete():
    """Свежие настройки заполнены всеми блоками — запуск без файла возможен."""
    settings = VoiceSettings()
    assert settings.audio.sample_rate == 16000
    assert settings.kws.keywords == ("пятница", "джарвис")
    assert settings.vad.min_silence_sec > 0
    assert settings.tts.enabled is True


def test_load_missing_file_returns_defaults(tmp_path):
    """Нет settings.json — работаем на умолчаниях, без исключения."""
    settings = load(tmp_path / "absent.json")
    assert settings == VoiceSettings()


def test_load_overrides_nested_values(tmp_path):
    """Значения из файла попадают в нужный блок и в нужный тип."""
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({
        "vad": {"threshold": 0.7, "min_silence_sec": 0.3},
        "kws": {"keywords": ["пятница"]},
    }), encoding="utf-8")
    settings = load(path)
    assert settings.vad.threshold == pytest.approx(0.7)
    assert settings.vad.min_silence_sec == pytest.approx(0.3)
    assert settings.kws.keywords == ("пятница",)
    assert isinstance(settings.kws.keywords, tuple)
    # Незатронутые поля остаются значениями по умолчанию.
    assert settings.vad.min_speech_sec == VadSettings().min_speech_sec


def test_load_rejects_wrong_type_with_field_name(tmp_path):
    """Опечатка в типе — понятная ошибка с именем поля, а не падение в конвейере."""
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"audio": {"sample_rate": "шестнадцать"}}),
                    encoding="utf-8")
    with pytest.raises(ValueError) as error:
        load(path)
    assert "audio.sample_rate" in str(error.value)


def test_load_rejects_bool_as_number(tmp_path):
    """true вместо числа — ошибка: иначе порог стал бы единицей молча."""
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"vad": {"threshold": True}}), encoding="utf-8")
    with pytest.raises(ValueError):
        load(path)


def test_load_rejects_broken_json(tmp_path):
    """Битый JSON не должен выглядеть как «настройки не применились»."""
    path = tmp_path / "settings.json"
    path.write_text("{ не json", encoding="utf-8")
    with pytest.raises(ValueError) as error:
        load(path)
    assert "JSON" in str(error.value)


def test_unknown_keys_are_ignored(tmp_path):
    """Неизвестный ключ — предупреждение, но не остановка запуска."""
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"nlu": {"thresholds": 50}}), encoding="utf-8")
    settings = load(path)
    assert settings.nlu == NluSettings()
