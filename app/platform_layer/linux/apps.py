# -*- coding: utf-8 -*-
"""Apps для Linux: xdg-open, .desktop-файлы, терминал.

Всё, что делает Windows-адаптер через ``os.startfile`` и меню «Пуск», здесь
делает ``xdg-open`` и поиск по ``.desktop``. Это работает в любом
дистрибутиве: xdg-utils есть и в Arch, и в Debian, и в Fedora.
"""

from __future__ import annotations

import os
import webbrowser
from pathlib import Path

from .._failures import note_failure as _fail
from ._run import first_available, run, spawn

#: Где лежат .desktop-файлы программ.
DESKTOP_DIRS = (
    Path("/usr/share/applications"),
    Path("/usr/local/share/applications"),
    Path.home() / ".local" / "share" / "applications",
    Path("/var/lib/flatpak/exports/share/applications"),
    Path("/var/lib/snapd/desktop/applications"),
)

#: Терминалы в порядке предпочтения: первый установленный и откроется.
TERMINALS = ("x-terminal-emulator", "gnome-terminal", "konsole", "kitty",
             "alacritty", "xfce4-terminal", "xterm")

#: Стандартные папки пользователя: русское слово -> имя каталога.
COMMON_FOLDERS = {
    "загрузки": "Downloads",
    "рабочий стол": "Desktop",
    "изображения": "Pictures",
    "музыка": "Music",
    "видео": "Videos",
    "документы": "Documents",
}


class LinuxApps:
    """Контракт ``Apps``: xdg-open и .desktop."""

    def launch(self, target: str, args: list[str] | None = None) -> bool:
        """Запускает программу в фоне, без привязки к терминалу."""
        return spawn([target] + list(args or []))

    def open_path(self, path: Path, label: str = "") -> str:
        """Открывает файл или папку программой по умолчанию."""
        if not run(["xdg-open", str(path)])[0]:
            _fail("запуск программы", f"xdg-open не открыл {path}")
            return f"Не удалось открыть {Path(path).name}."
        return f"Открыл {label or Path(path).name}."

    def open_uri(self, uri: str) -> bool:
        """Открывает URI системным обработчиком."""
        return run(["xdg-open", uri])[0]

    def open_url(self, url: str) -> str:
        """Открывает ссылку в браузере по умолчанию."""
        try:
            webbrowser.open(url)
            return "Открываю браузер."
        except Exception as exc:  # noqa: BLE001
            _fail("браузер", f"Ошибка открытия браузера: {exc}")
            return "Не удалось открыть браузер."

    def open_app(self, name: str) -> str:
        """Ищет программу по .desktop-файлам и запускает её."""
        shortcut = self.find_shortcut(name)
        if shortcut is None:
            return f"Не нашёл приложение «{name}», сэр."
        exec_line = self._desktop_exec(shortcut)
        if not exec_line:
            return f"У «{name}» нет команды запуска, сэр."
        if spawn(exec_line):
            return f"Запускаю {name}."
        return f"Не удалось запустить «{name}», сэр."

    def open_terminal(self) -> str:
        """Открывает первый доступный терминал."""
        terminal = first_available(TERMINALS)
        if terminal is None:
            return "Не нашёл терминал — установите x-terminal-emulator."
        return "Открываю терминал." if spawn([terminal]) else "Не удалось открыть терминал."

    def open_settings(self, raw: str = "") -> str:
        """Открывает системные настройки, если в системе есть чем."""
        settings = first_available(("gnome-control-center", "systemsettings",
                                    "systemsettings5", "xfce4-settings-manager"))
        if settings is None:
            return "Не нашёл приложение настроек, сэр."
        return "Открываю настройки." if spawn([settings]) else "Не удалось открыть настройки, сэр."

    def open_common_folder(self, raw: str) -> str:
        """Открывает стандартную папку: «загрузки», «документы»."""
        text = (raw or "").lower()
        for key, folder in COMMON_FOLDERS.items():
            if key in text:
                path = Path.home() / folder
                if not path.is_dir():
                    return f"Папка «{folder}» не найдена, сэр."
                return self.open_path(path, folder)
        return "Какую папку открыть, сэр? Например, «открой загрузки»."

    def find_shortcut(self, name: str) -> Path | None:
        """Ищет .desktop-файл по имени программы (без учёта регистра)."""
        needle = (name or "").strip().lower()
        if not needle:
            return None
        best: tuple[int, Path] | None = None
        for directory in DESKTOP_DIRS:
            if not directory.is_dir():
                continue
            for path in directory.glob("*.desktop"):
                title = self._desktop_name(path).lower()
                if not title:
                    continue
                if title == needle:
                    return path
                if needle in title and (best is None or len(title) < best[0]):
                    best = (len(title), path)
        return best[1] if best else None

    def desktop_dir(self) -> Path:
        """Рабочий стол: ``$XDG_DESKTOP_DIR``, иначе ``~/Desktop``, иначе дом."""
        configured = (os.environ.get("XDG_DESKTOP_DIR") or "").strip()
        if configured and Path(configured).is_absolute():
            return Path(configured)
        for candidate in (Path.home() / "Desktop", Path.home() / "Рабочий стол"):
            if candidate.is_dir():
                return candidate
        return Path.home()

    def create_shortcut(self, link: Path, target: Path, arguments: str = "",
                        working_dir: Path | None = None, description: str = "") -> bool:
        """Создаёт .desktop-файл — аналог ярлыка Windows."""
        # Пути в .desktop всегда POSIX-овые: на Linux ``as_posix()`` ничего не
        # меняет, зато запись не зависит от того, на какой ОС её собирали.
        exec_line = f"{Path(target).as_posix()} {arguments}".rstrip()
        body = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            f"Name={link.stem}\n"
            f"Comment={description}\n"
            f"Exec={exec_line}\n"
            f"Path={Path(working_dir or target.parent).as_posix()}\n"
            "Terminal=false\n"
        )
        try:
            link.parent.mkdir(parents=True, exist_ok=True)
            link.write_text(body, encoding="utf-8")
            os.chmod(link, 0o755)
            return True
        except OSError as exc:
            _fail("ярлык", f"Не удалось создать {link}: {exc}")
            return False

    # ---------------- ВНУТРЕННЕЕ ----------------
    @staticmethod
    def _desktop_name(path: Path) -> str:
        """Поле Name из .desktop-файла. Пустая строка — не разобрался."""
        try:
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("Name="):
                    return line.split("=", 1)[1].strip()
        except OSError:
            return ""
        return ""

    @staticmethod
    def _desktop_exec(path: Path) -> list[str]:
        """Команда запуска из поля Exec (без %-подстановок)."""
        try:
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("Exec="):
                    command = line.split("=", 1)[1].strip()
                    return [part for part in command.split() if not part.startswith("%")]
        except OSError:
            return []
        return []
