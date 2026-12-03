# -*- coding: utf-8 -*-
"""Создаёт релиз 4.0 на GitHub: тело берётся из release-notes.md.

Токен не печатается и не сохраняется: берётся у git credential helper и
живёт только в памяти процесса.
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import urllib.request

OWNER = "Dimonpekimon"
REPO = "Pyatnitsa-Vosk"
TAG = "v4.0"
NAME = "Пятница 4.0 — тестовая сборка отдельно, «ключи» и паритет команд"
NOTES = pathlib.Path("release-notes.md")


def token() -> str:
    """Забирает пароль у git credential fill, не показывая его."""
    out = subprocess.run(
        ["git", "credential", "fill"],
        input="protocol=https\nhost=github.com\n\n",
        capture_output=True, text=True, timeout=60,
    ).stdout
    for line in out.splitlines():
        if line.startswith("password="):
            return line[len("password="):].strip()
    raise SystemExit("нет сохранённого токена GitHub")


def api(url: str, payload: dict, tok: str) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, method="POST",
        headers={
            "Authorization": f"Bearer {tok}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "Pyatnitsa-Release",
        },
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> int:
    tok = token()
    body = NOTES.read_text(encoding="utf-8")
    url = f"https://api.github.com/repos/{OWNER}/{REPO}/releases"
    try:
        release = api(url, {
            "tag_name": TAG,
            "target_commitish": "test/voice-pipeline",
            "name": NAME,
            "body": body,
            "draft": False,
            "prerelease": False,
        }, tok)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        print("HTTP", exc.code, detail[:400])
        return 1
    print("release_id:", release["id"])
    print("html_url:", release["html_url"])
    print("upload_url:", release["upload_url"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
