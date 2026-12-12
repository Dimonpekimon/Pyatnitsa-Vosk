# -*- coding: utf-8 -*-
"""Ocr для Windows: встроенный движок ``Windows.Media.Ocr`` (winrt).

Делегирует в ``Vision._ocr_windows`` — там уже решены выбор языка, создание
движка и прогон корутины в отдельном потоке. Этап 3 перенесёт этот код сюда
целиком, а ``vision.py`` останется только с выбором движка.
"""

from __future__ import annotations

from pathlib import Path


class WindowsOcr:
    """Контракт ``Ocr`` поверх существующего движка Windows."""

    def recognize(self, image_path: Path) -> str:
        """Текст с картинки средствами Windows. Пустая строка — не вышло."""
        from vision import Vision

        return Vision._ocr_windows(Path(image_path))
