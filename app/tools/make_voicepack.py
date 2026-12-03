# -*- coding: utf-8 -*-
"""Собирает голосовой пак: все короткие реплики Пятницы отдельными WAV.

Зачем паком, а не синтезом на лету: реплики банка (``responses.py``) — это
готовые короткие фразы, которые ассистент говорит чаще всего. Если лежат
файлы, ответ звучит мгновенно, одинаково и без задержки синтеза. Длинные
фразы (погода, курс, пересказ) в пак не входят — их собирает TTS по месту.

    python tools/make_voicepack.py --speaker xenia
    python tools/make_voicepack.py --speaker baya --out data/voicepack/silero-baya

Кладёт рядом ``manifest.json`` (что где лежит) и ``index.html`` — страницу
прослушивания. Голоса — Silero v4_ru: baya, kseniya, xenia (женские),
aidar, eugene (мужские, Пятнице не подходят, но пусть будут).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import wave
from pathlib import Path

import numpy as np

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import config  # noqa: E402
import responses  # noqa: E402
from textnorm import verbalize  # noqa: E402

#: Частота Silero. 48 кГц — родная для v4_ru, пересэмплирование только портит.
SAMPLE_RATE = 48000
#: Целевой уровень: одинаковая громкость всех файлов пака.
TARGET_RMS = 0.09          # ≈ −21 dBFS
PEAK_LIMIT = 0.98
#: Порог тишины для обрезки краёв (−46 dBFS).
SILENCE = 0.005
PAD = 0.02                 # 20 мс воздуха по краям


def trim(audio: np.ndarray) -> np.ndarray:
    """Обрезает тишину по краям: в паке не нужны паузы неизвестной длины."""
    loud = np.abs(audio) > SILENCE
    if not loud.any():
        return audio
    first = int(np.argmax(loud))
    last = len(audio) - int(np.argmax(loud[::-1]))
    pad = int(PAD * SAMPLE_RATE)
    return audio[max(0, first - pad):min(len(audio), last + pad)]


def normalize(audio: np.ndarray) -> np.ndarray:
    """Выравнивает громкость по RMS, не давая пику упереться в предел."""
    rms = float(np.sqrt(np.mean(audio ** 2)) + 1e-9)
    audio = audio * (TARGET_RMS / rms)
    peak = float(np.max(np.abs(audio)))
    if peak > PEAK_LIMIT:
        audio = audio * (PEAK_LIMIT / peak)
    return audio


#: Мужские формы, которые в репликах Пятницы всегда означают ошибку: она
#: женщина. «Снимок готов» и «компьютер занят» сюда не попадают — там
#: подлежащее не она, и форма правильная.
SELF_MASCULINE = re.compile(
    r"\b(готов|рад|должен|уверен|согласен|весь|сам|один|прав|виноват|"
    r"внимателен|осторожен|понял|записал|отправил|вернул|расслышал|"
    r"рассказал|сделал|проверил|нашёл|нашел|успел|смог|был|поспешил)\b",
    re.IGNORECASE)


def grammar_warnings(items: list) -> list:
    """Ищет мужские формы там, где речь о самой Пятнице.

    Признак «о ней»: форма начинает предложение (в том числе после «сэр.»)
    или стоит в пределах 30 знаков после «я». Так «Готов к работе» и
    «Понял.» ловятся, а «Снимок готов» и «компьютер занят» — нет: там
    подлежащее — предмет, и мужская форма правильная.
    """
    found = []
    for intent, index, text in items:
        low = text.lower()
        for match in SELF_MASCULINE.finditer(low):
            prefix = low[:match.start()]
            at_start = not prefix.strip() or bool(re.search(r"[.!?…]\s+$", prefix))
            after_me = bool(re.search(r"(^|\W)я\s[^.!?…]{0,30}$", prefix))
            if at_start or after_me:
                found.append((intent, index, text))
                break
    return found


#: Ручные правки ударений. Ключ — слово в нижнем регистре, значение — та же
#: словоформа с «+» перед ударной гласной (так Silero понимает ударение).
#:
#: Откуда список: у Silero v4 своя расстановка ударений, и она не всегда верна.
#: Проверял так — синтезировал слово без метки и с меткой на каждой гласной;
#: вариант, звучащий в точности как немаркированный, и есть выбор модели.
#: Дальше сравнил с ruaccent и вручную разобрал расхождения в контексте фразы.
#: «На связи» модель читала как «связи́», «свои» — как «сво́и», «проснусь» —
#: как «про́снусь», «по-своему» — как «по-свое́му». Эти четыре и правим.
#: «по-другому» модель произносит верно, метка оставлена как страховка:
#: если она совпадает с выбором модели, звук не меняется.
STRESS_OVERRIDES = {
    "связи": "св+язи",
    "свои": "сво+и",
    "проснусь": "просн+усь",
    "по-своему": "по-св+оему",
    "по-другому": "по-друг+ому",
}


def apply_stress(text: str) -> str:
    """Расставляет метки ударения в словах из ``STRESS_OVERRIDES``.

    Регистр сохраняется: «Связи» в начале фразы останется с большой буквы,
    иначе Silero прочтёт слово как имя собственное.
    """
    def fix(match):
        word = match.group(0)
        marked = STRESS_OVERRIDES.get(word.lower())
        if not marked:
            return word
        return marked[0].upper() + marked[1:] if word[0].isupper() else marked

    return re.sub(r"[А-Яа-яЁё-]+", fix, text)


def collect() -> list:
    """Все реплики банка: (интент, номер, текст).

    Приветствия запуска (``_STARTUP``) — списки вариантов на каждое время
    суток, а не строки: если прогнать список через ``str()``, в пак попадёт
    его питоновское представление со скобками и кавычками, и Silero прочтёт
    это вслух. Поэтому разворачиваем.
    """
    items = []
    name = getattr(config, "ASSISTANT_NAME", "Пятница")
    skipped = 0
    for intent, phrases in responses.ResponseBank._responses.items():
        for index, text in enumerate(phrases, start=1):
            text = str(text).strip().replace("{name}", name)
            # {reason} и {value} подставляет движок в момент ответа — такую
            # реплику нельзя записать заранее: получится «потому что причина».
            if "{" in text:
                skipped += 1
                continue
            items.append((intent, index, text))
    for key, value in getattr(responses.ResponseBank, "_STARTUP", {}).items():
        variants = [value] if isinstance(value, str) else list(value)
        for index, text in enumerate(variants, start=1):
            items.append((f"startup_{key}", index, str(text).strip().replace("{name}", name)))
    if skipped:
        print(f"  пропущено {skipped} реплик с подстановкой в момент ответа", flush=True)
    return items


def build(speaker: str, out_dir: Path, limit: int | None = None) -> dict:
    import torch

    model, _ = torch.hub.load("snakers4/silero-models", "silero_tts",
                              language="ru", speaker="v4_ru", trust_repo=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    items = collect()
    if limit:
        items = items[:limit]

    # Пятница — женщина: мужские формы в репликах о ней слышны сразу.
    # Не блокируем сборку (реплики мог писать человек и намеренно), но
    # показываем список — глазами это проверять дороже.
    warnings = grammar_warnings(items)
    if warnings:
        print(f"  ВНИМАНИЕ: {len(warnings)} реплик с мужскими формами о Пятнице:")
        for intent, index, text in warnings[:10]:
            print(f"    {intent}[{index}] {text[:70]}")
    else:
        print("  мужских форм о Пятнице не найдено", flush=True)

    manifest = {"voice": speaker, "engine": "silero-v4_ru",
                "sample_rate": SAMPLE_RATE, "generated": time.strftime("%Y-%m-%d %H:%M"),
                "count": len(items), "items": []}

    started = time.time()
    for number, (intent, index, text) in enumerate(items, start=1):
        # Сначала числа словами, потом ударения: иначе «21:36» Silero
        # просто выбросит, и реплика останется без самого главного.
        spoken = apply_stress(verbalize(text))
        audio = model.apply_tts(text=spoken, speaker=speaker, sample_rate=SAMPLE_RATE,
                                put_accent=True, put_yo=True).numpy()
        audio = normalize(trim(audio))
        name = f"{number:04d}-{intent}-{index:02d}.wav"
        path = out_dir / name
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(SAMPLE_RATE)
            handle.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
        manifest["items"].append({
            "file": name, "intent": intent, "text": text,
            "spoken": spoken,
            "seconds": round(len(audio) / SAMPLE_RATE, 2),
        })
        if number % 50 == 0:
            print(f"  {number}/{len(items)}", flush=True)

    manifest["seconds_total"] = round(sum(i["seconds"] for i in manifest["items"]), 1)
    manifest["build_seconds"] = round(time.time() - started, 1)
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return manifest


def page(out_dir: Path, manifest: dict) -> None:
    """Страница прослушивания: реплики сгруппированы по интенту."""
    from html import escape
    from urllib.parse import quote

    groups: dict = {}
    for item in manifest["items"]:
        groups.setdefault(item["intent"], []).append(item)

    blocks = []
    for intent, items in groups.items():
        rows = "".join(
            f'<div class="row"><span class="txt">{escape(i["text"])}</span>'
            f'<span class="dur">{i["seconds"]:.1f} с</span>'
            f'<audio controls preload="none" src="{quote(i["file"])}"></audio></div>'
            for i in items)
        blocks.append(f'<section class="grp"><h3>{escape(intent)} '
                      f'<span class="n">{len(items)}</span></h3>{rows}</section>')

    css = """
:root{--bg:#f6f4f0;--card:#fff;--ink:#1b1a18;--muted:#6d6862;--line:#e3dfd7;--accent:#8a5a2b}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font-family:-apple-system,"Segoe UI",Roboto,Arial,sans-serif;line-height:1.5}
.wrap{max-width:980px;margin:0 auto;padding:44px 24px 72px}
.kicker{font-size:12px;letter-spacing:.18em;text-transform:uppercase;color:var(--accent);font-weight:600}
h1{font-family:Georgia,serif;font-weight:400;font-size:40px;margin:10px 0 10px}
.lede{color:var(--muted);max-width:640px;margin:0 0 28px}
.grp{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px 20px;margin-bottom:12px}
.grp h3{margin:0 0 10px;font-size:15px;font-weight:600}
.n{font-weight:400;color:var(--muted);font-size:12px}
.row{display:grid;grid-template-columns:1fr 52px 240px;gap:12px;align-items:center;padding:6px 0;border-top:1px solid #f1ede5}
.row:first-of-type{border-top:none}
.txt{font-size:13.5px}.dur{font-size:11.5px;color:var(--muted);text-align:right}
audio{width:100%;height:30px}
footer{margin-top:28px;font-size:12.5px;color:var(--muted)}
@media(max-width:700px){.row{grid-template-columns:1fr}.dur{text-align:left}}
"""
    html = f"""<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Голосовой пак · {escape(manifest['voice'])}</title><style>{css}</style></head>
<body><div class="wrap">
<div class="kicker">Пятница · голосовой пак</div>
<h1>{escape(manifest['voice'])} — {manifest['count']} реплик</h1>
<p class="lede">Короткие фразы банка, каждая отдельным файлом. Собрано
{manifest['generated']}, {manifest['seconds_total']} секунд речи за
{manifest['build_seconds']} с синтеза. Голос Silero v4_ru.</p>
{"".join(blocks)}
<footer>Файлы лежат рядом со страницей, описание — в manifest.json.</footer>
</div></body></html>"""
    (out_dir / "index.html").write_text(html, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Голосовой пак Пятницы")
    parser.add_argument("--speaker", default="xenia",
                        help="baya | kseniya | xenia | aidar | eugene")
    parser.add_argument("--out", default=None, help="папка пака")
    parser.add_argument("--limit", type=int, default=None, help="только N реплик (проба)")
    args = parser.parse_args()

    out_dir = Path(args.out) if args.out else Path(config.BASE_DIR) / "data" / "voicepack" / f"silero-{args.speaker}"
    manifest = build(args.speaker, out_dir, args.limit)
    page(out_dir, manifest)
    size = sum(f.stat().st_size for f in out_dir.glob("*.wav")) / 1e6
    print(f"Готово: {manifest['count']} файлов, {manifest['seconds_total']} с речи, "
          f"{size:.1f} МБ → {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
