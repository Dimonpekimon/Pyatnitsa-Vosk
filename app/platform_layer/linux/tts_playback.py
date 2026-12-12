# -*- coding: utf-8 -*-
"""TtsPlayback для Linux: paplay / aplay / ffplay.

Основной путь озвучки — sounddevice в ``tts.py``, он кроссплатформенный.
Этот адаптер — запасной: если PortAudio не поднялся или файл не разобрался
штатным декодером, проигрываем системным плеером.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

from .._failures import note_failure as _fail
from ..base import SpeechCancelled
from ._run import first_available

#: Чем играть WAV: PulseAudio/PipeWire → ALSA → ffmpeg.
WAV_PLAYERS = ("paplay", "aplay", "ffplay")

#: Чем играть всё остальное (MP3 от edge-tts): aplay и paplay MP3 не читают,
#: поэтому первым идёт ffplay — он единственный разбирает что угодно.
OTHER_PLAYERS = ("ffplay", "paplay", "aplay")

#: Аргументы каждого плеера под конкретный файл.
ARGUMENTS = {
    "paplay": lambda path: ["paplay", str(path)],
    "aplay": lambda path: ["aplay", "-q", str(path)],
    "ffplay": lambda path: ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", str(path)],
}

#: Как часто проверяем отмену и конец файла, секунды.
POLL_SEC = 0.05

#: Текущий процесс воспроизведения: его останавливает ``stop``.
_player: subprocess.Popen | None = None


def players_for(path: Path) -> tuple[str, ...]:
    """Порядок плееров под формат файла: WAV — системные, остальное — ffplay."""
    if Path(path).suffix.lower() == ".wav":
        return WAV_PLAYERS
    return OTHER_PLAYERS


class LinuxTtsPlayback:
    """Контракт ``TtsPlayback``: системный плеер."""

    def play(self, path: Path, on_level=None, cancel=None) -> None:
        """Проигрывает файл и ждёт конца, если не отменили.

        ``on_level`` не используется: системный плеер не отдаёт уровень
        сигнала. Пульс ядра в этом пути просто не горит — как и на Windows
        при выводе через MCI.
        """
        global _player
        path = Path(path)
        tool = first_available(players_for(path))
        if tool is None:
            _fail("озвучка", f"Нет ни одного плеера из {players_for(path)}")
            raise RuntimeError("нечем воспроизвести звук")
        try:
            _player = subprocess.Popen(
                ARGUMENTS[tool](path),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            _fail("озвучка", f"{tool} не запустился: {exc}")
            raise RuntimeError(f"не удалось запустить {tool}") from exc

        while _player.poll() is None:
            if cancel is not None and cancel.is_set():
                self.stop()
                raise SpeechCancelled
            time.sleep(POLL_SEC)

        code = _player.returncode
        _player = None
        # Ненулевой код — файл не открылся или формат не подошёл. Молчать
        # нельзя: вызывающий должен попробовать другой путь вывода звука.
        if code:
            _fail("озвучка", f"{tool} завершился с кодом {code}")
            raise RuntimeError(f"{tool} не смог проиграть файл (код {code})")

    def stop(self) -> None:
        """Глушит текущее воспроизведение."""
        global _player
        if _player is not None and _player.poll() is None:
            _player.terminate()
        _player = None
