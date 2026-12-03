# -*- coding: utf-8 -*-
"""Запуск программ и браузера.

Часть класса ``Pyatnitsa``: методы-обработчики живут здесь, а сам класс
в ``pyatnitsa_core`` остаётся их наследником. Имена и сигнатуры не менялись.
"""

from __future__ import annotations

import re

from utils import normalize_text


class AppHandlers:
    def _h_browser(self, raw, _alias) -> str:
        text = normalize_text(raw or "")
        for key, app in self._BROWSER_APPS:
            if key in text:
                return self.actions.open_app(app)
        return self.actions.open_browser("https://google.com")

    def _h_youtube(self, _raw, _alias) -> str:
        return self.actions.open_browser("https://youtube.com")

    def _h_steam(self, _raw, _alias) -> str:
        return self.actions.open_app("steam")

    def _h_roblox(self, _raw, _alias) -> str:
        return self.actions.open_roblox()

    def _h_roblox_studio(self, _raw, _alias) -> str:
        return self.actions.open_roblox(studio=True)

    def _h_vscode(self, _raw, _alias) -> str:
        return self.actions.open_app("vscode")

    def _h_pycharm(self, _raw, _alias) -> str:
        return self.actions.open_app("pycharm")

    def _h_terminal(self, _raw, _alias) -> str:
        return self.actions.open_terminal()

    def _h_powershell(self, _raw, _alias) -> str:
        return self.actions.open_powershell()

    def _h_notepad(self, _raw, _alias) -> str:
        return self.actions.open_app("notepad")

    def _h_calculator_app(self, _raw, _alias) -> str:
        return self.actions.open_app("калькулятор")

    def _h_explorer(self, _raw, _alias) -> str:
        return self.actions.open_app("проводник")

    def _h_taskmgr(self, _raw, _alias) -> str:
        return self.actions.open_app("диспетчер задач")

    def _h_open_url(self, raw, _alias) -> str:
        match = re.search(r"(https?://\S+|[\w-]+\.(?:ru|com|org|net|io)\S*)", raw, re.IGNORECASE)
        if not match:
            return "Какой сайт открыть, сэр?"
        url = match.group(1)
        if not url.startswith("http"):
            url = "https://" + url
        return self.actions.open_browser(url)
