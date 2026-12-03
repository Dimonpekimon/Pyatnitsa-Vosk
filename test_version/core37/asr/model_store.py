# -*- coding: utf-8 -*-
"""Скачивание и распаковка моделей распознавания речи.

Один модуль на все движки: и Vosk (zip), и Sherpa-ONNX (tar.bz2) качаются,
распаковываются и проверяются одинаково. Раньше эта логика жила внутри
``speech.py`` и была жёстко привязана к Vosk; при добавлении второго движка
её пришлось бы копировать.

Гарантии, которые здесь обеспечиваются:

* **недокачанный файл не попадает в кэш** — качаем в ``.part`` и
  переименовываем только после проверки размера;
* **битый архив не оставляет мусора** — распаковка идёт во временную папку,
  которая удаляется в ``finally``;
* **архив не может писать вне целевой папки** — имена членов с ``..`` или
  абсолютным путём отбрасываются (path traversal);
* **модель считается готовой только по файлам**, а не по наличию папки:
  пустой каталог после неудачной распаковки — частая причина «модель есть,
  но не грузится».
"""

from __future__ import annotations

import shutil
import tarfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

from asr.contracts import ModelNotFound, ModelSpec
from utils import log

#: Размер одного сетевого чтения. 1 МБ — компромисс между числом syscall
#: и отзывчивостью прогресса в логе.
_CHUNK = 1 << 20
#: Сколько раз пробуем скачать, прежде чем сдаться.
_ATTEMPTS = 2
#: Как часто писать прогресс, байт.
_PROGRESS_EVERY = 10 * _CHUNK
#: Приставка временных папок распаковки: их видно в ``data/models`` при сбое.
_TMP_PREFIX = ".unpack-"


def model_ready(spec: ModelSpec) -> bool:
    """Есть ли на диске все файлы модели."""
    return all(spec.file(name).exists() for name in spec.required_files)


def ensure_model(
    spec: ModelSpec,
    *,
    models_dir: Path | None = None,
    allow_download: bool | None = None,
) -> Path:
    """Возвращает папку модели, скачивая и распаковывая её при необходимости.

    ``models_dir`` — куда класть архив (по умолчанию папка рядом с моделью,
    то есть ``spec.path.parent``); параметр нужен тестам, чтобы не трогать
    настоящие данные пользователя.
    """
    if model_ready(spec):
        return spec.path

    target_dir = Path(models_dir) if models_dir else spec.path.parent
    target_dir.mkdir(parents=True, exist_ok=True)

    # Архив, положенный рядом вручную, распаковываем без сети: именно так
    # работает установщик (vendor\models) и офлайн-установка. Сеть нужна
    # только когда архива нет.
    local = target_dir / spec.archive_name
    if local.exists():
        log(f"Распаковываю готовый архив модели «{spec.name}»...", "info")
        started = time.perf_counter()
        _unpack(local, spec, target_dir)
        _verify(spec)
        log(f"Модель «{spec.name}» готова за {time.perf_counter() - started:.1f} с: {spec.path}", "info")
        return spec.path

    download_allowed = spec.auto_download if allow_download is None else allow_download
    if not download_allowed:
        raise ModelNotFound(
            f"Модель «{spec.name}» не найдена: {spec.path}. Скачайте её вручную "
            f"с {spec.url} и положите архив в {target_dir}."
        )

    archive = target_dir / f".{spec.archive_name}.part"
    log(f"Скачиваю модель «{spec.name}» ({spec.kind})...", "info")
    started = time.perf_counter()
    try:
        _download(spec.url, archive, timeout=spec.download_timeout)
        _unpack(archive, spec, target_dir)
    finally:
        archive.unlink(missing_ok=True)

    _verify(spec)
    log(f"Модель «{spec.name}» готова за {time.perf_counter() - started:.1f} с: {spec.path}", "info")
    return spec.path


def _verify(spec: ModelSpec) -> None:
    """Проверяет, что после распаковки на месте все файлы модели."""
    if model_ready(spec):
        return
    raise ModelNotFound(
        f"После распаковки модель «{spec.name}» не найдена в {spec.path}. "
        f"Проверьте архив {spec.url}."
    )


def _download(url: str, destination: Path, *, timeout: int = 60) -> None:
    """Качает файл с повторами и прогрессом. Неудача — исключение, не пустой файл."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    last_error: Exception | None = None

    for attempt in range(1, _ATTEMPTS + 1):
        try:
            _download_once(url, destination, timeout)
            return
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            last_error = exc
            destination.unlink(missing_ok=True)
            if attempt < _ATTEMPTS:
                log(f"Скачивание не удалось ({exc}), повтор {attempt + 1}/{_ATTEMPTS}...", "warn")
                time.sleep(1.0)
    raise ModelNotFound(f"Не удалось скачать {url}: {last_error}")


def _download_once(url: str, destination: Path, timeout: int) -> None:
    """Одна попытка скачивания: пишет во временный файл и проверяет размер."""
    partial = destination.with_name(destination.name + ".tmp")
    partial.unlink(missing_ok=True)
    received = 0
    next_report = _PROGRESS_EVERY

    request = urllib.request.Request(url, headers={"User-Agent": "Pyatnitsa/4.0"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response, open(partial, "wb") as handle:
            total = int(response.headers.get("Content-Length") or 0)
            while True:
                block = response.read(_CHUNK)
                if not block:
                    break
                handle.write(block)
                received += len(block)
                if received >= next_report:
                    percent = f" ({received * 100 // total}%)" if total else ""
                    log(f"  ... {received // (1 << 20)} МБ{percent}", "debug")
                    next_report += _PROGRESS_EVERY
        if received == 0:
            raise OSError("сервер вернул пустой файл")
        # Обрыв на середине при известной длине — тоже ошибка, иначе битый
        # архив упадёт уже на распаковке с невнятным сообщением.
        if total and received < total:
            raise OSError(f"получено {received} из {total} байт")
        partial.replace(destination)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise


def _unpack(archive: Path, spec: ModelSpec, target_dir: Path) -> None:
    """Распаковывает архив во временную папку и переносит модель на место."""
    temp = target_dir / f"{_TMP_PREFIX}{spec.name}"
    if temp.exists():
        shutil.rmtree(temp, ignore_errors=True)
    temp.mkdir(parents=True, exist_ok=True)
    try:
        if spec.kind == "zip":
            _extract_zip(archive, temp)
        else:
            _extract_tar(archive, temp)
        source = _locate_payload(temp, spec)
        if source is None:
            raise ModelNotFound(f"В архиве {archive.name} нет файлов модели «{spec.name}».")
        if spec.path.exists():
            # Папка есть, но модель в ней неполная (обрыв при прошлой
            # распаковке) — заменяем целиком, а не докидываем поверх.
            shutil.rmtree(spec.path, ignore_errors=True)
        source.replace(spec.path)
    except (zipfile.BadZipFile, tarfile.TarError, OSError) as exc:
        raise ModelNotFound(f"Архив модели «{spec.name}» повреждён: {exc}") from exc
    finally:
        shutil.rmtree(temp, ignore_errors=True)


def _locate_payload(root: Path, spec: ModelSpec) -> Path | None:
    """Находит папку с файлами модели внутри распакованного дерева.

    Архивы в природе встречаются двух видов: с единственной вложенной папкой
    (``sherpa-.../encoder.onnx``) и с файлами в корне (``encoder.onnx``).
    Оба варианта должны работать, иначе половина моделей «не распаковывается».
    """
    if model_ready(spec) or all((root / name).exists() for name in spec.required_files):
        return root
    for candidate in root.iterdir():
        if candidate.is_dir() and all((candidate / name).exists() for name in spec.required_files):
            return candidate
    # Файлы модели могут лежать в папке с другим именем, чем ожидалось:
    # берём первую папку, где есть хоть один обязательный файл.
    for candidate in root.iterdir():
        if candidate.is_dir() and any((candidate / name).exists() for name in spec.required_files):
            return candidate
    return None


def _is_safe_member(name: str) -> bool:
    """Отсекает абсолютные пути и выход из целевой папки (path traversal)."""
    path = PurePosixPath(name.replace("\\", "/"))
    if path.is_absolute():
        return False
    return not any(part == ".." for part in path.parts)


def _extract_zip(archive: Path, destination: Path) -> None:
    """Распаковка zip с проверкой имён."""
    with zipfile.ZipFile(archive) as bundle:
        for member in bundle.infolist():
            if not _is_safe_member(member.filename):
                log(f"Пропущен подозрительный путь в архиве: {member.filename}", "warn")
                continue
            bundle.extract(member, destination)


def _extract_tar(archive: Path, destination: Path) -> None:
    """Распаковка tar.bz2 с проверкой имён (модели Sherpa-ONNX приходят так)."""
    with tarfile.open(archive, "r:bz2") as bundle:
        for member in bundle.getmembers():
            if not _is_safe_member(member.name):
                log(f"Пропущен подозрительный путь в архиве: {member.name}", "warn")
                continue
            if member.issym() or member.islnk():
                # Симлинки в архивах моделей не нужны и опасны: цель может
                # указывать за пределы папки распаковки.
                continue
            try:
                # filter="data" появился в 3.12; на 3.10-3.11 его нет, но там
                # и угроза ниже — проверка имён уже сделана выше.
                bundle.extract(member, destination, filter="data")
            except TypeError:  # pragma: no cover - старые интерпретаторы
                bundle.extract(member, destination)
