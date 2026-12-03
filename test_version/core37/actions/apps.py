# -*- coding: utf-8 -*-
"""Запуск программ, пути установки и ярлыки «Пуска».

Часть класса ``Actions`` (см. ``actions/__init__.py``): методы живут здесь,
а сам класс остаётся фасадом с теми же именами.
"""

from __future__ import annotations

import os
import subprocess
import webbrowser
from pathlib import Path

import config
from utils import normalize_text

from .failures import note as _fail


class AppsMixin:
    # ---------------- ЗАПУСК ПРИЛОЖЕНИЙ ----------------
    @staticmethod
    def _launch(target: str, args: list | None = None) -> bool:
        try:
            subprocess.Popen([target] + (args or []),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return True
        except (FileNotFoundError, OSError):
            return False

    def open_browser(self, url: str = "https://google.com") -> str:
        try:
            webbrowser.open(url)
            return "Открываю браузер."
        except Exception as exc:  # noqa: BLE001
            _fail("браузер", f"Ошибка открытия браузера: {exc}")
            return "Не удалось открыть браузер."

    def open_path(self, path: Path, label: str = "") -> str:
        """Открывает файл или ярлык. label — как назвать его в ответе.

        Без label берётся имя файла; для «Telegram.exe» это звучало бы как
        «Открыл Telegram.exe», поэтому программы передают своё название.
        """
        try:
            os.startfile(str(path))  # noqa: S606 — Windows-only API
            return f"Открыл {label or path.name}."
        except Exception as exc:  # noqa: BLE001
            _fail("запуск программы", f"Не удалось открыть {path}: {exc}")
            return f"Не удалось открыть {path.name}."

    #: Русские названия популярных программ -> как они подписаны в «Пуске».
    #: Без этого словаря «открой телеграм» не находил ничего: ярлык в «Пуске»
    #: подписан латиницей (Telegram Desktop), а распознавание речи приносит
    #: кириллицу, и сравнение строк не сходилось.
    APP_SYNONYMS = {
        "телеграм": ("telegram",),
        "телеграмм": ("telegram",),
        "телега": ("telegram",),
        "тг": ("telegram",),
        "дискорд": ("discord",),
        "дискордик": ("discord",),
        "ватсап": ("whatsapp",),
        "вотсап": ("whatsapp",),
        "вайбер": ("viber",),
        "файрфокс": ("firefox",),
        "фаерфокс": ("firefox",),
        "хром": ("chrome",),
        "опера": ("opera",),
        "эдж": ("edge",),
        "спотифай": ("spotify",),
        "зум": ("zoom",),
        "скайп": ("skype",),
        "влц": ("vlc",),
        "обс": ("obs",),
        "кубиторрент": ("qbittorrent",),
        "стим": ("steam",),
        "роблокс": ("roblox",),
        "эпик": ("epic games",),
        "ворлд оф танкс": ("world of tanks",),
    }

    #: Кэш ярлыков «Пуска»: обход двух папок занимает ~50 мс, а нужен он
    #: только когда команда не нашлась быстрее — поэтому считается один раз.
    _shortcut_cache = None

    @classmethod
    def _shortcuts(cls) -> list:
        """Все ярлыки из меню «Пуск»: (нормализованное имя, путь к .lnk)."""
        if cls._shortcut_cache is None:
            found = []
            for root in (os.environ.get("APPDATA"), os.environ.get("PROGRAMDATA")):
                if not root:
                    continue
                base = Path(root) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
                try:
                    found.extend(base.rglob("*.lnk"))
                except OSError:
                    continue
            cls._shortcut_cache = [(normalize_text(item.stem), item) for item in found]
        return cls._shortcut_cache

    @classmethod
    def find_shortcut(cls, name: str) -> Path | None:
        """Ищет ярлык программы в меню «Пуск» по русскому или английскому имени.

        Это последний и самый универсальный способ запуска: если программа
        установлена нормально, у неё есть ярлык в «Пуске», даже когда путь к
        exe нестандартный (Telegram, Discord, Viber, игры из Steam).
        """
        key = normalize_text(name)
        if not key:
            return None
        wanted = [key]
        for word, latin_names in cls.APP_SYNONYMS.items():
            if key == word or word in key or key.startswith(word):
                wanted.extend(latin_names)
        best = None
        for title, path in cls._shortcuts():
            for want in wanted:
                if not want:
                    continue
                if title == want:
                    return path
                if want in title:
                    # Из нескольких подходящих ярлыков берём самый короткий:
                    # «Telegram» точнее, чем «Telegram Desktop — ярлык».
                    if best is None or len(title) < len(best[0]):
                        best = (title, path)
        return best[1] if best else None

    #: Куда обычно ставится программа — один список на программу.
    #: Раньше список путей дублировался под каждое написание («steam» и
    #: «стим», «vscode» и «вскод»), и копии разошлись: у «телеграмм» не было
    #: пути из Program Files, у «пайчарм» — из JetBrains. Теперь источник
    #: один, а написания сводятся к нему через ``_APP_ALIASES``.
    _APP_PATHS = {
        "steam": (
            r"C:\Program Files (x86)\Steam\Steam.exe",
            r"C:\Program Files\Steam\Steam.exe",
        ),
        "vscode": (
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe"),
            r"C:\Program Files\Microsoft VS Code\Code.exe",
        ),
        "pycharm": (
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\PyCharm Community\bin\pycharm64.exe"),
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\PyCharm Professional\bin\pycharm64.exe"),
            r"C:\Program Files\JetBrains\PyCharm Community Edition\bin\pycharm64.exe",
        ),
        "telegram": (
            os.path.expandvars(r"%APPDATA%\Telegram Desktop\Telegram.exe"),
            os.path.expandvars(r"%LOCALAPPDATA%\Telegram Desktop\Telegram.exe"),
            r"C:\Program Files\Telegram Desktop\Telegram.exe",
        ),
    }

    #: Написание (в том числе кириллицей) -> ключ в ``_APP_PATHS``.
    _APP_ALIASES = {
        "steam": "steam",
        "стим": "steam",
        "vscode": "vscode",
        "вскод": "vscode",
        "pycharm": "pycharm",
        "пайчарм": "pycharm",
        "телеграм": "telegram",
        "телеграмм": "telegram",
    }

    def open_app(self, name: str) -> str:
        key = normalize_text(name)
        target = config.APPS.get(key)
        if target and self._launch(target):
            return f"Запускаю {key}."

        canonical = self._APP_ALIASES.get(key)
        for path in self._APP_PATHS.get(canonical, ()) if canonical else ():
            if os.path.exists(path):
                return self.open_path(Path(path))

        # Ярлык из «Пуска» — до попытки запустить имя как команду PATH.
        shortcut = self.find_shortcut(key)
        if shortcut is not None:
            return self.open_path(shortcut)

        aliases = {"стим": "steam", "вскод": "code", "пайчарм": "pycharm", "хром": "chrome"}
        command = aliases.get(key, key)
        if self._launch(command):
            return f"Запускаю {key}."
        if key == "steam":
            webbrowser.open("steam://open/main")
            return "Открываю Steam."
        return f"Не нашёл приложение «{name}», сэр."

    def open_telegram(self) -> str:
        """Запускает Telegram Desktop.

        Отдельный метод, а не просто ``open_app``: у Telegram три разных места
        установки (обычный установщик, Portable и Microsoft Store), и ещё
        остаётся протокол ``tg://``. Раньше команды не было вовсе — фраза
        уходила нейросети, а та открыть программу не может.
        """
        for path in (
            Path(os.environ.get("APPDATA", "")) / "Telegram Desktop" / "Telegram.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Telegram Desktop" / "Telegram.exe",
            Path(os.environ.get("PROGRAMFILES", "C:/Program Files"))
            / "Telegram Desktop" / "Telegram.exe",
        ):
            if path.exists():
                return self.open_path(path, "Telegram")

        shortcut = self.find_shortcut("телеграм")
        if shortcut is not None:
            return self.open_path(shortcut, "Telegram")

        # Версия из Microsoft Store не имеет .exe по известному пути, зато
        # регистрирует протокол tg:// — этого достаточно, чтобы её запустить.
        try:
            os.startfile("tg://")  # noqa: S606 — Windows-only API
            return "Открываю Telegram."
        except OSError:
            pass

        webbrowser.open("https://web.telegram.org")
        return "Не нашёл Telegram на компьютере — открыл веб-версию, сэр."

    def open_discord(self) -> str:
        """Запускает Discord (у него тоже несколько мест установки)."""
        base = Path(os.environ.get("LOCALAPPDATA", "")) / "Discord"
        # Обычный установщик Discord обновляет клиент через Update.exe —
        # запуск через него гарантирует, что откроется свежая версия.
        updater = base / "Update.exe"
        if updater.exists():
            try:
                subprocess.Popen([str(updater), "--processStart", "Discord.exe"],
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                return "Запускаю Discord."
            except OSError:
                pass
        direct = base / "Discord.exe"
        if direct.exists():
            return self.open_path(direct, "Discord")
        # Старые сборки держат exe внутри папки app-<версия>: берём свежую.
        try:
            builds = sorted(base.glob("app-*/Discord.exe"),
                            key=lambda item: item.stat().st_mtime, reverse=True)
        except OSError:
            builds = []
        for build in builds:
            return self.open_path(build)
        return self.open_app("дискорд")

    def open_terminal(self) -> str:
        if self._launch("cmd.exe"):
            return "Открываю командную строку."
        return "Не удалось открыть терминал."

    def open_powershell(self) -> str:
        if self._launch("powershell.exe"):
            return "Открываю PowerShell."
        return "Не удалось открыть PowerShell."

    @staticmethod
    def _roblox_candidates(exe: str) -> list:
        """Пути к исполняемому файлу Roblox во всех установленных версиях.

        Roblox держит рядом несколько папок ``version-<hex>`` и при каждом
        обновлении добавляет новую, оставляя старые. Поэтому имя папки нельзя
        вписывать в код: перебираем шаблоном и сортируем **по времени
        изменения**, а не по имени — hex-суффикс ничего не значит, и «самая
        большая» строка вовсе не самая свежая версия.
        """
        base = Path(os.environ.get("LOCALAPPDATA", "")) / "Roblox" / "Versions"
        try:
            dirs = [item for item in base.glob("version-*") if item.is_dir()]
        except OSError:
            return []
        try:
            dirs.sort(key=lambda item: item.stat().st_mtime, reverse=True)
        except OSError:
            pass
        return [item / exe for item in dirs]

    def open_roblox(self, studio: bool = False) -> str:
        """Запускает Roblox Player или Roblox Studio."""
        exe = "RobloxStudioBeta.exe" if studio else "RobloxPlayerBeta.exe"
        label = "Roblox Studio" if studio else "Roblox"

        for path in self._roblox_candidates(exe):
            if os.path.exists(path):
                return self.open_path(path)

        # Roblox мог быть установлен только через протокол (Microsoft Store).
        try:
            webbrowser.open("roblox-studio:" if studio else "roblox-player:")
            return f"Открываю {label}."
        except Exception as exc:  # noqa: BLE001
            _fail("Roblox", f"Ошибка запуска {label}: {exc}")
            return f"Не нашёл {label}, сэр. Проверьте, установлен ли он."
