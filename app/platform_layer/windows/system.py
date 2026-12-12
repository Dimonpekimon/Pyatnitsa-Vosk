# -*- coding: utf-8 -*-
"""System для Windows: железо, процессы, корзина, заголовок консоли.

Код перенесён из ``actions/system.py`` и ``pyatnitsa_core.py`` без изменения
поведения (этап 1): те же системные вызовы, те же ответы.
"""

from __future__ import annotations

import ctypes
import subprocess
import time

from ._failures import note_failure as _fail


class WindowsSystem:
    """Контракт ``System``: системные вызовы Windows."""

    # ---------------- ЖЕЛЕЗО ----------------
    def processor(self) -> str:
        """Имя процессора из реестра: там оно как в «Свойствах системы»."""
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
            ) as key:
                return str(winreg.QueryValueEx(key, "ProcessorNameString")[0])
        except (OSError, ImportError) as exc:
            _fail("процессор", f"Имя процессора не прочиталось: {exc}")
            return ""

    def memory_usage(self) -> tuple[int, float, float]:
        """(загрузка_%, занято_ГБ, всего_ГБ) через ``GlobalMemoryStatusEx``."""
        try:
            class _MemoryStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = _MemoryStatus()
            status.dwLength = ctypes.sizeof(_MemoryStatus)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return (0, 0.0, 0.0)
            total = status.ullTotalPhys / (1024 ** 3)
            used = (status.ullTotalPhys - status.ullAvailPhys) / (1024 ** 3)
            return (int(status.dwMemoryLoad), used, total)
        except Exception as exc:  # noqa: BLE001
            _fail("память", f"Ошибка чтения памяти: {exc}")
            return (0, 0.0, 0.0)

    def cpu_load(self, sample: float = 0.15) -> int:
        """Загрузка процессора по разнице ``GetSystemTimes`` за короткое окно.

        В ядре Windows время простоя входит в «ядро», поэтому занятость —
        это всё время минус простой. Мгновенного значения в системе нет,
        а опрос через WMI стоил бы сотни миллисекунд.
        """
        try:
            kernel32 = ctypes.windll.kernel32
            idle = ctypes.c_ulonglong()
            kernel = ctypes.c_ulonglong()
            user = ctypes.c_ulonglong()

            def snapshot() -> tuple:
                ok = kernel32.GetSystemTimes(ctypes.byref(idle),
                                             ctypes.byref(kernel),
                                             ctypes.byref(user))
                if not ok:
                    raise OSError("GetSystemTimes")
                return idle.value, kernel.value + user.value

            idle_before, total_before = snapshot()
            time.sleep(max(0.05, min(float(sample), 1.0)))
            idle_after, total_after = snapshot()
            total = total_after - total_before
            if total <= 0:
                return -1
            busy = total - (idle_after - idle_before)
            return max(0, min(100, round(100 * busy / total)))
        except Exception as exc:  # noqa: BLE001
            _fail("процессор", f"Загрузка процессора не прочиталась: {exc}")
            return -1

    def uptime_seconds(self) -> int:
        """Секунды с момента загрузки через ``GetTickCount64``."""
        try:
            func = ctypes.windll.kernel32.GetTickCount64
            # По умолчанию ctypes вернул бы c_int и обнулился бы через 24,9 суток.
            func.restype = ctypes.c_ulonglong
            return int(func() // 1000)
        except Exception as exc:  # noqa: BLE001
            _fail("время работы", f"Ошибка чтения времени работы: {exc}")
            return 0

    # ---------------- ПРОЦЕССЫ ----------------
    @staticmethod
    def _oem_encoding() -> str:
        """Кодировка консоли: tasklist пишет в OEM, а не в UTF-8."""
        try:
            code_page = int(ctypes.windll.kernel32.GetOEMCP())
        except Exception as exc:  # noqa: BLE001
            # Молча подставлять cp866 нельзя: на машине с другой кодовой
            # страницей это даёт мусор вместо имён процессов.
            _fail("кодировка консоли",
                  f"Не удалось определить кодировку консоли: {exc}")
            return "cp866"
        return {65001: "utf-8", 437: "cp437", 850: "cp850",
                852: "cp852", 855: "cp855", 866: "cp866"}.get(code_page, "cp866")

    def running_processes(self) -> list[tuple[str, int, int]]:
        """Все процессы через ``tasklist``: [(имя, экземпляров, память_КБ)]."""
        try:
            result = subprocess.run(
                ["tasklist", "/FO", "CSV", "/NH"],
                capture_output=True, timeout=20,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception as exc:  # noqa: BLE001
            _fail("процессы", f"tasklist не ответил: {exc}")
            return []
        raw = result.stdout or b""
        text = raw if isinstance(raw, str) else raw.decode(self._oem_encoding(), "replace")
        # Разбор — чистая функция приложения: она же проверяется тестами,
        # поэтому живёт в actions/system.py, а не здесь.
        from actions import Actions

        return Actions.parse_tasklist(text)

    # ---------------- КОРЗИНА ----------------
    def empty_trash(self) -> str:
        """Очистка корзины штатной командой Windows.

        Прежний вариант (``rd /s /q C:\\$Recycle.Bin``) удалял саму служебную
        папку, требовал прав администратора и мог повредить систему.
        """
        try:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                 "Clear-RecycleBin -Force -Confirm:$false -ErrorAction SilentlyContinue"],
                capture_output=True, text=True, timeout=60,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if result.returncode == 0:
                return "Корзина очищена."
            return "Корзина уже пуста или очистка недоступна."
        except Exception as exc:  # noqa: BLE001
            _fail("корзина", f"Ошибка очистки корзины: {exc}")
            return "Не удалось очистить корзину."

    # ---------------- КОНСОЛЬ ----------------
    def set_console_title(self, title: str) -> None:
        """Заголовок окна консоли: ``SetConsoleTitleW``, запасной путь — win32api."""
        try:
            ctypes.windll.kernel32.SetConsoleTitleW(title)
            return
        except Exception:  # noqa: BLE001
            pass
        try:  # запасной путь, если ctypes недоступен
            import win32api

            win32api.SetConsoleTitle(title)
        except Exception:  # noqa: BLE001
            pass
