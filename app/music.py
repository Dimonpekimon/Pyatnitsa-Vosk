# -*- coding: utf-8 -*-
"""Музыка по названию: поиск трека и ссылка на воспроизведение.

«Включи песню ду хаст» должна не открыть поиск, а заиграть. Поэтому трек
ищется заранее: берётся первый результат поиска YouTube и открывается сразу
с ``autoplay=1``. Если сеть не ответила, открывается страница поиска — человек
увидит список и нажмёт нужное сам. Не открыть ничего хуже: команда выглядела
бы сломанной, а браузер всё равно пришлось бы открывать вручную.

Модуль ничего не запускает — это делает ``actions/music.py``. Благодаря этому
поиск проверяется тестами без браузера и без сети: подменяется одна функция
:func:`_fetch`.

Сервис задаётся настройкой ``MUSIC_SERVICE``: ``youtube`` (по умолчанию),
``youtube_music``, ``yandex`` (Яндекс.Музыка) или ``vk``. У последних двух
автозапуск не поддерживается — открывается страница поиска.
"""

from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass

import config
from utils import log

#: Адреса. Плейсхолдеры подставляются через ``str.format`` — так видно, что
#: именно уходит в браузер, и это легко проверить тестом.
_SEARCH_URL = "https://www.youtube.com/results?search_query={query}&hl=ru"
_WATCH_URL = "https://www.youtube.com/watch?v={video_id}"
_MUSIC_WATCH_URL = "https://music.youtube.com/watch?v={video_id}"
_YANDEX_URL = "https://music.yandex.ru/search?text={query}"
_VK_URL = "https://vk.com/audio?q={query}"

#: Что умеет ``MUSIC_SERVICE``. Неизвестное значение — не ошибка: берём YouTube.
SERVICES = ("youtube", "youtube_music", "yandex", "vk")

#: Представляемся обычным браузером: без User-Agent YouTube отдаёт заглушку
#: без данных, и поиск «находил» бы пустоту.
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

#: Название берётся из данных страницы (``ytInitialData``), а не регуляркой по
#: всему HTML: рядом с названием лежат бейджи («Джем») и длительность («1:16»),
#: и «первый текст после videoId» оказывался то тем, то другим. Разбор JSON
#: даёт именно заголовок ролика.
#: Регулярка осталась запасным путём: если формат страницы изменится, ролик
#: всё равно найдётся — просто без подписи.
_VIDEO_ID_RE = re.compile(r'"videoId":"([\w-]{11})"')

#: Начало данных страницы. Имя переменной YouTube менял (``ytInitialData``),
#: поэтому ищем по подстроке, а не по точному виду скрипта.
_DATA_MARKER = "ytInitialData"

#: Экранирование из JSON страницы: ``\u0026`` — это «&» в названии трека.
_ESCAPES = (("\\u0026", "&"), ("\\u003c", "<"), ("\\u003e", ">"),
            ('\\"', '"'), ("\\/", "/"), ("\\n", " "))

#: Кэш ответов: одну и ту же песню часто просят дважды («включи ещё раз»),
#: а поиск занимает около секунды. Неудача кэшируется тоже — иначе при
#: недоступной сети каждая команда снова ждала бы таймаут.
CACHE_TTL_SEC = 600.0
_CACHE_MAX = 32
_cache: dict = {}

#: Служебные слова, которые не являются названием песни.
_QUERY_FILLERS = ("пожалуйста", "сэр", "мне", "плиз")

#: Кавычки и скобки: «включи песню «Ду хаст»» — кавычки в запрос не идут.
_QUERY_QUOTES = "«»\"'“”`()[]"


@dataclass(frozen=True)
class Track:
    """Найденный трек: идентификатор, название и ссылка на YouTube."""

    video_id: str
    title: str
    url: str


def clean_query(raw: str) -> str:
    """Название песни из произнесённой фразы.

    Убирает кавычки, вежливые вставки и лишние пробелы: «включи песню
    «Ду хаст», пожалуйста» -> «Ду хаст». Пустая строка — названия нет.
    """
    text = (raw or "").strip()
    for filler in _QUERY_FILLERS:
        text = re.sub(rf"\b{filler}\b", " ", text, flags=re.IGNORECASE)
    # Кавычки снимаем последними: «Ду хаст», пожалуйста — после удаления
    # «пожалуйста» закрывающая кавычка оказывается в середине и не снималась.
    text = " ".join(text.split()).strip(_QUERY_QUOTES + " ,.-—–")
    return text[:120]


def search_url(query: str) -> str:
    """Страница поиска YouTube для запроса."""
    return _SEARCH_URL.format(query=urllib.parse.quote_plus(clean_query(query)))


def _fetch(url: str, timeout: float) -> str:
    """Загружает страницу. Пустая строка — не достучались.

    Ошибка сети здесь ожидаема (нет интернета, YouTube медленный), поэтому она
    не поднимается наверх: вызывающий просто откроет страницу поиска.
    """
    request = urllib.request.Request(url, headers={
        "User-Agent": _USER_AGENT,
        "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.5",
    })
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read().decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001 — сеть бывает любой
        log(f"Поиск трека не удался: {exc.__class__.__name__}: {exc}", "debug")
        return ""


def _clean_title(raw: str) -> str:
    """Название без JSON-мусора и хвоста «- YouTube»."""
    title = raw
    for escaped, plain in _ESCAPES:
        title = title.replace(escaped, plain)
    title = " ".join(title.split()).strip()
    for tail in (" - YouTube", " - YouTube Music"):
        if title.endswith(tail):
            title = title[: -len(tail)].strip()
    return title[:120]


#: Где в названии ролика начинается «служебный хвост»: «(Official Video)»,
#: «| Remastered», «— Live». Всё это голосом читать незачем.
_TITLE_CUTS = (" (", " [", " | ", " — ", " – ")


def short_title(title: str, limit: int = 60) -> str:
    """Название трека, которое не стыдно произнести вслух.

    В названиях роликов живут «(Official 4K Video)», «| Remastered 2011» и
    рекламные хвосты через точку — целиком это читается как бесконечность.
    Поэтому служебный хвост отрезается, а остаток ограничивается по длине.
    """
    text = " ".join((title or "").split())
    for separator in _TITLE_CUTS:
        index = text.find(separator)
        if index > 0:
            text = text[:index]
    head, dot, _tail = text.partition(". ")
    if dot and len(head) >= 10:
        text = head
    text = text.strip(" -–—|")
    if len(text) > limit:
        cut = text[:limit].rsplit(" ", 1)[0] or text[:limit]
        text = cut.rstrip(" ,.-—") + "…"
    return text


def _initial_data(html: str):
    """Разбирает ``ytInitialData`` из страницы. None — данных нет.

    Ищем первую ``{`` после имени переменной и идём по скобкам, считая глубину
    и пропуская строки: так объект вырезается целиком, без хрупкой регулярки
    на мегабайт JSON.
    """
    index = html.find(_DATA_MARKER)
    if index < 0:
        return None
    start = html.find("{", index)
    if start < 0:
        return None
    depth = 0
    in_string = False
    escaped = False
    for position in range(start, len(html)):
        char = html[position]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(html[start:position + 1])
                except ValueError:
                    return None
    return None


def _renderer_title(renderer: dict) -> str:
    """Заголовок ролика: ``title.runs[0].text`` или ``title.simpleText``."""
    title = renderer.get("title")
    if isinstance(title, dict):
        runs = title.get("runs")
        if isinstance(runs, list) and runs and isinstance(runs[0], dict):
            return str(runs[0].get("text") or "")
        return str(title.get("simpleText") or "")
    return ""


def _first_video(node):
    """Первый ``videoRenderer`` в дереве данных: ``(video_id, title)``."""
    if isinstance(node, dict):
        renderer = node.get("videoRenderer")
        if isinstance(renderer, dict) and renderer.get("videoId"):
            return str(renderer["videoId"]), _renderer_title(renderer)
        for value in node.values():
            found = _first_video(value)
            if found:
                return found
    elif isinstance(node, list):
        for item in node:
            found = _first_video(item)
            if found:
                return found
    return None


def parse_track(html: str) -> Track | None:
    """Первый ролик из страницы поиска. None — страница без результатов."""
    if not html:
        return None
    found = _first_video(_initial_data(html))
    if found:
        video_id, title = found
        return Track(video_id, _clean_title(title), _WATCH_URL.format(video_id=video_id))
    # Данные не разобрались (страница изменилась) — но ролик, возможно, есть:
    # играть можно и без подписи, лишь бы идентификатор нашёлся.
    only = _VIDEO_ID_RE.search(html)
    if only is None:
        return None
    return Track(only.group(1), "", _WATCH_URL.format(video_id=only.group(1)))


def resolve(query: str, timeout: float | None = None, fetch=None) -> Track | None:
    """Ищет трек по названию. None — не нашла (сеть, пустой запрос).

    ``fetch`` подменяется в тестах: так проверяется разбор страницы без сети.
    """
    cleaned = clean_query(query)
    if not cleaned:
        return None
    key = cleaned.lower()
    now = time.monotonic()
    cached = _cache.get(key)
    if cached is not None and cached[0] > now:
        return cached[1]

    timeout = float(getattr(config, "MUSIC_TIMEOUT", 5) or 5) if timeout is None else float(timeout)
    loader = fetch or _fetch
    track = parse_track(loader(search_url(cleaned), timeout))

    if len(_cache) >= _CACHE_MAX:
        _cache.clear()
    _cache[key] = (now + CACHE_TTL_SEC, track)
    return track


def play_url(query: str, service: str | None = None) -> tuple:
    """Ссылка для браузера и название трека: ``(url, title)``.

    ``title`` пустой только тогда, когда трек не нашёлся и открывается страница
    поиска. Если ролик есть, а подписи к нему в странице не оказалось, названием
    становится сам запрос: «Включаю „nirvana lithium“» лучше, чем «ничего не
    нашла» при играющем треке.
    """
    cleaned = clean_query(query)
    if not cleaned:
        return "", ""
    service = str(service or getattr(config, "MUSIC_SERVICE", "youtube") or "youtube")
    service = service.strip().lower()
    if service not in SERVICES:
        service = "youtube"

    if service == "yandex":
        return _YANDEX_URL.format(query=urllib.parse.quote_plus(cleaned)), ""
    if service == "vk":
        return _VK_URL.format(query=urllib.parse.quote_plus(cleaned)), ""

    track = resolve(cleaned)
    if track is None:
        return search_url(cleaned), ""

    template = _MUSIC_WATCH_URL if service == "youtube_music" else _WATCH_URL
    url = template.format(video_id=track.video_id)
    if getattr(config, "MUSIC_AUTOPLAY", True):
        # Без этого параметра вкладка открывается на паузе: человек сказал
        # «включи», а ему показали кнопку play.
        url += "&autoplay=1"
    return url, track.title or cleaned


def reset_cache() -> None:
    """Сбрасывает кэш поиска — нужен тестам, чтобы они не зависели друг от друга."""
    _cache.clear()
