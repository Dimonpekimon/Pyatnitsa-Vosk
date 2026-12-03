# -*- coding: utf-8 -*-
"""Снимок экрана, буфер обмена и мультимедийные клавиши.

Часть класса ``Actions`` (см. ``actions/__init__.py``): методы живут здесь,
а сам класс остаётся фасадом с теми же именами.
"""

from __future__ import annotations

import ctypes
import re
import threading
from collections import deque
from datetime import datetime
from pathlib import Path

import config
from utils import normalize_text, stem_ru

from .failures import note as _fail

#: Строка заметки: «[2026-11-12 10:00] текст». Заметки пишутся локальным
#: временем строкой, поэтому в datetime их не переводим — только показываем.
_NOTE_LINE_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2})\]\s*(.*)$")

#: Служебные слова запроса: «что я записывал про машину» -> «машину».
_NOTE_QUERY_STOPWORDS = {
    "что", "я", "про", "о", "об", "обо", "в", "во", "на", "по", "у", "меня",
    "записывал", "записывала", "писал", "писала", "заметках", "заметку",
    "заметки", "заметка", "записях", "записи", "поищи", "поиск", "найди",
    "есть", "ли", "записано", "отмечал", "отмечала", "вспомни", "покажи",
    "мне", "пожалуйста", "сэр", "напомни", "напомнить", "было", "был",
    "была", "были", "мой", "мои", "моих",
}

# =====================================================================
#  СНИМОК ЭКРАНА
# =====================================================================
#: Сколько ждём захват экрана. ``ImageGrab`` блокируется, когда рабочий стол
#: занят полноэкранной игрой или защищённой поверхностью, а снимок выполняется
#: под общей блокировкой команд: зависший захват останавливал и остальные
#: команды, включая «пока». Снаружи это выглядело как «ассистент умер».
SCREENSHOT_TIMEOUT_SEC = 10.0


class MediaMixin:
    # ---------------- МЕДИА ----------------
    def media_key(self, vk_code: int) -> None:
        try:
            user32 = ctypes.windll.user32
            user32.keybd_event(vk_code, 0, 0, 0)
            user32.keybd_event(vk_code, 0, 2, 0)
        except Exception as exc:  # noqa: BLE001
            _fail("медиа-клавиша", f"Ошибка медиа-клавиши: {exc}")

    # ---------------- СКРИНШОТ ----------------
    def screenshot(self, prefix: str = "Screenshot") -> Path | None:
        """Снимок всех экранов в файл. None — снять не удалось.

        Захват выполняется в отдельном потоке с ожиданием: ``ImageGrab``
        блокируется, когда рабочий стол занят полноэкранной игрой или
        защищённой поверхностью, а команда при этом держит общую блокировку.
        Зависший захват останавливал вообще всё — включая «пока»: снаружи это
        выглядело как «Пятница умерла». Лучше честно не снять снимок, чем
        заморозить ассистента.
        """
        if not config.FEATURES["PIL"]:
            return None
        # Таймаут и логгер берём из пакета, а не из этого модуля: тест
        # подменяет их через patch.object(actions, ...), и значение должно
        # читаться в момент вызова, а не при импорте.
        from . import SCREENSHOT_TIMEOUT_SEC, log
        try:
            config.SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            log(f"Папка скриншотов недоступна: {exc}", "error")
            return None
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = config.SCREENSHOT_DIR / f"Pyatnitsa_{prefix}_{stamp}.png"

        result: dict = {}

        def grab() -> None:
            try:
                self._grab_screen(path)
                result["ok"] = True
            except Exception as exc:  # noqa: BLE001
                result["error"] = exc

        worker = threading.Thread(target=grab, name="screenshot", daemon=True)
        worker.start()
        worker.join(SCREENSHOT_TIMEOUT_SEC)
        if worker.is_alive():
            log(f"Снимок экрана не успел за {SCREENSHOT_TIMEOUT_SEC:g} с "
                "(похоже, полноэкранная игра или защищённая поверхность)", "warn")
            return None
        if "error" in result:
            _fail("скриншот", f"Ошибка скриншота: {result['error']}")
            return None
        return path if result.get("ok") else None

    @staticmethod
    def _grab_screen(path: Path) -> None:
        """Собственно захват экрана. Отдельным методом — чтобы подменять в тестах."""
        from PIL import ImageGrab

        ImageGrab.grab(all_screens=True).save(path)

    # ---------------- БУФЕР ОБМЕНА ----------------
    def clipboard_get(self) -> str:
        if not config.FEATURES["pyperclip"]:
            return "Установите pyperclip: pip install pyperclip"
        try:
            import pyperclip
            content = (pyperclip.paste() or "").strip()
            if not content:
                return "Буфер обмена пуст."
            return f"В буфере обмена: {content[:300]}"
        except Exception as exc:  # noqa: BLE001
            _fail("буфер обмена", f"Ошибка чтения буфера: {exc}")
            return "Не удалось прочитать буфер обмена."

    def clipboard_set(self, text: str) -> str:
        if not config.FEATURES["pyperclip"]:
            return "Установите pyperclip: pip install pyperclip"
        try:
            import pyperclip
            pyperclip.copy(text)
            return "Скопировал в буфер обмена."
        except Exception as exc:  # noqa: BLE001
            _fail("буфер обмена", f"Ошибка записи буфера: {exc}")
            return "Не удалось записать в буфер обмена."

    def clipboard_raw(self) -> str:
        """Содержимое буфера как есть — без «В буфере обмена:» и обрезки.

        Нужно отправке в Telegram: там важен исходный текст, а не ответ
        ассистента. Пустая строка — буфер пуст или недоступен.
        """
        if not config.FEATURES["pyperclip"]:
            return ""
        try:
            import pyperclip
            return (pyperclip.paste() or "").strip()
        except Exception as exc:  # noqa: BLE001
            _fail("буфер обмена", f"Ошибка чтения буфера: {exc}")
            return ""

    # ---------------- ЗАМЕТКИ ----------------
    @staticmethod
    def note_query_words(query: str) -> list:
        """Значимые основы запроса: «что писал про шины» -> [«шин»]."""
        words = []
        for word in normalize_text(query).split():
            if len(word) < 3 or word in _NOTE_QUERY_STOPWORDS:
                continue
            stem = stem_ru(word)
            if stem not in words:
                words.append(stem)
        return words

    def search_notes(self, query: str, limit: int = 5) -> list:
        """Ищет заметки по словам с учётом падежей: [(дата, текст)].

        Читает файл построчно и не держит его целиком в памяти сверх нужного:
        заметки бывают на десять тысяч строк. Битая кодировка не роняет
        поиск — непонятные байты заменяются, остальные строки читаются.
        Возвращает до ``limit`` последних совпадений, новые первыми.

        Совпадение — по началу слова: основа всегда префикс слова («шины» ->
        «шин», поэтому «шинах» находится), а «машина» на запрос «шины» не
        попадается. Дешёвая проверка подстрокой отсеивает строки до разбора
        на слова: иначе десять тысяч строк разбирались бы целиком.
        """
        needles = self.note_query_words(query)
        if not needles:
            return []
        path = config.NOTES_FILE
        try:
            if not path.exists():
                return []
            raw = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            _fail("заметки", f"Не удалось прочитать заметки: {exc}")
            return []
        found: deque = deque(maxlen=max(1, int(limit)))
        word_re = re.compile(r"\w+", re.UNICODE)
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            lowered = line.lower().replace("ё", "е")
            if not all(needle in lowered for needle in needles):
                continue
            words = word_re.findall(lowered)
            if not all(any(word.startswith(needle) for word in words)
                       for needle in needles):
                continue
            match = _NOTE_LINE_RE.match(line)
            stamp, text = (match.group(1), match.group(2)) if match else ("", line)
            if text:
                found.append((stamp, text))
        # Файл читаем целиком, а помним только последние совпадения: показать
        # нужно свежие, а не первые из прошлого года.
        return list(reversed(found))
