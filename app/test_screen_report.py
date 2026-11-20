# -*- coding: utf-8 -*-
"""Тесты отчёта «что сейчас запущено» и снимка экрана для Telegram.

Проверяется ровно то, что нельзя проверить глазами в консоли:

* разбор ``tasklist`` не зависит от локали Windows — «12 345 КБ» и
  «12,345 K» дают одно и то же, а «N/A» не ломает подсчёт;
* отчёт собирается из живых данных (процессы, окна, память, процессор,
  время работы) и не врёт, когда что-то из этого недоступно;
* ядро отдаёт снимок экрана вложением: ``process_telegram`` возвращает
  «текст + файл», а к снимку дописывает, что запущено;
* у новых намерений есть фразы-синонимы, и каждая фраза ведёт именно к ним.

Сеть, микрофон и настоящий экран не нужны: снимок подменяется временным
файлом, поэтому тесты можно гонять на любой машине.

Запуск: ``python test_screen_report.py`` (или ``python -m unittest``).
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import actions  # noqa: E402
import pyatnitsa_core as core  # noqa: E402
from responses import ResponseBank  # noqa: E402

#: Вывод ``tasklist /FO CSV /NH`` на русской Windows.
TASKLIST_RU = (
    '"chrome.exe","1200","Console","1","1 234 567 КБ"\n'
    '"chrome.exe","1201","Console","1","100 000 КБ"\n'
    '"Discord.exe","900","Console","1","N/A"\n'
)

#: Тот же вывод на английской Windows.
TASKLIST_EN = (
    '"chrome.exe","1200","Console","1","1,234,567 K"\n'
    '"notepad.exe","900","Console","1","2,048 K"\n'
)


# =====================================================================
#  РАЗБОР ВЫВОДА TASKLIST
# =====================================================================
class ParseTasklistTests(unittest.TestCase):
    def parse(self, text):
        return actions.Actions.parse_tasklist(text)

    def test_russian_locale_memory_is_summed(self):
        rows = dict((name, (count, kb)) for name, count, kb in self.parse(TASKLIST_RU))
        self.assertEqual(rows["chrome.exe"], (2, 1_334_567))
        self.assertEqual(rows["Discord.exe"], (1, 0))

    def test_english_locale_gives_same_numbers(self):
        rows = dict((name, (count, kb)) for name, count, kb in self.parse(TASKLIST_EN))
        self.assertEqual(rows["chrome.exe"], (1, 1_234_567))
        self.assertEqual(rows["notepad.exe"], (1, 2_048))

    def test_header_row_skipped(self):
        text = '"Image Name","PID","Session Name","Session#","Mem Usage"\n' + TASKLIST_EN
        self.assertEqual(len(self.parse(text)), 2)

    def test_empty_and_garbage(self):
        self.assertEqual(self.parse(""), [])
        self.assertEqual(self.parse("не csv вовсе"), [])
        self.assertEqual(self.parse(None), [])

    def test_short_rows_ignored(self):
        self.assertEqual(self.parse('"a.exe","1"\n'), [])


# =====================================================================
#  МЕЛКИЕ ФОРМАТТЕРЫ ОТЧЁТА
# =====================================================================
class FormatterTests(unittest.TestCase):
    def test_known_processes_get_human_names(self):
        label = actions.Actions._process_label
        self.assertEqual(label("chrome.exe"), "Chrome")
        self.assertEqual(label("CHROME.EXE"), "Chrome")
        self.assertEqual(label("Pyatnitsa.exe"), "Пятница")

    def test_unknown_process_shown_as_is_without_exe(self):
        self.assertEqual(actions.Actions._process_label("Trdo.exe"), "Trdo")

    def test_megabytes_and_gigabytes(self):
        human = actions.Actions._human_mb
        self.assertEqual(human(640), "640 МБ")
        self.assertEqual(human(2048), "2.0 ГБ")

    def test_shorten_keeps_short_titles(self):
        self.assertEqual(actions.Actions._shorten("Telegram", 40), "Telegram")

    def test_shorten_adds_ellipsis(self):
        shortened = actions.Actions._shorten("о" * 100, 40)
        self.assertEqual(len(shortened), 40)
        self.assertTrue(shortened.endswith("…"))


# =====================================================================
#  СБОРКА ОТЧЁТА
# =====================================================================
class RunningReportTests(unittest.TestCase):
    """Отчёт проверяется на подставных данных: экран и процессы — не наши."""

    def report(self, **overrides):
        data = {
            "running_processes": [("chrome.exe", 3, 2 * 1024 * 1024),
                                  ("notepad.exe", 1, 20 * 1024)],
            "foreground_title": "Отчёт — Word",
            "windows": ["Отчёт — Word", "Telegram"],
            "memory": (55, 8.8, 16.0),
            "cpu": 12,
            "uptime": 3600,
        }
        data.update(overrides)
        instance = actions.Actions()
        with mock.patch.object(actions.Actions, "running_processes",
                               return_value=data["running_processes"]), \
                mock.patch.object(actions.Actions, "foreground_title",
                                  return_value=data["foreground_title"]), \
                mock.patch.object(actions.Actions, "_window_titles",
                                  return_value=data["windows"]), \
                mock.patch.object(actions.Actions, "memory_usage",
                                  return_value=data["memory"]), \
                mock.patch.object(actions.Actions, "cpu_load",
                                  return_value=data["cpu"]), \
                mock.patch.object(actions.Actions, "uptime_seconds",
                                  return_value=data["uptime"]):
            return instance.running_report()

    def test_report_mentions_heavy_program_first(self):
        text = self.report()
        self.assertIn("Chrome (3 процесса) — 2.0 ГБ", text)
        self.assertLess(text.index("Chrome"), text.index("Блокнот"))

    def test_report_names_active_window(self):
        self.assertIn("Активное окно — «Отчёт — Word»", self.report())

    def test_report_counts_windows_with_correct_plural(self):
        self.assertIn("Открыто 2 окна", self.report())

    def test_report_includes_memory_cpu_and_uptime(self):
        text = self.report()
        self.assertIn("Память занята на 55%", text)
        self.assertIn("Процессор загружен на 12%", text)
        self.assertIn("без перезагрузки 1 ч", text)

    def test_report_counts_all_processes_not_just_visible(self):
        self.assertIn("Всего процессов: 4", self.report())

    def test_unknown_cpu_omitted(self):
        self.assertNotIn("Процессор", self.report(cpu=-1))

    def test_unknown_memory_omitted(self):
        self.assertNotIn("Память", self.report(memory=(0, 0.0, 0.0)))

    def test_no_windows_omitted(self):
        self.assertNotIn("Открыто", self.report(windows=[]))

    def test_no_processes_gives_honest_answer(self):
        self.assertIn("Не удалось получить список",
                      self.report(running_processes=[]))

    def test_zero_memory_processes_do_not_break_report(self):
        text = self.report(running_processes=[("svchost.exe", 40, 0)])
        self.assertIn("Всего процессов: 40", text)
        self.assertIn("Запущенных программ не вижу", text)

    def test_brief_report_skips_windows_and_uptime(self):
        # Голосу читать список окон и время работы незачем — фраза вдвое короче.
        instance = actions.Actions()
        with mock.patch.object(actions.Actions, "running_processes",
                               return_value=[("chrome.exe", 2, 1024 * 1024)]), \
                mock.patch.object(actions.Actions, "foreground_title",
                                  return_value="Chrome"), \
                mock.patch.object(actions.Actions, "_window_titles",
                                  return_value=["Chrome", "Telegram"]), \
                mock.patch.object(actions.Actions, "memory_usage",
                                  return_value=(55, 8.8, 16.0)), \
                mock.patch.object(actions.Actions, "cpu_load", return_value=12), \
                mock.patch.object(actions.Actions, "uptime_seconds", return_value=3600):
            brief = instance.running_report(brief=True)
            full = instance.running_report()

        self.assertIn("Chrome", brief)
        self.assertNotIn("Открыто", brief)
        self.assertNotIn("без перезагрузки", brief)
        self.assertIn("Открыто", full)
        self.assertIn("без перезагрузки", full)
        self.assertLess(len(brief), len(full))


# =====================================================================
#  НАМЕРЕНИЯ И ФРАЗЫ
# =====================================================================
class IntentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.by_name = {intent.name: intent for intent in core.INTENTS}
        cls.matcher = core.Pyatnitsa.__new__(core.Pyatnitsa)
        cls.matcher._alias_index = cls.matcher._build_alias_index()
        cls.matcher._match_cache = {}

    def test_intents_exist(self):
        self.assertIn("screen_report", self.by_name)
        self.assertIn("running_apps", self.by_name)
        self.assertIn("screenshot_send", self.by_name)

    def test_intents_have_handlers(self):
        for name in ("screen_report", "running_apps", "screenshot_send"):
            handler = self.by_name[name].handler
            self.assertTrue(callable(getattr(core.Pyatnitsa, handler, None)),
                            f"нет обработчика {handler}")

    def test_phrase_variety_is_not_worse_than_others(self):
        # У остальных команд 10–20 формулировок; у новых не меньше.
        for name in ("screen_report", "running_apps", "screenshot_send"):
            self.assertGreaterEqual(len(self.by_name[name].aliases), 15, name)

    def test_every_alias_routes_to_its_intent(self):
        for name in ("screen_report", "running_apps", "screenshot_send"):
            for alias in self.by_name[name].aliases:
                intent, _alias = self.matcher.match_intent(alias)
                self.assertIsNotNone(intent, f"фраза не распознана: {alias}")
                self.assertEqual(intent.name, name, f"фраза ушла не туда: {alias}")

    def test_make_and_send_are_different_commands(self):
        # «Сделай» — снять и сохранить, «скинь» — отправить. Это разные вещи.
        for phrase in ("сделай скрин", "сделай скриншот", "скриншот"):
            intent, _alias = self.matcher.match_intent(phrase)
            self.assertEqual(intent.name, "screenshot", phrase)
        for phrase in ("скинь скрин", "скинь скриншот", "отправь на телефон",
                       "пришли скрин", "покажи экран"):
            intent, _alias = self.matcher.match_intent(phrase)
            self.assertEqual(intent.name, "screenshot_send", phrase)

    def test_screenshot_bank_matches_phrases(self):
        # Правило банка: реплик ровно столько же, сколько фраз-триггеров.
        self.assertEqual(len(ResponseBank._responses["screenshot"]),
                         len(self.by_name["screenshot"].aliases))

    def test_screenshot_intent_unchanged(self):
        intent, _alias = self.matcher.match_intent("сделай скриншот")
        self.assertEqual(intent.name, "screenshot")

    def test_windows_intent_still_about_windows(self):
        intent, _alias = self.matcher.match_intent("какие окна открыты")
        self.assertEqual(intent.name, "list_windows")

    def test_phrase_about_processes_not_stolen_by_windows(self):
        for phrase in ("что у меня запущено", "что сейчас запущено"):
            intent, _alias = self.matcher.match_intent(phrase)
            self.assertEqual(intent.name, "running_apps", phrase)


# =====================================================================
#  СКРИНШОТ КАК ВЛОЖЕНИЕ
# =====================================================================
class TelegramScreenshotFlowTests(unittest.TestCase):
    """Ядро отдаёт снимок файлом и дописывает к нему отчёт."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.assistant = core.Pyatnitsa(mode="text", enable_tts=False)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def make_shot(self, name="shot.png"):
        path = Path(self.tmp.name) / name
        path.write_bytes(b"\x89PNG" + b"0" * 32)
        return path

    def test_screenshot_returns_file_and_running_report(self):
        shot = self.make_shot()
        with mock.patch.object(self.assistant.actions, "screenshot", return_value=shot), \
                mock.patch.object(self.assistant.actions, "running_report",
                                  return_value="Сейчас запущено, сэр: Chrome."):
            text, files = self.assistant.process_telegram("сделай скриншот")

        self.assertEqual(files, [shot])
        self.assertIn("Chrome", text)
        self.assertNotIn("C:\\", text)  # путь к файлу на телефоне не нужен

    def test_attachments_do_not_leak_into_next_command(self):
        shot = self.make_shot("first.png")
        with mock.patch.object(self.assistant.actions, "screenshot", return_value=shot), \
                mock.patch.object(self.assistant.actions, "running_report",
                                  return_value="Chrome."):
            self.assistant.process_telegram("сделай скриншот")

        with mock.patch.object(self.assistant.actions, "running_report",
                               return_value="Chrome."):
            _text, files = self.assistant.process_telegram("что сейчас запущено")
        self.assertEqual(files, [])

    def test_screen_report_sends_shot_with_report(self):
        shot = self.make_shot("report.png")
        with mock.patch.object(self.assistant.actions, "screenshot", return_value=shot), \
                mock.patch.object(self.assistant.actions, "running_report",
                                  return_value="Сейчас запущено, сэр: Chrome."):
            text, files = self.assistant.process_telegram("что происходит на компьютере")

        self.assertEqual(files, [shot])
        self.assertIn("Chrome", text)
        self.assertTrue(any(text.startswith(lead)
                            for lead in ResponseBank._responses["screen_report_lead"]))

    def test_running_apps_sends_no_file(self):
        with mock.patch.object(self.assistant.actions, "running_report",
                               return_value="Сейчас запущено, сэр: Chrome."):
            text, files = self.assistant.process_telegram("какие процессы запущены")

        self.assertEqual(files, [])
        self.assertIn("Chrome", text)

    def test_failed_screenshot_still_answers(self):
        with mock.patch.object(self.assistant.actions, "screenshot", return_value=None), \
                mock.patch.object(self.assistant.actions, "running_report",
                                  return_value="Chrome."):
            text, files = self.assistant.process_telegram("что происходит на компьютере")
        self.assertEqual(files, [])
        self.assertIn("Chrome", text)

    def test_vision_screenshot_attached_to_analysis(self):
        shot = self.make_shot("vision.png")

        def fake_analyze(_question=""):
            self.assistant.vision.last_path = shot
            return "На экране открыт браузер."

        with mock.patch.object(self.assistant.vision, "analyze", side_effect=fake_analyze):
            text, files = self.assistant.process_telegram("посмотри на экран")

        self.assertEqual(files, [shot])
        self.assertIn("браузер", text)


class ChannelTests(unittest.TestCase):
    """Одна и та же фраза — разный ответ: голос, окно, Telegram."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.assistant = core.Pyatnitsa(mode="text", enable_tts=False)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.shot = Path(self.tmp.name) / f"{self._testMethodName}.png"
        self.shot.write_bytes(b"\x89PNG")

    def test_voice_screenshot_gives_path_not_photo(self):
        with mock.patch.object(self.assistant.actions, "screenshot", return_value=self.shot):
            text = self.assistant.process("сделай скриншот", channel="voice")
        self.assertIn(str(self.shot), text)
        self.assertEqual(self.assistant._attachments, [])

    def test_api_screenshot_gives_path_not_photo(self):
        with mock.patch.object(self.assistant.actions, "screenshot", return_value=self.shot):
            text = self.assistant.process("сделай скриншот", channel="api")
        self.assertIn(str(self.shot), text)
        self.assertEqual(self.assistant._attachments, [])

    def test_telegram_screenshot_gives_photo_and_report(self):
        with mock.patch.object(self.assistant.actions, "screenshot", return_value=self.shot), \
                mock.patch.object(self.assistant.actions, "running_report",
                                  return_value="Chrome."):
            text, files = self.assistant.process_telegram("сделай скриншот")
        self.assertEqual(files, [self.shot])
        self.assertIn("Chrome", text)
        self.assertNotIn(str(self.shot), text)

    def test_unknown_channel_falls_back_to_voice(self):
        with mock.patch.object(self.assistant.actions, "screenshot", return_value=self.shot):
            text = self.assistant.process("сделай скриншот", channel="телепатия")
        self.assertIn(str(self.shot), text)
        self.assertEqual(self.assistant.channel, core.CHANNEL_VOICE)

    def test_voice_send_screenshot_pushes_to_telegram(self):
        with mock.patch.object(self.assistant.actions, "screenshot", return_value=self.shot), \
                mock.patch.object(self.assistant.telegram, "send_photo",
                                  return_value=1) as sender:
            text = self.assistant.process("скинь скрин", channel="voice")

        sender.assert_called_once()
        self.assertEqual(sender.call_args[0][0], self.shot)
        self.assertTrue(any(text.startswith(variant)
                            for variant in ResponseBank._responses["screenshot_sent"]))
        self.assertEqual(self.assistant._attachments, [])

    def test_voice_send_without_telegram_tells_path(self):
        with mock.patch.object(self.assistant.actions, "screenshot", return_value=self.shot), \
                mock.patch.object(self.assistant.telegram, "send_photo", return_value=0):
            text = self.assistant.process("скинь скрин", channel="voice")
        self.assertIn(str(self.shot), text)

    def test_telegram_send_screenshot_attaches_photo(self):
        with mock.patch.object(self.assistant.actions, "screenshot", return_value=self.shot):
            text, files = self.assistant.process_telegram("скинь скрин")
        self.assertEqual(files, [self.shot])
        self.assertTrue(any(text.startswith(variant)
                            for variant in ResponseBank._responses["screenshot_sent_telegram"]))

    def test_voice_running_report_is_brief(self):
        with mock.patch.object(self.assistant.actions, "running_report",
                               return_value="кратко") as report:
            text = self.assistant.process("что сейчас запущено", channel="voice")
        report.assert_called_once_with(brief=True)
        self.assertEqual(text, "кратко")

    def test_telegram_running_report_is_full(self):
        with mock.patch.object(self.assistant.actions, "running_report",
                               return_value="полно") as report:
            text, files = self.assistant.process_telegram("что сейчас запущено")
        report.assert_called_once_with(brief=False)
        self.assertEqual(files, [])
        self.assertEqual(text, "полно")

    def test_voice_screen_report_has_no_photo(self):
        with mock.patch.object(self.assistant.actions, "screenshot",
                               return_value=self.shot) as shot, \
                mock.patch.object(self.assistant.actions, "running_report",
                                  return_value="отчёт"):
            text = self.assistant.process("что происходит на компьютере", channel="voice")
        self.assertEqual(text, "отчёт")
        shot.assert_not_called()
        self.assertEqual(self.assistant._attachments, [])


class ScreenshotTimeoutTests(unittest.TestCase):
    """Зависший захват экрана не должен морозить ассистента.

    ``ImageGrab`` блокируется на полноэкранной игре, а снимок выполняется под
    общей блокировкой команд: без таймаута вставали все команды подряд,
    включая «пока». Здесь проверяем, что захват ограничен по времени и что
    вызывающий получает честный отказ вместо тишины.
    """

    def setUp(self):
        from actions import Actions

        self.actions_module = sys.modules["actions"]
        self.assistant = Actions()

    def test_hanging_grab_returns_none(self):
        from actions import Actions

        def hang(_path):
            time.sleep(5)

        started = time.monotonic()
        with mock.patch.object(Actions, "_grab_screen", staticmethod(hang)), \
                mock.patch.object(self.actions_module, "SCREENSHOT_TIMEOUT_SEC", 0.3), \
                mock.patch.object(self.actions_module, "log"):
            result = self.assistant.screenshot("TestHang")
        self.assertIsNone(result)
        self.assertLess(time.monotonic() - started, 2.0)

    def test_grab_error_returns_none(self):
        from actions import Actions

        def boom(_path):
            raise RuntimeError("экран недоступен")

        with mock.patch.object(Actions, "_grab_screen", staticmethod(boom)), \
                mock.patch.object(self.actions_module, "log"):
            self.assertIsNone(self.assistant.screenshot("TestError"))

    def test_successful_grab_returns_path(self):
        from actions import Actions

        written = {}

        def fake_grab(path):
            path.write_bytes(b"png")
            written["path"] = path

        with mock.patch.object(Actions, "_grab_screen", staticmethod(fake_grab)):
            result = self.assistant.screenshot("TestOk")
        try:
            self.assertIsNotNone(result)
            self.assertEqual(result, written["path"])
            self.assertTrue(result.exists())
        finally:
            if result is not None:
                result.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
