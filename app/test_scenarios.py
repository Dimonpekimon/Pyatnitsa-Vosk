# -*- coding: utf-8 -*-
"""Тесты сценариев: файл, разбор имени, выполнение шагов.

Запуск:  python test_scenarios.py
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import config
import scenarios


class ScenarioFileTests(unittest.TestCase):
    """Файл создаётся с примерами, читается и честно сообщает о поломке."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "scenarios.json"
        self._state = config.SCENARIOS_FILE
        config.SCENARIOS_FILE = self.path

    def tearDown(self):
        config.SCENARIOS_FILE = self._state
        self.tmp.cleanup()

    def write(self, data):
        self.path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def test_missing_file_is_created_with_examples(self):
        self.assertFalse(self.path.exists())
        loaded = scenarios.load()
        self.assertTrue(self.path.exists())
        self.assertEqual(loaded, scenarios.DEFAULT_SCENARIOS)

    def test_examples_are_work_and_cinema(self):
        self.assertEqual(sorted(scenarios.DEFAULT_SCENARIOS), ["кино", "работа"])

    def test_existing_file_is_not_overwritten(self):
        self.write({"ночь": ["который час"]})
        self.assertEqual(scenarios.load(), {"ночь": ["который час"]})

    def test_names_are_normalized(self):
        self.write({"Ночь ": ["который час"]})
        self.assertEqual(list(scenarios.load()), ["ночь"])

    def test_empty_scenario_is_dropped(self):
        self.write({"пустой": [], "нормальный": ["который час"]})
        self.assertEqual(list(scenarios.load()), ["нормальный"])

    def test_non_list_steps_are_ignored(self):
        self.write({"кривой": "который час", "нормальный": ["который час", 5, "  "]})
        self.assertEqual(scenarios.load(), {"нормальный": ["который час"]})

    def test_step_limit(self):
        self.write({"длинный": ["который час"] * 50})
        self.assertEqual(len(scenarios.load()["длинный"]), scenarios.SCENARIO_MAX_STEPS)

    def test_broken_json_raises_with_path(self):
        self.path.write_text("{битый", encoding="utf-8")
        with self.assertRaises(ValueError) as caught:
            scenarios.load()
        self.assertIn(str(self.path), str(caught.exception))

    def test_empty_file_is_not_a_crash(self):
        self.path.write_text("   ", encoding="utf-8")
        self.assertEqual(scenarios.load(), {})

    def test_json_array_is_not_a_crash(self):
        self.path.write_text("[1, 2, 3]", encoding="utf-8")
        self.assertEqual(scenarios.load(), {})

    def test_list_scenarios_swallows_broken_file(self):
        self.path.write_text("{битый", encoding="utf-8")
        self.assertEqual(scenarios.list_scenarios(), {})


class NameFromPhraseTests(unittest.TestCase):
    """Имя сценария понимается в падежах и с вежливыми вставками."""

    def setUp(self):
        self.known = {"работа": ["a"], "кино": ["b"]}

    def name(self, phrase):
        return scenarios.name_from_phrase(phrase, self.known)

    def test_plain_name(self):
        self.assertEqual(self.name("режим работа"), "работа")

    def test_genitive(self):
        self.assertEqual(self.name("включи режим работы"), "работа")

    def test_service_words_are_stripped(self):
        self.assertEqual(self.name("запусти сценарий кино"), "кино")

    def test_workplace_alias(self):
        self.assertEqual(self.name("собери рабочее место"), "работа")

    def test_unknown_name_gives_nothing(self):
        self.assertEqual(self.name("режим учебы"), "")

    def test_alias_without_scenario_gives_nothing(self):
        self.assertEqual(scenarios.name_from_phrase("собери рабочее место", {"кино": ["b"]}), "")

    def test_service_words_only_give_nothing(self):
        self.assertEqual(self.name("запусти сценарий"), "")

    def test_empty_phrase_gives_nothing(self):
        self.assertEqual(self.name(""), "")


class RunTests(unittest.TestCase):
    """Шаги выполняются по порядку, ошибки и просрочка попадают в «не выполнено»."""

    def setUp(self):
        self.steps = ["который час", "какое сегодня число", "абракадабра"]
        self.calls: list = []

    def execute(self, step):
        self.calls.append(step)
        return None if step == "абракадабра" else f"[{step}]"

    def test_steps_run_in_order(self):
        done, failed = scenarios.run("с", self.execute, steps=self.steps)
        self.assertEqual(done, ["который час", "какое сегодня число"])
        self.assertEqual(failed, ["абракадабра"])
        self.assertEqual(self.calls, self.steps)

    def test_empty_answer_is_success(self):
        done, failed = scenarios.run("с", lambda step: "", steps=["который час"])
        self.assertEqual((done, failed), (["который час"], []))

    def test_time_limit_stops_the_scenario(self):
        limit = scenarios.SCENARIO_TIME_LIMIT_SEC
        try:
            scenarios.SCENARIO_TIME_LIMIT_SEC = 0.0
            done, failed = scenarios.run("с", self.execute, steps=self.steps)
        finally:
            scenarios.SCENARIO_TIME_LIMIT_SEC = limit
        self.assertEqual(done, [])
        self.assertEqual(failed, self.steps)
        self.assertEqual(self.calls, [])

    def test_should_stop_prevents_execution(self):
        done, failed = scenarios.run("с", self.execute, should_stop=lambda: True,
                                     steps=self.steps)
        self.assertEqual(done, [])
        self.assertEqual(self.calls, [])

    def test_no_steps_gives_empty_result(self):
        self.assertEqual(scenarios.run("с", self.execute, steps=[]), ([], []))


if __name__ == "__main__":
    unittest.main(verbosity=2)
