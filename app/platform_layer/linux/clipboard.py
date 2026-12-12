# -*- coding: utf-8 -*-
"""Clipboard для Linux — заглушка (этап 3: wl-clipboard / xclip)."""

from __future__ import annotations

from ._stub import LinuxStub


class LinuxClipboard(LinuxStub):
    """Контракт ``Clipboard`` без реализации."""

    feature = "Буфер обмена"

    def get(self) -> str:
        self._unsupported()

    def set(self, text: str) -> str:
        self._unsupported()

    def raw(self) -> str:
        self._unsupported()
