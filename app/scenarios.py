# -*- coding: utf-8 -*-
"""Сценарии: именованные наборы команд в ``data/scenarios.json``.

Составная команда ограничена тремя частями и не имеет имени: «открой вскод и
телеграм и громкость на сорок» — это уже не речь, а список. Сценарий даёт
набору имя, которое можно произнести: «режим работа».

Модуль отвечает только за файл и порядок шагов; сами шаги выполняет ядро
(``Pyatnitsa._execute_single``), поэтому здесь нет ни одного импорта ядра —
иначе получился бы цикл.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import config
from utils import log, normalize_command_text, stem_matches, stem_ru, write_json

#: Больше минуты сценарий не идёт: это уже не «режим», а брошенный процесс.
SCENARIO_TIME_LIMIT_SEC = 60.0

#: Предел шагов: защита от файла, куда случайно вставили весь список дел.
SCENARIO_MAX_STEPS = 20

#: Примеры, которые создаются при первом обращении к файлу.
DEFAULT_SCENARIOS = {
    "работа": ["открой вскод", "открой телеграм", "громкость на 40"],
    "кино": ["громкость на 70", "выключи монитор"],
}

#: Служебные слова, которые не являются именем сценария.
_NAME_FILLERS = frozenset({
    "сценарий", "сценария", "сценарии", "режим", "режима", "режиме",
    "запусти", "запустить", "включи", "включить", "активируй", "активировать",
    "переключись", "переключи", "перейди", "перейти", "настройся",
    "собери", "собрать", "в", "во", "на", "мне", "пожалуйста", "давай",
})

#: Как ещё называют встроенные сценарии. Ключ — конец фразы, значение — имя.
_NAME_ALIASES = {
    "рабочее место": "работа",
    "рабочего места": "работа",
    "рабочем месте": "работа",
    "рабочая обстановка": "работа",
    "рабочую обстановку": "работа",
    "рабочий режим": "работа",
    "рабочего режима": "работа",
    "кино режим": "кино",
    "кинорежим": "кино",
    "режим кино": "кино",
    "режим работа": "работа",
    "режим работы": "работа",
}


# =====================================================================
#  ФАЙЛ
# =====================================================================
def scenarios_file() -> Path:
    """Путь к файлу сценариев из настроек."""
    return Path(config.SCENARIOS_FILE)


def _clean_steps(raw) -> list[str]:
    """Оставляет непустые строки-шаги, обрезая хвост до предела."""
    if not isinstance(raw, list):
        return []
    steps = [str(item).strip() for item in raw if isinstance(item, str)]
    return [step for step in steps if step][:SCENARIO_MAX_STEPS]


def _clean(data) -> dict:
    """Приводит словарь к виду {имя: [шаги]}, отбрасывая мусор."""
    if not isinstance(data, dict):
        return {}
    cleaned: dict = {}
    for name, steps in data.items():
        if not isinstance(name, str):
            continue
        key = normalize_command_text(name)
        if not key:
            continue
        valid = _clean_steps(steps)
        # Пустой сценарий хуже отсутствующего: человек скажет «режим работа»,
        # услышит «готово: 0 из 0» и решит, что сломалось распознавание.
        if valid:
            cleaned[key] = valid
    return cleaned


def ensure_file() -> Path:
    """Создаёт файл с примерами, если его нет. Возвращает путь."""
    path = scenarios_file()
    if path.exists():
        return path
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        log(f"Не удалось создать папку сценариев: {exc}", "warn")
        return path
    write_json(path, DEFAULT_SCENARIOS)
    log(f"Создан файл сценариев с примерами: {path}", "info")
    return path


def load() -> dict:
    """Читает сценарии. Битый файл — исключение, а не пустой словарь.

    Пустой словарь означал бы «сценариев нет», и человек искал бы причину в
    распознавании речи. Битый JSON надо назвать битым.
    """
    path = ensure_file()
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return _clean(DEFAULT_SCENARIOS)
    except OSError as exc:
        log(f"Не удалось прочитать сценарии: {exc}", "error")
        raise ValueError(str(path)) from exc
    if not raw.strip():
        # Пустой файл — это «пока ничего не настроено», а не поломка.
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        log(f"Файл сценариев повреждён: {exc}", "error")
        raise ValueError(str(path)) from exc
    return _clean(data)


def list_scenarios() -> dict:
    """Сценарии для «какие есть сценарии». Битый файл — пустой словарь."""
    try:
        return load()
    except ValueError:
        return {}


# =====================================================================
#  ИМЯ СЦЕНАРИЯ ИЗ ФРАЗЫ
# =====================================================================
def name_from_phrase(raw: str, known=None) -> str:
    """Имя сценария из произнесённой фразы. Пустая строка — не разобрала.

    Сначала отбрасываются служебные слова («запусти», «режим»), потом
    проверяются известные псевдонимы («рабочее место» — это «работа»), и
    только затем остаток сравнивается с именами из файла по основе: «работы»
    и «работа» — одно и то же.
    """
    text = normalize_command_text(raw)
    if not text:
        return ""
    names = list(known if known is not None else list_scenarios())
    # Псевдонимы проверяем по всей фразе: «собери рабочее место» кончается
    # на «рабочее место», и это важнее, чем отдельные слова.
    for phrase, canonical in _NAME_ALIASES.items():
        if text.endswith(phrase):
            for name in names:
                if stem_matches(stem_ru(canonical), stem_ru(name)):
                    return name
            # Псевдоним не выдумывает сценарий: «рабочее место» — это
            # «работа», только если «работа» есть в файле.
            return ""
    tokens = [token for token in text.split() if token not in _NAME_FILLERS]
    if not tokens:
        return ""
    # Имя — это хвост фразы: «запусти сценарий на ночь» — сценарий «на ночь»,
    # а не «на». Пробуем самые длинные хвосты первыми.
    for size in range(min(3, len(tokens)), 0, -1):
        candidate = " ".join(tokens[-size:])
        for name in names:
            if _same_name(candidate, name):
                return name
    return ""


def _same_name(candidate: str, name: str) -> bool:
    """Совпадает ли произнесённое имя с именем из файла (с точностью до падежа)."""
    left = [stem_ru(word) for word in candidate.split()]
    right = [stem_ru(word) for word in normalize_command_text(name).split()]
    if len(left) != len(right):
        return False
    return all(stem_matches(a, b) for a, b in zip(left, right))


# =====================================================================
#  ВЫПОЛНЕНИЕ
# =====================================================================
def run(name: str, execute, should_stop=None,
        steps=None) -> tuple[list[str], list[str]]:
    """Выполняет шаги сценария. Возвращает (выполнено, не выполнено).

    ``execute(step)`` возвращает ответ ассистента, а ``None`` — если шаг не
    распознан. ``should_stop()`` спрашивается перед каждым шагом: так сценарий
    останавливается, если предыдущий шаг попросил код подтверждения (A5) —
    иначе следующие команды съели бы введённый код. ``steps`` передаёт
    вызывающий, если файл уже прочитан: лишнего чтения с диска не будет.
    """
    if steps is None:
        steps = list_scenarios().get(normalize_command_text(name)) or []
    done: list[str] = []
    failed: list[str] = []
    deadline = time.monotonic() + SCENARIO_TIME_LIMIT_SEC
    for step in steps:
        if time.monotonic() > deadline:
            log(f"Сценарий «{name}» прерван по времени.", "warn")
            failed.append(step)
            continue
        if should_stop is not None and should_stop():
            failed.append(step)
            continue
        if execute(step) is None:
            failed.append(step)
            continue
        done.append(step)
    return done, failed
