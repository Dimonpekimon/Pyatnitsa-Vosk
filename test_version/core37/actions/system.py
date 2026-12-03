# -*- coding: utf-8 -*-
"""Питание, окна, громкость, яркость, железо и состояние системы.

Часть класса ``Actions`` (см. ``actions/__init__.py``): методы живут здесь,
а сам класс остаётся фасадом с теми же именами.
"""

from __future__ import annotations

import csv
import ctypes
import io
import os
import re
import shutil
import socket
import subprocess
import threading
import time
from difflib import SequenceMatcher
from pathlib import Path

import config
from utils import contains_word, human_duration, log, normalize_text, plural_ru

from .failures import note as _fail


def _ps_escape(text: str) -> str:
    return (text or "").replace("'", "''").replace("\n", " ")[:200]


#: Секунд до выключения или перезагрузки. Столько же, сколько было раньше:
#: человек успевает передумать и сказать «отмена выключения».
POWER_DELAY_SEC = 15


def _schedule_power(flag: str, delay: int) -> bool:
    """Ставит таймер питания штатной командой Windows. False — не вышло.

    ``/s`` — выключение, ``/r`` — перезагрузка, ``/t`` — задержка. Оба
    действия различаются одним флагом, поэтому команда живёт в одном месте:
    копия с другим флагом рано или поздно разошлась бы с оригиналом.
    """
    try:
        subprocess.run(["shutdown", flag, "/t", str(max(0, int(delay)))],
                       check=False,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return True
    except Exception as exc:  # noqa: BLE001
        _fail("питание", f"Команда shutdown {flag} не выполнилась: {exc}")
        return False


class SystemMixin:
    # ---------------- ГРОМКОСТЬ ----------------
    def _volume_interface(self):
        if self._volume is not None:
            return self._volume
        from ctypes import POINTER, cast

        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

        device = AudioUtilities.GetSpeakers()
        if hasattr(device, "EndpointVolume"):          # pycaw >= 2024
            self._volume = device.EndpointVolume
        else:                                          # старый API
            interface = device.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            self._volume = cast(interface, POINTER(IAudioEndpointVolume))
        return self._volume

    def volume(self, direction: str = "up", step: float = 0.1,
               level: int | None = None) -> str:
        if not config.FEATURES["pycaw"]:
            return "Для управления звуком установите pycaw: pip install pycaw comtypes"
        try:
            volume = self._volume_interface()
            if direction == "mute":
                volume.SetMute(1, None)
                return "Звук отключён, сэр."
            if direction == "unmute":
                volume.SetMute(0, None)
                return "Звук снова включён."
            if level is not None:
                new_level = min(100, max(0, int(level))) / 100.0
            else:
                current = volume.GetMasterVolumeLevelScalar()
                delta = step if direction == "up" else -step
                new_level = min(1.0, max(0.0, current + delta))
            volume.SetMasterVolumeLevelScalar(new_level, None)
            if volume.GetMute():
                volume.SetMute(0, None)
            percent = int(round(new_level * 100))
            verb = "увеличил" if direction == "up" else "уменьшил"
            return f"Громкость {verb} до {percent} процентов."
        except Exception as exc:  # noqa: BLE001
            _fail("громкость", f"Ошибка управления громкостью: {exc}")
            return "Не удалось изменить громкость, сэр."

    # ---------------- ЯРКОСТЬ ----------------
    def brightness(self, direction: str = "up", step: int = 10,
                   level: int | None = None) -> str:
        if not config.FEATURES["screen_brightness_control"]:
            return "Установите screen-brightness-control: pip install screen-brightness-control"
        try:
            import screen_brightness_control as sbc

            values = sbc.get_brightness()
            current = values[0] if isinstance(values, list) else values
            if level is not None:
                new_level = min(100, max(0, int(level)))
            else:
                new_level = min(100, max(0, current + (step if direction == "up" else -step)))
            sbc.set_brightness(new_level)
            return f"Яркость экрана теперь {new_level} процентов."
        except Exception as exc:  # noqa: BLE001
            _fail("яркость", f"Ошибка управления яркостью: {exc}")
            return "Не удалось изменить яркость, сэр."

    # ---------------- ПИТАНИЕ ----------------
    def lock_screen(self) -> str:
        try:
            ctypes.windll.user32.LockWorkStation()
            return "Рабочая станция заблокирована, сэр."
        except Exception as exc:  # noqa: BLE001
            _fail("блокировка экрана", f"Не удалось заблокировать экран: {exc}")
            return "Не удалось заблокировать экран."

    def shutdown(self, delay: int = POWER_DELAY_SEC) -> str:
        """Выключает компьютер с задержкой — время передумать."""
        if not _schedule_power("/s", delay):
            return "Не удалось выключить компьютер."
        log(f"Выключение запланировано через {delay} с.", "info")
        return (f"Выключаю компьютер через {delay} секунд. "
                "Скажите «отмена выключения», чтобы остановить.")

    def reboot(self, delay: int = POWER_DELAY_SEC, reason: str = "") -> str:
        """Перезагружает компьютер.

        ``reason`` — зачем перезагрузка («чтобы применились изменения»).
        Он звучит в ответе, чтобы человек слышал: его поняли правильно.
        """
        if not _schedule_power("/r", delay):
            return "Не удалось перезагрузить компьютер."
        log(f"Перезагрузка запланирована через {delay} с. "
            f"Повод: {reason or 'не назван'}.", "info")
        tail = f", {reason}" if reason else ""
        return (f"Перезагрузка через {delay} секунд{tail}. "
                "Скажите «отмена выключения», чтобы остановить.")

    def cancel_shutdown(self) -> str:
        try:
            # errors="replace": Windows пишет в консоль кодировкой OEM (cp866),
            # и без этого поток чтения падал с UnicodeDecodeError, когда
            # отменять было нечего. На результат это не влияет — важен код
            # возврата.
            result = subprocess.run(["shutdown", "/a"], capture_output=True, text=True,
                                    errors="replace",
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode == 0:
                return "Отменил выключение, сэр."
            return "Нечего отменять — таймер выключения не запущен."
        except Exception as exc:  # noqa: BLE001
            _fail("отмена выключения", f"Ошибка отмены выключения: {exc}")
            return "Не удалось отменить выключение."

    # ---------------- ОКНА ----------------
    def switch_window(self) -> str:
        if not config.FEATURES["pyautogui"]:
            return "Установите pyautogui: pip install pyautogui"
        try:
            import pyautogui
            pyautogui.keyDown("alt")
            pyautogui.press("tab")
            pyautogui.keyUp("alt")
            return "Переключил окно."
        except Exception as exc:  # noqa: BLE001
            _fail("окна", f"Ошибка переключения окна: {exc}")
            return "Не удалось переключить окно."

    # ---------------- ОКНО ПО ИМЕНИ ----------------
    #: Порог похожести заголовка. 0.6 — «хром» находит «Google Chrome», но
    #: «абракадабра» не цепляется за первое попавшееся окно.
    FOCUS_MIN_RATIO = 0.6

    #: Русское название -> как оно выглядит в заголовке окна. Без этого
    #: «переключись на хром» не находил бы «Google Chrome».
    _WINDOW_SYNONYMS = {
        "хром": ("chrome", "хром"),
        "хромум": ("chromium",),
        "браузер": ("chrome", "firefox", "edge", "opera", "brave", "яндекс"),
        "телеграм": ("telegram", "телеграм"),
        "телеграмм": ("telegram",),
        "телега": ("telegram",),
        "дискорд": ("discord", "дискорд"),
        "ютуб": ("youtube", "ютуб"),
        "стим": ("steam", "стим"),
        "проводник": ("проводник", "explorer"),
        "вскод": ("visual studio code", "code"),
        "код": ("visual studio code", "code"),
        "блокнот": ("блокнот", "notepad"),
        "калькулятор": ("калькулятор", "calculator"),
        "музыка": ("spotify", "music", "музыка", "яндекс музыка"),
        "спотифай": ("spotify",),
        "игра": ("game", "игра", "steam"),
        "параметры": ("параметры", "settings"),
    }

    @classmethod
    def _title_ratio(cls, needle: str, title: str) -> float:
        """Насколько заголовок окна похож на названное имя (0..1).

        Оценка ступенчатая, а не «вхождение = единица»: иначе «Telegram» и
        «Telegram — Иван» получали бы одинаковый балл, и выбиралось бы окно,
        которое просто выше в Z-порядке. Точное имя должно побеждать
        заголовок с хвостом, а прямое вхождение — похожесть по буквам.
        """
        variants = cls._WINDOW_SYNONYMS.get(needle, ())
        best = 0.0
        for variant in (needle, *variants):
            if not variant:
                continue
            if title == variant:
                return 1.0
            if title.startswith(variant):
                # Чем короче хвост, тем ближе окно к названному:
                # «Telegram (2)» точнее, чем «Telegram — Иван».
                score = 0.9 + 0.1 * len(variant) / len(title)
            elif contains_word(title, variant):
                score = 0.85
            elif variant in title:
                score = 0.8
            else:
                # Похожесть по буквам не должна перебивать прямое вхождение.
                score = min(0.79, SequenceMatcher(None, variant, title).ratio())
            best = max(best, score)
        return best

    def focus_window(self, name: str) -> str:
        """Выводит вперёд окно по названию программы.

        Alt-Tab переключает «куда попало», поэтому имя сопоставляется с
        заголовками открытых окон: сначала по подстроке, затем по похожести.
        Если окно не нашлось — честный отказ со списком того, что открыто.
        """
        needle = normalize_text(name)
        if not needle:
            return "Какое окно вывести вперёд, сэр?"
        windows = self._window_handles()
        if not windows:
            return "Открытых окон не вижу, сэр."
        best = None
        for hwnd, title in windows:
            ratio = self._title_ratio(needle, normalize_text(title))
            if ratio >= self.FOCUS_MIN_RATIO and (best is None or ratio > best[0]):
                best = (ratio, hwnd, title)
        if best is None:
            listing = ", ".join(f"«{self._shorten(title, 40)}»"
                                for _hwnd, title in windows[:5])
            return f"Не вижу окна с «{name}». Открытые: {listing}."
        _ratio, hwnd, title = best
        if not self._activate_window(hwnd):
            return f"Не смогла вывести окно «{self._shorten(title, 40)}», сэр."
        return f"Вывела вперёд: «{self._shorten(title, 40)}»."

    @staticmethod
    def _activate_window(hwnd) -> bool:
        """ShowWindow + SetForegroundWindow, при отказе — через AttachThreadInput.

        Windows не даёт менять фокус «чужому» потоку: SetForegroundWindow
        возвращает 0 и мигает кнопка на панели задач. Присоединяемся к потоку
        активного окна, пробуем снова и повторяем через 120 мс — этого хватает
        UWP-приложениям (Калькулятор, Параметры), которые поднимаются не с
        первого раза.
        """
        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
        except Exception as exc:  # noqa: BLE001
            _fail("окна", f"Окна недоступны: {exc}")
            return False

        SW_RESTORE = 9
        for attempt in range(2):
            try:
                user32.ShowWindow(hwnd, SW_RESTORE)
                if user32.SetForegroundWindow(hwnd):
                    return True
                foreground = user32.GetForegroundWindow()
                foreground_thread = user32.GetWindowThreadProcessId(foreground, None)
                own_thread = kernel32.GetCurrentThreadId()
                attached = bool(user32.AttachThreadInput(own_thread, foreground_thread, True))
                try:
                    user32.BringWindowToTop(hwnd)
                    user32.SetForegroundWindow(hwnd)
                finally:
                    if attached:
                        user32.AttachThreadInput(own_thread, foreground_thread, False)
                if user32.GetForegroundWindow() == hwnd:
                    return True
            except Exception as exc:  # noqa: BLE001
                _fail("окна", f"Не удалось вывести окно: {exc}")
                return False
            if attempt == 0:
                time.sleep(0.12)
        return False

    def _foreground_window(self):
        import win32gui
        return win32gui.GetForegroundWindow()

    def close_window(self) -> str:
        if not config.FEATURES["win32gui"]:
            return "Установите pywin32: pip install pywin32"
        try:
            import win32con
            import win32gui
            win32gui.PostMessage(self._foreground_window(), win32con.WM_CLOSE, 0, 0)
            return "Закрыл активное окно."
        except Exception as exc:  # noqa: BLE001
            _fail("окна", f"Ошибка закрытия окна: {exc}")
            return "Не удалось закрыть окно."

    def minimize_window(self) -> str:
        if not config.FEATURES["win32gui"]:
            return "Установите pywin32: pip install pywin32"
        try:
            import win32con
            import win32gui
            win32gui.ShowWindow(self._foreground_window(), win32con.SW_MINIMIZE)
            return "Свернул окно."
        except Exception as exc:  # noqa: BLE001
            _fail("окна", f"Ошибка сворачивания: {exc}")
            return "Не удалось свернуть окно."

    def maximize_window(self) -> str:
        if not config.FEATURES["win32gui"]:
            return "Установите pywin32: pip install pywin32"
        try:
            import win32con
            import win32gui
            win32gui.ShowWindow(self._foreground_window(), win32con.SW_MAXIMIZE)
            return "Развернул окно на весь экран."
        except Exception as exc:  # noqa: BLE001
            _fail("окна", f"Ошибка разворачивания: {exc}")
            return "Не удалось развернуть окно."

    def list_windows(self) -> str:
        """Заголовки видимых окон.

        Через ctypes, а не pywin32: список окон нужен и отчёту «что запущено»,
        и он не должен зависеть от установленного пакета.
        """
        titles = self._window_titles()
        if not titles:
            return "Открытых окон не вижу."
        return "Открытые окна: " + "; ".join(titles[:8])

    # ---------------- ЧТО ЗАПУЩЕНО ----------------
    #: Сколько программ показывать в отчёте. Восьми хватает, чтобы понять
    #: обстановку; длинный список на телефоне всё равно не читается.
    RUNNING_TOP = 8

    #: Знакомые процессы — человеческими именами. Незнакомые показываются как
    #: есть (без .exe): придумывать название чужой программе нельзя.
    _FRIENDLY_PROCESSES = {
        "chrome": "Chrome",
        "msedge": "Edge",
        "firefox": "Firefox",
        "opera": "Opera",
        "brave": "Brave",
        "yandexbrowser": "Яндекс.Браузер",
        "telegram": "Telegram",
        "discord": "Discord",
        "whatsapp": "WhatsApp",
        "viber": "Viber",
        "steam": "Steam",
        "code": "VS Code",
        "pycharm64": "PyCharm",
        "explorer": "Проводник",
        "spotify": "Spotify",
        "vlc": "VLC",
        "winword": "Word",
        "excel": "Excel",
        "powerpnt": "PowerPoint",
        "notepad": "Блокнот",
        "obs64": "OBS",
        "robloxplayerbeta": "Roblox",
        "robloxstudiobeta": "Roblox Studio",
        "taskmgr": "Диспетчер задач",
        "pyatnitsa": "Пятница",
    }

    @classmethod
    def _process_label(cls, image: str) -> str:
        """Имя процесса для человека: «chrome.exe» -> «Chrome»."""
        name = str(image or "").strip()
        stem = name[:-4] if name.lower().endswith(".exe") else name
        return cls._FRIENDLY_PROCESSES.get(stem.lower(), stem)

    @staticmethod
    def _human_mb(megabytes: int) -> str:
        """Мегабайты в читаемый вид: «640 МБ», «2.4 ГБ»."""
        if megabytes >= 1024:
            return f"{megabytes / 1024:.1f} ГБ"
        return f"{int(megabytes)} МБ"

    @staticmethod
    def _window_handles() -> list:
        """Пары ``(hwnd, заголовок)`` видимых окон в Z-порядке.

        ``EnumWindows`` идёт от верхнего окна вниз, поэтому первым в списке
        оказывается то, что человек видит перед собой. Дескриптор нужен
        :meth:`focus_window`: по одному заголовку окно не активировать.
        """
        try:
            user32 = ctypes.windll.user32
        except Exception as exc:  # noqa: BLE001
            _fail("окна", f"Окна недоступны: {exc}")
            return []

        found: list = []
        seen: set = set()
        prototype = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def collect(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = int(user32.GetWindowTextLengthW(hwnd))
            if length <= 0:
                return True
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            title = " ".join((buffer.value or "").split())
            if title and title not in seen:
                seen.add(title)
                found.append((int(hwnd), title))
            return True

        try:
            user32.EnumWindows(prototype(collect), 0)
        except Exception as exc:  # noqa: BLE001
            _fail("окна", f"Ошибка перечисления окон: {exc}")
        return found

    @classmethod
    def _window_titles(cls) -> list:
        """Заголовки видимых окон в Z-порядке: сверху активное."""
        return [title for _hwnd, title in cls._window_handles()]

    @staticmethod
    def foreground_title() -> str:
        """Заголовок активного окна. Пустая строка, если узнать не удалось."""
        try:
            user32 = ctypes.windll.user32
            hwnd = user32.GetForegroundWindow()
            length = int(user32.GetWindowTextLengthW(hwnd))
            if length <= 0:
                return ""
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            return " ".join((buffer.value or "").split())
        except Exception as exc:  # noqa: BLE001
            _fail("активное окно", f"Не удалось прочитать активное окно: {exc}")
            return ""

    @staticmethod
    def parse_tasklist(csv_text: str) -> list:
        """Разбирает вывод ``tasklist /FO CSV /NH`` в [(имя, процессов, КБ)].

        Память в этом выводе локализована: «12 345 КБ» на русской Windows,
        «12,345 K» на английской. Поэтому из поля вынимаются только цифры —
        так разбор не зависит от языка системы. Одинаковые процессы
        складываются: у Chrome легко набирается два десятка копий.
        """
        totals: dict = {}
        for row in csv.reader(io.StringIO(csv_text or "")):
            if len(row) < 5:
                continue
            name = (row[0] or "").strip()
            # Первая строка с заголовками — если /NH не сработал.
            if not name or name.lower() in ("image name", "имя образа"):
                continue
            digits = re.sub(r"\D", "", row[-1] or "")
            memory = int(digits) if digits else 0
            count, total = totals.get(name, (0, 0))
            totals[name] = (count + 1, total + memory)
        return [(name, count, memory) for name, (count, memory) in totals.items()]

    @staticmethod
    def _oem_encoding() -> str:
        """Кодировка консоли: tasklist пишет в OEM, а не в UTF-8."""
        try:
            code_page = int(ctypes.windll.kernel32.GetOEMCP())
        except Exception as exc:  # noqa: BLE001
            # Молча подставлять cp866 нельзя: на машине с другой кодовой
            # страницей это даёт мусор вместо имён процессов.
            _fail("кодировка консоли",
                  f"Не удалось определить кодировку консоли: {exc}")
            return "cp866"
        return {65001: "utf-8", 437: "cp437", 850: "cp850",
                852: "cp852", 855: "cp855", 866: "cp866"}.get(code_page, "cp866")

    def running_processes(self) -> list:
        """Все процессы: [(имя_образа, экземпляров, память_КБ)]."""
        try:
            result = subprocess.run(
                ["tasklist", "/FO", "CSV", "/NH"],
                capture_output=True, timeout=20,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception as exc:  # noqa: BLE001
            _fail("процессы", f"tasklist не ответил: {exc}")
            return []
        raw = result.stdout or b""
        if isinstance(raw, str):  # на случай text=True в будущем
            text = raw
        else:
            # errors="replace": имена пострадают максимум частично, цифры — нет.
            text = raw.decode(self._oem_encoding(), "replace")
        return self.parse_tasklist(text)

    @staticmethod
    def _shorten(text: str, limit: int) -> str:
        """Обрезает длинный заголовок окна по границе и ставит многоточие."""
        text = str(text or "").strip()
        if len(text) <= limit:
            return text
        return text[: max(1, limit - 1)].rstrip() + "…"

    def running_report(self, brief: bool = False) -> str:
        """Отчёт «что сейчас запущено» — одна связная строка.

        Им пользуются и голос, и Telegram: рядом со скриншотом этот текст
        объясняет, что за окна на нём видны и чем занят компьютер.

        ``brief`` — короткая версия для голоса: без списка окон и без времени
        работы. Их всё равно не слышно, а фраза становится вдвое длиннее.
        """
        rows = self.running_processes()
        if not rows:
            return "Не удалось получить список запущенных программ, сэр."

        total = sum(count for _name, count, _kb in rows)
        heavy = sorted(((name, count, kb) for name, count, kb in rows if kb > 0),
                       key=lambda item: item[2], reverse=True)[: self.RUNNING_TOP]
        programs = ", ".join(
            self._process_label(name)
            + (f" ({count} {plural_ru(count, 'процесс', 'процесса', 'процессов')})"
               if count > 1 else "")
            + f" — {self._human_mb(kb // 1024)}"
            for name, count, kb in heavy
        )
        parts = [f"Сейчас запущено, сэр: {programs}." if programs
                 else "Запущенных программ не вижу, сэр."]

        active = self.foreground_title()
        if active:
            parts.append(f"Активное окно — «{self._shorten(active, 70)}».")

        windows = [] if brief else self._window_titles()
        if windows:
            listed = ", ".join(f"«{self._shorten(title, 40)}»" for title in windows[:5])
            word = plural_ru(len(windows), "окно", "окна", "окон")
            parts.append(f"Открыто {len(windows)} {word}: {listed}.")

        load, used, total_gb = self.memory_usage()
        if total_gb > 0:
            parts.append(f"Память занята на {load}% ({used:.1f} из {total_gb:.1f} ГБ).")

        cpu = self.cpu_load()
        if cpu >= 0:
            parts.append(f"Процессор загружен на {cpu}%.")

        parts.append(f"Всего процессов: {total}.")
        seconds = 0 if brief else self.uptime_seconds()
        if seconds > 0:
            parts.append(f"Компьютер работает без перезагрузки {human_duration(seconds)}.")
        return " ".join(parts)

    # ---------------- КОРЗИНА ----------------
    def empty_trash(self) -> str:
        """Безопасная очистка корзины через штатную команду Windows.

        Прежний вариант (``rd /s /q C:\\$Recycle.Bin``) удалял саму служебную
        папку, требовал прав администратора и мог повредить систему.
        """
        try:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                 "Clear-RecycleBin -Force -Confirm:$false -ErrorAction SilentlyContinue"],
                capture_output=True, text=True, timeout=60,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if result.returncode == 0:
                return "Корзина очищена."
            return "Корзина уже пуста или очистка недоступна."
        except Exception as exc:  # noqa: BLE001
            _fail("корзина", f"Ошибка очистки корзины: {exc}")
            return "Не удалось очистить корзину."

    # ---------------- СВЕДЕНИЯ О КОМПЬЮТЕРЕ ----------------
    # Всё ниже — через системные вызовы Windows (ctypes) и стандартную
    # библиотеку: ни одной новой зависимости, как и требует проект.
    def disk_space(self) -> str:
        """Свободное место на локальных дисках."""
        try:
            parts = []
            for letter in "CDEFGH":
                root = f"{letter}:\\"
                if not os.path.exists(root):
                    continue
                try:
                    usage = shutil.disk_usage(root)
                except OSError:
                    continue
                free = usage.free / (1024 ** 3)
                total = usage.total / (1024 ** 3)
                parts.append(f"{letter}: {free:.0f} из {total:.0f} гигабайт свободно")
            if not parts:
                return "Не удалось определить диски, сэр."
            return "Место на дисках — " + "; ".join(parts) + "."
        except Exception as exc:  # noqa: BLE001
            _fail("диск", f"Ошибка чтения места на диске: {exc}")
            return "Не удалось узнать свободное место, сэр."

    @staticmethod
    def battery() -> str:
        """Заряд батареи через системный API Windows."""
        try:
            class _PowerStatus(ctypes.Structure):
                # Поля — беззнаковые байты: у знакового c_byte значение 255
                # («нет данных») превратилось бы в -1, и заряд показывался бы
                # как «-1 процент».
                _fields_ = [
                    ("ACLineStatus", ctypes.c_ubyte),
                    ("BatteryFlag", ctypes.c_ubyte),
                    ("BatteryLifePercent", ctypes.c_ubyte),
                    ("SystemStatusFlag", ctypes.c_ubyte),
                    ("BatteryLifeTime", ctypes.c_ulong),
                    ("BatteryFullLifeTime", ctypes.c_ulong),
                ]

            status = _PowerStatus()
            if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
                return "Не удалось определить состояние питания, сэр."
            percent = int(status.BatteryLifePercent)
            if percent == 255:
                return "Батарея не обнаружена — похоже, это стационарный компьютер, сэр."
            on_ac = status.ACLineStatus == 1
            tail = "питание от сети" if on_ac else "работаю от батареи"
            word = plural_ru(percent, "процент", "процента", "процентов")
            return f"Заряд батареи {percent} {word}, {tail}."
        except Exception as exc:  # noqa: BLE001
            _fail("батарея", f"Ошибка чтения заряда батареи: {exc}")
            return "Не удалось узнать заряд батареи, сэр."

    @staticmethod
    def memory_usage() -> tuple:
        """Загрузка памяти числами: (процент, занято_ГБ, всего_ГБ).

        Отдельно от :meth:`memory`, потому что отчёту «что запущено» нужны
        числа, а голосовому ответу — готовая фраза. Нули означают «прочитать
        не удалось».
        """
        try:
            class _MemoryStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = _MemoryStatus()
            status.dwLength = ctypes.sizeof(_MemoryStatus)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return (0, 0.0, 0.0)
            total = status.ullTotalPhys / (1024 ** 3)
            used = (status.ullTotalPhys - status.ullAvailPhys) / (1024 ** 3)
            return (int(status.dwMemoryLoad), used, total)
        except Exception as exc:  # noqa: BLE001
            _fail("память", f"Ошибка чтения памяти: {exc}")
            return (0, 0.0, 0.0)

    @classmethod
    def memory(cls) -> str:
        """Загрузка оперативной памяти."""
        load, used, total = cls.memory_usage()
        if total <= 0:
            return "Не удалось получить данные о памяти, сэр."
        word = plural_ru(load, "процент", "процента", "процентов")
        return (f"Оперативная память загружена на {load} {word}: "
                f"{used:.1f} из {total:.1f} гигабайта.")

    @staticmethod
    def cpu_load(sample: float = 0.15) -> int:
        """Загрузка процессора в процентах. -1 — прочитать не удалось.

        Считается по разнице счётчиков ``GetSystemTimes`` за короткое окно:
        в ядре Windows время простоя входит в «ядро», поэтому занятость —
        это всё время минус простой. Мгновенного значения в системе нет,
        а опрос через WMI стоил бы сотни миллисекунд.
        """
        try:
            kernel32 = ctypes.windll.kernel32
            idle = ctypes.c_ulonglong()
            kernel = ctypes.c_ulonglong()
            user = ctypes.c_ulonglong()

            def snapshot() -> tuple:
                ok = kernel32.GetSystemTimes(ctypes.byref(idle),
                                             ctypes.byref(kernel),
                                             ctypes.byref(user))
                if not ok:
                    raise OSError("GetSystemTimes")
                return idle.value, kernel.value + user.value

            idle_before, total_before = snapshot()
            time.sleep(max(0.05, min(float(sample), 1.0)))
            idle_after, total_after = snapshot()
            total = total_after - total_before
            if total <= 0:
                return -1
            busy = total - (idle_after - idle_before)
            return max(0, min(100, round(100 * busy / total)))
        except Exception as exc:  # noqa: BLE001
            _fail("процессор", f"Загрузка процессора не прочиталась: {exc}")
            return -1

    @staticmethod
    def uptime_seconds() -> int:
        """Секунды с момента загрузки. 0 — прочитать не удалось."""
        try:
            func = ctypes.windll.kernel32.GetTickCount64
            # По умолчанию ctypes вернул бы c_int и обнулился бы через 24,9 суток.
            func.restype = ctypes.c_ulonglong
            return int(func() // 1000)
        except Exception as exc:  # noqa: BLE001
            _fail("время работы", f"Ошибка чтения времени работы: {exc}")
            return 0

    @classmethod
    def uptime(cls) -> str:
        """Сколько времени компьютер работает без перезагрузки."""
        seconds = cls.uptime_seconds()
        if seconds <= 0:
            return "Не удалось узнать время работы, сэр."
        return f"Компьютер работает без перезагрузки {human_duration(seconds)}."

    @staticmethod
    def ip_address() -> str:
        """Локальный IP-адрес в текущей сети."""
        address = ""
        try:
            probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                # Пакеты не отправляются: сокет лишь выбирает маршрут и адрес.
                probe.connect(("8.8.8.8", 80))
                address = probe.getsockname()[0]
            finally:
                probe.close()
        except OSError:
            address = ""
        if not address or address.startswith("127."):
            try:
                address = socket.gethostbyname(socket.gethostname())
            except OSError:
                address = ""
        if not address or address.startswith("127."):
            return "Не удалось определить локальный адрес, сэр."
        return f"Ваш локальный IP-адрес — {address}."

    @staticmethod
    def monitor_off() -> str:
        """Гасит экран, не блокируя компьютер."""
        try:
            HWND_BROADCAST = 0xFFFF
            WM_SYSCOMMAND = 0x0112
            SC_MONITORPOWER = 0xF170
            ctypes.windll.user32.SendMessageW(
                HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, 2)
            return "Гашу экран, сэр. Двиньте мышью, чтобы вернуть."
        except Exception as exc:  # noqa: BLE001
            _fail("монитор", f"Не удалось выключить монитор: {exc}")
            return "Не удалось выключить монитор, сэр."

    @staticmethod
    def sleep_mode(delay: float = 1.5) -> str:
        """Переводит компьютер в спящий режим.

        Усыпление откладывается на пару секунд в отдельном потоке: иначе
        машина засыпает раньше, чем ассистент успевает попрощаться, и ответ
        просто не звучит.
        """
        def _suspend() -> None:
            time.sleep(max(0.0, float(delay)))
            try:
                ctypes.windll.powrprof.SetSuspendState(False, False, False)
            except Exception as exc:  # noqa: BLE001
                _fail("спящий режим", f"Ошибка спящего режима: {exc}")

        try:
            threading.Thread(target=_suspend, name="pyatnitsa-sleep", daemon=True).start()
        except Exception as exc:  # noqa: BLE001
            _fail("спящий режим", f"Не удалось запланировать сон: {exc}")
            return "Не удалось перейти в спящий режим, сэр."
        return f"Перехожу в спящий режим через {int(delay)} секунду, сэр."

    def processor(self) -> str:
        """Имя процессора и число логических ядер.

        ``platform.processor()`` на Windows отдаёт «Intel64 Family 6 Model…»,
        по чему модель не узнать, поэтому берём строку из реестра — там она
        ровно такая, как в «Свойствах системы».
        """
        name = ""
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
            ) as key:
                name = str(winreg.QueryValueEx(key, "ProcessorNameString")[0])
        except (OSError, ImportError):
            import platform

            name = platform.processor() or ""
        name = re.sub(r"\s+", " ", name).strip()
        cores = os.cpu_count() or 0
        if not name:
            return (f"Процессор: {cores} логических ядер." if cores
                    else "Процессор не определён, сэр.")
        if cores:
            return f"Процессор — {name}, {cores} логических ядер."
        return f"Процессор — {name}."

    def system_info(self) -> str:
        """Краткая сводка о компьютере одним ответом.

        Обычный метод, а не статический: он зовёт ``self.disk_space()``, а тот
        обращается к экземпляру.
        """
        return " ".join([
            self.processor(),
            self.memory(),
            self.disk_space(),
            self.uptime(),
            self.battery(),
        ])

    def open_common_folder(self, raw: str) -> str:
        """Открывает стандартную папку пользователя: «открой загрузки»."""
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
                try:
                    os.startfile(str(path))  # noqa: S606 — Windows-only API
                except OSError as exc:
                    log(f"Не удалось открыть {path}: {exc}", "error")
                    return f"Не удалось открыть папку «{label}», сэр."
                return f"Открываю папку «{label}»."
        return "Какую папку открыть, сэр? Например, «открой загрузки»."

    # ---------------- НАСТРОЙКИ WINDOWS ----------------
    #: Страницы «Параметров» Windows. URI открывается через os.startfile —
    #: это штатный способ, отдельные библиотеки не нужны.
    _SETTINGS_PAGES = (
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

    def open_settings(self, raw: str = "") -> str:
        """Открывает «Параметры» Windows — сразу нужный раздел, если он назван."""
        text = normalize_text(raw)
        uri, label = "ms-settings:", "параметры Windows"
        for keys, page, name in self._SETTINGS_PAGES:
            if any(key in text for key in keys):
                uri, label = page, name
                break
        try:
            os.startfile(uri)  # noqa: S606 — Windows-only API
            return f"Открываю {label}."
        except OSError as exc:
            log(f"Не удалось открыть настройки ({uri}): {exc}", "error")
            return "Не удалось открыть настройки, сэр."

    # ---------------- РАБОЧИЙ СТОЛ ----------------
    @staticmethod
    def show_desktop() -> str:
        """Сворачивает все окна — то же, что Win+D, но без нажатия клавиш."""
        try:
            import win32con
            import win32gui
        except ImportError:
            return "Нужен pywin32: pip install pywin32"
        hidden = []

        def collect(hwnd, _):
            if win32gui.IsWindowVisible(hwnd) and win32gui.GetWindowText(hwnd).strip():
                win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
                hidden.append(hwnd)

        try:
            win32gui.EnumWindows(collect, None)
        except Exception as exc:  # noqa: BLE001
            _fail("рабочий стол", f"Не удалось свернуть окна: {exc}")
            return "Не удалось свернуть окна, сэр."
        return "Свернул все окна." if hidden else "Открытых окон нет, сэр."

    # ---------------- ИНТЕРНЕТ И КУРСЫ ----------------
    @staticmethod
    def check_internet() -> str:
        """Проверяет связь тремя адресами: один недоступный сервер — не приговор."""
        for host, port in (("1.1.1.1", 53), ("8.8.8.8", 53), ("ya.ru", 443)):
            try:
                with socket.create_connection((host, port), timeout=1.5):
                    return "Интернет работает, сэр."
            except OSError:
                continue
        return "Интернета нет — проверьте подключение, сэр."

    # ---------------- УВЕДОМЛЕНИЯ ----------------
    @staticmethod
    def notify(title: str, message: str) -> bool:
        """Всплывающее уведомление Windows без сторонних библиотек."""
        script = (
            "Add-Type -AssemblyName System.Windows.Forms;"
            "$n = New-Object System.Windows.Forms.NotifyIcon;"
            "$n.Icon = [System.Drawing.SystemIcons]::Information;"
            "$n.Visible = $true;"
            f"$n.ShowBalloonTip(8000, '{_ps_escape(title)}', "
            f"'{_ps_escape(message)}', [System.Windows.Forms.ToolTipIcon]::Info);"
            "Start-Sleep -Seconds 9; $n.Dispose();"
        )
        try:
            subprocess.Popen(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return True
        except Exception as exc:  # noqa: BLE001
            _fail("уведомление", f"Не удалось показать уведомление: {exc}")
            return False
