# -*- coding: utf-8 -*-
"""Проверка обновлений: какая версия последняя и где её скачать.

Установщик «всё внутри», поэтому человек остаётся на своей сборке навсегда:
обновиться ему никто не сообщает. Модуль спрашивает GitHub о последнем
релизе, сравнивает с ``config.APP_VERSION`` и отдаёт готовую фразу.

Только информация: ни скачивания, ни подмены файлов. Автообновление с
самозаменой exe — это отдельное решение владельца, а не побочный эффект
проверки версии.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

import config
from utils import log

#: Репозиторий с релизами. Имя может смениться — тогда ответ 404 превращается
#: в честное «не смогла проверить», а не в падение.
GITHUB_REPO = "Dimonpekimon/Pyatnitsa-Vosk"

#: Адрес последнего релиза в API.
RELEASES_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"

#: Страница релизов — запасная ссылка, если в ответе нет html_url.
RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases/latest"

#: GitHub отвечает быстро; пять секунд — уже «нет связи», иначе окно висит.
TIMEOUT_SEC = 5.0

#: Анонимный API даёт 60 запросов в час, поэтому ответ живёт сутки.
CACHE_TTL_SEC = 24 * 60 * 60

#: GitHub отклоняет запросы без User-Agent.
USER_AGENT = "Pyatnitsa-Vosk-Updater"

_NUMBERS_RE = re.compile(r"\d+")


def cache_file() -> Path:
    """Путь к кэшу ответа GitHub."""
    return Path(config.UPDATE_CHECK_FILE)


# =====================================================================
#  ВЕРСИИ
# =====================================================================
def version_tuple(text: str) -> tuple:
    """«3.7.0» -> (3, 7, 0). Всё, что не число, отбрасывается."""
    return tuple(int(part) for part in _NUMBERS_RE.findall(str(text or "")))


def compare_versions(first: str, second: str) -> int:
    """Сравнивает версии: -1 — первая младше, 0 — равны, 1 — старше.

    Сравнение по числам, а не по строкам: «3.10.0» новее «3.9.0», хотя
    посимвольно это не так. Хвостовые нули не важны: «3.6» и «3.6.0» — одно.
    """
    left, right = version_tuple(first), version_tuple(second)
    if not left or not right:
        return 0
    size = max(len(left), len(right))
    left += (0,) * (size - len(left))
    right += (0,) * (size - len(right))
    if left == right:
        return 0
    return -1 if left < right else 1


# =====================================================================
#  СЕТЬ И КЭШ
# =====================================================================
def _fetch_release() -> dict | None:
    """Спрашивает GitHub. ``None`` — не получилось (сеть, 404, мусор)."""
    request = urllib.request.Request(
        RELEASES_URL,
        headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SEC) as response:
            payload = json.loads(response.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        # 404 — репозиторий переименован или закрыт; 403 — исчерпан лимит.
        log(f"GitHub не отдал релиз: {exc.code}.", "warn")
        return None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        log(f"Проверка обновлений: нет связи ({exc}).", "warn")
        return None
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        log(f"Проверка обновлений: странный ответ ({exc}).", "warn")
        return None
    if not isinstance(payload, dict):
        return None
    tag = str(payload.get("tag_name") or payload.get("name") or "").strip()
    version = ".".join(str(part) for part in version_tuple(tag))
    if not version:
        log("Проверка обновлений: в ответе нет версии.", "warn")
        return None
    url = str(payload.get("html_url") or RELEASES_PAGE).strip() or RELEASES_PAGE
    return {"version": version, "url": url,
            "name": str(payload.get("name") or "").strip()}


def _read_cache() -> dict | None:
    """Свежий кэш или ``None``, если его нет либо он протух."""
    path = cache_file()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    release = data.get("release")
    checked_at = data.get("checked_at")
    if not isinstance(release, dict) or not isinstance(checked_at, (int, float)):
        return None
    if time.time() - checked_at > CACHE_TTL_SEC:
        return None
    return release


def _write_cache(release: dict) -> None:
    """Кладёт ответ в кэш. Ошибка записи не мешает ответу."""
    path = cache_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"checked_at": time.time(), "release": release},
                                   ensure_ascii=False), encoding="utf-8")
    except OSError as exc:
        log(f"Не удалось сохранить кэш обновлений: {exc}", "debug")


def latest_release(force: bool = False) -> dict | None:
    """Последний релиз: {"version", "url", "name"} или ``None``.

    ``force=True`` — спросить GitHub заново, не глядя на кэш. Ошибки сети не
    кэшируются: иначе после одного «нет связи» сутки врало бы то же самое.
    """
    if not force:
        cached = _read_cache()
        if cached is not None:
            return cached
    release = _fetch_release()
    if release is not None:
        _write_cache(release)
    return release


# =====================================================================
#  ОТВЕТ
# =====================================================================
def check() -> str:
    """Готовая фраза про версии. Сеть проверяется здесь, не в обработчике."""
    current = str(config.APP_VERSION or "").strip()
    release = latest_release()
    if release is None:
        return "Не смогла проверить: нет связи."
    latest = release["version"]
    if compare_versions(current, latest) >= 0:
        return f"У вас последняя версия, {current}."
    return f"У вас {current}, последняя {latest}. Скачать: {release['url']}"
