# -*- coding: utf-8 -*-
"""Тесты проверки обновлений: версии, кэш, ответы.

Сеть не трогается: запрос к GitHub подменяется.

Запуск:  python test_updates.py
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import config
import updates


class CompareVersionsTests(unittest.TestCase):
    def test_patch_is_newer(self):
        self.assertEqual(updates.compare_versions("3.6.0", "3.7.0"), -1)
        self.assertEqual(updates.compare_versions("3.7.0", "3.6.0"), 1)

    def test_equal(self):
        self.assertEqual(updates.compare_versions("3.6.0", "3.6.0"), 0)

    def test_numbers_not_strings(self):
        # По строкам «3.10.0» < «3.9.0», по числам — наоборот.
        self.assertEqual(updates.compare_versions("3.10.0", "3.9.0"), 1)

    def test_trailing_zero_is_ignored(self):
        self.assertEqual(updates.compare_versions("3.6", "3.6.0"), 0)

    def test_v_prefix(self):
        self.assertEqual(updates.compare_versions("v3.7.0", "3.6.0"), 1)

    def test_suffix_is_ignored(self):
        self.assertEqual(updates.compare_versions("3.7.0-beta", "3.7.0"), 0)

    def test_garbage_compares_equal(self):
        self.assertEqual(updates.compare_versions("", "3.7.0"), 0)

    def test_version_tuple(self):
        self.assertEqual(updates.version_tuple("v3.7.1"), (3, 7, 1))


class CheckTests(unittest.TestCase):
    """Ответ собран из текущей версии и ответа GitHub; сеть подменяется."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._state = (config.UPDATE_CHECK_FILE, config.APP_VERSION)
        config.UPDATE_CHECK_FILE = Path(self.tmp.name) / "update_check.json"
        config.APP_VERSION = "3.6.0"
        self._fetch = updates._fetch_release
        self.calls: list = []

    def tearDown(self):
        updates._fetch_release = self._fetch
        config.UPDATE_CHECK_FILE, config.APP_VERSION = self._state
        self.tmp.cleanup()

    def fetch(self, release):
        def inner():
            self.calls.append(release)
            return release
        updates._fetch_release = inner

    def test_new_version_gives_link(self):
        self.fetch({"version": "3.7.0", "url": "https://example.org/v3.7.0", "name": ""})
        self.assertEqual(updates.check(),
                         "У вас 3.6.0, последняя 3.7.0. "
                         "Скачать: https://example.org/v3.7.0")

    def test_same_version_says_latest(self):
        self.fetch({"version": "3.6.0", "url": "u", "name": ""})
        self.assertEqual(updates.check(), "У вас последняя версия, 3.6.0.")

    def test_older_release_is_not_an_update(self):
        self.fetch({"version": "3.5.0", "url": "u", "name": ""})
        self.assertEqual(updates.check(), "У вас последняя версия, 3.6.0.")

    def test_network_failure(self):
        self.fetch(None)
        self.assertEqual(updates.check(), "Не смогла проверить: нет связи.")

    def test_cache_prevents_second_request(self):
        self.fetch({"version": "3.7.0", "url": "u", "name": ""})
        updates.check()
        updates.check()
        self.assertEqual(len(self.calls), 1)

    def test_cache_is_written(self):
        self.fetch({"version": "3.7.0", "url": "u", "name": ""})
        updates.check()
        self.assertTrue(config.UPDATE_CHECK_FILE.exists())

    def test_expired_cache_is_refetched(self):
        config.UPDATE_CHECK_FILE.write_text(json.dumps({
            "checked_at": 1, "release": {"version": "9.9.9", "url": "u", "name": ""},
        }), encoding="utf-8")
        self.fetch({"version": "3.7.0", "url": "u", "name": ""})
        self.assertEqual(updates.latest_release()["version"], "3.7.0")
        self.assertEqual(len(self.calls), 1)

    def test_broken_cache_is_ignored(self):
        config.UPDATE_CHECK_FILE.write_text("{битый", encoding="utf-8")
        self.fetch({"version": "3.7.0", "url": "u", "name": ""})
        self.assertEqual(updates.latest_release()["version"], "3.7.0")

    def test_network_error_is_not_cached(self):
        self.fetch(None)
        updates.check()
        self.assertFalse(config.UPDATE_CHECK_FILE.exists())

    def test_force_ignores_cache(self):
        self.fetch({"version": "3.7.0", "url": "u", "name": ""})
        updates.check()
        self.fetch({"version": "3.8.0", "url": "u", "name": ""})
        self.assertEqual(updates.latest_release(force=True)["version"], "3.8.0")

    def test_timeout_is_short(self):
        self.assertLessEqual(updates.TIMEOUT_SEC, 5.0)

    def test_cache_lives_a_day(self):
        self.assertEqual(updates.CACHE_TTL_SEC, 24 * 60 * 60)


class _FakeResponse:
    """Ответ urlopen: только read() и контекстный менеджер."""

    def __init__(self, body: bytes):
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class ParsingTests(unittest.TestCase):
    """Ответ GitHub разбирается терпимо: тег, имя, ссылка."""

    def open_with(self, body: bytes):
        def fake_urlopen(_request, timeout=None):
            self.assertLessEqual(timeout, 5.0)
            return _FakeResponse(body)
        return mock.patch.object(updates.urllib.request, "urlopen",
                                 side_effect=fake_urlopen)

    def test_tag_is_parsed(self):
        payload = {"tag_name": "v3.7.0", "html_url": "https://example.org/3.7"}
        with self.open_with(json.dumps(payload).encode()):
            self.assertEqual(updates._fetch_release(),
                             {"version": "3.7.0",
                              "url": "https://example.org/3.7", "name": ""})

    def test_missing_url_falls_back_to_releases_page(self):
        with self.open_with(json.dumps({"tag_name": "v3.7.0"}).encode()):
            self.assertEqual(updates._fetch_release()["url"], updates.RELEASES_PAGE)

    def test_name_is_used_when_tag_is_missing(self):
        with self.open_with(json.dumps({"name": "3.8.0"}).encode()):
            self.assertEqual(updates._fetch_release()["version"], "3.8.0")

    def test_payload_without_version_is_refused(self):
        with self.open_with(json.dumps({"html_url": "u"}).encode()):
            self.assertIsNone(updates._fetch_release())

    def test_not_a_dict_is_refused(self):
        with self.open_with(b"[1, 2, 3]"):
            self.assertIsNone(updates._fetch_release())

    def test_broken_json_is_refused(self):
        with self.open_with(b"{oops"):
            self.assertIsNone(updates._fetch_release())

    def test_404_is_refused(self):
        error = updates.urllib.error.HTTPError(updates.RELEASES_URL, 404,
                                               "Not Found", None, None)
        with mock.patch.object(updates.urllib.request, "urlopen", side_effect=error):
            self.assertIsNone(updates._fetch_release())

    def test_no_connection_is_refused(self):
        error = updates.urllib.error.URLError("нет сети")
        with mock.patch.object(updates.urllib.request, "urlopen", side_effect=error):
            self.assertIsNone(updates._fetch_release())

    def test_user_agent_is_sent(self):
        seen = {}

        def fake_urlopen(request, timeout=None):
            seen["agent"] = request.get_header("User-agent")
            return _FakeResponse(json.dumps({"tag_name": "v3.7.0"}).encode())

        with mock.patch.object(updates.urllib.request, "urlopen",
                               side_effect=fake_urlopen):
            updates._fetch_release()
        self.assertEqual(seen["agent"], updates.USER_AGENT)


if __name__ == "__main__":
    unittest.main(verbosity=2)
