# -*- coding: utf-8 -*-
"""Творческие «фишки»: музыка по названию и ответы нейросети на заказ.

Здесь живёт всё, что делает ассистента не справочником, а собеседником:
песня по названию в браузере, подбор музыки под настроение, факт, стих, тост,
загадка с ответом и комплимент. Всё, что требует нейросети, идёт через
``self.brain.ask`` с жёстко заданным промптом: без ограничения по длине модель
выдаёт абзац, который голосом слушать невозможно.

Часть класса ``Pyatnitsa``: методы-обработчики живут здесь, а сам класс
в ``pyatnitsa_core`` остаётся их наследником.
"""

from __future__ import annotations

import re
from datetime import datetime

from brain import BrainUnavailable
from responses import ResponseBank
from utils import log, normalize_text

#: Служебные слова, которые не являются ни темой, ни названием песни.
#: Список нужен потому, что совпавший синоним может оказаться в середине
#: фразы («расскажи интересный факт про космос» -> синоним «интересный факт»),
#: и тогда в остатке остаётся ещё и глагол.
_FILLERS = frozenset({
    "расскажи", "расскажите", "сочини", "придумай", "напиши", "сложи",
    "скажи", "произнеси", "подними", "предложи", "загадай", "поделись",
    "мне", "меня", "пожалуйста", "плиз", "сэр", "пожалуй", "пятница",
    "что", "нибудь", "что-нибудь", "немного", "короткий", "короткое",
})

#: Предлоги, с которых начинается тема: «стих про осень» -> «осень».
_TOPIC_PREPOSITIONS = re.compile(r"^(?:про|о|об|обо|для|за|на|в|во|под)\s+")

#: Сколько символов названия трека имеет смысл произносить вслух.
_MAX_TITLE_CHARS = 70

# =====================================================================
#  МУЗЫКА
# =====================================================================
#: Слова, которые в названии песни не значат ничего: «включи песню группы
#: рамштайн» -> «рамштайн». Сам синоним снимается отдельно — он приходит
#: в обработчик из реестра команд.
_MUSIC_FILLERS = frozenset({
    "включи", "включай", "поставь", "ставь", "вруби", "врубай", "запусти",
    "запускай", "песню", "песня", "трек", "композицию", "композиция", "клип",
    "музыку", "группы", "группа", "исполнителя", "исполнитель", "называется",
    "под", "настроение", "настроению", "настроения", "мне", "пожалуйста",
    "плиз", "сэр", "пожалуй", "пятница",
})

#: Глагол без слова «песня»: «включи эси диси», «вруби рамштайн». Такие фразы
#: не совпадают ни с одним синонимом и раньше уходили в нейросеть — та бодро
#: объясняла, как включить экран, вместо того чтобы играть музыку.
_BARE_MUSIC_VERBS = re.compile(
    r"^(?:включи|включай|вруби|врубай|поставь|ставь|воспроизведи|заведи)\s+(.+)$")

#: Остаток фразы, который музыкой точно не является: это про железо и связь.
#: Без списка «включи свет» открывало бы вкладку с песней «свет».
_NOT_MUSIC = frozenset({
    "свет", "светло", "экран", "монитор", "компьютер", "пк", "ноутбук",
    "колонки", "звук", "громкость", "громче", "тише", "блютус", "bluetooth",
    "вайфай", "wifi", "интернет", "микрофон", "камеру", "камера", "видео",
    "вентилятор", "подсветку", "режим", "проектор", "телевизор",
    "будильник", "таймер", "напоминание", "секундомер",
})

#: Подбор «под настроение»: модель называет одну песню, остальное — браузер.
_MOOD_PROMPT = (
    "Сейчас {part}. Подбери одну песню, которая подходит под это время суток "
    "и настроение человека за компьютером. Ответь ровно одной строкой "
    "«Исполнитель — Название», без кавычек и пояснений."
)

#: Части суток словами — для ответа и для промпта.
_MOOD_WORDS = {"morning": "утро", "day": "день", "evening": "вечер", "night": "ночь"}

#: Если нейросеть недоступна, «включи что-нибудь» всё равно должно играть:
#: эти запросы ищутся на YouTube как есть и всегда что-то находят.
_MOOD_FALLBACK = {
    "morning": "morning acoustic playlist",
    "day": "lofi hip hop radio",
    "evening": "evening chill playlist",
    "night": "night ambient playlist",
}

#: Ответ модели годен, только если это похоже на название, а не на отговорку.
_MOOD_REJECT = ("не могу", "извин", "к сожалению", "не знаю", "как ии", "языков")

# =====================================================================
#  НЕЙРОФИШКИ
# =====================================================================
#: Промпты нарочно короткие и с запретом на вступление: ответ читается вслух.
_PROMPTS = {
    "ai_fact": (
        "Расскажи один малоизвестный, но достоверный факт. Ровно два "
        "предложения, без вступления, без обращения и без вопроса в конце."
    ),
    "ai_poem": (
        "Сочини короткое стихотворение на русском: четыре-восемь строк, с "
        "рифмой. Выведи только текст стихотворения, без заголовка и пояснений."
    ),
    "ai_toast": (
        "Придумай короткий тост на русском: два-три предложения, тепло и с "
        "легкой иронией. Выведи только тост, без пояснений."
    ),
    "ai_compliment": (
        "Сделай человеку искренний комплимент на русском: одно-два "
        "предложения, без лести и без упоминания, что ты программа. "
        "Выведи только комплимент."
    ),
}

#: Загадка: ответ отдельной строкой, чтобы ассистент мог его не выдавать.
_RIDDLE_PROMPT = (
    "Загадай одну интересную загадку на русском. Сначала текст загадки, "
    "потом с новой строки «Ответ: » и сам ответ одним-двумя словами. "
    "Без пояснений и без подсказок."
)

#: Ответ модели: «Ответ: гроб» — и с новой строки, и в конце той же строки.
#: Двоеточие обязательно: «ответ знает каждый» — это часть загадки, а не ответ.
_ANSWER_PART = re.compile(r"\bответ\s*[:\-—]\s*(.+)$", re.IGNORECASE)


class CreativeHandlers:
    # ==================================================================
    #  МУЗЫКА
    # ==================================================================
    def _h_music_play(self, raw, alias) -> str:
        """«Включи песню ду хаст» — найти трек и открыть его играющим.

        Названия нет — подбираем сами. Спрашивать «какую песню?» бессмысленно:
        следующая реплика («кузнечик») не является командой, и диалог просто
        закрылся бы.
        """
        query = self._music_query(raw, alias)
        if query:
            return self.actions.play_music(query)
        return self._play_mood()

    def _h_music_mood(self, raw, alias) -> str:
        """«Включи что-нибудь» — нейросеть выбирает трек под время суток."""
        query = self._music_query(raw, alias)
        if query:
            return self.actions.play_music(query)
        return self._play_mood()

    @staticmethod
    def _music_query(raw: str, alias: str) -> str:
        """Название песни из фразы без служебных слов."""
        text = normalize_text(raw)
        if alias:
            text = text.replace(normalize_text(alias), " ")
        words = [word for word in text.split() if word not in _MUSIC_FILLERS]
        return " ".join(words).strip(" ,.-")

    @classmethod
    def bare_music_query(cls, text: str) -> str:
        """Название трека из фразы без слова «песня»: «включи эси диси».

        Вызывается только когда фраза не совпала ни с одной командой: иначе
        «включи музыку» (плеер) и «поставь будильник» перехватывались бы здесь.
        Возвращает пустую строку, если остаток — про железо («включи свет»)
        или слишком короткий, чтобы быть названием.
        """
        match = _BARE_MUSIC_VERBS.match(normalize_text(text))
        if not match:
            return ""
        rest = match.group(1).strip(" ,.-")
        if len(rest) < 2:
            return ""
        words = rest.split()
        if any(word in _NOT_MUSIC for word in words):
            return ""
        query = " ".join(word for word in words if word not in _MUSIC_FILLERS)
        return query.strip(" ,.-")

    def _play_mood(self) -> str:
        """Подбирает трек: нейросеть, а при её отказе — готовый запрос."""
        part = ResponseBank.part_of_day(datetime.now().hour)
        query = ""
        try:
            query = self._clean_mood(
                self.brain.ask(_MOOD_PROMPT.format(part=_MOOD_WORDS[part]),
                               remember=False))
        except BrainUnavailable as exc:
            log(f"Подбор музыки без нейросети: {exc}", "warn")
        if not query:
            query = _MOOD_FALLBACK[part]
        return self.actions.play_music(query, reason=f"Подобрала под {_MOOD_WORDS[part]}.")

    @staticmethod
    def _clean_mood(answer: str) -> str:
        """Ответ модели -> название трека. Пусто — ответ не годится."""
        line = next((row.strip() for row in (answer or "").splitlines() if row.strip()), "")
        line = line.strip("«»\"'`.,—- ").strip()
        if not line or len(line) > _MAX_TITLE_CHARS:
            return ""
        lowered = line.lower()
        if any(marker in lowered for marker in _MOOD_REJECT):
            return ""
        return line

    # ==================================================================
    #  НЕЙРОФИШКИ
    # ==================================================================
    def _h_ai_fact(self, raw, alias) -> str:
        return self._creative_answer("ai_fact", raw, alias)

    def _h_ai_poem(self, raw, alias) -> str:
        return self._creative_answer("ai_poem", raw, alias)

    def _h_ai_toast(self, raw, alias) -> str:
        return self._creative_answer("ai_toast", raw, alias)

    def _h_ai_compliment(self, raw, alias) -> str:
        return self._creative_answer("ai_compliment", raw, alias)

    def _creative_answer(self, kind: str, raw: str, alias: str) -> str:
        """Общий путь нейрофишек: промпт, необязательная тема, ответ модели."""
        prompt = _PROMPTS[kind]
        topic = self._creative_topic(raw, alias)
        if topic:
            prompt = f"{prompt} Тема: {topic}."
        try:
            return self.brain.ask(prompt, remember=False)
        except BrainUnavailable as exc:
            log(f"Нейрофишка «{kind}» недоступна: {exc}", "warn")
            return ResponseBank.error_phrase(exc.reason)

    @staticmethod
    def _creative_topic(raw: str, alias: str) -> str:
        """Тема из фразы: «сочини стих про осень» -> «осень»."""
        text = normalize_text(raw)
        if alias:
            text = text.replace(normalize_text(alias), " ")
        words = [word for word in text.split() if word not in _FILLERS]
        text = _TOPIC_PREPOSITIONS.sub("", " ".join(words).strip())
        return text.strip(" ,.-")[:80]

    # ---------------- Загадка с ответом ----------------
    def _h_ai_riddle(self, raw, alias) -> str:
        """Загадывает загадку, а ответ прячет до «скажи ответ»."""
        try:
            answer = self.brain.ask(_RIDDLE_PROMPT, remember=False)
        except BrainUnavailable as exc:
            log(f"Загадка недоступна: {exc}", "warn")
            return ResponseBank.error_phrase(exc.reason)
        text, hidden = self._split_riddle(answer)
        self._riddle_answer = hidden
        self._riddle_asked = True
        return text or answer

    def _h_ai_riddle_answer(self, _raw, _alias) -> str:
        """Отдаёт спрятанный ответ. Пусто — загадки не было или ответа нет."""
        if not getattr(self, "_riddle_asked", False):
            return ("Я ещё не загадывала загадку, сэр. "
                    "Скажите «загадай загадку» — и я спрячу ответ.")
        answer = getattr(self, "_riddle_answer", "")
        if not answer:
            return "Ответа у меня нет, сэр: эта загадка пришла без ответа."
        return f"Ответ: {answer}."

    @staticmethod
    def _split_riddle(answer: str) -> tuple:
        """Делит ответ модели на загадку и ответ: ``(текст, ответ)``.

        Модель не всегда соблюдает формат: ответ бывает и отдельной строкой, и
        в конце той же строки («… Что это? Ответ: гроб»). Поэтому текст
        склеивается в одну строку и режется по «Ответ:». Голосом читается
        только загадка — иначе загадывать бессмысленно.
        """
        text = " ".join((answer or "").split())
        match = _ANSWER_PART.search(text)
        if match is None:
            return text, ""
        riddle = text[: match.start()].strip(" ,-—–")
        hidden = match.group(1).strip(" .\"'«»,")
        return riddle, hidden
