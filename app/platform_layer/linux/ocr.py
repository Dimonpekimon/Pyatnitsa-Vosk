# -*- coding: utf-8 -*-
"""Ocr для Linux: tesseract через pytesseract.

Встроенного движка, как в Windows, здесь нет — нужен пакет ``tesseract`` и
языковые данные ``tesseract-data-rus``. Если их нет, честно вернём пустую
строку: ассистент скажет, что текста не нашёл.
"""

from __future__ import annotations

from pathlib import Path

from .._tesseract import recognize as recognize_text


class LinuxOcr:
    """Контракт ``Ocr``: tesseract."""

    def recognize(self, image_path: Path) -> str:
        """Текст с картинки. Пустая строка — распознать не удалось."""
        return recognize_text(Path(image_path))
