# -*- coding: utf-8 -*-
"""Power для Linux: loginctl, systemctl, /sys, xset.

Выключение с задержкой сделано так же, как в Windows-версии: команда не
выполняется сразу, а ждёт в фоновом процессе — за это время «отмена
выключения» успевает её остановить.
"""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from pathlib import Path

from .._failures import note_failure as _fail
from ..base import POWER_DELAY_SEC, SLEEP_DELAY_SEC
from ._run import first_available, run

#: Отложенная команда питания: её же останавливает «отмена выключения».
_pending: subprocess.Popen | None = None

#: Статусы батареи из ``/sys/class/power_supply/*/status``, при которых
#: ноутбук питается от сети. «Full» и «Not charging» — тоже сеть: заряд
#: держится на месте именно потому, что адаптер воткнут.
AC_STATUSES = frozenset({"Charging", "Full", "Not charging"})


def _kill_pending() -> None:
    """Гасит отложенную команду вместе с её ``sleep``.

    Процесс запущен в отдельной сессии, поэтому сигнал нужен всей группе:
    ``terminate()`` убил бы только ``sh``, а ``sleep`` дожил бы до конца и
    команда питания всё равно не выполнилась — но занимала бы процесс зря.
    """
    process = _pending
    if process is None:
        return
    try:
        os.killpg(os.getpgid(process.pid), signal.SIGTERM)
    except (OSError, AttributeError):
        # Нет /proc-группы (не POSIX-ветка) — остаётся обычный terminate.
        try:
            process.terminate()
        except OSError:
            pass



class LinuxPower:
    """Контракт ``Power``: systemd-logind и /sys."""

    def lock_screen(self) -> str:
        """Блокирует сессию: loginctl, затем запасные варианты."""
        for command in (["loginctl", "lock-session"],
                        ["xdg-screensaver", "lock"],
                        ["gnome-screensaver-command", "-l"]):
            if first_available((command[0],)) is None:
                continue
            if run(command)[0]:
                return "Рабочая станция заблокирована, сэр."
        _fail("блокировка экрана", "Ни loginctl, ни xdg-screensaver не сработали")
        return "Не удалось заблокировать экран."

    def shutdown(self, delay: int = POWER_DELAY_SEC) -> str:
        """Выключает компьютер с задержкой — время передумать."""
        if not self._schedule(["systemctl", "poweroff"], delay):
            return "Не удалось выключить компьютер."
        return (f"Выключаю компьютер через {delay} секунд. "
                "Скажите «отмена выключения», чтобы остановить.")

    def reboot(self, delay: int = POWER_DELAY_SEC, reason: str = "") -> str:
        """Перезагружает компьютер с задержкой."""
        if not self._schedule(["systemctl", "reboot"], delay):
            return "Не удалось перезагрузить компьютер."
        tail = f", {reason}" if reason else ""
        return (f"Перезагрузка через {delay} секунд{tail}. "
                "Скажите «отмена выключения», чтобы остановить.")

    def cancel_shutdown(self) -> str:
        """Останавливает отложенную команду питания."""
        global _pending
        stopped = _pending is not None and _pending.poll() is None
        if stopped:
            _kill_pending()
        _pending = None
        # systemd мог успеть взять задержку на себя — снимаем и её.
        run(["shutdown", "-c"])
        if stopped:
            return "Отменил выключение, сэр."
        return "Нечего отменять — таймер выключения не запущен."

    def sleep_mode(self, delay: float = SLEEP_DELAY_SEC) -> str:
        """Переводит компьютер в спящий режим через systemctl suspend."""
        if first_available(("systemctl",)) is None:
            return "Не удалось перейти в спящий режим, сэр."

        def _suspend() -> None:
            time.sleep(max(0.0, float(delay)))
            if not run(["systemctl", "suspend"], timeout=10.0)[0]:
                _fail("спящий режим", "systemctl suspend не сработал")

        threading.Thread(target=_suspend, name="pyatnitsa-sleep", daemon=True).start()
        return f"Перехожу в спящий режим через {int(delay)} секунду, сэр."

    def monitor_off(self) -> str:
        """Гасит экран: xset в X11, swaymsg в Sway."""
        for command in (["xset", "dpms", "force", "off"],
                        ["swaymsg", "output", "*", "dpms", "off"]):
            if first_available((command[0],)) is None:
                continue
            if run(command)[0]:
                return "Гашу экран, сэр. Двиньте мышью, чтобы вернуть."
        _fail("монитор", "Ни xset, ни swaymsg не сработали")
        return "Не удалось выключить монитор, сэр."

    def battery(self) -> str:
        """Заряд батареи из /sys/class/power_supply."""
        capacity, status = self._battery_state()
        if capacity is None:
            return "Батарея не обнаружена — похоже, это стационарный компьютер, сэр."
        from utils import plural_ru

        word = plural_ru(capacity, "процент", "процента", "процентов")
        # «Полный» и «не заряжается» — это тоже питание от сети: ноутбук при
        # этом воткнут, и говорить «работаю от батареи» было бы неправдой.
        on_ac = status in AC_STATUSES
        tail = "питание от сети" if on_ac else "работаю от батареи"
        return f"Заряд батареи {capacity} {word}, {tail}."

    # ---------------- ВНУТРЕННЕЕ ----------------
    @staticmethod
    def _schedule(command: list[str], delay: int) -> bool:
        """Запускает команду через ``delay`` секунд в отдельном процессе.

        Процесс стартует в своей сессии (``start_new_session``), поэтому
        отменить его можно только по группе: иначе ``sleep`` остался бы жить
        сиротой, а вместе с ним и надежда на отмену.
        """
        global _pending
        if _pending is not None and _pending.poll() is None:
            _kill_pending()
        script = f"sleep {max(0, int(delay))}; exec {' '.join(command)}"
        try:
            _pending = subprocess.Popen(
                ["sh", "-c", script],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as exc:
            _fail("питание", f"Не удалось запланировать {command[0]}: {exc}")
            return False
        return True

    @staticmethod
    def _battery_state() -> tuple[int | None, str]:
        """(заряд_%, статус) первой батареи. (None, "") — батареи нет."""
        for supply in Path("/sys/class/power_supply").glob("BAT*"):
            try:
                capacity = int((supply / "capacity").read_text().strip())
                status = (supply / "status").read_text().strip()
            except (OSError, ValueError):
                continue
            return capacity, status
        return None, ""
