# -*- coding: utf-8 -*-
"""NLU — понимание команд без нейросети (RapidFuzz по реестру ядра).

Зачем отдельный этап, если ядро 3.7 и так умеет сопоставлять команды: старый
матчер работает по точным формулировкам и стемам, поэтому «вруби музыку
погромче» он не узнаёт, а нейросеть на такой фразе думает секунду и стоит
денег. Нечёткое сравнение закрывает этот зазор за единицы миллисекунд.

Важная граница: NLU **ничего не выполняет** и не подменяет ИИ. Он только
отвечает на вопрос «это похоже на известную команду?» и с какой
уверенностью. Решение и выполнение остаются за ядром — так «не трогай ИИ»
соблюдается буквально, а не на словах.

Реестр берётся из ``pyatnitsa_core.INTENTS``, а не переписывается: одна
таблица команд на весь проект (DRY).
"""

from __future__ import annotations

from dataclasses import dataclass

from _bootstrap import APP_DIR  # noqa: F401  — sys.path до utils
from utils import log, normalize_command_text
from voice.contracts import IntentMatch
from voice.settings import NluSettings

try:
    from rapidfuzz import fuzz, process

    HAS_RAPIDFUZZ = True
except ImportError:  # pragma: no cover - резерв без внешней библиотеки
    fuzz = None  # type: ignore[assignment]
    process = None  # type: ignore[assignment]
    HAS_RAPIDFUZZ = False

#: Минимальная длина слова, которое сравниваем с обращением: «пятно» не
#: должно окликать ассистента.
_WAKE_MIN_LEN = 6
#: Порог нечёткого сравнения для обращения (0..100).
_WAKE_CUTOFF = 78.0


@dataclass(frozen=True, slots=True)
class _Alias:
    """Одна формулировка команды в индексе поиска."""

    text: str
    intent: str
    priority: int


class CommandMatcher:
    """Сопоставляет фразу с командами ядра по нечёткому сходству."""

    def __init__(self, settings: NluSettings, *, intents=None,
                 wake_words=None, source=None):
        self._settings = settings
        self._intents = list(intents) if intents is not None else _load_intents(source)
        self._wake_words = tuple(wake_words) if wake_words is not None else _load_wake_words()
        self._aliases = self._build_index()
        if not HAS_RAPIDFUZZ:
            log("rapidfuzz не установлен — NLU работает на difflib (медленнее).", "warn")

    # ---------------- индекс ----------------
    def _build_index(self) -> list[_Alias]:
        """Разворачивает реестр команд в плоский список формулировок."""
        index: list[_Alias] = []
        for intent in self._intents:
            name = getattr(intent, "name", "")
            priority = int(getattr(intent, "priority", 0) or 0)
            for alias in getattr(intent, "aliases", ()) or ():
                normalized = normalize_command_text(str(alias))
                if normalized:
                    index.append(_Alias(text=normalized, intent=name, priority=priority))
        return index

    @property
    def alias_count(self) -> int:
        """Сколько формулировок в индексе (для диагностики)."""
        return len(self._aliases)

    # ---------------- сопоставление ----------------
    def match(self, text: str) -> IntentMatch | None:
        """Ищет лучшую команду; ``None`` — ничего похожего нет."""
        normalized = normalize_command_text(text)
        if not normalized or len(normalized) < self._settings.min_chars:
            return None
        if not self._aliases:
            return None

        best = self._best(normalized)
        if best is None:
            return None
        alias, score = best
        # Приоритет команды слегка повышает уверенность: у «выключись» он выше,
        # чем у «как дела», и при равном сходстве побеждает более важная.
        adjusted = min(100.0, score + alias.priority)
        return IntentMatch(
            name=alias.intent,
            alias=alias.text,
            score=round(adjusted, 1),
            confident=adjusted >= self._settings.threshold,
        )

    def _best(self, normalized: str) -> tuple[_Alias, float] | None:
        """Лучшая формулировка и её балл 0..100."""
        if HAS_RAPIDFUZZ:
            choices = [alias.text for alias in self._aliases]
            result = process.extractOne(normalized, choices, scorer=fuzz.WRatio,
                                        score_cutoff=self._settings.threshold - 20)
            if result is None:
                return None
            _, score, position = result
            return self._aliases[position], float(score)
        return self._best_difflib(normalized)

    def _best_difflib(self, normalized: str) -> tuple[_Alias, float] | None:
        """Резерв без rapidfuzz: та же логика на стандартной библиотеке."""
        from difflib import SequenceMatcher

        best: tuple[_Alias, float] | None = None
        for alias in self._aliases:
            score = SequenceMatcher(None, normalized, alias.text).ratio() * 100.0
            if best is None or score > best[1]:
                best = (alias, score)
        return best

    # ---------------- вспомогательные проверки ----------------
    def is_wake_word(self, text: str) -> bool:
        """Прозвучало ли обращение — резерв, когда KWS недоступен.

        Точное вхождение проверяется первым: это дёшево и не ошибается на
        «пятница». Нечёткое сравнение нужно для падежей и вольного
        произношения, которые STT слышит как «петница».
        """
        normalized = normalize_command_text(text)
        if not normalized:
            return False
        for wake in self._wake_words:
            if wake in normalized.split():
                return True
        for token in normalized.split():
            if len(token) < _WAKE_MIN_LEN:
                continue
            for wake in self._wake_words:
                if _ratio(token, wake) >= _WAKE_CUTOFF:
                    log(f"Похоже на обращение: «{token}» ≈ «{wake}».", "debug")
                    return True
        return False

    def is_actionable(self, text: str) -> bool:
        """Стоит ли отдавать фразу ядру.

        Отсекает шум распознавания («ну», «ага», обрывки) до обращения к
        нейросети: пустой запрос — это потраченные секунды и деньги.
        """
        normalized = normalize_command_text(text)
        if len(normalized) < self._settings.min_chars:
            return False
        match = self.match(normalized)
        if match is not None and match.confident:
            return True
        first = normalized.split(" ", 1)[0]
        if first in self._settings.question_prefixes:
            return True
        # Свободная фраза: достаточно длинная, чтобы быть вопросом, а не шумом.
        return len(normalized) >= self._settings.free_form_min_chars


def _ratio(left: str, right: str) -> float:
    """Сходство двух строк в процентах (rapidfuzz или difflib)."""
    if HAS_RAPIDFUZZ:
        return float(fuzz.ratio(left, right))
    from difflib import SequenceMatcher

    return SequenceMatcher(None, left, right).ratio() * 100.0


def _load_intents(source=None):
    """Ленивая загрузка реестра команд из ядра (тяжёлый импорт)."""
    if source is not None:
        return source
    from pyatnitsa_core import INTENTS

    return INTENTS


def _load_wake_words() -> tuple[str, ...]:
    """Слова-обращения из настроек ядра: «пятница» и её падежи."""
    import config

    return tuple(getattr(config, "WAKE_WORDS", ("пятница",)))
