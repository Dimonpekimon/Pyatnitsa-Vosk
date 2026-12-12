# -*- coding: utf-8 -*-
"""WindowManager для Linux: wmctrl (X11 и Wayland через XWayland).

Управление окнами в Linux — это протокол оконного менеджера, а не системный
вызов. Универсальный мост к нему один — ``wmctrl``: он говорит по EWMH и
работает в GNOME, KDE, XFCE, Sway (через XWayland). Если пакета нет, честно
говорим об этом, а не делаем вид, что переключили окно.
"""

from __future__ import annotations

from .._failures import note_failure as _fail
from ._run import first_available, run

#: Специальная цель wmctrl: текущее активное окно.
ACTIVE = ":ACTIVE:"


class LinuxWindowManager:
    """Контракт ``WindowManager``: EWMH через wmctrl."""

    def handles(self) -> list[tuple[str, str]]:
        """Пары (id окна, заголовок) в порядке wmctrl — сверху активное."""
        if first_available(("wmctrl",)) is None:
            return []
        ok, output = run(["wmctrl", "-l"])
        if not ok:
            return []
        windows: list[tuple[str, str]] = []
        seen: set[str] = set()
        for line in output.splitlines():
            # Формат: «0x03a00007  0 hostname Заголовок окна».
            parts = line.split(None, 3)
            if len(parts) < 4:
                continue
            handle, title = parts[0], parts[3].strip()
            if title and title not in seen:
                seen.add(title)
                windows.append((handle, title))
        return windows

    def foreground_title(self) -> str:
        """Заголовок активного окна. Пустая строка — узнать не удалось."""
        if first_available(("xdotool",)) is None:
            return ""
        ok, output = run(["xdotool", "getactivewindow", "getwindowname"])
        return output.strip() if ok else ""

    def activate(self, handle: str) -> bool:
        """Выводит окно вперёд по его id."""
        if first_available(("wmctrl",)) is None:
            _fail("окна", "wmctrl не установлен")
            return False
        return run(["wmctrl", "-i", "-a", handle])[0]

    def close_active(self) -> bool:
        """Закрывает активное окно — то же, что кнопка «×»."""
        if first_available(("wmctrl",)) is None:
            return False
        return run(["wmctrl", "-c", ACTIVE])[0]

    def minimize_active(self) -> bool:
        """Сворачивает активное окно."""
        if first_available(("xdotool",)):
            return run(["xdotool", "getactivewindow", "windowminimize"])[0]
        if first_available(("wmctrl",)):
            return run(["wmctrl", "-r", ACTIVE, "-b", "add,hidden"])[0]
        return False

    def maximize_active(self) -> bool:
        """Разворачивает активное окно на весь экран."""
        if first_available(("wmctrl",)) is None:
            return False
        return run(["wmctrl", "-r", ACTIVE, "-b", "add,maximized_vert,maximized_horz"])[0]

    def show_desktop(self) -> str:
        """Сворачивает все окна: ``wmctrl -k on`` — «показать рабочий стол»."""
        if first_available(("wmctrl",)) is None:
            return "Для окон нужен wmctrl: установите пакет wmctrl."
        if run(["wmctrl", "-k", "on"])[0]:
            return "Свернул все окна."
        return "Не удалось свернуть окна, сэр."
