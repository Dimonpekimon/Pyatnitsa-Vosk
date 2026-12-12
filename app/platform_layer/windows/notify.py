# -*- coding: utf-8 -*-
"""Notify для Windows: всплывающее уведомление через PowerShell + NotifyIcon."""

from __future__ import annotations

from ._actions import get_actions


class WindowsNotify:
    """Контракт ``Notify`` поверх ``Actions.notify``."""

    def notify(self, title: str, message: str) -> bool:
        """Показывает уведомление. False — не получилось."""
        return get_actions().notify(title, message)
