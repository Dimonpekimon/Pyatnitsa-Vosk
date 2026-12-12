# -*- coding: utf-8 -*-
"""Запуск системных утилит Linux: одна обёртка на все адаптеры.

Linux не даёт одного API на громкость, яркость и уведомления: в каждом
дистрибутиве свой набор утилит (pactl/wpctl, brightnessctl, notify-send).
Поэтому адаптеры зовут команды, а эта обёртка прячет от них subprocess.
"""

from __future__ import annotations

import subprocess

from .._failures import note_failure

#: Сколько ждём обычную утилиту. Больше пяти секунд — уже зависание.
DEFAULT_TIMEOUT = 5.0


def run(command: list[str], timeout: float = DEFAULT_TIMEOUT) -> tuple[bool, str]:
    """Запускает команду: (успех, stdout). Ошибки не бросает."""
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        # Утилиты нет — это не сбой программы, а отсутствующий пакет.
        return False, ""
    except (OSError, subprocess.SubprocessError) as exc:
        note_failure(command[0], f"Команда {command[0]} не выполнилась: {exc}")
        return False, ""
    return result.returncode == 0, (result.stdout or "").strip()


def spawn(command: list[str]) -> bool:
    """Запускает команду в фоне, не дожидаясь её. True — процесс создан."""
    try:
        subprocess.Popen(command, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except (OSError, subprocess.SubprocessError) as exc:
        note_failure(command[0], f"Не удалось запустить {command[0]}: {exc}")
        return False


def first_available(candidates: tuple[str, ...]) -> str | None:
    """Первая установленная утилита из списка. None — ни одной."""
    from shutil import which

    for name in candidates:
        if which(name):
            return name
    return None
