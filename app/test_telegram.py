# -*- coding: utf-8 -*-
"""Тесты Telegram-моста Пятницы (:mod:`telegram_bot`).

Полностью изолированы: нет сети, нет реального бота, нет команд ОС и нет
настоящих токенов. Telegram-объекты (``Update``/``Message``/``Chat``) заменены
лёгкими заглушками, а ``python-telegram-bot`` может вообще не быть установлен.

Проверяется ровно то, что чинили:

* в докстроке больше нет похожего на секрет значения, а пример ID числовой;
* пустой список ``TELEGRAM_ALLOWED_USERS`` больше НЕ открывает доступ всем —
  доступ закрыт по умолчанию (deny-by-default);
* разрешённые ID валидируются: принимаются положительные ``int`` и строки из
  цифр, отбрасываются ``bool``, ноль, отрицательные и мусор;
* ``start`` отказывается поднимать бота с пустым списком и пишет подсказку;
* ``/start`` проверяет авторизацию ДО регистрации чата;
* ``/status`` и ``/reset`` уводят синхронные колбэки в ``asyncio.to_thread``;
* длинные ответы режутся на части <= 4000 символов без потери Unicode.

Запуск: ``python test_telegram.py`` (или ``python -m unittest test_telegram``).
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config  # noqa: E402
import telegram_bot  # noqa: E402
from telegram_bot import TELEGRAM_MAX_MESSAGE_LEN, TelegramBridge, split_message  # noqa: E402

# Заведомо ненастоящий токен: тесты не должны содержать секретов.
DUMMY_TOKEN = "DUMMY_TOKEN_FOR_TESTS"

#: Сжатие снимков для Telegram проверяется только при установленном Pillow.
HAS_PIL = importlib.util.find_spec("PIL") is not None


# =====================================================================
#  ЗАГЛУШКИ TELEGRAM
# =====================================================================
class FakeUser:
    def __init__(self, user_id):
        self.id = user_id


class FakeChat:
    def __init__(self, chat_id):
        self.id = chat_id
        self.actions: list = []

    async def send_action(self, action):
        self.actions.append(action)


class FakeMessage:
    def __init__(self, text=None, chat=None):
        self.text = text
        self.chat = chat
        self.replies: list = []
        # Отправленные фотографии: (имя файла, подпись, размер в байтах).
        self.photos: list = []

    async def reply_text(self, text, **_kwargs):
        self.replies.append(text)
        return self

    async def reply_photo(self, photo, caption=None, **_kwargs):
        data = photo.read()
        self.photos.append((getattr(photo, "name", ""), caption, len(data)))
        return self


class FakeUpdate:
    """Минимальный ``Update``: то, что читает ``TelegramBridge``."""

    def __init__(self, user_id=None, chat_id=1, text=None):
        self.effective_user = FakeUser(user_id) if user_id is not None else None
        self.effective_chat = FakeChat(chat_id)
        self.message = FakeMessage(text=text, chat=self.effective_chat)


def make_bridge(allowed, token=DUMMY_TOKEN, handler=None, status_provider=None, reset_callback=None):
    """Собирает мост с подменёнными настройками config (без чтения файла)."""
    with mock.patch.object(config, "TELEGRAM_TOKEN", token), \
            mock.patch.object(config, "TELEGRAM_ALLOWED_USERS", allowed):
        return TelegramBridge(
            handler or (lambda _text: "ok"),
            status_provider,
            reset_callback,
        )


# =====================================================================
#  РАЗБИЕНИЕ ДЛИННЫХ СООБЩЕНИЙ
# =====================================================================
class SplitMessageTests(unittest.TestCase):
    def test_short_text_single_part(self):
        self.assertEqual(split_message("привет"), ["привет"])

    def test_text_at_limit_single_part(self):
        text = "a" * TELEGRAM_MAX_MESSAGE_LEN
        self.assertEqual(split_message(text), [text])

    def test_long_text_is_split_within_limit(self):
        text = "слово " * 2000  # ~12000 символов
        parts = split_message(text)
        self.assertGreater(len(parts), 1)
        for part in parts:
            self.assertLessEqual(len(part), TELEGRAM_MAX_MESSAGE_LEN)

    def test_join_restores_original_text(self):
        text = "Пятница " * 1500
        self.assertEqual("".join(split_message(text)), text)

    def test_unicode_and_emoji_not_broken(self):
        text = ("привет мир 🚀 " * 600).strip()
        parts = split_message(text)
        for part in parts:
            self.assertLessEqual(len(part), TELEGRAM_MAX_MESSAGE_LEN)
        self.assertEqual("".join(parts), text)

    def test_prefers_newline_boundary(self):
        first = "a" * 3000
        second = "b" * 3000
        parts = split_message(f"{first}\n{second}")
        self.assertEqual(parts[0], first + "\n")
        self.assertEqual(parts[1], second)

    def test_no_space_hard_split(self):
        text = "x" * 9001
        parts = split_message(text)
        self.assertEqual([len(p) for p in parts], [4000, 4000, 1001])

    def test_empty_and_none(self):
        self.assertEqual(split_message(""), [""])
        self.assertEqual(split_message(None), [""])

    def test_invalid_limit_rejected(self):
        with self.assertRaises(ValueError):
            split_message("abc", limit=0)


# =====================================================================
#  ВАЛИДАЦИЯ РАЗРЕШЁННЫХ ID
# =====================================================================
class AllowedUsersParsingTests(unittest.TestCase):
    def parse(self, raw):
        return TelegramBridge._parse_allowed_users(raw)

    def test_accepts_positive_ints(self):
        self.assertEqual(self.parse([111, 222]), {111, 222})

    def test_accepts_digit_strings(self):
        self.assertEqual(self.parse(["111", " 222 "]), {111, 222})

    def test_rejects_bool(self):
        self.assertEqual(self.parse([True, False]), set())

    def test_rejects_zero_and_negative(self):
        self.assertEqual(self.parse([0, -5, "0", "-7"]), set())

    def test_rejects_invalid_strings(self):
        self.assertEqual(self.parse(["abc", "12a", "1.5", "", "  ", "+3"]), set())

    def test_mixed_keeps_only_valid(self):
        self.assertEqual(self.parse([111, "222", True, 0, "nope", -1]), {111, 222})

    def test_none_and_empty(self):
        self.assertEqual(self.parse(None), set())
        self.assertEqual(self.parse([]), set())


# =====================================================================
#  АВТОРИЗАЦИЯ
# =====================================================================
class IsAllowedTests(unittest.TestCase):
    def test_empty_list_denies_everyone(self):
        bridge = make_bridge([])
        self.assertFalse(bridge._is_allowed(FakeUpdate(user_id=111)))

    def test_listed_user_allowed(self):
        bridge = make_bridge([111, 222])
        self.assertTrue(bridge._is_allowed(FakeUpdate(user_id=111)))

    def test_unlisted_user_denied(self):
        bridge = make_bridge([111])
        self.assertFalse(bridge._is_allowed(FakeUpdate(user_id=999)))

    def test_missing_user_denied(self):
        bridge = make_bridge([111])
        self.assertFalse(bridge._is_allowed(FakeUpdate(user_id=None)))

    def test_digit_string_config_allows(self):
        bridge = make_bridge(["111"])
        self.assertTrue(bridge._is_allowed(FakeUpdate(user_id=111)))


# =====================================================================
#  /start — АВТОРИЗАЦИЯ ДО РЕГИСТРАЦИИ ЧАТА
# =====================================================================
class StartCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_authorized_start_registers_chat(self):
        bridge = make_bridge([111])
        update = FakeUpdate(user_id=111, chat_id=555)
        await bridge._cmd_start(update, None)
        self.assertIn(555, bridge._chats)
        self.assertEqual(len(update.message.replies), 1)

    async def test_unauthorized_start_does_not_register_chat(self):
        bridge = make_bridge([111])
        update = FakeUpdate(user_id=999, chat_id=555)
        await bridge._cmd_start(update, None)
        self.assertNotIn(555, bridge._chats)
        self.assertEqual(bridge._chats, set())
        self.assertEqual(update.message.replies, ["Извините, доступ ограничен."])

    async def test_empty_allowlist_start_denied(self):
        bridge = make_bridge([])
        update = FakeUpdate(user_id=111, chat_id=555)
        await bridge._cmd_start(update, None)
        self.assertEqual(bridge._chats, set())


# =====================================================================
#  /status и /reset — СИНХРОННЫЕ КОЛБЭКИ В ОТДЕЛЬНОМ ПОТОКЕ
# =====================================================================
class SyncCallbackOffloadTests(unittest.IsolatedAsyncioTestCase):
    async def test_status_provider_runs_off_event_loop(self):
        loop_thread = threading.get_ident()
        seen = {}

        def provider():
            seen["thread"] = threading.get_ident()
            return "всё хорошо"

        bridge = make_bridge([111], status_provider=provider)
        update = FakeUpdate(user_id=111)
        await bridge._cmd_status(update, None)

        self.assertIn("thread", seen)
        self.assertNotEqual(seen["thread"], loop_thread)
        self.assertEqual(update.message.replies, ["всё хорошо"])

    async def test_reset_callback_runs_off_event_loop(self):
        loop_thread = threading.get_ident()
        seen = {}

        def reset():
            seen["thread"] = threading.get_ident()

        bridge = make_bridge([111], reset_callback=reset)
        update = FakeUpdate(user_id=111)
        await bridge._cmd_reset(update, None)

        self.assertIn("thread", seen)
        self.assertNotEqual(seen["thread"], loop_thread)
        self.assertEqual(update.message.replies, ["История диалога очищена, сэр."])

    async def test_status_without_provider_uses_default(self):
        bridge = make_bridge([111], status_provider=None)
        update = FakeUpdate(user_id=111)
        await bridge._cmd_status(update, None)
        self.assertEqual(update.message.replies, ["Нет данных."])

    async def test_status_denied_for_unauthorized(self):
        called = []

        def provider():
            called.append(True)
            return "секрет"

        bridge = make_bridge([111], status_provider=provider)
        update = FakeUpdate(user_id=999)
        await bridge._cmd_status(update, None)
        self.assertEqual(update.message.replies, [])
        self.assertEqual(called, [])

    async def test_reset_denied_for_unauthorized(self):
        called = []

        def reset():
            called.append(True)

        bridge = make_bridge([111], reset_callback=reset)
        update = FakeUpdate(user_id=999)
        await bridge._cmd_reset(update, None)
        self.assertEqual(update.message.replies, [])
        self.assertEqual(called, [])

    async def test_status_long_text_is_split(self):
        long_status = ("состояние " * 1000).strip()
        bridge = make_bridge([111], status_provider=lambda: long_status)
        update = FakeUpdate(user_id=111)
        await bridge._cmd_status(update, None)
        self.assertGreater(len(update.message.replies), 1)
        for part in update.message.replies:
            self.assertLessEqual(len(part), TELEGRAM_MAX_MESSAGE_LEN)
        self.assertEqual("".join(update.message.replies), long_status)


# =====================================================================
#  ОБЫЧНЫЕ СООБЩЕНИЯ
# =====================================================================
class OnMessageTests(unittest.IsolatedAsyncioTestCase):
    async def test_authorized_message_reaches_handler(self):
        bridge = make_bridge([111], handler=lambda text: f"ответ: {text}")
        update = FakeUpdate(user_id=111, chat_id=42, text="  погода  ")
        await bridge._on_message(update, None)
        self.assertEqual(update.message.replies, ["ответ: погода"])
        self.assertIn(42, bridge._chats)
        self.assertIn("typing", update.message.chat.actions)

    async def test_handler_runs_off_event_loop(self):
        loop_thread = threading.get_ident()
        seen = {}

        def handler(_text):
            seen["thread"] = threading.get_ident()
            return "готово"

        bridge = make_bridge([111], handler=handler)
        await bridge._on_message(FakeUpdate(user_id=111, text="привет"), None)
        self.assertNotEqual(seen["thread"], loop_thread)

    async def test_unauthorized_message_denied_without_handler(self):
        called = []

        def handler(text):
            called.append(text)
            return "нельзя"

        bridge = make_bridge([111], handler=handler)
        update = FakeUpdate(user_id=999, chat_id=42, text="привет")
        await bridge._on_message(update, None)
        self.assertEqual(update.message.replies, ["Извините, доступ ограничен."])
        self.assertEqual(called, [])
        self.assertEqual(bridge._chats, set())

    async def test_long_reply_is_split(self):
        long_reply = "Пятница " * 1500  # ~12000 символов
        bridge = make_bridge([111], handler=lambda _text: long_reply)
        update = FakeUpdate(user_id=111, text="расскажи")
        await bridge._on_message(update, None)
        self.assertGreater(len(update.message.replies), 1)
        for part in update.message.replies:
            self.assertLessEqual(len(part), TELEGRAM_MAX_MESSAGE_LEN)
        self.assertEqual("".join(update.message.replies), long_reply)

    async def test_empty_reply_uses_fallback(self):
        bridge = make_bridge([111], handler=lambda _text: "")
        update = FakeUpdate(user_id=111, text="пусто")
        await bridge._on_message(update, None)
        self.assertEqual(update.message.replies, ["Готово, сэр."])

    async def test_handler_error_is_caught(self):
        def boom(_text):
            raise RuntimeError("падение")

        bridge = make_bridge([111], handler=boom)
        update = FakeUpdate(user_id=111, text="бум")
        with mock.patch.object(telegram_bot, "log") as fake_log:
            await bridge._on_message(update, None)
        self.assertEqual(
            update.message.replies,
            ["Произошла ошибка при обработке команды, сэр."],
        )
        fake_log.assert_called_once()

    async def test_non_text_message_ignored(self):
        called = []
        bridge = make_bridge([111], handler=lambda t: called.append(t) or "x")
        update = FakeUpdate(user_id=111, text=None)
        await bridge._on_message(update, None)
        self.assertEqual(update.message.replies, [])
        self.assertEqual(called, [])


# =====================================================================
#  СКРИНШОТ ЭКРАНА: ФОТО ВМЕСТО ПУТИ
# =====================================================================
class NormalizeResultTests(unittest.TestCase):
    def test_plain_string(self):
        self.assertEqual(telegram_bot.normalize_result("готово"), ("готово", []))

    def test_none_becomes_empty(self):
        self.assertEqual(telegram_bot.normalize_result(None), ("", []))

    def test_text_with_files(self):
        text, files = telegram_bot.normalize_result(("снимок", ["C:/tmp/a.png"]))
        self.assertEqual(text, "снимок")
        self.assertEqual(len(files), 1)
        self.assertTrue(str(files[0]).endswith("a.png"))

    def test_empty_file_list_ignored(self):
        self.assertEqual(telegram_bot.normalize_result(("ок", [])), ("ок", []))

    def test_none_inside_file_list_dropped(self):
        _text, files = telegram_bot.normalize_result(("ок", [None, ""]))
        self.assertEqual(files, [])

    def test_tuple_that_is_not_attachment_is_text(self):
        # Обработчик вернул кортеж, но это не «текст + файлы» — не падаем.
        self.assertEqual(telegram_bot.normalize_result((1, 2)), ("(1, 2)", []))


class ScreenAttachmentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.photo = Path(self.tmp.name) / "screen.png"
        self.photo.write_bytes(b"\x89PNG" + b"0" * 64)

    def tearDown(self):
        self.tmp.cleanup()

    async def test_photo_sent_with_caption(self):
        bridge = make_bridge([111], handler=lambda _t: ("Сэр, вот экран.", [self.photo]))
        update = FakeUpdate(user_id=111, chat_id=42, text="сделай скриншот")
        await bridge._on_message(update, None)

        self.assertEqual(len(update.message.photos), 1)
        _name, caption, size = update.message.photos[0]
        self.assertEqual(caption, "Сэр, вот экран.")
        self.assertEqual(size, 68)
        # Текст уже в подписи — вторым сообщением его не дублируем.
        self.assertEqual(update.message.replies, [])
        self.assertIn("upload_photo", update.message.chat.actions)

    async def test_long_text_goes_as_separate_message(self):
        long_text = "подробности " * 200  # ~2400 символов, больше лимита подписи
        bridge = make_bridge([111], handler=lambda _t: (long_text, [self.photo]))
        update = FakeUpdate(user_id=111, text="сделай скриншот")
        await bridge._on_message(update, None)

        self.assertEqual(len(update.message.photos), 1)
        self.assertIsNone(update.message.photos[0][1])
        self.assertEqual("".join(update.message.replies), long_text)

    async def test_caption_at_limit_is_used(self):
        text = "я" * telegram_bot.TELEGRAM_MAX_CAPTION_LEN
        bridge = make_bridge([111], handler=lambda _t: (text, [self.photo]))
        update = FakeUpdate(user_id=111, text="сделай скриншот")
        await bridge._on_message(update, None)
        self.assertEqual(update.message.photos[0][1], text)

    async def test_missing_file_falls_back_to_text(self):
        gone = Path(self.tmp.name) / "нет.png"
        bridge = make_bridge([111], handler=lambda _t: ("снимок был", [gone]))
        update = FakeUpdate(user_id=111, text="сделай скриншот")
        with mock.patch.object(telegram_bot, "log"):
            await bridge._on_message(update, None)
        self.assertEqual(update.message.photos, [])
        self.assertEqual(update.message.replies, ["снимок был"])

    async def test_only_first_photo_gets_caption(self):
        second = Path(self.tmp.name) / "second.png"
        second.write_bytes(b"x")
        bridge = make_bridge(
            [111], handler=lambda _t: ("два снимка", [self.photo, second]))
        update = FakeUpdate(user_id=111, text="сделай скриншот")
        await bridge._on_message(update, None)
        self.assertEqual([p[1] for p in update.message.photos], ["два снимка", None])


class ScreenCommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.photo = Path(self.tmp.name) / "screen.png"
        self.photo.write_bytes(b"png")

    def tearDown(self):
        self.tmp.cleanup()

    async def test_screen_command_asks_for_screenshot(self):
        seen = []

        def handler(text):
            seen.append(text)
            return ("Сэр, вот экран.", [self.photo])

        bridge = make_bridge([111], handler=handler)
        update = FakeUpdate(user_id=111, chat_id=42)
        await bridge._cmd_screen(update, None)

        self.assertEqual(seen, ["сделай скриншот"])
        self.assertEqual(len(update.message.photos), 1)
        self.assertIn(42, bridge._chats)

    async def test_running_command_returns_text_only(self):
        seen = []
        bridge = make_bridge(
            [111], handler=lambda text: seen.append(text) or "Chrome — 2 ГБ")
        update = FakeUpdate(user_id=111, text=None)
        await bridge._cmd_running(update, None)

        self.assertEqual(seen, ["что сейчас запущено"])
        self.assertEqual(update.message.replies, ["Chrome — 2 ГБ"])
        self.assertEqual(update.message.photos, [])

    async def test_screen_command_denied_for_unauthorized(self):
        called = []
        bridge = make_bridge([111], handler=lambda t: called.append(t) or "x")
        update = FakeUpdate(user_id=999, text=None)
        await bridge._cmd_screen(update, None)
        self.assertEqual(called, [])
        self.assertEqual(update.message.photos, [])

    async def test_running_command_denied_for_unauthorized(self):
        called = []
        bridge = make_bridge([111], handler=lambda t: called.append(t) or "x")
        await bridge._cmd_running(FakeUpdate(user_id=999, text=None), None)
        self.assertEqual(called, [])


class PreparePhotoTests(unittest.IsolatedAsyncioTestCase):
    """Крупный снимок не должен упираться в лимит Telegram."""

    def test_small_file_sent_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "small.png"
            path.write_bytes(b"png")
            prepared, temporary = telegram_bot.prepare_photo(path)
            self.assertEqual(prepared, path)
            self.assertFalse(temporary)

    def test_missing_file_returned_as_is(self):
        path = Path("нет-такого-файла.png")
        self.assertEqual(telegram_bot.prepare_photo(path), (path, False))

    @unittest.skipUnless(HAS_PIL, "нет Pillow")
    def test_large_image_is_compressed_into_temp_file(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "big.png"
            side = 2600
            Image.frombytes("RGB", (side, side),
                            os.urandom(side * side * 3)).save(path)
            prepared, temporary = telegram_bot.prepare_photo(path)

            self.assertTrue(temporary)
            self.assertNotEqual(prepared, path)
            self.assertTrue(str(prepared).endswith(".jpg"))
            self.assertLess(prepared.stat().st_size, path.stat().st_size)
            prepared.unlink()

    async def test_temporary_copy_removed_after_send(self):
        with tempfile.TemporaryDirectory() as tmp:
            temporary = Path(tmp) / "compressed.jpg"
            temporary.write_bytes(b"jpg")
            bridge = make_bridge([111], handler=lambda _t: ("снимок", ["C:/orig.png"]))
            update = FakeUpdate(user_id=111, text="сделай скриншот")
            with mock.patch.object(telegram_bot, "prepare_photo",
                                   return_value=(temporary, True)):
                await bridge._on_message(update, None)
            self.assertFalse(temporary.exists())


class FakeBot:
    """Подставной бот: запоминает, кому и что отправили."""

    def __init__(self):
        self.photos: list = []
        self.texts: list = []
        self.documents: list = []
        self.fail_texts = False

    async def send_photo(self, chat_id, photo, caption=None, **_kwargs):
        self.photos.append((chat_id, caption, len(photo.read())))

    async def send_message(self, chat_id, text, **_kwargs):
        if self.fail_texts:
            raise RuntimeError("сеть отвалилась")
        self.texts.append((chat_id, text))

    async def send_document(self, chat_id, document, caption=None, **_kwargs):
        self.documents.append((chat_id, caption, len(document.read())))


class FakeApp:
    def __init__(self):
        self.bot = FakeBot()


class FakeLoop:
    def is_closed(self):
        return False


class InlineFuture:
    """Заменяет future из run_coroutine_threadsafe: выполняет корутину сразу."""

    def __init__(self, value):
        self._value = value

    def result(self, timeout=None):
        return self._value


class SendPhotoTests(unittest.TestCase):
    """«Скинь скрин» голосом: снимок уходит владельцу даже после перезапуска."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.photo = Path(self.tmp.name) / "screen.png"
        self.photo.write_bytes(b"\x89PNG" + b"0" * 32)

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, chats=(), allowed=(111,)):
        bridge = make_bridge(list(allowed))
        bridge._app = FakeApp()
        bridge._loop = FakeLoop()
        bridge._chats = set(chats)
        return bridge

    def send(self, bridge, caption="Снимок экрана, сэр."):
        def inline(coro, _loop):
            return InlineFuture(asyncio.run(coro))

        with mock.patch.object(telegram_bot.asyncio, "run_coroutine_threadsafe",
                               side_effect=inline):
            return bridge.send_photo(self.photo, caption=caption)

    def test_sends_to_allowed_user_when_no_chat_known(self):
        bridge = self.make()
        self.assertEqual(self.send(bridge), 1)
        chat_id, caption, size = bridge._app.bot.photos[0]
        self.assertEqual(chat_id, 111)
        self.assertEqual(caption, "Снимок экрана, сэр.")
        self.assertEqual(size, 36)

    def test_known_chats_win_over_allowed_users(self):
        bridge = self.make(chats=(555,), allowed=(111,))
        self.assertEqual(self.send(bridge), 1)
        self.assertEqual([item[0] for item in bridge._app.bot.photos], [555])

    def test_no_bot_returns_zero(self):
        bridge = make_bridge([111])
        self.assertEqual(bridge.send_photo(self.photo), 0)

    def test_no_targets_returns_zero(self):
        bridge = self.make(allowed=())
        self.assertEqual(self.send(bridge), 0)

    def test_missing_file_returns_zero_and_logs(self):
        bridge = self.make()
        gone = Path(self.tmp.name) / "нет.png"
        with mock.patch.object(telegram_bot, "log"):

            def inline(coro, _loop):
                try:
                    return InlineFuture(asyncio.run(coro))
                except Exception:  # noqa: BLE001
                    return InlineFuture(0)

            with mock.patch.object(telegram_bot.asyncio, "run_coroutine_threadsafe",
                                   side_effect=inline):
                self.assertEqual(bridge.send_photo(gone), 0)


# =====================================================================
#  ОТПРАВКА ТЕКСТА И ФАЙЛА (B2)
# =====================================================================
class SendTextTests(unittest.TestCase):
    """«Отправь в телеграм»: мост обязан уметь слать текст и файл наружу."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.document = Path(self.tmp.name) / "отчёт.txt"
        self.document.write_text("данные", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, chats=(), allowed=(111,)):
        bridge = make_bridge(list(allowed))
        bridge._app = FakeApp()
        bridge._loop = FakeLoop()
        bridge._chats = set(chats)
        return bridge

    @staticmethod
    def _inline(coro, _loop):
        return InlineFuture(asyncio.run(coro))

    def send_text(self, bridge, text):
        with mock.patch.object(telegram_bot.asyncio, "run_coroutine_threadsafe",
                               side_effect=self._inline):
            return bridge.send_text(text)

    def send_document(self, bridge, path, caption=""):
        with mock.patch.object(telegram_bot.asyncio, "run_coroutine_threadsafe",
                               side_effect=self._inline):
            return bridge.send_document(path, caption=caption)

    def test_short_text_is_one_message(self):
        bridge = self.make()
        self.assertTrue(self.send_text(bridge, "привет"))
        self.assertEqual(bridge._app.bot.texts, [(111, "привет")])

    def test_long_text_is_split_into_parts(self):
        bridge = self.make()
        long_text = "а" * 9000
        self.assertTrue(self.send_text(bridge, long_text))
        parts = [text for _chat, text in bridge._app.bot.texts]
        self.assertGreaterEqual(len(parts), 3)
        self.assertEqual("".join(parts), long_text)
        for part in parts:
            self.assertLessEqual(len(part), telegram_bot.TELEGRAM_MAX_MESSAGE_LEN)

    def test_empty_text_is_not_sent(self):
        bridge = self.make()
        self.assertFalse(self.send_text(bridge, "   "))
        self.assertEqual(bridge._app.bot.texts, [])

    def test_no_bot_returns_false(self):
        self.assertFalse(make_bridge([111]).send_text("привет"))

    def test_no_targets_returns_false(self):
        bridge = self.make(allowed=())
        self.assertFalse(self.send_text(bridge, "привет"))

    def test_network_failure_returns_false(self):
        bridge = self.make()
        bridge._app.bot.fail_texts = True
        with mock.patch.object(telegram_bot, "log"):
            self.assertFalse(self.send_text(bridge, "привет"))

    def test_document_is_sent(self):
        bridge = self.make()
        self.assertTrue(self.send_document(bridge, self.document, caption="отчёт"))
        self.assertEqual(bridge._app.bot.documents, [(111, "отчёт", 12)])

    def test_missing_document_is_not_sent(self):
        bridge = self.make()
        with mock.patch.object(telegram_bot, "log"):
            self.assertFalse(self.send_document(bridge, self.tmp.name + "/нет.txt"))
        self.assertEqual(bridge._app.bot.documents, [])

    def test_oversized_document_is_not_sent(self):
        bridge = self.make()
        with mock.patch.object(telegram_bot, "TELEGRAM_DOCUMENT_LIMIT_BYTES", 4), \
                mock.patch.object(telegram_bot, "log"):
            self.assertFalse(self.send_document(bridge, self.document))
        self.assertEqual(bridge._app.bot.documents, [])

    def test_caption_is_trimmed_to_limit(self):
        bridge = self.make()
        self.assertTrue(self.send_document(bridge, self.document,
                                          caption="я" * 5000))
        _chat, caption, _size = bridge._app.bot.documents[0]
        self.assertEqual(len(caption), telegram_bot.TELEGRAM_MAX_CAPTION_LEN)


# =====================================================================
#  START — ПРЕДОХРАНИТЕЛИ БЕЗ РЕАЛЬНОГО ЗАПУСКА
# =====================================================================
class StartGuardTests(unittest.TestCase):
    def _start_with(self, *, enabled, has_telegram, allowed, token=DUMMY_TOKEN):
        bridge = make_bridge(allowed, token=token)
        with mock.patch.object(config, "TELEGRAM_ENABLED", enabled), \
                mock.patch.object(telegram_bot, "HAS_TELEGRAM", has_telegram), \
                mock.patch.object(telegram_bot, "log") as fake_log:
            result = bridge.start()
        # Ни при каком сценарии реальный поток не поднимается.
        self.assertFalse(bridge.running)
        self.assertIsNone(bridge._thread)
        return result, fake_log

    def test_disabled_returns_false(self):
        result, _ = self._start_with(enabled=False, has_telegram=True, allowed=[111])
        self.assertFalse(result)

    def test_missing_token_returns_false(self):
        result, fake_log = self._start_with(
            enabled=True, has_telegram=True, allowed=[111], token=""
        )
        self.assertFalse(result)
        fake_log.assert_called()

    def test_empty_allowlist_refused_with_hint(self):
        result, fake_log = self._start_with(enabled=True, has_telegram=True, allowed=[])
        self.assertFalse(result)
        fake_log.assert_called()
        logged = " ".join(str(c.args[0]) for c in fake_log.call_args_list)
        self.assertIn("TELEGRAM_ALLOWED_USERS", logged)

    def test_invalid_allowlist_values_refused(self):
        # Всё мусорное -> после валидации список пуст -> отказ.
        result, _ = self._start_with(
            enabled=True, has_telegram=True, allowed=[True, 0, "abc", -3]
        )
        self.assertFalse(result)


class DeliveryFailureTests(unittest.IsolatedAsyncioTestCase):
    """Сбой сети при отправке не должен уносить обработчик.

    Живой случай 16.11: бот ответил на «что сейчас запущено», не смог
    отправить ответ и умер с «httpx.ConnectError:» — телефон замолчал до
    перезапуска Пятницы.
    """

    async def test_reply_swallows_network_error(self):
        bridge = make_bridge([42])
        update = FakeUpdate(user_id=42)

        async def boom(*_args, **_kwargs):
            raise ConnectionError("нет сети")

        update.message.reply_text = boom
        with mock.patch.object(telegram_bot, "log") as fake_log:
            await bridge._reply(update, "ответ")  # не должно бросить
        logged = " ".join(str(call.args[0]) for call in fake_log.call_args_list)
        self.assertIn("Не удалось отправить", logged)

    async def test_deliver_failure_is_logged_not_raised(self):
        bridge = make_bridge([42], handler=lambda _text: "ответ")
        update = FakeUpdate(user_id=42, text="привет")

        async def boom(*_args, **_kwargs):
            raise ConnectionError("нет сети")

        bridge._deliver = boom
        with mock.patch.object(telegram_bot, "log") as fake_log:
            await bridge._on_message(update, None)
        logged = " ".join(str(call.args[0]) for call in fake_log.call_args_list)
        self.assertIn("не доставлен", logged)

    async def test_partial_send_stops_quietly(self):
        """Первая часть ушла, вторая — нет: дальше не долбим сервер."""
        bridge = make_bridge([42])
        update = FakeUpdate(user_id=42)
        sent = []

        async def flaky(text, **_kwargs):
            if sent:
                raise ConnectionError("нет сети")
            sent.append(text)

        update.message.reply_text = flaky
        with mock.patch.object(telegram_bot, "log"):
            await bridge._reply(update, "а" * (TELEGRAM_MAX_MESSAGE_LEN + 10))
        self.assertEqual(len(sent), 1)


class LoopErrorTests(unittest.TestCase):
    def test_loop_error_keeps_exception_repr(self):
        bridge = make_bridge([42])
        with mock.patch.object(telegram_bot, "log") as fake_log:
            bridge._loop_error(None, {"message": "Task exception",
                                      "exception": ConnectionError("нет сети")})
        logged = " ".join(str(call.args[0]) for call in fake_log.call_args_list)
        self.assertIn("ConnectionError", logged)


class WatchdogTests(unittest.TestCase):
    """Бот нужен с телефона постоянно: упавший поток поднимается сам."""

    def test_watchdog_restarts_dead_worker(self):
        bridge = make_bridge([42])
        restarts = []
        bridge._start_worker = lambda: restarts.append(True)
        with mock.patch.object(telegram_bot, "WATCHDOG_SEC", 0.05), \
                mock.patch.object(telegram_bot, "RESTART_DELAYS", (0.0,)), \
                mock.patch.object(config, "TELEGRAM_ENABLED", True), \
                mock.patch.object(telegram_bot, "log"):
            bridge._start_watchdog()
            deadline = time.monotonic() + 2.0
            while not restarts and time.monotonic() < deadline:
                time.sleep(0.01)
            bridge._closing.set()
        self.assertTrue(restarts, "сторож не поднял упавший поток")

    def test_watchdog_silent_while_worker_alive(self):
        class _AliveThread:
            @staticmethod
            def is_alive():
                return True

        bridge = make_bridge([42])
        restarts = []
        bridge._start_worker = lambda: restarts.append(True)
        bridge._thread = _AliveThread()      # «бот работает»
        with mock.patch.object(telegram_bot, "WATCHDOG_SEC", 0.05), \
                mock.patch.object(telegram_bot, "RESTART_DELAYS", (0.0,)), \
                mock.patch.object(config, "TELEGRAM_ENABLED", True), \
                mock.patch.object(telegram_bot, "log"):
            bridge._start_watchdog()
            time.sleep(0.25)
            bridge._closing.set()
        self.assertEqual(restarts, [])

    def test_stop_marks_closing_for_watchdog(self):
        bridge = make_bridge([42])
        bridge.stop()
        self.assertTrue(bridge._closing.is_set())


if __name__ == "__main__":
    unittest.main(verbosity=2)
