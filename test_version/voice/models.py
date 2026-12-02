# -*- coding: utf-8 -*-
"""Модели конвейера: что скачать, куда положить и как проверить.

Две формы поставки — и обе должны вести себя одинаково надёжно:

* **один файл** (``silero_vad.onnx``) — качаем во временный ``.part`` и
  переименовываем только после проверки размера;
* **архив** (голос Piper) — распаковка делегируется ``asr.model_store`` из
  ядра 3.7: там уже есть защита от path traversal, атомарная распаковка и
  проверка по списку файлов. Дублировать это во второй раз было бы ошибкой.

Модель считается готовой по файлам, а не по наличию папки: пустой каталог
после оборванной распаковки — самая частая причина «модель есть, но не
грузится».
"""

from __future__ import annotations

import shutil
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from _bootstrap import APP_DIR  # noqa: F401  — sys.path до asr/utils
from asr.contracts import ModelSpec
from asr.model_store import ensure_model as ensure_archive
from asr.model_store import model_ready
from utils import log
from voice.contracts import ModelMissing
from voice.settings import MODELS_DIR

#: Откуда берём Silero VAD: официальный релиз sherpa-onnx.
VAD_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx"
#: Минимальный разумный размер VAD-модели: обрезанный файл (~10 КБ) не грузится.
VAD_MIN_BYTES = 500_000

#: Голоса Piper, доступные для русского. Ключ — имя в настройках.
PIPER_VOICES: dict[str, str] = {
    "irina": "vits-piper-ru_RU-irina-medium-int8",
    "dmitri": "vits-piper-ru_RU-dmitri-medium-int8",
    "ruslan": "vits-piper-ru_RU-ruslan-medium-int8",
    "denis": "vits-piper-ru_RU-denis-medium-int8",
}
#: Шаблон ссылки на архив голоса.
PIPER_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/"
             "{name}.tar.bz2")


@dataclass(frozen=True, slots=True)
class TtsModel:
    """Разобранный голос Piper: что подать в синтезатор."""

    model: Path
    tokens: Path
    data_dir: Path
    sample_rate: int
    name: str


# =====================================================================
#  ОДИН ФАЙЛ
# =====================================================================
def _download_single(url: str, destination: Path, *, min_bytes: int,
                     timeout: int = 60) -> None:
    """Качает один файл атомарно: ``.part`` → проверка → переименование.

    Оборванная закачка не должна выглядеть как готовая модель, поэтому
    целевое имя появляется только после успешной проверки размера.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_suffix(destination.suffix + ".part")
    log(f"Скачиваю {destination.name}…", "info")
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response, \
                open(partial, "wb") as handle:
            shutil.copyfileobj(response, handle, length=1 << 20)
        size = partial.stat().st_size
        if size < min_bytes:
            raise ModelMissing(
                f"{destination.name}: скачано {size} байт, ожидалось не меньше {min_bytes}"
            )
        partial.replace(destination)
    except (urllib.error.URLError, OSError) as exc:
        partial.unlink(missing_ok=True)
        raise ModelMissing(f"не удалось скачать {destination.name}: {exc}") from exc
    log(f"{destination.name}: готово ({size / 1024:.0f} КБ).", "info")


def ensure_vad_model(model_file: str = "silero_vad.onnx", *,
                     allow_download: bool = True) -> Path:
    """Возвращает путь к ``silero_vad.onnx``, скачивая его при необходимости."""
    target = MODELS_DIR / model_file
    if target.exists() and target.stat().st_size >= VAD_MIN_BYTES:
        return target
    if not allow_download:
        raise ModelMissing(f"нет модели VAD: {target}")
    _download_single(VAD_URL, target, min_bytes=VAD_MIN_BYTES)
    return target


# =====================================================================
#  АРХИВ (ГОЛОС)
# =====================================================================
def _voice_spec(voice: str) -> ModelSpec:
    """Описание архива голоса Piper для ``asr.model_store``."""
    key = voice.lower().strip()
    if key not in PIPER_VOICES:
        raise ModelMissing(
            f"неизвестный голос «{voice}»; доступны: {', '.join(sorted(PIPER_VOICES))}"
        )
    name = PIPER_VOICES[key]
    # Внутри архива файл называется по голосу, а не по архиву:
    # vits-piper-ru_RU-irina-medium-int8/ru_RU-irina-medium.onnx.
    onnx_name = f"ru_RU-{key}-medium.onnx"
    return ModelSpec(
        name=name,
        url=PIPER_URL.format(name=name),
        path=MODELS_DIR / name,
        # Модель и словарь — минимум для синтеза. espeak-ng-data проверяется
        # отдельно: без него Piper молча не произносит ни слова.
        required_files=(onnx_name, "tokens.txt"),
        auto_download=True,
        archive_kind="tar.bz2",
    )


def _resolve_tts_model(spec: ModelSpec) -> TtsModel:
    """Собирает пути синтезатора и проверяет, что папка данных на месте."""
    model_file = next(spec.path.glob("*.onnx"), None)
    if model_file is None:
        raise ModelMissing(f"{spec.path.name}: в архиве нет .onnx")
    data_dir = spec.path / "espeak-ng-data"
    if not data_dir.is_dir():
        raise ModelMissing(f"{spec.path.name}: нет папки espeak-ng-data")
    return TtsModel(
        model=model_file,
        tokens=spec.path / "tokens.txt",
        data_dir=data_dir,
        # Частота Piper для русского — 22,05 кГц; берём из имени модели, если
        # она там указана, иначе значение по умолчанию.
        sample_rate=_piper_rate(model_file.name),
        name=spec.path.name,
    )


def _piper_rate(filename: str) -> int:
    """Частота дискретизации голоса: у всех русских Piper-моделей 22,05 кГц."""
    lowered = filename.lower()
    if "16khz" in lowered or "low" in lowered:
        return 16000
    return 22050


def ensure_tts_model(voice: str = "irina", *, allow_download: bool = True) -> TtsModel:
    """Возвращает готовый голос, скачивая архив при необходимости.

    Повторный вызов на готовой модели ничего не делает: ``ensure_archive``
    проверяет файлы, а не папку.
    """
    spec = _voice_spec(voice)
    if not model_ready(spec):
        if not allow_download:
            raise ModelMissing(f"нет голоса «{voice}»: {spec.path}")
        ensure_archive(spec)
    return _resolve_tts_model(spec)


# =====================================================================
#  ДИАГНОСТИКА
# =====================================================================
def describe(vad_file: str = "silero_vad.onnx", voice: str = "irina") -> dict:
    """Состояние моделей для ``--check``: что есть, чего нет, сколько весит."""
    vad = MODELS_DIR / vad_file
    try:
        spec = _voice_spec(voice)
        tts_ready = model_ready(spec)
        tts_path = spec.path
    except ModelMissing:
        tts_ready = False
        tts_path = MODELS_DIR / PIPER_VOICES.get(voice, voice)
    return {
        "vad": {
            "path": str(vad),
            "ready": vad.exists() and vad.stat().st_size >= VAD_MIN_BYTES,
            "size_mb": round(vad.stat().st_size / 1e6, 1) if vad.exists() else 0.0,
        },
        "tts": {
            "path": str(tts_path),
            "ready": tts_ready,
            "voice": voice,
        },
    }
