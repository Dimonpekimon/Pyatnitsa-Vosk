# -*- coding: utf-8 -*-
"""Notify для Windows: всплывающее уведомление через PowerShell + NotifyIcon.

Код перенесён из ``actions/system.py`` без изменения поведения (этап 1).
"""

from __future__ import annotations

import subprocess

from ._failures import note_failure as _fail


def _ps_escape(text: str) -> str:
    """Готовит строку для вставки в PowerShell-скрипт в одинарных кавычках."""
    return (text or "").replace("'", "''").replace("\n", " ")[:200]


class WindowsNotify:
    """Контракт ``Notify``: системный трей Windows."""

    def notify(self, title: str, message: str) -> bool:
        """Показывает уведомление. False — не получилось."""
        script = (
            "Add-Type -AssemblyName System.Windows.Forms;"
            "$n = New-Object System.Windows.Forms.NotifyIcon;"
            "$n.Icon = [System.Drawing.SystemIcons]::Information;"
            "$n.Visible = $true;"
            f"$n.ShowBalloonTip(8000, '{_ps_escape(title)}', "
            f"'{_ps_escape(message)}', [System.Windows.Forms.ToolTipIcon]::Info);"
            "Start-Sleep -Seconds 9; $n.Dispose();"
        )
        try:
            subprocess.Popen(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return True
        except Exception as exc:  # noqa: BLE001
            _fail("уведомление", f"Не удалось показать уведомление: {exc}")
            return False
