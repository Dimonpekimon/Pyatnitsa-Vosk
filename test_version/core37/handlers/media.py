# -*- coding: utf-8 -*-
"""Экран, буфер обмена, заметки и медиа.

Часть класса ``Pyatnitsa``: методы-обработчики живут здесь, а сам класс
в ``pyatnitsa_core`` остаётся их наследником. Имена и сигнатуры не менялись.
"""

from __future__ import annotations

import re
from datetime import datetime

import config
from responses import ResponseBank
from utils import log, normalize_text, plural_ru

from .common import _MONTHS_GENITIVE, CHANNEL_TELEGRAM, CHANNEL_VOICE


class MediaHandlers:
    def _h_screenshot(self, _raw, _alias) -> str:
        """Сделать снимок экрана и сохранить его.

        Форма ответа зависит от канала: телефону отправляется картинка (путь
        к файлу на компьютере там бесполезен), голосу и окну — путь, потому
        что открыть файл можно только на самой машине.
        """
        path = self.actions.screenshot()
        if path is None:
            return "Не удалось сделать скриншот — установите Pillow: pip install pillow"
        if self.channel == CHANNEL_TELEGRAM:
            self._attachments.append(path)
            return self._screenshot_caption()
        return ResponseBank.get("screenshot", value=str(path))

    def _h_screenshot_send(self, _raw, _alias) -> str:
        """«Скинь скрин»: снять экран и отправить снимок в Telegram.

        Из Telegram картинка и так уходит вложением. Голосом и из окна
        отправляем сами — на телефон, в чат с ботом. Если бот выключен или
        ему ещё никто не писал, честно говорим путь к файлу.
        """
        path = self.actions.screenshot(prefix="Send")
        if path is None:
            return "Не удалось сделать скриншот — установите Pillow: pip install pillow"
        if self.channel == CHANNEL_TELEGRAM:
            self._attachments.append(path)
            return ResponseBank.get("screenshot_sent_telegram")
        sent = self.telegram.send_photo(path, caption=ResponseBank.get("screenshot_sent_caption"))
        if sent:
            return ResponseBank.get("screenshot_sent")
        return (f"{ResponseBank.get('screenshot_not_sent')} "
                f"Снимок сохранён: {path}")

    def _h_screen_report(self, _raw, _alias) -> str:
        """Снимок экрана плюс рассказ о том, что сейчас запущено."""
        report = self.actions.running_report(brief=self.channel == CHANNEL_VOICE)
        if self.channel != CHANNEL_TELEGRAM:
            # Голосу и окну картинка ничего не добавляет: экран и так перед
            # глазами, а читать вслух путь к файлу бессмысленно.
            return report
        path = self.actions.screenshot(prefix="Report")
        if path is not None:
            self._attachments.append(path)
        lead = ResponseBank.get("screen_report_lead")
        return f"{lead}\n\n{report}" if report else lead

    def _h_running_apps(self, _raw, _alias) -> str:
        """Только список запущенного, без снимка.

        Голосу — коротко (он это читает вслух), окну и телефону — полностью:
        там текст можно перечитать глазами.
        """
        return self.actions.running_report(brief=self.channel == CHANNEL_VOICE)

    def _h_read_screen(self, _raw, _alias) -> str:
        self._warm_recognizer()   # распознаватель поднимаем до OCR
        return self.vision.read_screen_text()

    def _h_analyze_screen(self, raw, _alias) -> str:
        self._warm_recognizer()   # распознаватель поднимаем до OCR
        question = self._strip_aliases(raw, ("посмотри на экран", "проанализируй экран",
                                             "что происходит на экране", "оцени экран",
                                             "что на экране", "что я делаю"))
        answer = self.vision.analyze(question)
        # Снимок уже сделан для анализа — с телефона полезно увидеть его же.
        if self.vision.last_path:
            self._attachments.append(self.vision.last_path)
        return answer

    def _h_note_add(self, raw, _alias) -> str:
        text = self._strip_aliases(raw, ("запиши заметку", "сделай заметку", "добавь заметку",
                                         "запиши в заметки", "запомни что", "запомни",
                                         "запиши"))
        if not text:
            return "Что записать, сэр?"
        try:
            config.NOTES_FILE.parent.mkdir(parents=True, exist_ok=True)
            with open(config.NOTES_FILE, "a", encoding="utf-8") as handle:
                handle.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M')}] {text}\n")
        except OSError as exc:
            log(f"Не удалось сохранить заметку: {exc}", "error")
            return "Не удалось сохранить заметку, сэр."
        return ResponseBank.get("note_saved")

    def _h_note_read(self, _raw, _alias) -> str:
        try:
            if not config.NOTES_FILE.exists():
                return ResponseBank.get("note_empty")
            content = config.NOTES_FILE.read_text(encoding="utf-8").strip()
        except OSError as exc:
            log(f"Не удалось прочитать заметки: {exc}", "error")
            return "Не удалось прочитать заметки, сэр."
        if not content:
            return ResponseBank.get("note_empty")
        lines = [line for line in content.splitlines() if line.strip()]
        return "Ваши заметки: " + "; ".join(lines[-5:])

    #: Служебные части фразы поиска. Длинные варианты идут первыми, иначе
    #: «найди в заметках» не снимется целиком.
    _NOTE_SEARCH_ALIASES = (
        "что я записывал про", "что я записывала про", "что я писал про",
        "что я писала про", "что я отмечал про", "что я отмечала про",
        "что у меня записано про", "что было в заметках про",
        "напомни что я писал про", "напомни что я записывал про",
        "вспомни что писал про", "вспомни что я писал про",
        "найди в заметках", "поищи в заметках", "поищи среди заметок",
        "найди в записях", "поиск по заметкам", "найди заметку про",
        "найди заметку", "покажи заметки про", "есть ли заметка про",
        "что я писал про", "что я записывал про")

    @staticmethod
    def _note_day(stamp: str) -> str:
        """«2026-11-12 10:00» -> «12 ноября». Не разобралось — как есть."""
        try:
            day, month = int(stamp[8:10]), int(stamp[5:7])
            return f"{day} {_MONTHS_GENITIVE[month - 1]}"
        except (ValueError, IndexError):
            return stamp

    def _h_note_search(self, raw, _alias) -> str:
        """Поиск по заметкам: «что я записывал про машину»."""
        query = self._strip_aliases(raw, self._NOTE_SEARCH_ALIASES)
        query = re.sub(r"^(?:про|о|об|обо|на|в|во)\s+", "", query).strip(" ,.-")
        if not query:
            return "Что искать в заметках, сэр?"
        if not config.NOTES_FILE.exists():
            return ResponseBank.get("note_empty")
        found = self.actions.search_notes(query)
        if not found:
            return f"Про «{query}» в заметках ничего нет, сэр."
        parts = []
        for stamp, text in found:
            short = text if len(text) <= 70 else text[:69].rstrip() + "…"
            parts.append(f"{self._note_day(stamp)} — {short}" if stamp else short)
        word = plural_ru(len(found), "заметку", "заметки", "заметок")
        return f"Нашла {len(found)} {word}: " + "; ".join(parts) + "."

    # ==================================================================
    #  ОБРАБОТЧИКИ: БУФЕР, МЕДИА, КОРЗИНА
    # ==================================================================
    def _h_clipboard_read(self, _raw, _alias) -> str:
        return self.actions.clipboard_get()

    def _h_clipboard_write(self, raw, _alias) -> str:
        text = self._strip_aliases(raw, ("скопируй текст", "положи в буфер",
                                         "запиши в буфер обмена", "скопируй"))
        if not text:
            return "Что скопировать, сэр?"
        return self.actions.clipboard_set(text)

    def _h_media_play(self, raw, alias) -> str:
        """«Включи музыку» — продолжить; «включи музыку рамштайн» — включить трек.

        Синоним команды короткий, поэтому название песни остаётся в остатке
        фразы. Если остаток — не другая команда («включи музыку погромче»),
        считаем его названием и открываем трек в браузере.
        """
        query = self._music_leftover(raw, alias)
        if query and self.match_intent(query)[0] is None:
            return self.actions.play_music(query)
        self.actions.media_key(config.VK_MEDIA_PLAY_PAUSE)
        return "Воспроизведение."

    @staticmethod
    def _music_leftover(raw: str, alias: str) -> str:
        """Что осталось от фразы после синонима: «включи музыку ду хаст» -> «ду хаст»."""
        text = normalize_text(raw)
        if alias:
            text = text.replace(normalize_text(alias), " ")
        words = [word for word in text.split()
                 if word not in ("пожалуйста", "плиз", "сэр", "мне", "пожалуй")]
        return " ".join(words).strip(" ,.-")

    def _h_media_pause(self, _raw, _alias) -> str:
        self.actions.media_key(config.VK_MEDIA_PLAY_PAUSE)
        return "Пауза."

    def _h_media_next(self, _raw, _alias) -> str:
        self.actions.media_key(config.VK_MEDIA_NEXT_TRACK)
        return "Следующий трек."

    def _h_media_prev(self, _raw, _alias) -> str:
        self.actions.media_key(config.VK_MEDIA_PREV_TRACK)
        return "Предыдущий трек."

    def _h_trash(self, _raw, _alias) -> str:
        return self.actions.empty_trash()

    # ==================================================================
    #  ОТПРАВКА В TELEGRAM
    # ==================================================================
    def _h_send_telegram(self, raw, _alias) -> str:
        """«Отправь в телеграм»: буфер, заметки или найденный файл.

        Мост работал в одну сторону — команды с телефона приходили, а наружу
        уходили только снимки экрана. Здесь источник выбирается по фразе, а
        отказ всегда объясняется: «не настроен», «некуда», «в буфере пусто».
        """
        if not self.telegram.running:
            return ("Телеграм не настроен, сэр: нет токена или списка "
                    "пользователей.")
        text = normalize_text(raw)
        if "заметк" in text:
            return self._send_notes_to_telegram()
        if "файл" in text:
            return self._send_file_to_telegram()
        return self._send_clipboard_to_telegram()

    def _send_clipboard_to_telegram(self) -> str:
        content = self.actions.clipboard_raw()
        if not content:
            return "В буфере пусто, сэр."
        if self.telegram.send_text(content):
            return "Отправила в Телеграм."
        return "Мне ещё никто не писал в Телеграм — отправлять некуда."

    def _send_notes_to_telegram(self) -> str:
        if not config.NOTES_FILE.exists():
            return ResponseBank.get("note_empty")
        try:
            content = config.NOTES_FILE.read_text(encoding="utf-8",
                                                  errors="replace").strip()
        except OSError as exc:
            log(f"Не удалось прочитать заметки: {exc}", "error")
            return "Не удалось прочитать заметки, сэр."
        if not content:
            return ResponseBank.get("note_empty")
        lines = [line for line in content.splitlines() if line.strip()]
        body = "\n".join(lines[-20:])
        if self.telegram.send_text(body):
            return f"Отправила в Телеграм {len(lines[-20:])} последних заметок."
        return "Мне ещё никто не писал в Телеграм — отправлять некуда."

    def _send_file_to_telegram(self) -> str:
        path = getattr(self, "_last_found_file", None)
        if not path:
            return ("Какой файл отправить, сэр? Сначала скажите "
                    "«найди файл …», а потом «отправь файл в телеграм».")
        if self.telegram.send_document(path):
            return "Отправила файл в Телеграм."
        return ("Не смогла отправить файл: он исчез или больше 50 МБ, сэр.")
