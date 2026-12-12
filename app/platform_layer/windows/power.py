# -*- coding: utf-8 -*-
"""Power для Windows: блокировка, выключение, сон, экран, батарея.

Делегирует в ``actions.SystemMixin``: ``LockWorkStation``, ``shutdown.exe``,
``SetSuspendState``, ``GetSystemPowerStatus`` остаются там до этапа 5.
"""

from __future__ import annotations

from ..base import POWER_DELAY_SEC, SLEEP_DELAY_SEC
from ._actions import get_actions


class WindowsPower:
    """Контракт ``Power`` поверх готовых методов ``Actions``."""

    def lock_screen(self) -> str:
        """Блокирует рабочую станцию."""
        return get_actions().lock_screen()

    def shutdown(self, delay: int = POWER_DELAY_SEC) -> str:
        """Выключает компьютер с задержкой."""
        return get_actions().shutdown(delay)

    def reboot(self, delay: int = POWER_DELAY_SEC, reason: str = "") -> str:
        """Перезагружает компьютер с задержкой."""
        return get_actions().reboot(delay, reason)

    def cancel_shutdown(self) -> str:
        """Отменяет запланированные выключение или перезагрузку."""
        return get_actions().cancel_shutdown()

    def sleep_mode(self, delay: float = SLEEP_DELAY_SEC) -> str:
        """Переводит компьютер в спящий режим."""
        return get_actions().sleep_mode(delay)

    def monitor_off(self) -> str:
        """Гасит экран через ``WM_SYSCOMMAND``/``SC_MONITORPOWER``."""
        return get_actions().monitor_off()

    def battery(self) -> str:
        """Заряд батареи через ``GetSystemPowerStatus``."""
        return get_actions().battery()
