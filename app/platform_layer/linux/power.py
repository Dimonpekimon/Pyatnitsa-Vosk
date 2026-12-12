# -*- coding: utf-8 -*-
"""Power для Linux — заглушка (этап 5: loginctl, systemctl, upower)."""

from __future__ import annotations

from ..base import POWER_DELAY_SEC, SLEEP_DELAY_SEC
from ._stub import LinuxStub


class LinuxPower(LinuxStub):
    """Контракт ``Power`` без реализации."""

    feature = "Блокировка, выключение, сон и заряд батареи"

    def lock_screen(self) -> str:
        self._unsupported()

    def shutdown(self, delay: int = POWER_DELAY_SEC) -> str:
        self._unsupported()

    def reboot(self, delay: int = POWER_DELAY_SEC, reason: str = "") -> str:
        self._unsupported()

    def cancel_shutdown(self) -> str:
        self._unsupported()

    def sleep_mode(self, delay: float = SLEEP_DELAY_SEC) -> str:
        self._unsupported()

    def monitor_off(self) -> str:
        self._unsupported()

    def battery(self) -> str:
        self._unsupported()
