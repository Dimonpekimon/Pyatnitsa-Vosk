# -*- coding: utf-8 -*-
"""Notify для Linux — заглушка (этап 2: ``notify-send`` через D-Bus)."""

from __future__ import annotations

from ._stub import LinuxStub


class LinuxNotify(LinuxStub):
    """Контракт ``Notify`` без реализации."""

    feature = "Всплывающие уведомления"

    def notify(self, title: str, message: str) -> bool:
        self._unsupported()
