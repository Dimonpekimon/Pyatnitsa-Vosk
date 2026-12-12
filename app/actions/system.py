# -*- coding: utf-8 -*-
"""Питание, окна, громкость, яркость, железо и состояние системы.

Часть класса ``Actions`` (см. ``actions/__init__.py``): методы живут здесь,
а сам класс остаётся фасадом с теми же именами.
"""

from __future__ import annotations

import csv
import io
import os
import re
import shutil
import socket
from difflib import SequenceMatcher

import config
from platform_layer import get_platform
from platform_layer.base import POWER_DELAY_SEC
from utils import contains_word, human_duration, normalize_text, plural_ru

from .failures import note as _fail
from .platform_bridge import platform_call, platform_flag


class SystemMixin:
    # ---------------- ГРОМКОСТЬ ----------------
    def volume(self, direction: str = "up", step: float = 0.1,
               level: int | None = None) -> str:
        """Громкость: Core Audio на Windows, pactl на Linux.

        Проверка «есть ли pycaw» переехала в windows-адаптер: на Linux звук
        работает без pycaw, и общая логика не должна про него спрашивать.
        """
        return platform_call(get_platform().media.volume, direction, step, level)

    # ---------------- ЯРКОСТЬ ----------------
    def brightness(self, direction: str = "up", step: int = 10,
                   level: int | None = None) -> str:
        """Яркость: screen-brightness-control на Windows, brightnessctl на Linux."""
        return platform_call(get_platform().media.brightness, direction, step, level)

    # ---------------- ПИТАНИЕ ----------------
    def lock_screen(self) -> str:
        return platform_call(get_platform().power.lock_screen)

    def shutdown(self, delay: int = POWER_DELAY_SEC) -> str:
        """Выключает компьютер с задержкой — время передумать."""
        return platform_call(get_platform().power.shutdown, delay)

    def reboot(self, delay: int = POWER_DELAY_SEC, reason: str = "") -> str:
        """Перезагружает компьютер.

        ``reason`` — зачем перезагрузка («чтобы применились изменения»).
        Он звучит в ответе, чтобы человек слышал: его поняли правильно.
        """
        return platform_call(get_platform().power.reboot, delay, reason)

    def cancel_shutdown(self) -> str:
        return platform_call(get_platform().power.cancel_shutdown)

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
        """Выводит окно вперёд средствами платформы.

        В Windows это ``ShowWindow`` + ``SetForegroundWindow`` с обходом
        запрета на смену фокуса чужому потоку, в Linux — ``wmctrl``.
        """
        return platform_flag(get_platform().window_manager.activate, str(hwnd))

    def close_window(self) -> str:
        if platform_flag(get_platform().window_manager.close_active):
            return "Закрыл активное окно."
        return "Не удалось закрыть окно."

    def minimize_window(self) -> str:
        if platform_flag(get_platform().window_manager.minimize_active):
            return "Свернул окно."
        return "Не удалось свернуть окно."

    def maximize_window(self) -> str:
        if platform_flag(get_platform().window_manager.maximize_active):
            return "Развернул окно на весь экран."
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
        """Пары ``(дескриптор, заголовок)`` видимых окон в Z-порядке.

        Дескриптор нужен :meth:`focus_window`: по одному заголовку окно не
        активировать. Его формат знает только платформа — здесь он
        непрозрачен.
        """
        return get_platform().window_manager.handles()

    @classmethod
    def _window_titles(cls) -> list:
        """Заголовки видимых окон в Z-порядке: сверху активное."""
        return [title for _handle, title in cls._window_handles()]

    @staticmethod
    def foreground_title() -> str:
        """Заголовок активного окна. Пустая строка, если узнать не удалось."""
        return get_platform().window_manager.foreground_title()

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

    def running_processes(self) -> list:
        """Все процессы: [(имя_образа, экземпляров, память_КБ)]."""
        return get_platform().system.running_processes()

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
        """Очистка корзины штатными средствами платформы."""
        return platform_call(get_platform().system.empty_trash)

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
        """Заряд батареи через системный API."""
        return platform_call(get_platform().power.battery)

    @staticmethod
    def memory_usage() -> tuple:
        """Загрузка памяти числами: (процент, занято_ГБ, всего_ГБ).

        Отдельно от :meth:`memory`, потому что отчёту «что запущено» нужны
        числа, а голосовому ответу — готовая фраза. Нули означают «прочитать
        не удалось».
        """
        return get_platform().system.memory_usage()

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
        """Загрузка процессора в процентах. -1 — прочитать не удалось."""
        return get_platform().system.cpu_load(sample)

    @staticmethod
    def uptime_seconds() -> int:
        """Секунды с момента загрузки. 0 — прочитать не удалось."""
        return get_platform().system.uptime_seconds()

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
        return platform_call(get_platform().power.monitor_off)

    @staticmethod
    def sleep_mode(delay: float = 1.5) -> str:
        """Переводит компьютер в спящий режим.

        Усыпление откладывается на пару секунд в отдельном потоке: иначе
        машина засыпает раньше, чем ассистент успевает попрощаться, и ответ
        просто не звучит.
        """
        return platform_call(get_platform().power.sleep_mode, delay)

    def processor(self) -> str:
        """Имя процессора и число логических ядер.

        Имя берётся у платформы: в Windows это строка из реестра (ровно как в
        «Свойствах системы»), в Linux — ``model name`` из ``/proc/cpuinfo``.
        """
        name = re.sub(r"\s+", " ", get_platform().system.processor() or "").strip()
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
        """Открывает стандартную папку пользователя: «открой загрузки».

        Имена папок и способ открытия знает платформа: на Windows это
        ``Downloads``/``Pictures``, на Linux — ``$XDG_*_DIR`` и xdg-open.
        """
        return platform_call(get_platform().apps.open_common_folder, raw)

    # ---------------- НАСТРОЙКИ СИСТЕМЫ ----------------
    def open_settings(self, raw: str = "") -> str:
        """Открывает системные настройки — сразу нужный раздел, если он назван.

        Страницы «Параметров» Windows (``ms-settings:``) живут в
        ``platform_layer/windows/apps.py``: этот URI существует только в
        Windows, а на Linux свои приложения настроек.
        """
        return platform_call(get_platform().apps.open_settings, raw)

    # ---------------- РАБОЧИЙ СТОЛ ----------------
    @staticmethod
    def show_desktop() -> str:
        """Сворачивает все окна — то же, что Win+D, но без нажатия клавиш."""
        return platform_call(get_platform().window_manager.show_desktop)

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
        """Всплывающее уведомление системы."""
        return platform_flag(get_platform().notify.notify, title, message)
