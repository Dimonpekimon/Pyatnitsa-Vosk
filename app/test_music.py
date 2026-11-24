# -*- coding: utf-8 -*-
"""Тесты музыки по названию: разбор фразы, поиск трека, ссылка, браузер.

Запуск:  python test_music.py

Сеть здесь не нужна и не используется: страница поиска подменяется строкой,
а ``webbrowser.open`` — списком. Тест должен проходить и без интернета, иначе
он начнёт «падать» в поезде и никто не поймёт, что сломалось.
"""

from __future__ import annotations

import unittest
from unittest import mock

import config
import music
from actions.music import MusicMixin
from handlers.creative import CreativeHandlers

#: Минимальный кусок страницы поиска YouTube: именно эти поля читает разбор.
PAGE = (
    '<script>var ytInitialData={"contents":[{"videoRenderer":{'
    '"videoId":"W3q8Od5qJio","title":{"runs":[{"text":'
    '"Rammstein - Du Hast (Official 4K Video)"}]}}}]};</script>'
)

TRACK = music.Track("W3q8Od5qJio", "Rammstein - Du Hast (Official 4K Video)",
                    "https://www.youtube.com/watch?v=W3q8Od5qJio")


class CleanQueryTests(unittest.TestCase):
    def test_quotes_and_politeness_are_removed(self):
        self.assertEqual(music.clean_query("«Ду хаст», пожалуйста"), "Ду хаст")

    def test_spaces_are_collapsed(self):
        self.assertEqual(music.clean_query("  ду   хаст  "), "ду хаст")

    def test_empty_query_stays_empty(self):
        self.assertEqual(music.clean_query(""), "")
        self.assertEqual(music.clean_query(None), "")

    def test_long_query_is_cut(self):
        self.assertEqual(len(music.clean_query("а" * 300)), 120)


class SearchUrlTests(unittest.TestCase):
    def test_query_is_encoded(self):
        url = music.search_url("ду хаст")
        self.assertTrue(url.startswith("https://www.youtube.com/results?search_query="))
        self.assertIn("%D0%B4%D1%83+%D1%85%D0%B0%D1%81%D1%82", url)

    def test_latin_query_is_encoded(self):
        self.assertIn("search_query=du+hast", music.search_url("du hast"))


class ParseTrackTests(unittest.TestCase):
    def test_first_video_is_parsed(self):
        track = music.parse_track(PAGE)
        self.assertEqual(track.video_id, "W3q8Od5qJio")
        self.assertTrue(track.title.startswith("Rammstein - Du Hast"))
        self.assertEqual(track.url, "https://www.youtube.com/watch?v=W3q8Od5qJio")

    def test_video_without_title_still_plays(self):
        track = music.parse_track('<div>"videoId":"W3q8Od5qJio"</div>')
        self.assertEqual(track.video_id, "W3q8Od5qJio")
        self.assertEqual(track.title, "")

    def test_empty_page_has_no_track(self):
        self.assertIsNone(music.parse_track(""))
        self.assertIsNone(music.parse_track("<html></html>"))

    def test_escaped_ampersand_is_decoded(self):
        page = ('<script>var ytInitialData = {"contents":[{"videoRenderer":{'
                '"videoId":"W3q8Od5qJio","title":{"runs":[{"text":'
                '"AC\\u0026DC - Thunderstruck"}]}}}]};</script>')
        self.assertIn("AC&DC", music.parse_track(page).title)

    def test_braces_inside_title_do_not_break_parsing(self):
        page = ('<script>var ytInitialData = {"contents":[{"videoRenderer":{'
                '"videoId":"W3q8Od5qJio","title":{"runs":[{"text":'
                '"Song {remix} }"}]}}}]};</script>')
        self.assertIn("{remix}", music.parse_track(page).title)

    def test_renderer_without_title_still_gives_video(self):
        page = ('<script>var ytInitialData = {"contents":[{"videoRenderer":'
                '{"videoId":"W3q8Od5qJio"}}]};</script>')
        track = music.parse_track(page)
        self.assertEqual((track.video_id, track.title), ("W3q8Od5qJio", ""))


class ShortTitleTests(unittest.TestCase):
    def test_brackets_are_cut(self):
        self.assertEqual(music.short_title("Rammstein - Du Hast (Official 4K Video)"),
                         "Rammstein - Du Hast")

    def test_advertising_tail_is_cut(self):
        self.assertEqual(
            music.short_title("Премьера! Тима Белорусских - Мокрые кроссы. Два клипа"),
            "Премьера! Тима Белорусских - Мокрые кроссы")

    def test_short_title_is_kept(self):
        self.assertEqual(music.short_title("Nirvana - Lithium"), "Nirvana - Lithium")

    def test_long_title_is_truncated(self):
        result = music.short_title("слово " * 40)
        self.assertLessEqual(len(result), 61)
        self.assertTrue(result.endswith("…"))


class ResolveTests(unittest.TestCase):
    def setUp(self):
        music.reset_cache()

    def tearDown(self):
        music.reset_cache()

    def test_empty_query_is_not_searched(self):
        calls = []
        self.assertIsNone(music.resolve("", fetch=lambda url, timeout: calls.append(url)))
        self.assertEqual(calls, [])

    def test_fetch_result_is_parsed(self):
        track = music.resolve("ду хаст", fetch=lambda url, timeout: PAGE)
        self.assertEqual(track.video_id, "W3q8Od5qJio")

    def test_result_is_cached(self):
        calls = []

        def fetch(url, timeout):
            calls.append(url)
            return PAGE

        music.resolve("ду хаст", fetch=fetch)
        music.resolve("ду хаст", fetch=fetch)
        self.assertEqual(len(calls), 1)

    def test_failure_is_cached_too(self):
        calls = []

        def fetch(url, timeout):
            calls.append(url)
            return ""

        self.assertIsNone(music.resolve("ничего", fetch=fetch))
        self.assertIsNone(music.resolve("ничего", fetch=fetch))
        self.assertEqual(len(calls), 1)


class PlayUrlTests(unittest.TestCase):
    def setUp(self):
        music.reset_cache()
        self._state = config.MUSIC_SERVICE, config.MUSIC_AUTOPLAY
        config.MUSIC_SERVICE = "youtube"
        config.MUSIC_AUTOPLAY = True

    def tearDown(self):
        config.MUSIC_SERVICE, config.MUSIC_AUTOPLAY = self._state
        music.reset_cache()

    def test_youtube_autoplays(self):
        with mock.patch.object(music, "resolve", return_value=TRACK):
            url, title = music.play_url("ду хаст")
        self.assertEqual(url, "https://www.youtube.com/watch?v=W3q8Od5qJio&autoplay=1")
        self.assertTrue(title.startswith("Rammstein"))

    def test_autoplay_can_be_disabled(self):
        config.MUSIC_AUTOPLAY = False
        with mock.patch.object(music, "resolve", return_value=TRACK):
            url, _title = music.play_url("ду хаст")
        self.assertNotIn("autoplay", url)

    def test_youtube_music_uses_its_own_host(self):
        config.MUSIC_SERVICE = "youtube_music"
        with mock.patch.object(music, "resolve", return_value=TRACK):
            url, _title = music.play_url("ду хаст")
        self.assertTrue(url.startswith("https://music.youtube.com/watch?v="))

    def test_yandex_opens_search_without_title(self):
        config.MUSIC_SERVICE = "yandex"
        url, title = music.play_url("молчат дома")
        self.assertTrue(url.startswith("https://music.yandex.ru/search?text="))
        self.assertEqual(title, "")

    def test_unknown_service_falls_back_to_youtube(self):
        config.MUSIC_SERVICE = "spotify"
        with mock.patch.object(music, "resolve", return_value=TRACK):
            url, _title = music.play_url("ду хаст")
        self.assertIn("youtube.com/watch", url)

    def test_no_track_opens_search_page(self):
        with mock.patch.object(music, "resolve", return_value=None):
            url, title = music.play_url("абракадабра")
        self.assertIn("/results?search_query=", url)
        self.assertEqual(title, "")

    def test_title_falls_back_to_query(self):
        track = music.Track("W3q8Od5qJio", "",
                            "https://www.youtube.com/watch?v=W3q8Od5qJio")
        with mock.patch.object(music, "resolve", return_value=track):
            _url, title = music.play_url("nirvana lithium")
        self.assertEqual(title, "nirvana lithium")


class PlayMusicActionTests(unittest.TestCase):
    """Реплика ассистента: она должна честно говорить, что произошло."""

    class Actions(MusicMixin):
        pass

    def setUp(self):
        self.actions = self.Actions()
        music.reset_cache()

    def tearDown(self):
        music.reset_cache()

    def test_track_is_opened_and_named(self):
        opened = []
        with mock.patch.object(music, "play_url", return_value=("https://y/1", "Du Hast")), \
                mock.patch("actions.music.webbrowser.open", side_effect=opened.append):
            answer = self.actions.play_music("ду хаст")
        self.assertEqual(opened, ["https://y/1"])
        self.assertIn("Du Hast", answer)

    def test_search_is_reported_honestly(self):
        with mock.patch.object(music, "play_url",
                               return_value=("https://y/results", "")), \
                mock.patch("actions.music.webbrowser.open"):
            answer = self.actions.play_music("абракадабра")
        self.assertIn("поиск", answer)

    def test_reason_is_prepended(self):
        with mock.patch.object(music, "play_url", return_value=("https://y/1", "Du Hast")), \
                mock.patch("actions.music.webbrowser.open"):
            answer = self.actions.play_music("ду хаст", reason="Подобрала под вечер.")
        self.assertTrue(answer.startswith("Подобрала под вечер."))

    def test_empty_query_asks_again(self):
        self.assertIn("Повторите", self.actions.play_music(""))

    def test_browser_failure_is_reported(self):
        with mock.patch.object(music, "play_url", return_value=("https://y/1", "Du Hast")), \
                mock.patch("actions.music.webbrowser.open", side_effect=OSError("нет")):
            self.assertIn("Не удалось", self.actions.play_music("ду хаст"))


class BareMusicQueryTests(unittest.TestCase):
    """«Включи эси диси» — глагол есть, слова «песня» нет.

    Такие фразы не совпадают ни с одним синонимом, и раньше они уходили
    в нейросеть: та объясняла, как включить экран, вместо музыки.
    """

    def test_artist_after_verb(self):
        self.assertEqual(CreativeHandlers.bare_music_query("включи эси диси"), "эси диси")

    def test_other_verbs(self):
        for phrase in ("вруби рамштайн", "поставь nirvana lithium", "заведи моторхэд"):
            self.assertTrue(CreativeHandlers.bare_music_query(phrase), phrase)

    def test_fillers_are_dropped(self):
        self.assertEqual(
            CreativeHandlers.bare_music_query("включи мне пожалуйста ac/dc"), "ac/dc")

    def test_hardware_is_not_music(self):
        for phrase in ("включи свет", "включи экран", "включи телевизор",
                       "поставь будильник", "включи блютус"):
            self.assertEqual(CreativeHandlers.bare_music_query(phrase), "", phrase)

    def test_bare_verb_without_object(self):
        self.assertEqual(CreativeHandlers.bare_music_query("включи"), "")
        self.assertEqual(CreativeHandlers.bare_music_query("включи   "), "")

    def test_question_is_not_music(self):
        self.assertEqual(CreativeHandlers.bare_music_query("почему небо синее"), "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
