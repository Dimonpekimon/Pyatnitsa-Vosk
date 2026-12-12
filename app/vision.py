# -*- coding: utf-8 -*-
"""«Зрение» Пятницаа: скриншот, распознавание текста и анализ изображения.

Распознавание текста делегируется платформенному слою: на Windows это
встроенный движок ``Windows.Media.Ocr``, на Linux — ``pytesseract``. Запасной
вариант в обоих случаях — ``pytesseract`` (см. ``platform_layer``).

Анализ картинки целиком (а не только текста) идёт через мультимодальную
модель Gemini — она задаётся в настройке ``GEMINI_VISION_MODEL``.

.. note::
   Импорт ``winrt`` по-прежнему делается ПОСЛЕ инициализации распознавателя.
   Раньше обратный порядок ронял загрузку faster-whisper сегфолтом; сейчас
   распознавание работает на Vosk, но ядро всё равно вызывает
   ``Pyatnitsa._warm_recognizer()`` перед любым обращением к OCR — так первая
   команда не ждёт загрузку модели.
"""

from __future__ import annotations

from pathlib import Path

import config
from brain import BrainUnavailable
from platform_layer import get_platform
from utils import log

# Подсказки по установке OCR — разные для разных ОС.
_OCR_HINT_WINDOWS = (
    "установите компонент Windows OCR "
    "(pip install winrt-Windows.Media.Ocr winrt-Windows.Storage "
    "winrt-Windows.Storage.Streams winrt-Windows.Graphics.Imaging "
    "winrt-Windows.Globalization winrt-Windows.Foundation)"
)
_OCR_HINT_LINUX = (
    "установите tesseract и его русский языковой пакет "
    "(Arch: sudo pacman -S tesseract tesseract-data-rus; "
    "Debian/Ubuntu: sudo apt install tesseract-ocr tesseract-ocr-rus), "
    "затем pip install pytesseract"
)


def _ocr_hint() -> str:
    """Текст-подсказка про установку OCR для текущей платформы."""
    if get_platform().name == "windows":
        return _OCR_HINT_WINDOWS
    return _OCR_HINT_LINUX


class Vision:
    def __init__(self, actions, brain):
        self.actions = actions
        self.brain = brain
        # Последний снимок: его забирает Telegram, чтобы отправить картинку
        # вместе с описанием. Голос этот путь не использует.
        self.last_path: Path | None = None

    # ------------------------------------------------------------------
    def capture(self) -> Path | None:
        path = self.actions.screenshot(prefix="Vision")
        self.last_path = path
        return path

    # ------------------------------------------------------------------
    #  OCR
    # ------------------------------------------------------------------
    def ocr(self, image_path: Path) -> str:
        """Распознаёт текст на изображении. Пустая строка, если не получилось."""
        try:
            return get_platform().ocr.recognize(Path(image_path))
        except Exception as exc:  # noqa: BLE001
            log(f"Распознавание текста не сработало: {exc}", "debug")
            return ""

    # ------------------------------------------------------------------
    #  Публичные сценарии
    # ------------------------------------------------------------------
    def read_screen_text(self) -> str:
        """«Пятница, прочитай, что на экране»."""
        path = self.capture()
        if path is None:
            return "Не удалось сделать скриншот — установите Pillow: pip install pillow"

        text = self.ocr(path)
        if text:
            return f"На экране написано: {text[:700]}"

        if not (config.FEATURES["windows_ocr"] or config.FEATURES["pytesseract"]):
            return (f"Распознавание текста недоступно: {_ocr_hint()}. "
                    "А сказать «что на экране» — я разберу картинку целиком.")
        return "Не нашёл текст на экране, сэр."

    def analyze(self, question: str = "") -> str:
        """Анализирует текущий экран и отвечает на вопрос по нему."""
        question = (question or "").strip() or "Опиши кратко, что происходит на экране."
        path = self.capture()
        if path is None:
            return "Не удалось сделать скриншот — установите Pillow: pip install pillow"

        # 1. Полноценный анализ картинки мультимодальной моделью Gemini.
        if self.brain.vision_available():
            try:
                return self.brain.ask_with_image(question, path)
            except BrainUnavailable as exc:
                log(f"Анализ изображения не удался: {exc}", "warn")
            except Exception as exc:  # noqa: BLE001
                log(f"Анализ изображения не удался: {exc}", "warn")

        # 2. Иначе — распознаём текст и отдаём его обычной модели.
        text = self.ocr(path)
        if text:
            prompt = (f"Пользователь смотрит на свой экран. Текст с экрана:\n{text[:1500]}\n\n"
                      f"Вопрос: {question}")
            try:
                return self.brain.ask(prompt, remember=False)
            except BrainUnavailable as exc:
                return f"Не удалось разобрать экран: {exc.reason}. Текст с экрана: {text[:400]}"

        if config.GEMINI_VISION_MODEL:
            return (f"Скриншот сохранён в {path}. Модель "
                    f"«{config.GEMINI_VISION_MODEL}» сейчас недоступна: "
                    "проверьте ключ Gemini и интернет.")
        return (f"Скриншот сохранён в {path}, но текста на нём я не нашёл. "
                "Чтобы я мог описывать картинки, задайте GEMINI_VISION_MODEL "
                "(например «gemini-3.5-flash»).")
