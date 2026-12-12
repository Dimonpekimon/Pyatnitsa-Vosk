# -*- coding: utf-8 -*-
"""Apps для Windows: открытие файлов и ссылок, запуск программ.

``open_path`` и ``open_uri`` перенесены из ``actions/apps.py`` и
``actions/system.py`` без изменения поведения (этап 1): это и есть тот самый
``os.startfile``, который нельзя держать в общей логике. Остальные методы
пока делегируют в ``Actions`` — поиск ярлыков и путей установки переедет
сюда на этапе 2 вместе с Linux-реализацией.
"""

from __future__ import annotations

import os
from pathlib import Path

from ._actions import get_actions
from ._failures import note_failure as _fail


class WindowsApps:
    """Контракт ``Apps``: системный запуск и открытие."""

    def launch(self, target: str, args: list[str] | None = None) -> bool:
        """Запускает команду без окна консоли (``Actions._launch``)."""
        return get_actions()._launch(target, list(args) if args else None)

    def open_path(self, path: Path, label: str = "") -> str:
        """Открывает файл или ярлык программой, назначенной в системе.

        ``label`` — как назвать файл в ответе: для «Telegram.exe» ответ
        «Открыл Telegram.exe» звучал бы хуже, чем «Открыл Telegram».
        """
        try:
            os.startfile(str(path))  # noqa: S606 — Windows-only API
            return f"Открыл {label or Path(path).name}."
        except Exception as exc:  # noqa: BLE001
            _fail("запуск программы", f"Не удалось открыть {path}: {exc}")
            return f"Не удалось открыть {Path(path).name}."

    def open_uri(self, uri: str) -> bool:
        """Открывает URI системным обработчиком: ``ms-settings:``, ``tg://``.

        Отдельный метод, а не ``open_path``: URI — не путь, и ``Path`` из
        него делать нельзя (двоеточие в первом сегменте ломает разбор).
        """
        try:
            os.startfile(uri)  # noqa: S606 — Windows-only API
            return True
        except OSError as exc:
            _fail("открытие ссылки", f"Не удалось открыть {uri}: {exc}")
            return False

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
