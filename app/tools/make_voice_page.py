# -*- coding: utf-8 -*-
"""Собирает страницу сравнения голосов: outputs/voice-samples/index.html.

Запускать из папки app::

    python tools/make_voice_page.py

Берёт готовые WAV из ``outputs/voice-samples`` и замеры из
``outputs/voice-samples/metrics.json`` (высота тона по YIN и CER —
распознавание sherpa-onnx по трём фразам). Стили — в ``_style.css``
рядом со страницей. Сами образцы делает ``python voice.py samples``.
"""

import html
import json
import os
import sys
sys.path.insert(0, os.getcwd())
from pathlib import Path
from urllib.parse import quote
import config
import voices

OUT = Path(config.BASE_DIR) / "outputs" / "voice-samples"
M = json.loads((OUT / "metrics.json").read_text(encoding="utf-8"))

LABELS = {"01-приветствие": "Приветствие", "02-ответ": "Ответ с числами",
          "03-длинная": "Длинная фраза"}

MAIN = ["irina", "mari", "sova200", "kat580"]
NEW = [
    ("april420", "Апрель 420", "самый высокий из новых — почти детский тембр при чистой дикции"),
    ("april682", "Апрель 682", "ещё тоньше и звонче «Апреля», на длинных фразах чуть спешит"),
    ("terra5319", "Терра 5319", "ровный средний женский — ближайший аналог «Совы», но собраннее"),
    ("terra5839", "Терра 5839", "та же дикторша, другая эпоха обучения: мягче и плотнее"),
    ("terra5862", "Терра 5862", "сестра предыдущей, чуть темнее в низах"),
    ("terra5871", "Терра 5871", "самая «взрослая» из Терр, спокойная подача"),
    ("fr6800", "FR 6800", "низкий женский, спокойный — но разборчивость худшая из всех"),
]

def chips(key, extra=""):
    m = M.get(key, {})
    return (f'<span class="chip">{m.get("f0",0):.0f} Гц</span>'
            f'<span class="chip">CER {m.get("cer",0):.1f}%</span>' + extra)

def player(fname, label):
    return (f'<div class="pl"><span class="pl-label">{label}</span>'
            f'<audio controls preload="none" src="{quote(fname)}"></audio></div>')

def card(key, title, note, meta_chips, active=False, cls=""):
    files = {lang: f"{key}-{lang}.wav" for lang in LABELS
             if (OUT / f"{key}-{lang}.wav").exists()}
    players = "".join(player(name, LABELS[lang]) for lang, name in files.items())
    m = M.get(key, {})
    return f'''
    <article class="card{' active' if active else ''} {cls}" data-key="{key}">
      <div class="card-head">
        <div>
          <h3>{title} <span class="mono">{key}</span></h3>
          <div class="chips">{meta_chips}</div>
        </div>
        <div class="stat">{m.get('dur',0):.1f} с</div>
      </div>
      <p class="note">{note}</p>
      <div class="players">{players}</div>
    </article>'''

main_cards, new_cards, greet = [], [], []
for key in MAIN:
    info = voices.VOICE_CATALOG[key]
    active = key == voices.active_name()
    extra = (f'<span class="chip">темп {info["speed"]:.2f}</span>'
             f'<span class="chip">тембр {info.get("tone","off")}</span>'
             + ('<span class="chip now">сейчас</span>' if active else ''))
    main_cards.append(card(key, info["title"], html.escape(info["note"]), chips(key, extra), active))
    greet.append((key, f"{key}-01-приветствие.wav"))

for key, title, note in NEW:
    new_cards.append(card(key, title, note, chips(key)))
    greet.append((key, f"{key}-01-приветствие.wav"))

tone_cards = []
prof_names = {"off": "без обработки", "soft": "мягче", "confident": "собраннее", "brisk": "бодрее"}
for key in ("irina", "mari", "sova200", "kat580"):
    inner = []
    for prof in ("off", "soft", "confident", "brisk"):
        p = OUT / f"tone-{key}-{prof}.wav"
        if not p.exists():
            continue
        inner.append(f'''<div class="tone-row">
          <span class="tone-name">{prof_names[prof]}<span class="mono"> {prof}</span></span>
          <audio controls preload="none" src="{quote(p.name)}"></audio></div>''')
    tone_cards.append(f'<div class="tone-card"><h4>{voices.VOICE_CATALOG[key]["title"]}</h4>{"".join(inner)}</div>')

GREET_JSON = "[" + ",".join(f'["{k}","{quote(f)}"]' for k, f in greet) + "]"

CSS = open(Path(config.BASE_DIR) / "outputs" / "voice-samples" / "_style.css", encoding="utf-8").read() \
    if (Path(config.BASE_DIR) / "outputs" / "voice-samples" / "_style.css").exists() else ""

HTML = f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Пятница — все женские голоса</title>
<style>{CSS}</style>
</head>
<body>
<div class="wrap">
<header>
  <div class="kicker">Пятница · синтез речи</div>
  <h1>Одиннадцать женских голосов</h1>
  <p class="lede">Все русские модели Piper, какие существуют: четыре официальные и семь из сообщества. Офлайн, локально, без облака. У каждой три фразы и два замера — высота тона и разборчивость.</p>
</header>
<div class="bar">
  <button class="primary" id="playall">Прослушать все приветствия подряд</button>
  <button id="stopall" disabled>Стоп</button>
  <span class="hint" id="hint">11 голосов · 33 образца · 16 вариантов тембра</span>
</div>

<h2 style="margin-top:8px">Базовый набор</h2>
<p class="sub">Четыре модели, которые уже были в каталоге. Цифры в чипах — замер по этим самым файлам, а не паспорт модели. CER — доля ошибок распознавания на трёх фразах: чем меньше, тем чище дикция.</p>
{"".join(main_cards)}

<h2>Раунд второй: сообщество</h2>
<p class="sub">Ещё семь женских моделей из репозитория <span class="mono">rraaww/ru_piper</span>. Обучены на коротких записях, поэтому характер у каждой свой — и огрехи тоже.</p>
{"".join(new_cards)}

<div class="note-box">
<b>Отдельно: «Дикт» (dict), 157 Гц, CER 5.1%.</b> Голос пограничный — либо контральто, либо тихий мужчина: на слух я не проверял, а по высоте тона он ровно между. В основной список не ставлю, но файлы лежат рядом (<span class="mono">dict-01-приветствие.wav</span>), если захотите послушать сами.
</div>

<h2>Короткий вывод</h2>
<div class="note-box">
<b>Ирина</b> и <b>Мари</b> делят первое место по разборчивости — 1.3% ошибок. Разница в характере: Ирина ровная и взрослая, Мари держится только на темпе 1.35 и профиле <code>brisk</code>, без них вянет. <b>Терра 5319</b> — 2.6% при 232 Гц: то же место, что у Совы, но аккуратнее. <b>Апрель 420</b> и <b>Апрель 682</b> — 270 и 287 Гц, CER 4.5%: заметно моложе всех, ценой лёгкой спешки. <b>FR 6800</b> — 196 Гц и 11.5% ошибок: красивый тембр, для ассистента не годится. <b>Сова</b> — 5.1%, на длинных фразах плывёт.
</div>

<h2>Один голос, четыре характера</h2>
<p class="sub">Обработка тембра после синтеза: тот же голос, разная подача.</p>
<div class="tone-grid">{"".join(tone_cards)}</div>
<div class="note-box" style="margin-top:16px">
<b>Мужские модели не рассматриваем.</b> Дмитрий, Денис и Руслан удалены с диска: Пятница — женщина. Руслан вдобавок под лицензией CC&nbsp;BY-NC-SA — только некоммерческое использование.
</div>

<h2>Резерв: edge-tts</h2>
<p class="sub">Нейронные голоса Microsoft — живее по интонации, но нужен интернет и уходит в облако.</p>
<div class="note-box">
<b>Сейчас недоступен.</b> Проверка 2 декабря: рукопожатие с сервером Microsoft отбивается ошибкой <code>403</code> ещё до синтеза — «Светлана» не отдала ни байта. Сборка edge-tts 7.2.8, конфигурация Пятницы ни при чём. Пока Piper работает локально, это не мешает; но как аварийный резерв он сейчас пустой.
</div>

<h2>Как переключить</h2>
<p class="sub">Голоса из сообщества пока не в каталоге — их можно поставить вручную, я это сделаю по вашему выбору.</p>
<div class="note-box">
<code>python voice.py use irina</code> — выбрать голос из каталога<br>
<code>python voice.py tone confident</code> — характер: off · soft · confident · brisk · auto<br>
<code>python voice.py test irina --play</code> — пробная фраза и замеры<br>
<code>python voice.py list</code> — что есть и что выбрано
</div>
<footer>Piper, ru_RU · medium, 22 050 Гц. Замеры CER — распознавание sherpa-onnx по трём фразам, 2 декабря 2026. Файлы лежат рядом с этой страницей.</footer>
</div>
<script>
const list = {GREET_JSON};
let cur = null, idx = 0, playing = false;
const btn = document.getElementById('playall');
const stop = document.getElementById('stopall');
const hint = document.getElementById('hint');
function mark(key, on){{
  document.querySelectorAll('.card').forEach(c => {{
    c.classList.toggle('playing', on && c.dataset.key === key);
  }});
}}
function step(){{
  if(!playing || idx >= list.length){{ finish(); return; }}
  const [key, src] = list[idx++];
  cur = new Audio(src);
  mark(key, true);
  hint.textContent = 'Играет: ' + key;
  cur.onended = () => {{ mark(key, false); step(); }};
  cur.play().catch(() => {{ mark(key, false); step(); }});
}}
function finish(){{
  playing = false; hint.textContent = 'Готово.';
  btn.disabled = false; stop.disabled = true;
  document.querySelectorAll('.card').forEach(c => c.classList.remove('playing'));
}}
btn.onclick = () => {{ playing = true; idx = 0; btn.disabled = true; stop.disabled = false; step(); }};
stop.onclick = () => {{ playing = false; if(cur){{ cur.pause(); }} finish(); hint.textContent = 'Остановлено.'; }};
document.querySelectorAll('audio').forEach(a => {{
  a.addEventListener('play', () => {{
    document.querySelectorAll('audio').forEach(o => {{ if(o !== a) o.pause(); }});
  }});
}});
</script>
</body>
</html>"""
(OUT / "index.html").write_text(HTML, encoding="utf-8")
print("written", len(HTML))
