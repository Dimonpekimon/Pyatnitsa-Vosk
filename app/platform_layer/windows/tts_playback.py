# -*- coding: utf-8 -*-
"""TtsPlayback для Windows: winsound и MCI.

Основной путь озвучки — sounddevice и pyav в ``tts.py``, он кроссплатформенный.
Этот адаптер — запасной: WAV играет ``winsound``, остальное — MCI через
``winmm``. Код перенесён из ``tts.py`` без изменения поведения (этап 1).
"""

from __future__ import annotations

import ctypes
import threading
import time
from pathlib import Path

from ..base import SpeechCancelled

#: Псевдоним MCI-устройства: один на процесс, чтобы ``stop`` знал, что глушить.
MCI_ALIAS = "pyatnitsa_tts"

#: Как часто опрашиваем MCI, не доиграло ли.
POLL_SEC = 0.05


class WindowsTtsPlayback:
    """Контракт ``TtsPlayback``: winsound для WAV, MCI для остального."""

    def play(self, path: Path, on_level=None, cancel=None) -> None:
        """Проигрывает файл, пока не кончится или не отменят."""
        if Path(path).suffix.lower() == ".wav":
            try:
                import winsound

                if cancel is not None and cancel.is_set():
                    raise SpeechCancelled
                winsound.PlaySound(str(path), winsound.SND_FILENAME)
                return
            except SpeechCancelled:
                raise
            except Exception:  # noqa: BLE001
                pass
        self._play_with_mci(Path(path), cancel)

    def stop(self) -> None:
        """Глушит любой активный вывод звука."""
        try:
            ctypes.windll.winmm.mciSendStringW(f"stop {MCI_ALIAS}", None, 0, None)
        except Exception:  # noqa: BLE001
            pass
        try:
            import winsound

            winsound.PlaySound(None, 0)  # None глушит текущий поток звука
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _play_with_mci(path: Path, cancel: threading.Event | None = None) -> None:
        """Проигрывает файл средствами Windows (MCI). Работает без зависимостей.

        Раньше здесь стоял ``play ... wait``: вызов блокировал поток и его
        нельзя было прервать. Теперь играем асинхронно и опрашиваем
        ``status mode``, чтобы отмена доходила и до этого пути.
        """
        winmm = ctypes.windll.winmm
        alias = MCI_ALIAS
        winmm.mciSendStringW(f"close {alias}", None, 0, None)

        def send(cmd: str) -> int:
            return winmm.mciSendStringW(cmd, None, 0, None)

        err = send(f'open "{path}" alias {alias}')
        if err:
            err = send(f'open "{path}" type mpegvideo alias {alias}')
        if err:
            raise RuntimeError(f"MCI не смог открыть файл (код {err})")
        try:
            err = send(f"play {alias}")
            if err:
                raise RuntimeError(f"MCI не смог воспроизвести (код {err})")
            mode = ctypes.create_unicode_buffer(64)
            while True:
                if cancel is not None and cancel.is_set():
                    send(f"stop {alias}")
                    raise SpeechCancelled
                winmm.mciSendStringW(f"status {alias} mode", mode, 64, None)
                if mode.value.strip().lower() not in ("playing", "seeking"):
                    break
                time.sleep(POLL_SEC)
        finally:
            send(f"close {alias}")
