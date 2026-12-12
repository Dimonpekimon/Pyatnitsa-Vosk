# -*- coding: utf-8 -*-
"""Apps для Windows: делегирование в ``actions.AppsMixin``.

Ни строчки логики здесь нет намеренно: этап 0 переносит WinAPI в адаптеры,
ничего не меняя в поведении. Всё, что делает эти методы рабочими
(``os.startfile``, обход меню «Пуск», поиск пути установки), остаётся в
``actions/apps.py`` до этапа 2 — там оно переедет сюда целиком.
"""

from __future__ import annotations

from pathlib import Path

from ._actions import get_actions


class WindowsApps:
    """Контракт ``Apps`` поверх готовых методов ``Actions``."""

    def launch(self, target: str, args: list[str] | None = None) -> bool:
        """Запускает команду без окна консоли (``Actions._launch``)."""
        return get_actions()._launch(target, list(args) if args else None)

    def open_path(self, path: Path, label: str = "") -> str:
        """Открывает файл или ярлык через ``os.startfile`` внутри Actions."""
        return get_actions().open_path(Path(path), label)

    def open_url(self, url: str) -> str:
        """Открывает ссылку в браузере по умолчанию."""
        return get_actions().open_browser(url)

    def open_app(self, name: str) -> str:
        """Ищет и запускает программу по имени."""
        return get_actions().open_app(name)

    def open_terminal(self) -> str:
        """Открывает ``cmd.exe``."""
        return get_actions().open_terminal()

    def open_settings(self, raw: str = "") -> str:
        """Открывает «Параметры» Windows (URI ``ms-settings:``)."""
        return get_actions().open_settings(raw)

    def open_common_folder(self, raw: str) -> str:
        """Открывает «Загрузки», «Документы» и прочие стандартные папки."""
        return get_actions().open_common_folder(raw)

    def find_shortcut(self, name: str) -> Path | None:
        """Ищет ярлык в меню «Пуск»."""
        return get_actions().find_shortcut(name)
