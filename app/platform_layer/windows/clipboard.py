# -*- coding: utf-8 -*-
"""Clipboard для Windows: буфер обмена через ``pyperclip``.

Код перенесён из ``actions/media.py`` без изменения поведения (этап 1).
``get`` отдаёт готовую фразу для голоса, ``raw`` — исходный текст (нужен
отправке в Telegram).
"""

from __future__ import annotations

from .._failures import note_failure as _fail


def _paste() -> str:
    """Содержимое буфера обмена как есть. Пустая строка — недоступен."""
    import pyperclip

    return (pyperclip.paste() or "").strip()


class WindowsClipboard:
    """Контракт ``Clipboard``: pyperclip поверх системного буфера."""

    def get(self) -> str:
        """Содержимое буфера фразой для голоса."""
        from config import FEATURES

        if not FEATURES["pyperclip"]:
            return "Установите pyperclip: pip install pyperclip"
        try:
            content = _paste()
        except Exception as exc:  # noqa: BLE001
            _fail("буфер обмена", f"Ошибка чтения буфера: {exc}")
            return "Не удалось прочитать буфер обмена."
        if not content:
            return "Буфер обмена пуст."
        return f"В буфере обмена: {content[:300]}"

    def set(self, text: str) -> str:
        """Кладёт текст в буфер обмена."""
        from config import FEATURES

        if not FEATURES["pyperclip"]:
            return "Установите pyperclip: pip install pyperclip"
        try:
            import pyperclip

            pyperclip.copy(text)
        except Exception as exc:  # noqa: BLE001
            _fail("буфер обмена", f"Ошибка записи буфера: {exc}")
            return "Не удалось записать в буфер обмена."
        return "Скопировал в буфер обмена."

    def raw(self) -> str:
        """Содержимое буфера как есть, без обрезки."""
        from config import FEATURES

        if not FEATURES["pyperclip"]:
            return ""
        try:
            return _paste()
        except Exception as exc:  # noqa: BLE001
            _fail("буфер обмена", f"Ошибка чтения буфера: {exc}")
            return ""
