# -*- coding: utf-8 -*-
"""Apps для Windows: открытие файлов и ссылок, запуск программ.

``open_path``, ``open_uri``, ``open_settings`` и ``open_common_folder``
перенесены из ``actions/apps.py`` и ``actions/system.py`` без изменения
поведения (этап 1): это и есть тот самый ``os.startfile``, который нельзя
держать в общей логике. Остальные методы пока делегируют в ``Actions`` — поиск
ярлыков и путей установки переедет сюда на этапе 2 вместе с Linux-реализацией.
"""

from __future__ import annotations

import os
from pathlib import Path

from ._actions import get_actions
from ._failures import note_failure as _fail

#: Страницы «Параметров» Windows: (ключевые слова, URI, название для голоса).
#: Таблица именно здесь, а не в общей логике: URI ``ms-settings:`` существует
#: только в Windows, у Linux свои приложения настроек.
SETTINGS_PAGES = (
    (("панель управления", "control panel"), "control", "панель управления"),
    (("bluetooth", "блютуз", "блютус", "блютуф"), "ms-settings:bluetooth", "настройки Bluetooth"),
    (("звук", "динамик", "аудио", "наушник"), "ms-settings:sound", "настройки звука"),
    (("дисплей", "экран", "монитор"), "ms-settings:display", "настройки экрана"),
    (("wifi", "вайфай", "wi-fi", "сеть", "интернет"), "ms-settings:network", "настройки сети"),
    (("обновлен", "update"), "ms-settings:windowsupdate", "центр обновления Windows"),
    (("принтер", "печать"), "ms-settings:printers", "настройки принтеров"),
    (("приложени", "программ"), "ms-settings:appsfeatures", "настройки приложений"),
    (("аккумулятор", "батаре", "питани"), "ms-settings:batterysaver", "настройки питания"),
    (("конфиденциальн", "приватн"), "ms-settings:privacy", "настройки конфиденциальности"),
    (("учетн", "аккаунт"), "ms-settings:yourinfo", "настройки учётной записи"),
    (("дата", "время", "язык", "раскладк"), "ms-settings:dateandtime", "дата и время"),
    (("мыш", "клавиатур", "тачпад"), "ms-settings:mousetouchpad", "настройки мыши"),
    (("персонализац", "обои", "тему"), "ms-settings:personalization", "персонализация"),
)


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
        """Открывает «Параметры» Windows — сразу нужный раздел, если он назван.

        URI ``ms-settings:`` — штатный способ Windows: отдельные библиотеки и
        COM не нужны, поэтому таблица страниц переехала сюда целиком.
        """
        from utils import normalize_text

        text = normalize_text(raw)
        uri, label = "ms-settings:", "параметры Windows"
        for keys, page, name in SETTINGS_PAGES:
            if any(key in text for key in keys):
                uri, label = page, name
                break
        if not self.open_uri(uri):
            return "Не удалось открыть настройки, сэр."
        return f"Открываю {label}."

    def open_common_folder(self, raw: str) -> str:
        """Открывает «Загрузки», «Документы» и прочие стандартные папки."""
        from utils import normalize_text

        text = normalize_text(raw)
        home = Path.home()
        folders = (
            (("загрузк", "download"), home / "Downloads", "Загрузки"),
            (("рабочий стол", "desktop"), home / "Desktop", "Рабочий стол"),
            (("картинк", "изображени", "picture"), home / "Pictures", "Изображения"),
            (("музык", "music"), home / "Music", "Музыка"),
            (("видео", "video"), home / "Videos", "Видеозаписи"),
            (("документ", "document"), home / "Documents", "Документы"),
        )
        for keys, path, label in folders:
            if any(key in text for key in keys):
                if not path.exists():
                    return f"Папка «{label}» не найдена, сэр."
                if not self.open_uri(str(path)):
                    return f"Не удалось открыть папку «{label}», сэр."
                return f"Открываю папку «{label}»."
        return "Какую папку открыть, сэр? Например, «открой загрузки»."

    def find_shortcut(self, name: str) -> Path | None:
        """Ищет ярлык в меню «Пуск»."""
        return get_actions().find_shortcut(name)

    def desktop_dir(self) -> Path:
        """Рабочий стол пользователя. Учитывает переезд папки в OneDrive."""
        candidates = [
            Path.home() / "Desktop",
            Path.home() / "OneDrive" / "Desktop",
            Path.home() / "Рабочий стол",
        ]
        for path in candidates:
            if path.is_dir():
                return path
        return candidates[0]

    def create_shortcut(self, link: Path, target: Path, arguments: str = "",
                        working_dir: Path | None = None, description: str = "") -> bool:
        """Создаёт .lnk через ``WScript.Shell`` (pywin32)."""
        try:
            import win32com.client
        except ImportError as exc:
            _fail("ярлык", f"Нужен pywin32: {exc}")
            return False
        try:
            shell = win32com.client.Dispatch("WScript.Shell")
            shortcut = shell.CreateShortcut(str(link))
            shortcut.TargetPath = str(target)
            shortcut.Arguments = arguments
            shortcut.WorkingDirectory = str(working_dir or Path(target).parent)
            shortcut.Description = description
            shortcut.WindowStyle = 7          # свёрнуто (у pythonw окна нет вовсе)
            shortcut.Save()
            return True
        except Exception as exc:  # noqa: BLE001
            _fail("ярлык", f"Не удалось создать {link}: {exc}")
            return False
