# -*- coding: utf-8 -*-
"""Ставит готовый голосовой пак в банк фраз тестовой Пятницы.

Банк — это папка ``data/phrases`` с WAV и ``index.json``: нормализованная
фраза → имя файла. Раньше файлы собирались синтезом Piper при первом запуске;
теперь их можно просто положить — тогда Пятница говорит выбранным голосом
сразу, без синтеза и без задержки.

    python tools/install_voicepack.py
    python tools/install_voicepack.py --pack ../app/data/voicepack/silero-xenia

Скрипт не удаляет чужие фразы: записи с теми же ключами перезаписываются,
остальные остаются. Файлы, на которые больше не ссылается индекс, убираются —
иначе папка копит мусор от прошлых голосов.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import _bootstrap  # noqa: E402,F401  — собирает sys.path до voice
from voice.settings import PHRASES_DIR  # noqa: E402
from voice.tts import _phrase_file, normalize_phrase  # noqa: E402

#: Пак по умолчанию — тот, что собран для основного приложения.
DEFAULT_PACK = ROOT.parent / "app" / "data" / "voicepack" / "silero-xenia"


def load_index() -> dict:
    """Читает существующий индекс банка (битый — считаем пустым)."""
    path = PHRASES_DIR / "index.json"
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, str)}


def save_index(index: dict) -> None:
    """Пишет индекс атомарно: недописанный JSON ломал бы банк при старте."""
    PHRASES_DIR.mkdir(parents=True, exist_ok=True)
    target = PHRASES_DIR / "index.json"
    partial = target.with_suffix(".part")
    partial.write_text(json.dumps(index, ensure_ascii=False, indent=2, sort_keys=True),
                       encoding="utf-8")
    partial.replace(target)


def main() -> int:
    parser = argparse.ArgumentParser(description="Установка голосового пака в банк фраз")
    parser.add_argument("--pack", default=str(DEFAULT_PACK), help="папка пака с manifest.json")
    args = parser.parse_args()

    pack = Path(args.pack)
    manifest_path = pack / "manifest.json"
    if not manifest_path.exists():
        print(f"Нет манифеста: {manifest_path}")
        return 1
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    index = load_index()
    before = len(index)
    added = replaced = 0
    #: Файлы, пришедшие из пака. Всё остальное в индексе — записи прежнего
    #: голоса: если оставить их, Пятница на одной фразе звучала бы Ириной,
    #: а на соседней — xenia. Такие записи убираем, фраза соберётся заново
    #: уже голосом пака (Silero) при первом обращении.
    pack_files: set[str] = set()
    for item in manifest["items"]:
        source = pack / item["file"]
        if not source.exists():
            print(f"  пропуск: нет файла {item['file']}")
            continue
        key = normalize_phrase(item["text"])
        if not key:
            continue
        target = _phrase_file(item["text"])
        if key in index and index[key] == target.name:
            replaced += 1
        else:
            added += 1
        shutil.copyfile(source, target)
        index[key] = target.name
        pack_files.add(target.name)

    # Записи не из пака могут быть двух сортов: прежний голос (другая частота)
    # и фразы, синтезированные тем же Silero при старте. Вторые удалять нельзя:
    # они наши. Отличаем по частоте дискретизации пака.
    pack_rate = int(manifest.get("sample_rate", 48000))
    stale = {}
    for key, name in index.items():
        if name in pack_files:
            continue
        path = PHRASES_DIR / name
        if path.exists():
            try:
                with wave.open(str(path), "rb") as handle:
                    if handle.getframerate() == pack_rate:
                        continue
            except (OSError, wave.Error):
                pass
        stale[key] = name
    if stale:
        print(f"  убрано записей прежнего голоса: {len(stale)}")
        for key in stale:
            index.pop(key, None)

    save_index(index)

    # Чистка: файлы, на которые индекс больше не ссылается, — мусор прошлых голосов.
    keep = set(index.values())
    removed = 0
    for wav in PHRASES_DIR.glob("*.wav"):
        if wav.name not in keep:
            wav.unlink()
            removed += 1

    size = sum((PHRASES_DIR / name).stat().st_size for name in keep
               if (PHRASES_DIR / name).exists()) / 1e6
    print(f"Пак: {manifest.get('voice', '?')} ({manifest.get('engine', '?')})")
    print(f"Реплик в паке: {len(manifest['items'])}")
    print(f"Банк: было {before}, стало {len(index)} (новых {added}, перезаписано {replaced})")
    print(f"Удалено лишних файлов: {removed}")
    print(f"Размер банка: {size:.1f} МБ в {PHRASES_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
