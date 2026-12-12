# -*- coding: utf-8 -*-
"""Power для Windows: блокировка, выключение, сон, экран, батарея.

Код перенесён из ``actions/system.py`` без изменения поведения: те же
системные вызовы, те же тексты ответов. Этап 1 — только перенос, поэтому
логика не переписывалась.
"""

from __future__ import annotations

import ctypes
import subprocess
import threading
import time

from ..base import POWER_DELAY_SEC, SLEEP_DELAY_SEC
from ._failures import note_failure as _fail


def _schedule_power(flag: str, delay: int) -> bool:
    """Ставит таймер питания штатной командой Windows. False — не вышло.

    ``/s`` — выключение, ``/r`` — перезагрузка, ``/t`` — задержка. Оба
    действия различаются одним флагом, поэтому команда живёт в одном месте:
    копия с другим флагом рано или поздно разошлась бы с оригиналом.
    """
    try:
        subprocess.run(["shutdown", flag, "/t", str(max(0, int(delay)))],
                       check=False,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return True
    except Exception as exc:  # noqa: BLE001
        _fail("питание", f"Команда shutdown {flag} не выполнилась: {exc}")
        return False


class WindowsPower:
    """Контракт ``Power``: системные вызовы Windows."""

    def lock_screen(self) -> str:
        """Блокирует рабочую станцию через ``LockWorkStation``."""
        try:
            ctypes.windll.user32.LockWorkStation()
            return "Рабочая станция заблокирована, сэр."
        except Exception as exc:  # noqa: BLE001
            _fail("блокировка экрана", f"Не удалось заблокировать экран: {exc}")
            return "Не удалось заблокировать экран."

    def shutdown(self, delay: int = POWER_DELAY_SEC) -> str:
        """Выключает компьютер с задержкой — время передумать."""
        if not _schedule_power("/s", delay):
            return "Не удалось выключить компьютер."
        from utils import log

        log(f"Выключение запланировано через {delay} с.", "info")
        return (f"Выключаю компьютер через {delay} секунд. "
                "Скажите «отмена выключения», чтобы остановить.")

    def reboot(self, delay: int = POWER_DELAY_SEC, reason: str = "") -> str:
        """Перезагружает компьютер.

        ``reason`` — зачем перезагрузка («чтобы применились изменения»).
        Он звучит в ответе, чтобы человек слышал: его поняли правильно.
        """
        if not _schedule_power("/r", delay):
            return "Не удалось перезагрузить компьютер."
        from utils import log

        log(f"Перезагрузка запланирована через {delay} с. "
            f"Повод: {reason or 'не назван'}.", "info")
        tail = f", {reason}" if reason else ""
        return (f"Перезагрузка через {delay} секунд{tail}. "
                "Скажите «отмена выключения», чтобы остановить.")

    def cancel_shutdown(self) -> str:
        """Отменяет запланированные выключение или перезагрузку."""
        try:
            # errors="replace": Windows пишет в консоль кодировкой OEM (cp866),
            # и без этого поток чтения падал с UnicodeDecodeError, когда
            # отменять было нечего. На результат это не влияет — важен код
            # возврата.
            result = subprocess.run(["shutdown", "/a"], capture_output=True, text=True,
                                    errors="replace",
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode == 0:
                return "Отменил выключение, сэр."
            return "Нечего отменять — таймер выключения не запущен."
        except Exception as exc:  # noqa: BLE001
            _fail("отмена выключения", f"Ошибка отмены выключения: {exc}")
            return "Не удалось отменить выключение."

    def sleep_mode(self, delay: float = SLEEP_DELAY_SEC) -> str:
        """Переводит компьютер в спящий режим.

        Усыпление откладывается на пару секунд в отдельном потоке: иначе
        машина засыпает раньше, чем ассистент успевает попрощаться, и ответ
        просто не звучит.
        """
        def _suspend() -> None:
            time.sleep(max(0.0, float(delay)))
            try:
                ctypes.windll.powrprof.SetSuspendState(False, False, False)
            except Exception as exc:  # noqa: BLE001
                _fail("спящий режим", f"Ошибка спящего режима: {exc}")

        try:
            threading.Thread(target=_suspend, name="pyatnitsa-sleep", daemon=True).start()
        except Exception as exc:  # noqa: BLE001
            _fail("спящий режим", f"Не удалось запланировать сон: {exc}")
            return "Не удалось перейти в спящий режим, сэр."
        return f"Перехожу в спящий режим через {int(delay)} секунду, сэр."

    def monitor_off(self) -> str:
        """Гасит экран, не блокируя компьютер."""
        try:
            hwnd_broadcast = 0xFFFF
            wm_syscommand = 0x0112
            sc_monitorpower = 0xF170
            ctypes.windll.user32.SendMessageW(
                hwnd_broadcast, wm_syscommand, sc_monitorpower, 2)
            return "Гашу экран, сэр. Двиньте мышью, чтобы вернуть."
        except Exception as exc:  # noqa: BLE001
            _fail("монитор", f"Не удалось выключить монитор: {exc}")
            return "Не удалось выключить монитор, сэр."

    def battery(self) -> str:
        """Заряд батареи через ``GetSystemPowerStatus``."""
        try:
            class _PowerStatus(ctypes.Structure):
                # Поля — беззнаковые байты: у знакового c_byte значение 255
                # («нет данных») превратилось бы в -1, и заряд показывался бы
                # как «-1 процент».
                _fields_ = [
                    ("ACLineStatus", ctypes.c_ubyte),
                    ("BatteryFlag", ctypes.c_ubyte),
                    ("BatteryLifePercent", ctypes.c_ubyte),
                    ("SystemStatusFlag", ctypes.c_ubyte),
                    ("BatteryLifeTime", ctypes.c_ulong),
                    ("BatteryFullLifeTime", ctypes.c_ulong),
                ]

            status = _PowerStatus()
            if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
                return "Не удалось определить состояние питания, сэр."
            percent = int(status.BatteryLifePercent)
            if percent == 255:
                return "Батарея не обнаружена — похоже, это стационарный компьютер, сэр."
            on_ac = status.ACLineStatus == 1
            tail = "питание от сети" if on_ac else "работаю от батареи"
            from utils import plural_ru

            word = plural_ru(percent, "процент", "процента", "процентов")
            return f"Заряд батареи {percent} {word}, {tail}."
        except Exception as exc:  # noqa: BLE001
            _fail("батарея", f"Ошибка чтения заряда батареи: {exc}")
            return "Не удалось узнать заряд батареи, сэр."
