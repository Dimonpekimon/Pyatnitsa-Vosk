# -*- coding: utf-8 -*-
"""Распознавание текста через pytesseract — общий запасной движок.

Tesseract есть под обе ОС, поэтому реализация одна: Linux использует её как
основную, Windows — когда встроенный движок Windows не сработал.
"""

from __future__ import annotations

from pathlib import Path

from ._failures import note_failure

#: Языки распознавания: русский и английский, как в настройках проекта.
LANGUAGES = "rus+eng"


def recognize(image_path: Path) -> str:
    """Текст с картинки. Пустая строка — не вышло (нет пакета или tesseract)."""
    try:
        import pytesseract
        from PIL import Image

        with Image.open(image_path) as image:
            text = pytesseract.image_to_string(image, lang=LANGUAGES)
        return " ".join(text.split())
    except Exception as exc:  # noqa: BLE001
        note_failure("pytesseract", f"pytesseract не сработал: {exc}")
        return ""
