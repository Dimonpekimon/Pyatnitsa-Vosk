# -*- coding: utf-8 -*-
"""Тесты разбора питания: выключить компьютер или перезагрузить.

Проверяется главное свойство: Пятница отличает просьбу о перезагрузке от
просьбы о выключении, понимает фразы с лишними словами («перезагрузись,
я поправил настройки») и при этом не срабатывает на вопрос, отрицание,
прошедшее время и разговор о чужом объекте.

Вторая половина проверок — сквозная: настоящий ``Pyatnitsa.process``
с подменёнными действиями. Она ловит то, что модульный тест пропустил бы:
команду, до которой не доходит управление.

Запуск: ``python test_power.py`` (или ``python -m unittest``).
"""

from __future__ import annotations

import subprocess
import unittest
from unittest import mock

import actions
import config
import power
import pyatnitsa_core


class DecisionTests(unittest.TestCase):
    """``power.decide`` — что именно просят."""

    def assert_action(self, phrase: str, expected, reason: str | None = None):
        decision = power.decide(phrase)
        self.assertIsNotNone(decision, f"«{phrase}» не распознана")
        self.assertIs(decision.action, expected, f"«{phrase}»")
        if reason is not None:
            self.assertEqual(decision.reason, reason, f"«{phrase}»")

    def test_reflexive_reboot(self):
        """«Перезагрузись» — главная форма, ради которой всё делалось."""
        self.assert_action("перезагрузись", power.PowerAction.REBOOT)

    def test_wake_word_does_not_break_reboot(self):
        """Обращение перед глаголом — часть фразы, а не помеха."""
        self.assert_action("Пятница, перезагрузись", power.PowerAction.REBOOT)

    def test_politeness_does_not_break_reboot(self):
        self.assert_action("перезагрузись, пожалуйста",
                           power.PowerAction.REBOOT)

    def test_reboot_with_settings_reason(self):
        """Повод называется вслух — человек слышит, что его поняли."""
        self.assert_action("перезагрузись, чтобы применить настройки",
                           power.PowerAction.REBOOT,
                           "чтобы применились изменения")

    def test_reboot_reason_from_other_words(self):
        self.assert_action("я поменял настройки, перезагрузись",
                           power.PowerAction.REBOOT,
                           "чтобы применились изменения")

    def test_reboot_after_driver_install(self):
        self.assert_action("перезагрузи компьютер после установки драйвера",
                           power.PowerAction.REBOOT,
                           "чтобы применилась установка")

    def test_other_reboot_forms(self):
        for phrase in ("перезапустись", "ребутнись", "перезагрузитесь",
                       "перезагрузиться", "перезагружайся", "давай перезагрузимся"):
            with self.subTest(phrase=phrase):
                self.assert_action(phrase, power.PowerAction.REBOOT)

    def test_problem_statement_is_not_a_question(self):
        """«Что-то зависло, перезагрузись» — просьба, а не вопрос."""
        self.assert_action("что-то зависло, перезагрузись",
                           power.PowerAction.REBOOT)

    def test_question_with_lead_in_word(self):
        """«Скажи, как перезагрузить» — вопрос, хотя глагол и не первый."""
        for phrase in ("скажи как перезагрузить компьютер",
                       "а можно перезагрузиться",
                       "что будет если перезагрузиться"):
            with self.subTest(phrase=phrase):
                self.assertIsNone(power.decide(phrase))

    def test_shutdown(self):
        self.assert_action("выключи компьютер", power.PowerAction.SHUTDOWN)

    def test_shutdown_with_reason(self):
        self.assert_action("выключи компьютер, я спать",
                           power.PowerAction.SHUTDOWN)

    def test_shutdown_needs_object(self):
        """«Выключи свет» и «выключи музыку» — не про компьютер."""
        for phrase in ("выключи свет", "выключи музыку", "отключи звук"):
            with self.subTest(phrase=phrase):
                self.assertIsNone(power.decide(phrase))

    def test_question_is_not_a_command(self):
        """Вопрос о перезагрузке не должен её запускать."""
        for phrase in ("как перезагрузить компьютер",
                       "можно перезагрузить компьютер",
                       "нужно ли перезагружаться",
                       "почему перезагрузился компьютер"):
            with self.subTest(phrase=phrase):
                self.assertIsNone(power.decide(phrase))

    def test_past_tense_is_not_a_command(self):
        self.assertIsNone(power.decide("я перезагрузил компьютер"))

    def test_noun_is_not_a_command(self):
        """«После перезагрузки» — существительное, а не просьба."""
        self.assertIsNone(power.decide("после перезагрузки компьютер быстрее"))

    def test_future_tense_is_not_a_command(self):
        self.assertIsNone(power.decide("компьютер перезагрузится сам"))

    def test_negation_cancels_command(self):
        for phrase in ("не перезагружай", "не надо перезагружаться",
                       "не стоит выключать компьютер"):
            with self.subTest(phrase=phrase):
                self.assertIsNone(power.decide(phrase))

    def test_negation_of_forgetting_is_a_command(self):
        """«Не забудь перезагрузиться» — просьба, а не отказ."""
        self.assert_action("не забудь перезагрузиться",
                           power.PowerAction.REBOOT)

    def test_foreign_object_cancels_command(self):
        """Страницу и роутер перезагружают отдельно от компьютера."""
        for phrase in ("перезагрузи страницу", "перезагрузи роутер",
                       "перезагрузи приложение"):
            with self.subTest(phrase=phrase):
                self.assertIsNone(power.decide(phrase))

    def test_empty_text(self):
        for phrase in ("", "   ", "погода"):
            with self.subTest(phrase=phrase):
                self.assertIsNone(power.decide(phrase))

    def test_trigger_is_reported(self):
        decision = power.decide("перезагрузись")
        self.assertEqual(decision.trigger, "перезагрузись")


class ConflictTests(unittest.TestCase):
    """Противоречивая просьба не выполняется наугад."""

    def test_both_actions_conflict(self):
        for phrase in ("выключи компьютер и перезагрузи",
                       "перезагрузись и выключи компьютер"):
            with self.subTest(phrase=phrase):
                self.assertTrue(power.has_conflict(phrase))
                self.assertIsNone(power.decide(phrase))

    def test_negated_alternative_is_not_conflict(self):
        """«Перезагрузи, а не выключай» — одна просьба."""
        self.assertFalse(power.has_conflict("перезагрузи, а не выключай"))
        self.assertIs(power.decide("перезагрузи, а не выключай").action,
                      power.PowerAction.REBOOT)

    def test_single_action_is_not_conflict(self):
        self.assertFalse(power.has_conflict("выключи компьютер"))
        self.assertFalse(power.has_conflict("перезагрузись"))


class AssistantTests(unittest.TestCase):
    """Сквозная проверка: команда доходит до действия."""

    def setUp(self):
        self._guard_state = (config.GUARD_PIN, list(config.GUARD_INTENTS))
        config.GUARD_PIN = ""
        self.assistant = pyatnitsa_core.Pyatnitsa(mode="text", enable_tts=False)
        self.calls: list = []
        self.assistant.actions.reboot = self._fake_reboot
        self.assistant.actions.shutdown = lambda: self._record("shutdown")

    def tearDown(self):
        config.GUARD_PIN, config.GUARD_INTENTS = self._guard_state

    def _record(self, action: str, reason: str = "") -> str:
        self.calls.append((action, reason))
        return f"{action.upper()}:{reason}"

    def _fake_reboot(self, delay: int = 15, reason: str = "") -> str:
        return self._record("reboot", reason)

    def say(self, phrase: str) -> str:
        return self.assistant.process(phrase, channel="api")

    def test_reboot_is_reached(self):
        self.assertEqual(self.say("пятница, перезагрузись"), "REBOOT:")
        self.assertEqual(self.calls, [("reboot", "")])

    def test_reboot_with_context_is_reached(self):
        self.assertEqual(self.say("пятница, перезагрузись чтобы применить настройки"),
                         "REBOOT:чтобы применились изменения")

    def test_reboot_with_polite_extra_words(self):
        self.assertEqual(self.say("пятница, перезагрузись, пожалуйста"),
                         "REBOOT:")

    def test_shutdown_is_not_confused_with_reboot(self):
        self.assertEqual(self.say("пятница, выключи компьютер"), "SHUTDOWN:")
        self.assertEqual(self.calls, [("shutdown", "")])

    def test_conflict_asks_for_one_command(self):
        self.assertEqual(self.say("пятница, выключи компьютер и перезагрузи"),
                         power.CONFLICT_ANSWER)
        self.assertEqual(self.calls, [])

    def test_pin_guards_context_reboot(self):
        """Разбор питания не должен обходить код подтверждения."""
        config.GUARD_PIN = "4821"
        self.assertEqual(self.say("пятница, перезагрузись чтобы применить настройки"),
                         "Назовите код, сэр.")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.say("четыре восемь два один"),
                         "REBOOT:чтобы применились изменения")


class ActionTests(unittest.TestCase):
    """Слой действий: перезагрузка с поводом и без."""

    @staticmethod
    def _run_with_fake_shutdown(call):
        """Зовёт метод Actions, подменяя саму команду ``shutdown``.

        Подменяется ``subprocess.run`` в windows-адаптере, а не
        ``_schedule_power``: так проверяется и сборка команды, и то, что
        настоящий ``shutdown.exe`` не запускается — иначе тест выключил бы
        машину через 15 секунд.
        """
        import actions
        from platform_layer.windows import power as windows_power

        commands: list = []

        def fake_run(command, **_kwargs):
            commands.append(command)
            return subprocess.CompletedProcess(command, 0)

        with mock.patch.object(windows_power.subprocess, "run", fake_run):
            call(actions.Actions())
        return commands

    def test_reboot_reason_is_spoken(self):
        answers: list = []

        def call(executor):
            answers.append(executor.reboot(reason="чтобы применились изменения"))
            answers.append(executor.reboot())

        commands = self._run_with_fake_shutdown(call)
        self.assertIn("чтобы применились изменения", answers[0])
        self.assertNotIn(", .", answers[1])
        self.assertEqual([command[1] for command in commands], ["/r", "/r"])

    def test_shutdown_uses_shutdown_flag(self):
        commands = self._run_with_fake_shutdown(lambda executor: executor.shutdown())
        self.assertEqual(
            commands,
            [["shutdown", "/s", "/t", str(actions.system.POWER_DELAY_SEC)]],
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
