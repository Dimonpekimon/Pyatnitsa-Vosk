# -*- coding: utf-8 -*-
"""WindowManager для Windows: перечисление, активация, закрытие окон.

Код перенесён из ``actions/system.py`` без изменения поведения (этап 1):
``EnumWindows``, ``SetForegroundWindow`` с ``AttachThreadInput``, ``PostMessage``
и ``ShowWindow`` — те же вызовы в том же порядке.
"""

from __future__ import annotations

import ctypes
import time

from ._failures import note_failure as _fail

#: Константы WinAPI, которые нужны окнам.
SW_MINIMIZE = 6
SW_MAXIMIZE = 3
SW_RESTORE = 9
WM_CLOSE = 0x0010


class WindowsWindowManager:
    """Контракт ``WindowManager``: окна Windows."""

    # ---------------- ПЕРЕЧИСЛЕНИЕ ----------------
    def handles(self) -> list[tuple[str, str]]:
        """Пары ``(hwnd, заголовок)`` видимых окон в Z-порядке.

        ``EnumWindows`` идёт от верхнего окна вниз, поэтому первым в списке
        оказывается то, что человек видит перед собой. Дескриптор нужен
        ``activate``: по одному заголовку окно не активировать.
        """
        try:
            user32 = ctypes.windll.user32
        except Exception as exc:  # noqa: BLE001
            _fail("окна", f"Окна недоступны: {exc}")
            return []

        found: list = []
        seen: set = set()
        prototype = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def collect(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = int(user32.GetWindowTextLengthW(hwnd))
            if length <= 0:
                return True
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            title = " ".join((buffer.value or "").split())
            if title and title not in seen:
                seen.add(title)
                found.append((str(int(hwnd)), title))
            return True

        try:
            user32.EnumWindows(prototype(collect), 0)
        except Exception as exc:  # noqa: BLE001
            _fail("окна", f"Ошибка перечисления окон: {exc}")
        return found

    def foreground_title(self) -> str:
        """Заголовок активного окна. Пустая строка, если узнать не удалось."""
        try:
            user32 = ctypes.windll.user32
            hwnd = user32.GetForegroundWindow()
            length = int(user32.GetWindowTextLengthW(hwnd))
            if length <= 0:
                return ""
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            return " ".join((buffer.value or "").split())
        except Exception as exc:  # noqa: BLE001
            _fail("активное окно", f"Не удалось прочитать активное окно: {exc}")
            return ""

    # ---------------- АКТИВАЦИЯ ----------------
    def activate(self, handle: str) -> bool:
        """``ShowWindow`` + ``SetForegroundWindow``, при отказе — ``AttachThreadInput``.

        Windows не даёт менять фокус «чужому» потоку: ``SetForegroundWindow``
        возвращает 0 и мигает кнопка на панели задач. Присоединяемся к потоку
        активного окна, пробуем снова и повторяем через 120 мс — этого хватает
        UWP-приложениям (Калькулятор, Параметры), которые поднимаются не с
        первого раза.
        """
        try:
            hwnd = int(handle)
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
        except Exception as exc:  # noqa: BLE001
            _fail("окна", f"Окна недоступны: {exc}")
            return False

        for attempt in range(2):
            try:
                user32.ShowWindow(hwnd, SW_RESTORE)
                if user32.SetForegroundWindow(hwnd):
                    return True
                foreground = user32.GetForegroundWindow()
                foreground_thread = user32.GetWindowThreadProcessId(foreground, None)
                own_thread = kernel32.GetCurrentThreadId()
                attached = bool(user32.AttachThreadInput(own_thread, foreground_thread, True))
                try:
                    user32.BringWindowToTop(hwnd)
                    user32.SetForegroundWindow(hwnd)
                finally:
                    if attached:
                        user32.AttachThreadInput(own_thread, foreground_thread, False)
                if user32.GetForegroundWindow() == hwnd:
                    return True
            except Exception as exc:  # noqa: BLE001
                _fail("окна", f"Не удалось вывести окно: {exc}")
                return False
            if attempt == 0:
                time.sleep(0.12)
        return False

    # ---------------- ДЕЙСТВИЯ С АКТИВНЫМ ----------------
    @staticmethod
    def _foreground():
        """Дескриптор активного окна. None — недоступен."""
        try:
            return ctypes.windll.user32.GetForegroundWindow()
        except Exception as exc:  # noqa: BLE001
            _fail("окна", f"Окна недоступны: {exc}")
            return None

    def close_active(self) -> bool:
        """Посылает ``WM_CLOSE`` активному окну."""
        hwnd = self._foreground()
        if not hwnd:
            return False
        try:
            ctypes.windll.user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            return True
        except Exception as exc:  # noqa: BLE001
            _fail("окна", f"Ошибка закрытия окна: {exc}")
            return False

    def minimize_active(self) -> bool:
        """Сворачивает активное окно."""
        hwnd = self._foreground()
        if not hwnd:
            return False
        try:
            ctypes.windll.user32.ShowWindow(hwnd, SW_MINIMIZE)
            return True
        except Exception as exc:  # noqa: BLE001
            _fail("окна", f"Ошибка сворачивания: {exc}")
            return False

    def maximize_active(self) -> bool:
        """Разворачивает активное окно на весь экран."""
        hwnd = self._foreground()
        if not hwnd:
            return False
        try:
            ctypes.windll.user32.ShowWindow(hwnd, SW_MAXIMIZE)
            return True
        except Exception as exc:  # noqa: BLE001
            _fail("окна", f"Ошибка разворачивания: {exc}")
            return False

    def show_desktop(self) -> str:
        """Сворачивает все окна — то же, что Win+D, но без нажатия клавиш."""
        try:
            user32 = ctypes.windll.user32
        except Exception as exc:  # noqa: BLE001
            _fail("рабочий стол", f"Окна недоступны: {exc}")
            return "Не удалось свернуть окна, сэр."

        hidden = []

        def collect(hwnd, _):
            if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0:
                user32.ShowWindow(hwnd, SW_MINIMIZE)
                hidden.append(hwnd)
            return True

        prototype = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        try:
            user32.EnumWindows(prototype(collect), 0)
        except Exception as exc:  # noqa: BLE001
            _fail("рабочий стол", f"Не удалось свернуть окна: {exc}")
            return "Не удалось свернуть окна, сэр."
        return "Свернул все окна." if hidden else "Открытых окон нет, сэр."
