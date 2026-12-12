# -*- coding: utf-8 -*-
"""TtsPlayback для Linux — заглушка (этап 6: sounddevice + PipeWire/PulseAudio)."""

from __future__ import annotations

from pathlib import Path

from ._stub import LinuxStub


class LinuxTtsPlayback(LinuxStub):
    """Контракт ``TtsPlayback`` без реализации."""

    feature = "Воспроизведение озвучки"

    def play(self, path: Path, on_level=None, cancel=None) -> None:
        self._unsupported()

    def stop(self) -> None:
        self._unsupported()
