# -*- coding: utf-8 -*-
"""Ocr для Linux — заглушка (этап 3: tesseract, если он установлен)."""

from __future__ import annotations

from pathlib import Path

from ._stub import LinuxStub


class LinuxOcr(LinuxStub):
    """Контракт ``Ocr`` без реализации."""

    feature = "Распознавание текста с экрана"

    def recognize(self, image_path: Path) -> str:
        self._unsupported()
