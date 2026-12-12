# -*- coding: utf-8 -*-
"""Clipboard для Windows: буфер обмена через ``pyperclip``.

Три метода повторяют три существующих: ``get`` -> ``clipboard_get``,
``set`` -> ``clipboard_set``, ``raw`` -> ``clipboard_raw``. Разница только в
том, что ``get`` отдаёт готовую фразу для голоса, а ``raw`` — исходный текст
(нужен отправке в Telegram).
"""

from __future__ import annotations

from ._actions import get_actions


class WindowsClipboard:
    """Контракт ``Clipboard`` поверх готовых методов ``Actions``."""

    def get(self) -> str:
        """Содержимое буфера фразой для голоса."""
        return get_actions().clipboard_get()

    def set(self, text: str) -> str:
        """Кладёт текст в буфер обмена."""
        return get_actions().clipboard_set(text)

    def raw(self) -> str:
        """Содержимое буфера как есть, без обрезки."""
        return get_actions().clipboard_raw()
