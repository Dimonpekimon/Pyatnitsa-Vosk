# -*- coding: utf-8 -*-
"""Справка и расчёты: погода, курсы, файлы, единицы, проценты, даты.

Часть класса ``Actions`` (см. ``actions/__init__.py``): методы живут здесь,
а сам класс остаётся фасадом с теми же именами.
"""

from __future__ import annotations

import os
import re
import secrets
import time
import urllib.parse
from datetime import date
from pathlib import Path

import requests

import config
from utils import log, normalize_text, plural_ru

from .failures import note as _fail


def _ru_number(value: float, digits: int = 2) -> str:
    """Число в русской записи: 3.086 -> «3,09», 300.0 -> «300».

    Ответ озвучивается вслух, поэтому десятичный разделитель — запятая,
    а хвостовые нули отбрасываются: «300,00 рублей» звучит как ошибка.
    """
    text = f"{value:.{digits}f}".rstrip("0").rstrip(".")
    return (text or "0").replace(".", ",")


# Геокодер: ограничители, чтобы поиск города не подвешивал ассистента.
# Удачный ответ приходит за ~0.2 с, «зависшие» запросы обрываются таймаутом,
# поэтому короткий таймаут + несколько повторов надёжнее одного долгого запроса.
_GEOCODE_TIMEOUT = 2.5          # секунд на один HTTP-запрос


_GEOCODE_DEADLINE = 18.0        # секунд на весь перебор вариантов


_GEOCODE_MAX_REQUESTS = 8       # потолок запросов к геокодеру на один город


_GEOCODE_ATTEMPTS = 3           # попыток на один вариант написания


_GEOCODE_ALIAS_ATTEMPTS = 5     # больше попыток для разговорного названия:


                                # отступать к буквальному совпадению нельзя
_FORECAST_ATTEMPTS = 4          # повторов для запроса самого прогноза


def _http_json(url: str, timeout: float, attempts: int = _GEOCODE_ATTEMPTS) -> dict | None:
    """GET JSON с повторами: внешние сервисы иногда отвечают таймаутом.

    Возвращает словарь или None, если все попытки не удались. Никогда не бросает
    исключение — вызывающий код не должен падать из-за капризов погодного API.
    """
    for attempt in range(max(1, attempts)):
        try:
            return requests.get(url, timeout=timeout).json()
        except Exception as exc:  # noqa: BLE001
            _fail("сеть", f"Запрос {url.split('?')[0]} не удался "
                f"(попытка {attempt + 1}/{attempts}): {exc}", "debug")
    return None


# Разговорные названия городов. Без них «Питер» находится в Пермском крае,
# а не в Санкт-Петербурге (геокодер честно находит одноимённую деревню).
# Для составных названий падеж меняет не только последнее слово
# («Нижнем Новгороде»), поэтому такие формы перечислены явно.
_CITY_ALIASES = {
    "питер": "Санкт-Петербург",
    "спб": "Санкт-Петербург",
    "петербург": "Санкт-Петербург",
    "санкт петербург": "Санкт-Петербург",
    "санкт-петербург": "Санкт-Петербург",
    "мск": "Москва",
    "екб": "Екатеринбург",
    "нск": "Новосибирск",
    "нижний": "Нижний Новгород",
    "нижний новгород": "Нижний Новгород",
    "нижнем новгороде": "Нижний Новгород",
    "ростов": "Ростов-на-Дону",
    "ростов на дону": "Ростов-на-Дону",
    "ростов-на-дону": "Ростов-на-Дону",
    "ростове-на-дону": "Ростов-на-Дону",
    "великий новгород": "Великий Новгород",
    "великом новгороде": "Великий Новгород",
    "владик": "Владивосток",
    "набережные": "Набережные Челны",
    "набережные челны": "Набережные Челны",
    "набережных челнах": "Набережные Челны",
    "сочи": "Сочи",
}


# Окончания предложного/родительного падежа -> варианты именительного.
# Пример: «москве» -> «москв», «москва»; «казани» -> «казань»; «питере» -> «питер».
_CASE_ENDINGS = (
    ("е", ("", "а", "я")),
    ("и", ("ь", "я", "а")),
    ("у", ("а", "я")),
    ("ю", ("я", "а")),
    ("ой", ("ая", "а")),
    ("ей", ("ея", "ь")),
)


# Предлоги, которые речь приклеивает к названию: «в Москве», «на Кубе».
# Пробел после предлога обязателен, иначе пострадают «Набережные», «Изюм».
_PREPOSITION_RE = re.compile(r"^(?:в|во|на|из|с|со|у|к|ко|по|от|до|для|о|об)\s+")


def _strip_preposition(text: str) -> str:
    """Убирает ведущий предлог: «в Москве» -> «Москве»."""
    return _PREPOSITION_RE.sub("", (text or "").strip().lower()).strip()


def _city_stem(base: str) -> tuple:
    """Отделяет падежное окончание: («питере») -> («питер», «е»).

    Возвращает (основа, окончание); окончание — None, если падеж не распознан.
    """
    for ending, _ in _CASE_ENDINGS:
        if base.endswith(ending) and len(base) - len(ending) >= 3:
            return base[: -len(ending)], ending
    return base, None


def _city_alias(city: str) -> str | None:
    """Каноническое название для разговорного: «в Питере» -> «Санкт-Петербург».

    Нужна отдельно от _city_candidates, потому что для разговорного названия
    отступать к буквальному совпадению нельзя: «Питер» — это деревня в
    Пермском крае, а пользователь имеет в виду Санкт-Петербург.
    """
    base = _strip_preposition(city)
    if not base:
        return None
    stem, ending = _city_stem(base)
    # «Санкт-Петербург» и «санкт петербург» — одно и то же название.
    keys = [base, base.replace("-", " ")]
    if ending:
        keys += [stem, stem.replace("-", " ")]
    for key in keys:
        alias = _CITY_ALIASES.get(key)
        if alias:
            return alias
    return None


def _city_candidates(city: str) -> list:
    """Формы названия города для поиска, в порядке убывания правдоподобия.

    Геокодер не понимает «в Москве», а «Питер» трактует буквально, поэтому
    сначала подставляем разговорные названия, затем исходную форму и падежи.
    """
    base = _strip_preposition(city)
    if not base:
        return []

    candidates: list = []

    def add(value: str) -> None:
        value = value.strip()
        if value and value not in candidates:
            candidates.append(value)

    stem, matched_ending = _city_stem(base)

    # Разговорные названия — строго первыми.
    for key in (base, stem):
        alias = _CITY_ALIASES.get(key)
        if alias:
            add(alias)

    add(base)
    add(base.capitalize())
    if "-" in base:
        add(base.replace("-", " "))

    if matched_ending:
        for replacement in dict(_CASE_ENDINGS)[matched_ending]:
            add(stem + replacement)

    return candidates


def _weather_description(code: int) -> str:
    if code == 0:
        return "ясно"
    if code in (1, 2, 3):
        return "переменная облачность"
    if code in (45, 48):
        return "туман"
    if code in (51, 53, 55, 56, 57):
        return "морось"
    if code in (61, 63, 65, 80, 81, 82):
        return "дождь"
    if code in (66, 67):
        return "ледяной дождь"
    if code in (71, 73, 75, 77, 85, 86):
        return "снег"
    if code in (95, 96, 99):
        return "гроза"
    return "непонятная погода"


class InfoMixin:
    # ---------------- МЕЛКИЕ УТИЛИТЫ ----------------
    @staticmethod
    def random_choice(raw: str = "") -> str:
        """Монетка, кубик или случайное число из фразы.

        Случайность берём из ``secrets``: тот же модуль даёт равномерное
        распределение без настройки seed.
        """
        text = normalize_text(raw)
        if "монет" in text:
            return "Орёл!" if secrets.randbelow(2) == 0 else "Решка!"
        if "кубик" in text or "кост" in text:
            return f"Выпало {secrets.randbelow(6) + 1}."
        low, high = 1, 100
        match = re.search(r"от\s+(\d+)\s+до\s+(\d+)", text)
        if match:
            low, high = int(match.group(1)), int(match.group(2))
            if low > high:
                low, high = high, low
        elif "числ" not in text:
            return ("Подбросить монетку, бросить кубик или загадать число "
                    "«от и до», сэр?")
        # Ограничиваем размах, чтобы не выдать бессмысленное число.
        high = min(high, low + 10 ** 6)
        return f"Случайное число: {low + secrets.randbelow(high - low + 1)}."

    @staticmethod
    def generate_password(length: int = 16) -> str:
        """Стойкий пароль: буквы обоих регистров, цифры и символы.

        Похожие символы (l, I, 1, O, 0) исключены — такой пароль проще
        продиктовать и переписать без ошибок.
        """
        alphabet = ("abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ"
                    "23456789!@#$%^&*()-_=+")
        length = max(8, min(int(length), 64))
        return "".join(secrets.choice(alphabet) for _ in range(length))

    # ---------------- ПЕРЕВОД ЕДИНИЦ ----------------
    #: Таблица единиц: (группа, [(синонимы, сколько базовых единиц в одной)]).
    #: База для длины и объёма — метры и литры, для массы — граммы.
    #: Температура в таблицу не входит: у неё не масштаб, а сдвиг.
    _UNIT_TABLE = (
        ("length", (
            (("мм", "миллиметр", "миллиметра", "миллиметров", "миллиметры"), 0.001),
            (("см", "сантиметр", "сантиметра", "сантиметров", "сантиметры"), 0.01),
            (("м", "метр", "метра", "метров", "метры"), 1.0),
            (("км", "километр", "километра", "километров", "километры"), 1000.0),
            (("дюйм", "дюйма", "дюймов", "дюймы"), 0.0254),
            (("фут", "фута", "футов", "футы"), 0.3048),
            (("ярд", "ярда", "ярдов", "ярды"), 0.9144),
            (("миля", "мили", "миль", "милю", "милях"), 1609.344),
        )),
        ("mass", (
            (("мг", "миллиграмм", "миллиграмма", "миллиграммов"), 0.001),
            (("г", "грамм", "грамма", "граммов", "граммы"), 1.0),
            (("кг", "килограмм", "килограмма", "килограммов", "килограммы", "кило"), 1000.0),
            (("тонна", "тонны", "тонн", "тонной"), 1_000_000.0),
            (("фунт", "фунта", "фунтов", "фунты"), 453.59237),
            (("унция", "унции", "унций"), 28.3495),
        )),
        ("volume", (
            (("мл", "миллилитр", "миллилитра", "миллилитров"), 0.001),
            (("л", "литр", "литра", "литров", "литры"), 1.0),
            (("галлон", "галлона", "галлонов"), 3.78541),
        )),
    )

    #: Подписи для ответа: как назвать результат в зависимости от числа.
    _UNIT_NAMES = {
        "length": {"мм": ("миллиметр", "миллиметра", "миллиметров"),
                   "см": ("сантиметр", "сантиметра", "сантиметров"),
                   "м": ("метр", "метра", "метров"),
                   "км": ("километр", "километра", "километров"),
                   "дюйм": ("дюйм", "дюйма", "дюймов"),
                   "фут": ("фут", "фута", "футов"),
                   "ярд": ("ярд", "ярда", "ярдов"),
                   "миля": ("миля", "мили", "миль")},
        "mass": {"мг": ("миллиграмм", "миллиграмма", "миллиграммов"),
                 "г": ("грамм", "грамма", "граммов"),
                 "кг": ("килограмм", "килограмма", "килограммов"),
                 "тонна": ("тонна", "тонны", "тонн"),
                 "фунт": ("фунт", "фунта", "фунтов"),
                 "унция": ("унция", "унции", "унций")},
        "volume": {"мл": ("миллилитр", "миллилитра", "миллилитров"),
                   "л": ("литр", "литра", "литров"),
                   "галлон": ("галлон", "галлона", "галлонов")},
    }

    @classmethod
    def _unit_index(cls) -> dict:
        """Основа слова-единицы -> (группа, сколько базовых единиц, короткое имя).

        Ключ — именно основа (``stem_ru``), а не слово целиком: речь приносит
        «километрах», «фунтах», «градусах», и перечислять все падежи в таблице
        бессмысленно. Основа у них общая: «километр», «фунт», «градус».
        """
        from utils import stem_ru

        index = {}
        for group, units in cls._UNIT_TABLE:
            for aliases, factor in units:
                short = aliases[0]
                for alias in aliases:
                    index[stem_ru(alias)] = (group, factor, short)
        # Температура: отдельная группа, коэффициент не нужен.
        for aliases, short in (
            (("градус", "градуса", "градусов", "цельсий", "цельсия", "цельсию",
              "цельсиях", "c", "ц"), "цельсий"),
            (("фаренгейт", "фаренгейта", "фаренгейту", "фаренгейтах", "f"), "фаренгейт"),
            (("кельвин", "кельвина", "кельвинов", "k"), "кельвин"),
        ):
            for alias in aliases:
                index[stem_ru(alias)] = ("temp", 0.0, short)
        return index

    #: Названия валют для ответа: (один, два-четыре, много).
    _MONEY_NAMES = {
        "RUB": ("рубль", "рубля", "рублей"),
        "USD": ("доллар", "доллара", "долларов"),
        "EUR": ("евро", "евро", "евро"),
        "CNY": ("юань", "юаня", "юаней"),
        "GBP": ("фунт", "фунта", "фунтов"),
        "KZT": ("тенге", "тенге", "тенге"),
        "UAH": ("гривна", "гривны", "гривен"),
        "TRY": ("лира", "лиры", "лир"),
        "JPY": ("иена", "иены", "иен"),
        "CHF": ("франк", "франка", "франков"),
        "BYN": ("белорусский рубль", "белорусских рубля", "белорусских рублей"),
    }

    @classmethod
    def _currency_code(cls, word: str) -> str | None:
        """Код валюты по слову фразы: «долларов» -> USD, «рублях» -> RUB."""
        if word.startswith(("рубл", "руб")):
            return "RUB"
        for alias, code in cls._CURRENCY_ALIASES.items():
            if word.startswith(alias):
                return code
        return None

    def _cbr_rates(self) -> dict[str, float]:
        """Курсы ЦБ в рублях за единицу валюты. Пусто — если сервис молчит."""
        data = _http_json("https://www.cbr-xml-daily.ru/daily_json.js", 5.0, attempts=2)
        valute = (data or {}).get("Valute") or {}
        rates: dict[str, float] = {"RUB": 1.0}
        for code, item in valute.items():
            try:
                nominal = float(item.get("Nominal") or 1) or 1.0
                rates[code] = float(item["Value"]) / nominal
            except (KeyError, TypeError, ValueError):
                continue
        return rates if len(rates) > 1 else {}

    @classmethod
    def _money_word(cls, amount: float, code: str) -> str:
        one, few, many = cls._MONEY_NAMES.get(code, (code.lower(),) * 3)
        rounded = int(round(amount))
        if abs(amount - rounded) > 0.001:
            return few
        return plural_ru(rounded, one, few, many)

    def _convert_money(self, text: str) -> str | None:
        """«10 долларов в рубли» по курсу ЦБ.

        Отдельно от физических единиц: раньше такая фраза попадала в общий
        конвертер и он отвечал «назовите число и единицы», хотя и то и другое
        было названо. None — если валюты во фразе нет или она одна.
        """
        tokens = re.findall(r"[а-яa-z]+|\d+(?:[.,]\d+)?", text)
        marks = [(index, self._currency_code(token))
                 for index, token in enumerate(tokens)
                 if self._currency_code(token)]
        if len(marks) < 2:
            return None
        source_index, source = marks[0]
        target = marks[1][1]
        if source == target:
            return None

        number = None
        for index in range(source_index - 1, -1, -1):
            if re.fullmatch(r"\d+(?:[.,]\d+)?", tokens[index]):
                number = float(tokens[index].replace(",", "."))
                break
        if number is None:
            for token in tokens:
                if re.fullmatch(r"\d+(?:[.,]\d+)?", token):
                    number = float(token.replace(",", "."))
                    break
        if number is None:
            return "Назовите сумму, сэр. Например, «переведи 10 долларов в рубли»."

        rates = self._cbr_rates()
        if not rates:
            return "Курсовой сервис недоступен, сэр."
        if source not in rates or target not in rates:
            return "Такой валюты в курсах ЦБ нет, сэр."

        result = number * rates[source] / rates[target]
        return (f"{_ru_number(number)} {self._money_word(number, source)} — это "
                f"{_ru_number(result)} {self._money_word(result, target)} по курсу ЦБ.")

    def convert_units(self, raw: str) -> str:
        """Переводит единицы: «переведи 5 километров в мили», «сколько метров в 3 км»."""
        from utils import stem_ru

        text = normalize_text(raw)
        money = self._convert_money(text)
        if money:
            return money
        index = self._unit_index()
        words = text.split()
        number = r"(\d+(?:[.,]\d+)?)"

        def unit_of(word: str):
            return index.get(stem_ru(word))

        # Форма «сколько метров в 3 километрах»: цель стоит ПЕРЕД числом.
        reverse = re.search(rf"([а-яa-z]+)\s+в\s+{number}\s*([а-яa-z]+)", text)
        forward = re.findall(rf"{number}\s*([а-яa-z]+)", text)

        if reverse and unit_of(reverse.group(1)) and unit_of(reverse.group(3)):
            target, value, source = reverse.group(1), reverse.group(2), reverse.group(3)
        elif len(forward) >= 2 and unit_of(forward[0][1]) and unit_of(forward[1][1]):
            value, source, target = forward[0][0], forward[0][1], forward[1][1]
        elif len(forward) == 1 and unit_of(forward[0][1]):
            value, source = forward[0]
            position = words.index(source) if source in words else 0
            # «68 градусов фаренгейта»: слово «градусов» само по себе означает
            # Цельсия, но уточнение сразу после него важнее — иначе перевод
            # пойдёт в обратную сторону.
            if (stem_ru(source) == stem_ru("градус") and position + 1 < len(words)):
                following = unit_of(words[position + 1])
                if following and following[0] == "temp":
                    source, position = words[position + 1], position + 1
            # Цель — первая единица ПОСЛЕ числа (иначе находилась бы она же).
            target = next((word for word in words[position + 1:] if unit_of(word)), None)
            if target is None:
                return "Во что перевести, сэр? Например, «переведи 5 километров в мили»."
        else:
            return "Назовите число и единицы, сэр. Например, «переведи 5 километров в мили»."

        try:
            amount = float(value.replace(",", "."))
        except ValueError:
            return "Не разобрал число, сэр."

        src_group, src_factor, src_short = unit_of(source)
        dst_group, dst_factor, dst_short = unit_of(target)
        if src_group != dst_group:
            return "Так переводить нельзя, сэр: это разные величины."

        if src_group == "temp":
            celsius = self._to_celsius(amount, src_short)
            result = self._from_celsius(celsius, dst_short)
            return (f"{self._temp_label(amount, src_short)} — это "
                    f"{self._temp_label(result, dst_short)}.")

        base = amount * src_factor
        result = base / dst_factor
        source_word = plural_ru(int(amount), *self._UNIT_NAMES[src_group][src_short])
        # Нецелое количество («0,79 галлона», «11,02 фунта») требует формы
        # родительного падежа единственного числа — она же стоит в слоте «few».
        rounded = int(round(result))
        target_word = (self._UNIT_NAMES[dst_group][dst_short][1]
                       if abs(result - rounded) > 0.001
                       else plural_ru(rounded, *self._UNIT_NAMES[dst_group][dst_short]))
        return f"{_ru_number(amount)} {source_word} — это {_ru_number(result)} {target_word}."

    #: Дательный падеж для «градусов по ...» — иначе выходит «по цельсий».
    _TEMP_DATIVE = {"цельсий": "Цельсию", "фаренгейт": "Фаренгейту"}

    @classmethod
    def _temp_label(cls, value: float, unit: str) -> str:
        if unit == "кельвин":
            word = plural_ru(int(round(value)), "кельвин", "кельвина", "кельвинов")
            return f"{_ru_number(value, 1)} {word}"
        return f"{_ru_number(value, 1)} градусов по {cls._TEMP_DATIVE.get(unit, unit)}"

    @staticmethod
    def _to_celsius(value: float, unit: str) -> float:
        if unit == "фаренгейт":
            return (value - 32) * 5 / 9
        if unit == "кельвин":
            return value - 273.15
        return value

    @staticmethod
    def _from_celsius(value: float, unit: str) -> float:
        if unit == "фаренгейт":
            return value * 9 / 5 + 32
        if unit == "кельвин":
            return value + 273.15
        return value

    # ---------------- ПРОЦЕНТЫ ----------------
    def percent_of(self, raw: str) -> str:
        """Считает проценты: «15 процентов от 2000», «2000 минус 15 процентов»."""
        text = (raw or "").lower().replace("ё", "е")
        percent = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:%|процент\w*)", text)
        if percent is None:
            return ("Сколько процентов считать, сэр? Например, "
                    "«сколько будет 15 процентов от 2000».")
        rate = float(percent.group(1).replace(",", "."))
        rest = text[:percent.start()] + " " + text[percent.end():]
        numbers = [float(item.replace(",", ".")) for item in re.findall(r"\d+(?:[.,]\d+)?", rest)]
        if not numbers:
            return "От какого числа считать проценты, сэр?"
        base = numbers[0]
        part = base * rate / 100

        if "минус" in text or "скидк" in text or "вычесть" in text:
            return (f"{_ru_number(rate)} процентов от {_ru_number(base)} — это "
                    f"{_ru_number(part)}. Со скидкой получится "
                    f"{_ru_number(base - part)}.")
        if "плюс" in text or "наценк" in text or "прибавить" in text:
            return (f"{_ru_number(rate)} процентов от {_ru_number(base)} — это "
                    f"{_ru_number(part)}. С наценкой получится "
                    f"{_ru_number(base + part)}.")
        return f"{_ru_number(rate)} процентов от {_ru_number(base)} — это {_ru_number(part)}."

    # ---------------- СКОЛЬКО ДНЕЙ ДО ----------------
    #: Праздники и времена года: (как называют, месяц, день).
    _MILESTONES = (
        (("новый год", "нового года", "новому году", "нг"), 1, 1, "Нового года"),
        (("рождество", "рождества"), 1, 7, "Рождества"),
        (("23 февраля", "день защитника", "защитника отечества"), 2, 23,
         "Дня защитника Отечества"),
        (("8 марта", "женский день", "международный женский"), 3, 8, "Восьмого марта"),
        (("1 мая", "первое мая", "первомай", "праздник весны"), 5, 1, "Первого мая"),
        (("9 мая", "день победы"), 5, 9, "Дня Победы"),
        (("день россии", "12 июня"), 6, 12, "Дня России"),
        (("1 сентября", "первое сентября", "день знаний"), 9, 1, "Первое сентября"),
        (("хэллоуин", "хеллоуин"), 10, 31, "Хэллоуина"),
        (("день народного единства", "4 ноября"), 11, 4, "Дня народного единства"),
        (("весна", "весны", "весне"), 3, 1, "весны"),
        (("лето", "лета", "лету"), 6, 1, "лета"),
        (("осень", "осени"), 9, 1, "осени"),
        (("зима", "зимы", "зиме"), 12, 1, "зимы"),
    )

    _MONTH_FORMS = (
        "января", "февраля", "марта", "апреля", "мая", "июня",
        "июля", "августа", "сентября", "октября", "ноября", "декабря",
    )

    def days_until(self, raw: str) -> str:
        """Сколько дней осталось до праздника, времени года или названной даты."""
        text = normalize_text(raw)
        today = date.today()
        target = None
        label = ""

        for aliases, month, day, name in self._MILESTONES:
            if any(alias in text for alias in aliases):
                target, label = (month, day), name
                break

        if target is None:
            # «сколько дней до 8 марта» — дата названа числом и месяцем.
            match = re.search(r"(\d{1,2})\s+(" + "|".join(self._MONTH_FORMS) + ")", text)
            if match:
                day = int(match.group(1))
                month = self._MONTH_FORMS.index(match.group(2)) + 1
                target, label = (month, day), f"{day} {match.group(2)}"

        if target is None:
            return ("До чего считать дни, сэр? Например, «сколько дней до нового года» "
                    "или «сколько дней до 8 марта».")

        month, day = target
        try:
            moment = date(today.year, month, day)
        except ValueError:
            return "Такой даты в календаре нет, сэр."
        if moment < today:
            try:
                moment = date(today.year + 1, month, day)
            except ValueError:
                return "Такой даты в календаре нет, сэр."
        days = (moment - today).days
        if days == 0:
            return f"Это сегодня, сэр! {label} — прямо сейчас."
        weeks, rest = divmod(days, 7)
        tail = ""
        if weeks:
            tail = f" Это {weeks} {plural_ru(weeks, 'неделя', 'недели', 'недель')}"
            if rest:
                tail += f" и {rest} {plural_ru(rest, 'день', 'дня', 'дней')}"
            tail += "."
        return (f"До {label} {days} {plural_ru(days, 'день', 'дня', 'дней')}.{tail} "
                f"Дата — {moment.strftime('%d.%m.%Y')}.")

    # ---------------- ПОИСК ФАЙЛОВ ----------------
    #: Где искать по команде «найди файл договор». Обход всей домашней папки
    #: занимал бы десятки секунд, поэтому только личные папки и глубина 3.
    _SEARCH_FOLDERS = ("Desktop", "Downloads", "Documents", "Pictures", "Videos", "Music")

    _SEARCH_MAX_DEPTH = 3

    _SEARCH_MAX_SECONDS = 4.0

    _SEARCH_MAX_RESULTS = 5

    def _walk_files(self, root: Path, deadline: float):
        """Обход папки в ширину с ограничением глубины и общего времени."""
        stack = [(root, 0)]
        while stack:
            folder, depth = stack.pop()
            if time.time() > deadline:
                return
            try:
                entries = list(os.scandir(folder))
            except OSError:
                continue
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if depth < self._SEARCH_MAX_DEPTH:
                            stack.append((Path(entry.path), depth + 1))
                    else:
                        yield Path(entry.path)
                except OSError:
                    continue

    def find_file(self, query: str) -> str:
        """Ищет файл по имени в личных папках пользователя."""
        # Служебные слова команды не должны участвовать в сравнении: иначе
        # «найди файл отчёт» искал бы файл, в названии которого есть «найди».
        stopwords = {"найди", "найти", "поищи", "файл", "файлы", "файла", "папку",
                     "папке", "документ", "пожалуйста", "сэр", "мне", "где"}
        words = [word for word in normalize_text(query).split()
                 if len(word) > 1 and word not in stopwords]
        if not words:
            return "Какой файл искать, сэр? Например, «найди файл договор»."
        deadline = time.time() + self._SEARCH_MAX_SECONDS
        found = []
        # Прошлый результат больше не актуален: «отправь файл» не должен взять
        # файл из позавчерашнего поиска.
        self.last_found_file = None
        for name in self._SEARCH_FOLDERS:
            root = Path.home() / name
            if not root.exists():
                continue
            for path in self._walk_files(root, deadline):
                title = normalize_text(path.stem)
                if all(word in title for word in words):
                    found.append(path)
                    if len(found) >= self._SEARCH_MAX_RESULTS:
                        break
            if len(found) >= self._SEARCH_MAX_RESULTS or time.time() > deadline:
                break
        if not found:
            return (f"Файл «{' '.join(words)}» не нашёл, сэр. Искал на рабочем столе, "
                    f"в загрузках и документах.")
        # Запоминаем путь: «отправь файл в телеграм» берёт именно его.
        self.last_found_file = found[0]
        parts = []
        for path in found[:3]:
            parts.append(f"{path.name} — в папке «{path.parent.name}»")
        if len(found) > 1:
            head = f"Нашёл {len(found)} {plural_ru(len(found), 'файл', 'файла', 'файлов')}: "
        else:
            head = "Нашёл файл: "
        tail = f" И ещё {len(found) - 3}." if len(found) > 3 else ""
        return head + "; ".join(parts) + "." + tail

    # ---------------- ВЫБОР ИЗ ВАРИАНТОВ ----------------
    def choose_between(self, raw: str) -> str:
        """Выбирает случайный вариант: «выбери между пиццей и суши»."""
        text = normalize_text(raw)
        options = []
        if "между" in text:
            tail = text.split("между", 1)[1]
            options = re.split(r"\s+или\s+|\s+и\s+|,", tail)
        elif " или " in text:
            options = re.split(r"\s+или\s+", text)
        elif " из " in text:
            options = re.split(r"\s+из\s+", text, 1)[1].split(",")
        cleaned = []
        for option in options:
            option = re.sub(r"\b(выбери|выбрать|что|лучше|вариант|давай|пожалуйста|"
                            r"или|между|из|мне|сэр)\b", " ", option)
            option = " ".join(option.split()).strip(" ,.-")
            if option:
                cleaned.append(option)
        if len(cleaned) < 2:
            return "Назовите варианты, сэр. Например, «выбери между пиццей и суши»."
        choice = cleaned[secrets.randbelow(len(cleaned))]
        return f"Я бы выбрал «{choice}», сэр."

    #: Разговорные названия валют -> код ЦБ.
    _CURRENCY_ALIASES = {
        "доллар": "USD", "доллара": "USD", "долларов": "USD", "бакс": "USD",
        "доллар сша": "USD", "usd": "USD",
        "евро": "EUR", "eur": "EUR",
        "юан": "CNY", "юань": "CNY", "юаня": "CNY", "cny": "CNY", "женьминьби": "CNY",
        "фунт": "GBP", "фунта": "GBP", "фунтов": "GBP", "gbp": "GBP",
        "тенге": "KZT", "kzt": "KZT",
        "гривн": "UAH", "uah": "UAH",
        "лир": "TRY", "try": "TRY",
        "йен": "JPY", "иен": "JPY", "jpy": "JPY",
        "франк": "CHF", "chf": "CHF",
        "белорусск": "BYN", "byn": "BYN",
    }

    def currency_rate(self, raw: str = "") -> str:
        """Курс валют ЦБ РФ. Без названия валюты — доллар, евро и юань."""
        text = normalize_text(raw)
        code = None
        for alias, value in self._CURRENCY_ALIASES.items():
            if alias in text:
                code = value
                break
        # cbr-xml-daily.ru — тот же справочник ЦБ, но в JSON и без ключа.
        data = _http_json("https://www.cbr-xml-daily.ru/daily_json.js", 5.0, attempts=2)
        if not data:
            return "Курсовой сервис недоступен, сэр."
        valute = data.get("Valute") or {}
        if not valute:
            return "Курсы валют не пришли, сэр."

        if code is None:
            parts = []
            for name in ("USD", "EUR", "CNY"):
                item = valute.get(name)
                if not item:
                    continue
                value = item["Value"] / (item.get("Nominal") or 1)
                parts.append(f"{item.get('Name', name)} — {_ru_number(value)} рубля")
            if not parts:
                return "Курсы валют не пришли, сэр."
            return "Курсы ЦБ на сегодня: " + "; ".join(parts) + "."

        item = valute.get(code)
        if not item:
            return "Такой валюты в курсах ЦБ нет, сэр."
        nominal = item.get("Nominal") or 1
        value = item["Value"] / nominal
        answer = f"{item.get('Name', code)} — {_ru_number(value)} рубля."
        previous = item.get("Previous")
        if previous:
            was = previous / nominal
            diff = value - was
            if abs(diff) < 0.005:
                answer += " С прошлого дня не изменился."
            else:
                word = "вырос" if diff > 0 else "упал"
                answer += (f" С прошлого дня {word} на {_ru_number(abs(diff))} рубля, "
                           f"было {_ru_number(was)}.")
        return answer

    # ---------------- ПОГОДА ----------------
    def weather(self, city: str | None = None) -> str:
        city = city or config.WEATHER_DEFAULT_CITY
        try:
            location = self._geocode(city)
            if location is None:
                return f"Не нашёл город «{city}», сэр."
            latitude, longitude = location["latitude"], location["longitude"]
            name = location.get("name", city)

            weather_url = (
                "https://api.open-meteo.com/v1/forecast"
                f"?latitude={latitude}&longitude={longitude}"
                "&current=temperature_2m,apparent_temperature,weather_code,wind_speed_10m"
                "&timezone=auto&wind_speed_unit=ms"
            )
            data = _http_json(weather_url, config.WEATHER_TIMEOUT, attempts=_FORECAST_ATTEMPTS)
            if not data:
                return "Метеослужба недоступна, сэр."
            current = data.get("current", {})
            temperature = round(current.get("temperature_2m", 0))
            feels = round(current.get("apparent_temperature", temperature))
            wind = round(current.get("wind_speed_10m", 0))
            status = _weather_description(current.get("weather_code", 0))
            return (f"В городе {name} сейчас {status}, {temperature} градусов, "
                    f"ощущается как {feels}. Ветер {wind} метров в секунду.")
        except Exception as exc:  # noqa: BLE001
            _fail("погода", f"Ошибка метеослужбы: {exc}")
            return "Метеослужба недоступна, сэр."

    def _lookup(self, name: str, timeout: float, deadline: float,
                attempts: int) -> dict | None:
        """Один запрос к геокодеру с повторами.

        Различает два исхода: «сервер не ответил» (сетевая осечка — повторяем)
        и «сервер ответил, но такого города нет» (повторять бессмысленно).
        Возвращает запись о городе или None.
        """
        for attempt in range(attempts):
            if time.time() > deadline:
                break
            try:
                url = (
                    "https://geocoding-api.open-meteo.com/v1/search"
                    f"?name={urllib.parse.quote(name)}&count=1&language=ru&format=json"
                )
                response = requests.get(url, timeout=timeout).json()
            except Exception as exc:  # noqa: BLE001
                _fail("геокодер", f"Геокодер: «{name}» не ответил "
                    f"(попытка {attempt + 1}/{attempts}): {exc}", "debug")
                continue
            results = response.get("results")
            return results[0] if results else None
        return None

    def _geocode(self, city: str) -> dict | None:
        """Ищет координаты города, перебирая падежные формы.

        Речь даёт «в Москве», «в Казани», «в Питере» — геокодер такие формы
        не находит, поэтому пробуем исходную и нормализованные (именительный падеж).
        """
        cached = self._city_cache.get(city)
        if cached is not None:
            return cached or None

        # Общий лимит времени: перебор вариантов не должен подвешивать ассистента.
        # Удачный ответ приходит за ~0,2 с, поэтому 8 с — с большим запасом.
        deadline = time.time() + float(getattr(config, "WEATHER_DEADLINE", _GEOCODE_DEADLINE))
        # Короткий таймаут на один запрос: удачный ответ приходит за ~0.2 с,
        # а «зависшие» запросы обрываем быстро, чтобы успеть повторить.
        timeout = min(config.WEATHER_TIMEOUT, _GEOCODE_TIMEOUT)

        # Разговорное название («Питер», «МСК»): ищем только канонический город.
        # Иначе при сетевой осечке «Питер» деградирует до деревни в Пермском крае.
        alias = _city_alias(city)
        if alias:
            found = self._lookup(alias, timeout, deadline, _GEOCODE_ALIAS_ATTEMPTS)
            if found:
                # Неудачу НЕ кэшируем: геокодер мог не ответить из-за сети, и
                # «Питер» оставался «не найден» до перезапуска Пятницы — ровно
                # то, от чего защищает комментарий ниже для обычных городов.
                self._city_cache[city] = found
                if alias.lower() != city.strip().lower():
                    log(f"Город «{city}» распознан как «{alias}».", "debug")
            return found

        requests_left = _GEOCODE_MAX_REQUESTS
        for candidate in _city_candidates(city):
            if time.time() > deadline or requests_left <= 0:
                log(f"Геокодер: бюджет на «{city}» исчерпан.", "debug")
                break
            attempts = min(_GEOCODE_ATTEMPTS, requests_left)
            requests_left -= attempts
            found = self._lookup(candidate, timeout, deadline, attempts)
            if found:
                self._city_cache[city] = found
                if candidate != city:
                    log(f"Город «{city}» распознан как «{candidate}».", "debug")
                return found

        # Сетевой сбой не должен блокировать город до перезапуска.
        return None

    # ---------------- ВЕБ-ПОИСК ----------------
    def web_search(self, query: str, max_results: int | None = None) -> str:
        query = (query or "").strip()
        if not query:
            return "Уточните, что искать, сэр."
        max_results = max_results or config.WEB_SEARCH_RESULTS

        snippets = self._duckduckgo(query, max_results)
        if snippets:
            return " ".join(snippets)
        return self._wikipedia(query)

    @staticmethod
    def _duckduckgo(query: str, max_results: int) -> list:
        try:
            try:
                from ddgs import DDGS            # новый пакет
            except ImportError:
                from duckduckgo_search import DDGS  # старый пакет
        except ImportError:
            return []

        for attempt in (
            {"query": query, "max_results": max_results, "region": "ru-ru"},
            {"query": query, "max_results": max_results},
        ):
            try:
                with DDGS() as ddgs:
                    results = list(ddgs.text(**attempt))
                if results:
                    return [
                        f"{item.get('title', '')}. {item.get('body', '')}".strip()
                        for item in results[:max_results]
                    ]
            except Exception as exc:  # noqa: BLE001
                _fail("поиск", f"DuckDuckGo недоступен: {exc}")
        return []

    @staticmethod
    def _wikipedia(query: str) -> str:
        try:
            import wikipedia
            wikipedia.set_lang("ru")
            found = wikipedia.search(query)
            if found:
                return wikipedia.summary(found[0], sentences=2)
        except Exception as exc:  # noqa: BLE001
            _fail("википедия", f"Wikipedia недоступна: {exc}")
        return "Не удалось найти информацию, сэр."
