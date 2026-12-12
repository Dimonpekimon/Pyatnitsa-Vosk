# -*- coding: utf-8 -*-
"""Ocr для Windows: встроенный движок ``Windows.Media.Ocr``, запасной — tesseract.

Код перенесён из ``vision.py`` без изменения поведения (этап 1): тот же выбор
языка, тот же прогон корутины в отдельном потоке.
"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

from .._failures import note_failure as _fail
from .._tesseract import recognize as recognize_tesseract


def _run_async(factory):
    """Выполняет корутину, даже если текущий поток уже внутри событийного цикла.

    Vision вызывается и из главного цикла, и из потока Telegram-бота,
    где цикл уже запущен — там ``asyncio.run`` бросил бы исключение.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(factory())

    result: dict = {}

    def worker():
        try:
            result["value"] = asyncio.run(factory())
        except Exception as exc:  # noqa: BLE001
            result["error"] = exc

    thread = threading.Thread(target=worker, name="vision-ocr", daemon=True)
    thread.start()
    thread.join()
    if "error" in result:
        raise result["error"]
    return result.get("value")


class WindowsOcr:
    """Контракт ``Ocr``: движок Windows, при неудаче — tesseract."""

    def recognize(self, image_path: Path) -> str:
        """Текст с картинки. Пустая строка — распознать не удалось."""
        text = self._windows_engine(Path(image_path))
        if text:
            return text
        return recognize_tesseract(Path(image_path))

    @staticmethod
    def _windows_engine(image_path: Path) -> str:
        """Встроенный OCR Windows. Русский — если стоит языковой пакет."""
        try:
            from winrt.windows.globalization import Language
            from winrt.windows.graphics.imaging import BitmapDecoder
            from winrt.windows.media.ocr import OcrEngine
            from winrt.windows.storage import FileAccessMode, StorageFile
        except ImportError as exc:
            _fail("OCR", f"Компонент Windows OCR не установлен: {exc}")
            return ""

        from config import OCR_LANGUAGE

        async def recognize():
            storage_file = await StorageFile.get_file_from_path_async(str(image_path))
            stream = await storage_file.open_async(FileAccessMode.READ)
            decoder = await BitmapDecoder.create_async(stream)
            bitmap = await decoder.get_software_bitmap_async()

            engine = None
            for tag in (OCR_LANGUAGE, "en-US"):
                try:
                    if OcrEngine.is_language_supported(Language(tag)):
                        engine = OcrEngine.try_create_from_language(Language(tag))
                        if engine is not None:
                            break
                except Exception:  # noqa: BLE001
                    continue
            if engine is None:
                engine = OcrEngine.try_create_from_user_profile_languages()
            if engine is None:
                raise RuntimeError("движок OCR недоступен для этого языка")

            result = await engine.recognize_async(bitmap)
            return result.text

        try:
            text = _run_async(recognize)
        except Exception as exc:  # noqa: BLE001
            _fail("OCR", f"Windows OCR не сработал: {exc}")
            return ""
        return " ".join((text or "").split())
