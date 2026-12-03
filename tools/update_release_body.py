# -*- coding: utf-8 -*-
"""Обновляет тело релиза 4.0 из release-notes.md (PATCH, без пересоздания)."""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import urllib.request

OWNER = "Dimonpekimon"
REPO = "Pyatnitsa-Vosk"
RELEASE_ID = 468231796


def token() -> str:
    out = subprocess.run(
        ["git", "credential", "fill"],
        input="protocol=https\nhost=github.com\n\n",
        capture_output=True, text=True, timeout=60,
    ).stdout
    for line in out.splitlines():
        if line.startswith("password="):
            return line[len("password="):].strip()
    raise SystemExit("нет токена")


def main() -> int:
    tok = token()
    body = pathlib.Path("release-notes.md").read_text(encoding="utf-8")
    url = f"https://api.github.com/repos/{OWNER}/{REPO}/releases/{RELEASE_ID}"
    req = urllib.request.Request(
        url,
        data=json.dumps({"body": body}).encode("utf-8"),
        method="PATCH",
        headers={
            "Authorization": f"Bearer {tok}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "Pyatnitsa-Release",
        },
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    print("updated:", data["html_url"], "| body chars:", len(data["body"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
