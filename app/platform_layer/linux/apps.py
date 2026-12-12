# -*- coding: utf-8 -*-
"""Apps для Linux — заглушка (этап 2: xdg-open, .desktop, аналоги «Пуска»)."""

from __future__ import annotations

from pathlib import Path

from ._stub import LinuxStub


class LinuxApps(LinuxStub):
    """Контракт ``Apps`` без реализации."""

    feature = "Открытие файлов, ссылок и приложений"

    def launch(self, target: str, args: list[str] | None = None) -> bool:
        self._unsupported()

    def open_path(self, path: Path, label: str = "") -> str:
        self._unsupported()

    def open_uri(self, uri: str) -> bool:
        self._unsupported()

    def open_url(self, url: str) -> str:
        self._unsupported()

    def open_app(self, name: str) -> str:
        self._unsupported()

    def open_terminal(self) -> str:
        self._unsupported()

    def open_settings(self, raw: str = "") -> str:
        self._unsupported()

    def open_common_folder(self, raw: str) -> str:
        self._unsupported()

    def find_shortcut(self, name: str) -> Path | None:
        self._unsupported()
