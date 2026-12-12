# -*- coding: utf-8 -*-
"""TtsPlayback для Windows: sounddevice / pyav / winsound / MCI.

Делегирует в ``tts.play_audio_file`` и ``tts.stop_playback`` — там уже есть
перебор способов вывода, отмена и «пульс» громкости для интерфейса.
Этап 6 перенесёт сам перебор сюда, а Linux получит свой (PipeWire/PulseAudio).
"""

from __future__ import annotations

from pathlib import Path


class WindowsTtsPlayback:
    """Контракт ``TtsPlayback`` поверх существующего ``tts``."""

    def play(self, path: Path, on_level=None, cancel=None) -> None:
        """Проигрывает файл, перебирая доступные способы вывода."""
        from tts import play_audio_file

        play_audio_file(Path(path), on_level=on_level, cancel=cancel)

    def stop(self) -> None:
        """Глушит любой активный вывод звука."""
        from tts import stop_playback

        stop_playback()
