# -*- coding: utf-8 -*-
"""Рабочая заглушка платформенного слоя: для тестов и незнакомых ОС.

Отличается от ``linux/`` тем, что ничего не падает: это полноценная
реализация, которая просто ничего не делает с системой. Она нужна в двух
случаях:

* тесты — проверяют логику, не трогая реальный экран, звук и питание;
* неизвестная ОС (macOS, BSD) — лучше работать без системных функций, чем не
  запуститься вовсе.

Каждая группа ведёт журнал вызовов ``calls``: тест видит, что заглушку
действительно позвали, а не просто получили строку.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from .base import POWER_DELAY_SEC, SLEEP_DELAY_SEC, Platform
from .paths import AppDirs


class _Recorder:
    """Журнал вызовов: [(имя метода, аргументы)]."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple]] = []

    def _record(self, name: str, *args: object) -> None:
        """Запоминает вызов — по нему тест проверяет, что метод позвали."""
        self.calls.append((name, args))

    def called(self, name: str) -> bool:
        """Был ли метод с таким именем вызван хотя бы раз."""
        return any(call_name == name for call_name, _ in self.calls)


class StubApps(_Recorder):
    """``Apps`` без побочных эффектов: ничего не запускает."""

    def launch(self, target: str, args: list[str] | None = None) -> bool:
        """Делает вид, что команда нашлась."""
        self._record("launch", target, args)
        return True

    def open_path(self, path: Path, label: str = "") -> str:
        """Возвращает ответ, ничего не открывая."""
        self._record("open_path", path, label)
        return f"Заглушка: открываю {label or Path(path).name}."

    def open_uri(self, uri: str) -> bool:
        """Считает, что URI открылся, но ничего не делает."""
        self._record("open_uri", uri)
        return True

    def open_url(self, url: str) -> str:
        """Возвращает ответ, не трогая браузер."""
        self._record("open_url", url)
        return f"Заглушка: открываю {url}."

    def open_app(self, name: str) -> str:
        """Возвращает ответ, не запуская программу."""
        self._record("open_app", name)
        return f"Заглушка: запускаю {name}."

    def open_terminal(self) -> str:
        """Возвращает ответ, не открывая терминал."""
        self._record("open_terminal")
        return "Заглушка: терминал."

    def open_settings(self, raw: str = "") -> str:
        """Возвращает ответ, не открывая настройки."""
        self._record("open_settings", raw)
        return "Заглушка: настройки."

    def open_common_folder(self, raw: str) -> str:
        """Возвращает ответ, не открывая папку."""
        self._record("open_common_folder", raw)
        return "Заглушка: папка."

    def find_shortcut(self, name: str) -> Path | None:
        """Ярлыков нет: None."""
        self._record("find_shortcut", name)
        return None

    def desktop_dir(self) -> Path:
        """Временная папка вместо рабочего стола: заглушка не пишет в дом."""
        self._record("desktop_dir")
        return Path(tempfile.gettempdir()) / "pyatnitsa-stub" / "Desktop"

    def create_shortcut(self, link: Path, target: Path, arguments: str = "",
                        working_dir: Path | None = None, description: str = "") -> bool:
        """Делает вид, что ярлык создан."""
        self._record("create_shortcut", link, target)
        return True


class StubMedia(_Recorder):
    """``Media`` без побочных эффектов: экран и звук не трогаются."""

    def can_grab(self) -> bool:
        """Снимать нечем: False."""
        self._record("can_grab")
        return False

    def grab(self, path: Path) -> bool:
        """Снимков не делает: False."""
        self._record("grab", path)
        return False

    def media_key(self, vk_code: int) -> None:
        """Клавишу не нажимает."""
        self._record("media_key", vk_code)

    def volume(self, direction: str = "up", step: float = 0.1,
               level: int | None = None) -> str:
        """Громкость не меняет."""
        self._record("volume", direction, step, level)
        return "Заглушка: громкость."

    def brightness(self, direction: str = "up", step: int = 10,
                   level: int | None = None) -> str:
        """Яркость не меняет."""
        self._record("brightness", direction, step, level)
        return "Заглушка: яркость."


class StubPower(_Recorder):
    """``Power`` без побочных эффектов: компьютер не выключается."""

    def lock_screen(self) -> str:
        """Не блокирует."""
        self._record("lock_screen")
        return "Заглушка: блокировка."

    def shutdown(self, delay: int = POWER_DELAY_SEC) -> str:
        """Не выключает."""
        self._record("shutdown", delay)
        return "Заглушка: выключение."

    def reboot(self, delay: int = POWER_DELAY_SEC, reason: str = "") -> str:
        """Не перезагружает."""
        self._record("reboot", delay, reason)
        return "Заглушка: перезагрузка."

    def cancel_shutdown(self) -> str:
        """Отменять нечего, но ответ есть."""
        self._record("cancel_shutdown")
        return "Заглушка: отмена выключения."

    def sleep_mode(self, delay: float = SLEEP_DELAY_SEC) -> str:
        """Не усыпляет."""
        self._record("sleep_mode", delay)
        return "Заглушка: спящий режим."

    def monitor_off(self) -> str:
        """Экран не гасит."""
        self._record("monitor_off")
        return "Заглушка: экран."

    def battery(self) -> str:
        """Батареи «нет»."""
        self._record("battery")
        return "Заглушка: батарея не определена."


class StubNotify(_Recorder):
    """``Notify``: уведомление не показывается, но вызов считается успешным."""

    def notify(self, title: str, message: str) -> bool:
        """Запоминает вызов и возвращает True."""
        self._record("notify", title, message)
        return True

    def show_message(self, title: str, message: str, error: bool = False) -> None:
        """Запоминает вызов, окно не открывает."""
        self._record("show_message", title, message, error)


class StubClipboard(_Recorder):
    """``Clipboard`` с настоящим буфером в памяти — удобно для тестов."""

    def __init__(self) -> None:
        super().__init__()
        self._buffer = ""

    def get(self) -> str:
        """Содержимое буфера фразой для голоса."""
        self._record("get")
        if not self._buffer:
            return "Буфер обмена пуст."
        return f"В буфере обмена: {self._buffer[:300]}"

    def set(self, text: str) -> str:
        """Кладёт текст в буфер в памяти."""
        self._record("set", text)
        self._buffer = text
        return "Скопировал в буфер обмена."

    def raw(self) -> str:
        """Содержимое буфера как есть."""
        self._record("raw")
        return self._buffer


class StubOcr(_Recorder):
    """``Ocr``: возвращает заранее заданный текст (по умолчанию пустой)."""

    def __init__(self, text: str = "") -> None:
        super().__init__()
        self.text = text

    def recognize(self, image_path: Path) -> str:
        """Отдаёт заданный текст, не читая файл."""
        self._record("recognize", image_path)
        return self.text


class StubTtsPlayback(_Recorder):
    """``TtsPlayback``: звук не воспроизводится, вызовы запоминаются."""

    def play(self, path: Path, on_level=None, cancel=None) -> None:
        """Запоминает вызов, ничего не проигрывая."""
        self._record("play", path, on_level, cancel)

    def stop(self) -> None:
        """Запоминает вызов."""
        self._record("stop")


class StubSystem(_Recorder):
    """``System``: нули и пустые строки вместо чтения железа."""

    def processor(self) -> str:
        """Процессор не определён."""
        self._record("processor")
        return ""

    def memory_usage(self) -> tuple[int, float, float]:
        """Нули — «прочитать не удалось»."""
        self._record("memory_usage")
        return (0, 0.0, 0.0)

    def cpu_load(self, sample: float = 0.15) -> int:
        """-1 — «прочитать не удалось»."""
        self._record("cpu_load", sample)
        return -1

    def uptime_seconds(self) -> int:
        """0 — «прочитать не удалось»."""
        self._record("uptime_seconds")
        return 0

    def running_processes(self) -> list[tuple[str, int, int]]:
        """Пустой список."""
        self._record("running_processes")
        return []

    def empty_trash(self) -> str:
        """Корзины нет."""
        self._record("empty_trash")
        return "Заглушка: корзина."

    def set_console_title(self, title: str) -> None:
        """Заголовок не меняет."""
        self._record("set_console_title", title)


class StubWindowManager(_Recorder):
    """``WindowManager``: окон не видит и не трогает."""

    def handles(self) -> list[tuple[str, str]]:
        """Окон нет."""
        self._record("handles")
        return []

    def foreground_title(self) -> str:
        """Активного окна нет."""
        self._record("foreground_title")
        return ""

    def activate(self, handle: str) -> bool:
        """Ничего не активирует."""
        self._record("activate", handle)
        return True

    def close_active(self) -> bool:
        """Ничего не закрывает."""
        self._record("close_active")
        return True

    def minimize_active(self) -> bool:
        """Ничего не сворачивает."""
        self._record("minimize_active")
        return True

    def maximize_active(self) -> bool:
        """Ничего не разворачивает."""
        self._record("maximize_active")
        return True

    def show_desktop(self) -> str:
        """Рабочий стол не трогает."""
        self._record("show_desktop")
        return "Заглушка: рабочий стол."


def _default_dirs() -> AppDirs:
    """Каталоги во временной папке: заглушка не пишет в домашний каталог."""
    root = Path(tempfile.gettempdir()) / "pyatnitsa-stub"
    return AppDirs(
        config=root / "config",
        data=root / "data",
        cache=root / "cache",
        documents=root / "documents",
        screenshots=root / "screenshots",
    )


def build_stub_platform(dirs: AppDirs | None = None) -> Platform:
    """Собирает рабочую заглушку всех групп."""
    return Platform(
        name="stub",
        paths=dirs if dirs is not None else _default_dirs(),
        apps=StubApps(),
        media=StubMedia(),
        power=StubPower(),
        notify=StubNotify(),
        clipboard=StubClipboard(),
        ocr=StubOcr(),
        tts=StubTtsPlayback(),
        system=StubSystem(),
        window_manager=StubWindowManager(),
    )
