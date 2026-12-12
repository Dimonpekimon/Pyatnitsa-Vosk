# -*- coding: utf-8 -*-
"""Media для Linux — заглушка (этап 3: скриншот, этап 4: звук и яркость)."""

from __future__ import annotations

from pathlib import Path

from ._stub import LinuxStub


class LinuxMedia(LinuxStub):
    """Контракт ``Media`` без реализации."""

    feature = "Снимок экрана, громкость, яркость и мультимедийные клавиши"

    def screenshot(self, prefix: str = "Screenshot") -> Path | None:
        self._unsupported()

    def media_key(self, vk_code: int) -> None:
        self._unsupported()

    def volume(self, direction: str = "up", step: float = 0.1,
               level: int | None = None) -> str:
        self._unsupported()

    def brightness(self, direction: str = "up", step: int = 10,
                   level: int | None = None) -> str:
        self._unsupported()
