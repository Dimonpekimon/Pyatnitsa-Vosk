# -*- coding: utf-8 -*-
"""Telegram-бот Пятницы.

Позволяет отдавать команды ассистенту с телефона и получать ответы текстом.
Скриншот экрана приходит картинкой, а не путём к файлу: рядом с ней Пятница
пишет, что сейчас запущено на компьютере.
Работает в отдельном потоке, чтобы не мешать голосовому циклу.

Включение: в ``pyatnitsa_settings.json`` задайте::

    "TELEGRAM_ENABLED": true,
    "TELEGRAM_TOKEN": "123456:ABC...",
    "TELEGRAM_ALLOWED_USERS": [123456789]   // свой числовой Telegram ID

Список ``TELEGRAM_ALLOWED_USERS`` обязателен: пустой список означает «никому»
(доступ по умолчанию закрыт), и бот с таким списком не запускается.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from pathlib import Path

import config
from utils import log

try:
    from telegram import Update
    from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes, MessageHandler, filters
    HAS_TELEGRAM = True
except ImportError:
    HAS_TELEGRAM = False


#: Лимит Telegram — 4096 символов; берём с запасом.
TELEGRAM_MAX_MESSAGE_LEN = 4000

#: Лимит подписи к фотографии — 1024 символа. Длинный текст к снимку
#: не прикрепить, поэтому он уходит отдельным сообщением.
TELEGRAM_MAX_CAPTION_LEN = 1024

#: Telegram принимает фотографию не больше 10 МБ. Снимок трёх мониторов в PNG
#: легко перебирает этот предел, поэтому крупные файлы сжимаются заранее.
TELEGRAM_PHOTO_LIMIT_BYTES = 10 * 1024 * 1024
#: Выше этого размера сжимаем сразу: 10 МБ — уже отказ, а не «на грани».
TELEGRAM_PHOTO_SOFT_LIMIT = 6 * 1024 * 1024
#: Длинная сторона сжатого снимка: текст на экране остаётся читаемым.
TELEGRAM_PHOTO_MAX_SIDE = 2560

#: Документ ботом — не больше 50 МБ (лимит Bot API).
TELEGRAM_DOCUMENT_LIMIT_BYTES = 50 * 1024 * 1024

#: Как часто сторож проверяет, жив ли бот. Падение замечается не мгновенно,
#: зато проверка ничего не стоит: раз в полминуты один is_alive().
WATCHDOG_SEC = 30.0

#: Пауза перед повторным подъёмом бота. Растёт: при недоступной сети (а
#: api.telegram.org регулярно не отвечает) не хочется молотить в журнал
#: каждые пять секунд всю ночь.
RESTART_DELAYS = (5.0, 15.0, 60.0, 300.0)


class _BridgeLogHandler(logging.Handler):
    """Проводник логов python-telegram-bot и httpx в журнал Пятницы.

    Без него причина сбоя терялась: PTB пишет свои ошибки в stderr, а в
    фоновом режиме stderr — это DEVNULL. В журнале оставалась строка
    «Telegram-бот остановлен: httpx.ConnectError:» без единой подсказки.
    """

    def emit(self, record: logging.LogRecord) -> None:
        try:
            level = "error" if record.levelno >= logging.ERROR else "warn"
            log(f"[telegram] {record.getMessage()}", level)
        except Exception:  # noqa: BLE001 — логгер не имеет права падать
            pass


_LOGGING_ATTACHED = False


def _attach_logging() -> None:
    """Один раз подключает пересылку логов PTB/httpx в наш журнал."""
    global _LOGGING_ATTACHED
    if _LOGGING_ATTACHED:
        return
    handler = _BridgeLogHandler()
    handler.setLevel(logging.WARNING)
    for name in ("telegram", "telegram.ext", "httpx", "httpcore"):
        logger = logging.getLogger(name)
        if not any(isinstance(item, _BridgeLogHandler) for item in logger.handlers):
            logger.addHandler(handler)
        # Уровень не поднимаем: если пользователь включил VERBOSE, его выбор.
        if logger.level == logging.NOTSET or logger.level > logging.WARNING:
            logger.setLevel(logging.WARNING)
    _LOGGING_ATTACHED = True


def prepare_photo(path) -> tuple:
    """Готовит файл к отправке: ``(путь, временный ли он)``.

    Слишком крупный снимок пересохраняется в JPEG во временную папку —
    оригинал в «Скриншотах Пятницы» остаётся нетронутым. Если сжать нечем
    (нет Pillow) или не получилось, отправляем как есть: Telegram сам
    откажет, а текст ответа всё равно дойдёт.
    """
    path = Path(path)
    try:
        size = path.stat().st_size
    except OSError:
        return path, False
    if size <= TELEGRAM_PHOTO_SOFT_LIMIT:
        return path, False
    try:
        import tempfile

        from PIL import Image

        descriptor, name = tempfile.mkstemp(suffix=".jpg", prefix="pyatnitsa_tg_")
        os.close(descriptor)
        temporary = Path(name)
        try:
            with Image.open(path) as image:
                image = image.convert("RGB")
                image.thumbnail((TELEGRAM_PHOTO_MAX_SIDE, TELEGRAM_PHOTO_MAX_SIDE))
                image.save(temporary, "JPEG", quality=85, optimize=True)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
        compressed = temporary.stat().st_size
        log(f"Снимок сжат для Telegram: {size // 1024} -> "
            f"{compressed // 1024} КБ.", "debug")
        if compressed > TELEGRAM_PHOTO_LIMIT_BYTES:
            # Не молчим: иначе «фото не пришло» будет выглядеть поломкой бота.
            log("Сжатый снимок всё ещё больше лимита Telegram — отправляю как есть.",
                "warn")
        return temporary, True
    except Exception as exc:  # noqa: BLE001
        log(f"Не удалось сжать снимок для Telegram: {exc}", "warn")
        return path, False


def normalize_result(result) -> tuple:
    """Приводит ответ обработчика к виду ``(текст, [файлы])``.

    Обычный ответ — строка. Ядро для снимка экрана отдаёт пару
    «текст + файлы», чтобы картинка ушла вложением, а не путём к файлу
    в тексте.
    """
    if (isinstance(result, tuple) and len(result) == 2
            and isinstance(result[1], (list, tuple, set))):
        text, attachments = result
        files = [Path(item) for item in attachments if item]
        return ("" if text is None else str(text)), files
    if result is None:
        return "", []
    return str(result), []


def split_message(text: str, limit: int = TELEGRAM_MAX_MESSAGE_LEN) -> list[str]:
    """Делит длинный ответ на части не длиннее ``limit`` символов.

    Режет по последнему переводу строки или пробелу в окне, чтобы не рвать
    слова; если разрыва нет — режет жёстко по границе. Срез строки в Python
    идёт по code points, поэтому Unicode (кириллица, эмодзи) не ломается.
    Склейка частей даёт исходный текст.
    """
    if limit < 1:
        raise ValueError("limit must be positive")
    text = "" if text is None else str(text)
    if len(text) <= limit:
        return [text]

    parts: list[str] = []
    start = 0
    total = len(text)
    while start < total:
        end = min(start + limit, total)
        if end < total:
            boundary = max(text.rfind("\n", start, end), text.rfind(" ", start, end))
            if boundary > start:
                end = boundary + 1  # разделитель остаётся в конце части
        parts.append(text[start:end])
        start = end
    return parts


class TelegramBridge:
    """Мост между Telegram и ядром Пятницы."""

    def __init__(self, handler, status_provider=None, reset_callback=None):
        self.handler = handler                 # callable(text) -> str
        self.status_provider = status_provider  # callable() -> str
        self.reset_callback = reset_callback    # callable() -> None
        self.token = config.TELEGRAM_TOKEN
        self.allowed_users = self._parse_allowed_users(config.TELEGRAM_ALLOWED_USERS)
        self._app = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._chats: set = set()
        # Сторож и его состояние: бот с телефона нужен постоянно, а падение
        # сетевого потока раньше оставалось незамеченным до перезапуска.
        self._closing = threading.Event()
        self._watchdog: threading.Thread | None = None
        self._failures = 0
        self._watchdog_lock = threading.Lock()

    # ------------------------------------------------------------------
    @staticmethod
    def _parse_allowed_users(raw) -> set:
        """Оставляет только положительные целочисленные Telegram ID.

        Принимает ``int`` и строки из цифр; ``bool`` (подкласс ``int``) и любые
        нечисловые либо неположительные значения молча отбрасываются.
        """
        allowed: set = set()
        for item in raw or []:
            if isinstance(item, bool):
                continue
            if isinstance(item, int):
                value = item
            elif isinstance(item, str) and item.strip().isascii() and item.strip().isdigit():
                value = int(item.strip())
            else:
                continue
            if value > 0:
                allowed.add(value)
        return allowed

    # ------------------------------------------------------------------
    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _is_allowed(self, update: Update) -> bool:
        """Доступ только для явно перечисленных ID; пустой список — никому."""
        user = update.effective_user
        if not user or not self.allowed_users:
            return False
        return user.id in self.allowed_users

    # ------------------------------------------------------------------
    async def _reply(self, update: Update, text: str) -> None:
        """Отправляет ответ, разбивая его на части в пределах лимита Telegram.

        Сбой сети при отправке не должен уходить наверх: иначе одна
        неотправленная реплика обрывала обработчик, и телефон замолкал до
        перезапуска.
        """
        for part in split_message(text):
            try:
                await update.message.reply_text(part)
            except Exception as exc:  # noqa: BLE001
                log(f"Не удалось отправить сообщение в Telegram: {exc!r}", "error")
                return

    async def _send_photos(self, update: Update, photos, caption: str = "") -> bool:
        """Отправляет файлы фотографиями. True — если подпись ушла с первой.

        Файл может исчезнуть между снимком и отправкой (человек убрал его
        руками), поэтому отсутствие файла — не ошибка команды: текст всё
        равно дойдёт отдельным сообщением.
        """
        sent_caption = False
        for index, path in enumerate(photos):
            part_caption = caption if index == 0 and caption else None
            prepared, temporary = prepare_photo(path)
            try:
                with open(prepared, "rb") as handle:
                    await update.message.reply_photo(photo=handle, caption=part_caption)
                if part_caption:
                    sent_caption = True
            except FileNotFoundError:
                log(f"Файл для Telegram не найден: {path}", "warn")
            except Exception as exc:  # noqa: BLE001
                log(f"Не удалось отправить файл в Telegram: {exc}", "error")
            finally:
                if temporary:
                    prepared.unlink(missing_ok=True)
        return sent_caption

    async def _deliver(self, update: Update, text: str, photos=()) -> None:
        """Отправляет ответ: снимки вложением, текст — подписью или сообщением."""
        photos = list(photos)
        if photos:
            caption = text if len(text) <= TELEGRAM_MAX_CAPTION_LEN else ""
            try:
                await update.message.chat.send_action("upload_photo")
            except Exception:  # noqa: BLE001
                pass
            if await self._send_photos(update, photos, caption):
                return
        await self._reply(update, text or "Готово, сэр.")

    async def _run_command(self, update: Update, text: str) -> None:
        """Общий путь для текста и команд: выполнить и отправить результат."""
        try:
            await update.message.chat.send_action("typing")
            # Команды ассистента синхронные — уводим их в отдельный поток.
            result = await asyncio.to_thread(self.handler, text)
        except Exception as exc:  # noqa: BLE001
            log(f"Ошибка обработки сообщения Telegram: {exc}", "error")
            await self._reply(update, "Произошла ошибка при обработке команды, сэр.")
            return
        reply, photos = normalize_result(result)
        try:
            await self._deliver(update, reply, photos)
        except Exception as exc:  # noqa: BLE001
            # Ответ уже готов, потерялась только доставка. Раньше исключение
            # уходило в PTB, и снаружи это выглядело как «бот перестал
            # отвечать» — без единой строки в журнале Пятницы.
            log(f"Ответ не доставлен в Telegram: {exc!r}", "error")

    async def _cmd_start(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_allowed(update):
            await update.message.reply_text("Извините, доступ ограничен.")
            return
        self._chats.add(update.effective_chat.id)
        await update.message.reply_text(
            f"{config.ASSISTANT_NAME} на связи, сэр. Пишите команду обычным текстом — "
            "например «погода в Москве», «громче», «напомни через 10 минут позвонить маме».\n\n"
            "Команды: /screen — снимок экрана и что запущено, /running — только список "
            "запущенного, /status — состояние систем, /reset — очистить историю диалога."
        )

    async def _cmd_status(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_allowed(update):
            return
        if callable(self.status_provider):
            # Синхронный поставщик статуса — уводим его в отдельный поток.
            text = await asyncio.to_thread(self.status_provider)
        else:
            text = "Нет данных."
        await self._reply(update, text)

    async def _cmd_reset(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_allowed(update):
            return
        if callable(self.reset_callback):
            # Синхронный сброс истории — уводим его в отдельный поток.
            await asyncio.to_thread(self.reset_callback)
        await update.message.reply_text("История диалога очищена, сэр.")

    async def _on_message(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        if not update.message or not update.message.text:
            return
        if not self._is_allowed(update):
            await update.message.reply_text("Извините, доступ ограничен.")
            return

        self._chats.add(update.effective_chat.id)
        await self._run_command(update, update.message.text.strip())

    async def _cmd_screen(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        """Снимок экрана с отчётом о запущенном — одной командой."""
        if not self._is_allowed(update):
            return
        self._chats.add(update.effective_chat.id)
        await self._run_command(update, "сделай скриншот")

    async def _cmd_running(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        """Что запущено — без снимка, только список."""
        if not self._is_allowed(update):
            return
        self._chats.add(update.effective_chat.id)
        await self._run_command(update, "что сейчас запущено")

    # ------------------------------------------------------------------
    def start(self) -> bool:
        if not config.TELEGRAM_ENABLED:
            return False
        if not HAS_TELEGRAM:
            log("python-telegram-bot не установлен: pip install python-telegram-bot", "warn")
            return False
        if not self.token:
            log("Не задан TELEGRAM_TOKEN — бот не запущен.", "warn")
            return False
        if not self.allowed_users:
            log(
                "Не задан TELEGRAM_ALLOWED_USERS — бот не запущен: доступ закрыт "
                "по умолчанию. Укажите свой числовой Telegram ID в pyatnitsa_settings.json.",
                "warn",
            )
            return False
        if self.running:
            return True

        _attach_logging()
        self._closing.clear()
        self._failures = 0
        self._start_worker()
        self._start_watchdog()
        return True

    def _start_worker(self) -> None:
        """Поднимает поток с событийным циклом бота."""
        self._thread = threading.Thread(target=self._run, name="telegram", daemon=True)
        self._thread.start()

    def _start_watchdog(self) -> None:
        """Запускает сторожа один раз: он поднимает бота после падения."""
        with self._watchdog_lock:
            if self._watchdog is not None and self._watchdog.is_alive():
                return
            self._watchdog = threading.Thread(target=self._watch, name="telegram-watch",
                                              daemon=True)
            self._watchdog.start()

    def _watch(self) -> None:
        """Следит за ботом: упал — поднимает заново с растущей паузой."""
        while not self._closing.wait(WATCHDOG_SEC):
            if not config.TELEGRAM_ENABLED:
                return
            if self.running:
                self._failures = 0
                continue
            delay = RESTART_DELAYS[min(self._failures, len(RESTART_DELAYS) - 1)]
            self._failures += 1
            log(f"Telegram-бот не работает — поднимаю заново через {delay:g} с "
                f"(попытка {self._failures}).", "warn")
            if self._closing.wait(delay):
                return
            if self._closing.is_set() or self.running:
                return
            self._start_worker()

    def _loop_error(self, _loop, context) -> None:
        """Необработанная ошибка в цикле бота — в наш журнал, с причиной."""
        message = str(context.get("message") or "ошибка событийного цикла")
        error = context.get("exception")
        log(f"Telegram: {message}" + (f" — {error!r}" if error else ""), "warn")

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        loop.set_exception_handler(self._loop_error)
        app = None
        try:
            app = ApplicationBuilder().token(self.token).build()
            self._app = app
            app.add_handler(CommandHandler("start", self._cmd_start))
            app.add_handler(CommandHandler("help", self._cmd_start))
            app.add_handler(CommandHandler("status", self._cmd_status))
            app.add_handler(CommandHandler("reset", self._cmd_reset))
            # Снимок экрана и список запущенного: с телефона это быстрее,
            # чем вспоминать формулировку.
            for name in ("screen", "screenshot"):
                app.add_handler(CommandHandler(name, self._cmd_screen))
            for name in ("running", "processes"):
                app.add_handler(CommandHandler(name, self._cmd_running))
            app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self._on_message))

            async def bootstrap():
                await app.initialize()
                await app.start()
                await app.updater.start_polling(drop_pending_updates=True)
                log("Telegram-бот запущен.", "info")

            loop.run_until_complete(bootstrap())
            loop.run_forever()
        except Exception as exc:  # noqa: BLE001
            # repr, а не str: у сетевых ошибок сообщение часто пустое, и в
            # журнале оставалось «остановлен: httpx.ConnectError:» без причины.
            log(f"Telegram-бот остановлен: {exc!r}", "error")
        finally:
            self._app = None
            # Цикл больше не рабочий: send_photo и broadcast должны честно
            # сказать «некуда», а не ждать мёртвый цикл.
            self._loop = None
            # Закрываем клиентские соединения: иначе каждый перезапуск
            # оставлял бы за собой открытый пул httpx.
            if app is not None and not loop.is_closed():
                try:
                    loop.run_until_complete(app.shutdown())
                except Exception:  # noqa: BLE001
                    pass
            try:
                loop.close()
            except Exception:  # noqa: BLE001
                pass

    def stop(self) -> None:
        """Гасит бота и сторожа. Безопасно при повторном вызове."""
        self._closing.set()
        app, loop = self._app, self._loop
        if loop is None or loop.is_closed():
            return

        if app is not None:
            async def shutdown():
                try:
                    if app.updater and app.updater.running:
                        await app.updater.stop()
                    await app.stop()
                    await app.shutdown()
                except Exception:  # noqa: BLE001
                    pass

            try:
                future = asyncio.run_coroutine_threadsafe(shutdown(), loop)
                future.result(timeout=10)
            except Exception:  # noqa: BLE001
                pass
        # Цикл останавливаем всегда: даже если приложение не собралось,
        # поток не должен остаться в run_forever.
        try:
            loop.call_soon_threadsafe(loop.stop)
        except RuntimeError:
            pass

    # ------------------------------------------------------------------
    def broadcast(self, text: str) -> None:
        """Отправляет сообщение во все чаты, которые писали боту."""
        app, loop = self._app, self._loop
        if not text or app is None or loop is None or loop.is_closed() or not self._chats:
            return

        async def send_all():
            for chat_id in list(self._chats):
                try:
                    await app.bot.send_message(chat_id=chat_id, text=text)
                except Exception as exc:  # noqa: BLE001
                    log(f"Не удалось отправить в чат {chat_id}: {exc}", "debug")

        try:
            asyncio.run_coroutine_threadsafe(send_all(), loop)
        except Exception:  # noqa: BLE001
            pass

    def send_text(self, text: str) -> bool:
        """Отправляет текст владельцу. True — дошло хотя бы до одного чата.

        Длинный текст режется на части по 4000 символов и уходит несколькими
        сообщениями: обрезать посередине слова нельзя, а Telegram больше 4096
        символов в одном сообщении не принимает.
        """
        body = str(text or "").strip()
        if not body:
            return False
        app, loop = self._app, self._loop
        if app is None or loop is None or loop.is_closed():
            return False
        targets = set(self._chats) or set(self.allowed_users)
        if not targets:
            return False
        parts = split_message(body)

        async def send_all() -> int:
            sent = 0
            for chat_id in sorted(targets):
                for part in parts:
                    try:
                        await app.bot.send_message(chat_id=chat_id, text=part)
                        sent += 1
                    except Exception as exc:  # noqa: BLE001
                        log(f"Не удалось отправить текст в чат {chat_id}: {exc}", "debug")
                        break
            return sent

        try:
            future = asyncio.run_coroutine_threadsafe(send_all(), loop)
            return int(future.result(timeout=30)) > 0
        except Exception as exc:  # noqa: BLE001
            log(f"Текст в Telegram не отправлен: {exc}", "error")
            return False

    def send_document(self, path, caption: str = "") -> bool:
        """Отправляет файл владельцу. True — дошло хотя бы до одного чата.

        Лимит Bot API — 50 МБ на документ. Проверяем существование и размер до
        отправки: иначе пользователь получал бы «отправила», а в чате тишина.
        """
        if not path:
            return False
        document = Path(path)
        try:
            if not document.exists() or not document.is_file():
                return False
            size = document.stat().st_size
        except OSError as exc:
            log(f"Файл для Telegram недоступен: {exc}", "warn")
            return False
        if size > TELEGRAM_DOCUMENT_LIMIT_BYTES:
            log(f"Файл {document.name} больше 50 МБ — Telegram его не примет.", "warn")
            return False
        app, loop = self._app, self._loop
        if app is None or loop is None or loop.is_closed():
            return False
        targets = set(self._chats) or set(self.allowed_users)
        if not targets:
            return False
        trimmed_caption = (caption or "")[:TELEGRAM_MAX_CAPTION_LEN] or None

        async def send_all() -> int:
            sent = 0
            for chat_id in sorted(targets):
                try:
                    with open(document, "rb") as handle:
                        await app.bot.send_document(chat_id=chat_id, document=handle,
                                                    caption=trimmed_caption)
                    sent += 1
                except Exception as exc:  # noqa: BLE001
                    log(f"Не удалось отправить файл в чат {chat_id}: {exc}", "debug")
            return sent

        try:
            future = asyncio.run_coroutine_threadsafe(send_all(), loop)
            return int(future.result(timeout=60)) > 0
        except Exception as exc:  # noqa: BLE001
            log(f"Файл в Telegram не отправлен: {exc}", "error")
            return False

    def send_photo(self, path, caption: str = "") -> int:
        """Отправляет снимок в чат владельца.

        Адресат — чаты, которые писали боту в этом запуске, а если таких ещё
        нет (бот только поднялся), то разрешённые ID из настроек: для личной
        переписки chat_id совпадает с id пользователя, и снимок доходит без
        «напишите боту сначала».

        Возвращает число чатов, куда снимок ушёл. Ноль означает «отправлять
        некуда»: бот выключен или доступ никому не выдан — решение, что
        сказать человеку, остаётся за вызывающим.
        """
        app, loop = self._app, self._loop
        if not path or app is None or loop is None or loop.is_closed():
            return 0
        targets = set(self._chats) or set(self.allowed_users)
        if not targets:
            return 0

        async def send_all() -> int:
            sent = 0
            prepared, temporary = prepare_photo(path)
            try:
                for chat_id in sorted(targets):
                    try:
                        with open(prepared, "rb") as handle:
                            await app.bot.send_photo(chat_id=chat_id, photo=handle,
                                                     caption=caption or None)
                        sent += 1
                    except Exception as exc:  # noqa: BLE001
                        log(f"Не удалось отправить снимок в чат {chat_id}: {exc}", "debug")
            finally:
                if temporary:
                    prepared.unlink(missing_ok=True)
            return sent

        try:
            future = asyncio.run_coroutine_threadsafe(send_all(), loop)
            return int(future.result(timeout=30))
        except Exception as exc:  # noqa: BLE001
            log(f"Снимок в Telegram не отправлен: {exc}", "error")
            return 0
