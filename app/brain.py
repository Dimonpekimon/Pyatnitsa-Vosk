# -*- coding: utf-8 -*-
"""«Мозг» Пятницы — внешняя LLM.

Рабочая связка (см. ``pyatnitsa_settings.json``): OpenAI-совместимый шлюз
``https://anymodel.org/v1`` и модель ``ag/gemini-3.8-flash-low`` — это Gemini
3.8 Flash с минимальным «размышлением», то есть самый быстрый вариант для
голосового диалога. Уровень можно поднять, поменяв одну строку в настройках:
``ag/gemini-3.8-flash-medium`` (умнее, но ~2 с медленнее) или
``ag/gemini-3.8-flash-high``.

Всё, что относится к моделям, берётся из настроек: ``LLM_MODEL`` — основная,
``GEMINI_FALLBACK_MODELS`` — запасные (если основная недоступна или шлюз
вернул 5xx, берётся следующая). Ключ — ``LLM_API_KEY``, иначе
``GEMINI_API_KEY``; в репозиторий он не попадает.

Второй режим — родной протокол Google (``LLM_PROVIDER = "gemini"``,
``/v1beta/models/<model>:generateContent``). Оставлен на случай прямого ключа
из Google AI Studio.
"""

from __future__ import annotations

import base64
import io
import json
import mimetypes
import re
import time
from collections import deque
from pathlib import Path

import requests

import config
from utils import log

_MARKDOWN_PATTERNS = [
    (re.compile(r"\*\*(.+?)\*\*"), r"\1"),
    (re.compile(r"\*(.+?)\*"), r"\1"),
    (re.compile(r"__(.+?)__"), r"\1"),
    (re.compile(r"`{1,3}([^`]+)`{1,3}"), r"\1"),
    (re.compile(r"^#{1,6}\s*", re.MULTILINE), ""),
    (re.compile(r"^\s*[-*+]\s+", re.MULTILINE), ""),
    (re.compile(r"^\s*\d+\.\s+", re.MULTILINE), ""),
    (re.compile(r"\[(.+?)\]\(.+?\)"), r"\1"),
]

# Картинку больше этого размера отправлять накладно: запрос получается
# тяжёлым, а бесплатный тариф считает входные токены. Уменьшаем перед отправкой.
_MAX_INLINE_IMAGE_BYTES = 3_500_000
_MAX_IMAGE_SIDE = 1280

# Шлюзы за Cloudflare (anymodel.org) режут запросы с библиотечным User-Agent:
# «requests/2.x» получает 403 error code: 1010 ещё до авторизации. Поэтому
# представляемся обычным браузером — на протокол это не влияет.
_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def plain_text(text: str) -> str:
    """Убирает markdown, чтобы синтезатор не читал звёздочки и решётки."""
    result = text or ""
    for pattern, repl in _MARKDOWN_PATTERNS:
        result = pattern.sub(repl, result)
    result = result.replace("—", " — ")
    return re.sub(r"\s{2,}", " ", result).strip()


# =====================================================================
#  Причина ошибки по-русски
# =====================================================================
#: Корень сетевой ошибки. ``requests`` снаружи показывает только
#: ``ConnectionError``, а объяснение прячет в цепочке ``__cause__``:
#: DNS, TLS, «connection refused», сброс соединения. Без разбора цепочки
#: ассистент говорил «нет связи» и отправлял человека проверять VPN даже
#: когда виноват битый сертификат или мёртвый прокси.
_NET_HINTS = (
    (("getaddrinfo failed", "name or service not known", "nodename nor servname",
      "temporary failure in name resolution", "no address associated",
      "11001", "сервер не найден"),
     "не удаётся определить адрес сервера (DNS)"),
    (("certificate verify failed", "certificate_verify", "ssl: certificate"),
     "сертификат сервера не проходит проверку"),
    (("ssleoferror", "eof occurred in violation", "wrong version number",
      "ssl handshake", "handshake failure", "tlsv1 alert"),
     "сервер обрывает защищённое соединение (TLS)"),
    (("connection refused", "10061", "actively refused"),
     "сервер отклонил соединение"),
    (("connection reset", "10054", "connection aborted", "remotedisconnected",
      "remote end closed", "broken pipe", "forcibly closed"),
     "соединение сброшено"),
    (("network is unreachable", "no route to host", "10051", "10065"),
     "сеть недоступна, нет маршрута до сервера"),
    (("timed out", "timeout", "read timeout"),
     "сервер не ответил вовремя"),
    (("proxy", "tunnel connection failed", "407"),
     "не отвечает прокси-сервер"),
)

#: Формулировки шлюзов -> причина по-русски. Порядок важен: «invalid api key»
#: должен проверяться раньше, чем «model», иначе ключ примут за модель.
_HTTP_HINTS = (
    (("location is not supported", "failed_precondition", "unsupported country",
      "not available in your", "region", "territory"),
     "сервис блокирует этот регион"),
    (("invalid api key", "incorrect api key", "api key not valid", "invalid api-key",
      "api_key_invalid", "unauthorized", "unauthenticated", "authentication",
      "authorization", "invalid token", "token expired", "no such key",
      "неверн", "недействительн"),
     "ключ не принят"),
    (("insufficient balance", "not enough balance", "no balance", "balance is",
      "payment required", "billing", "недостаточно средств", "баланс"),
     "на счету сервиса нет денег"),
    (("context length", "maximum context", "too many tokens", "token limit",
      "context_length_exceeded", "too long"),
     "запрос слишком длинный для этой модели"),
    (("quota", "rate limit", "too many requests", "requests per", "limit exceeded",
      "resource_exhausted", "лимит"),
     "исчерпан лимит запросов"),
    (("model not found", "model_not_found", "does not exist", "no such model",
      "invalid model", "unknown model", "decommissioned", "not supported model"),
     "такой модели у сервиса нет"),
    (("content filter", "safety", "moderation", "prohibited", "blocklist"),
     "запрос отклонён фильтром безопасности"),
    (("overloaded", "temporarily unavailable", "internal server error",
      "service unavailable", "server error", "try again"),
     "сервер сервиса перегружен или недоступен"),
    (("unsupported", "not supported", "does not support"),
     "модель не поддерживает такой запрос"),
    (("invalid request", "bad request", "invalid argument", "malformed",
      "invalid value"),
     "сервис считает запрос некорректным"),
)

_CYRILLIC = re.compile(r"[а-яё]", re.IGNORECASE)


def _root_chain(exc: BaseException) -> list:
    """Цепочка исключений от внешнего к самому глубокому, без повторов."""
    chain: list = []
    seen: set = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        chain.append(current)
        current = current.__cause__ or current.__context__
    return chain


def describe_network_error(exc: BaseException) -> str:
    """Корневая причина сетевой ошибки по-русски.

    Разбирает цепочку ``requests``/``urllib3``/``socket`` и возвращает
    короткое объяснение: DNS, TLS, отказ в соединении, сброс, таймаут.
    Если ничего не узнали — название самого глубокого исключения.
    """
    chain = _root_chain(exc)
    text = " | ".join(f"{type(item).__name__}: {item}" for item in chain).lower()
    for needles, cause in _NET_HINTS:
        if any(needle in text for needle in needles):
            return cause
    root = chain[-1] if chain else exc
    short = str(root).strip().replace("\n", " ")[:90]
    if short and _CYRILLIC.search(short):
        return short
    return type(root).__name__


def ru_reason(detail: str) -> str:
    """Причина отказа по тексту ответа сервиса. Пусто — не распознали."""
    lowered = (detail or "").lower()
    if not lowered:
        return ""
    # «model <имя> not found» — слова не стоят рядом, поэтому проверяем пару
    # «модель + отказ» отдельно: иначе такой отказ маскировался под общий код.
    if "model" in lowered and any(
            word in lowered for word in
            ("not found", "does not exist", "no such", "unknown", "invalid",
             "not available", "not supported")):
        return "такой модели у сервиса нет"
    for needles, cause in _HTTP_HINTS:
        if any(needle in lowered for needle in needles):
            return cause
    return ""


def error_reason(status: int | None, detail: str = "") -> str:
    """Причина отказа для голоса: смысл ответа, иначе код, иначе «неизвестно».

    Английский текст сервиса вслух не читаем: синтезатор произносит его
    невнятно. Поэтому незнакомую формулировку заменяем кодом, а исходный
    текст остаётся в ``detail`` для журнала.
    """
    cause = ru_reason(detail)
    if cause:
        return cause
    raw = (detail or "").strip().replace("\n", " ")[:160]
    if raw and _CYRILLIC.search(raw):
        return raw.rstrip(".")
    if status:
        return f"сервис ответил ошибкой {status}"
    return "сервис не объяснил причину"


def _host_label(base: str) -> str:
    """«https://api.mistral.ai/v1» -> «api.mistral.ai»: адрес, который можно
    произнести вслух. Схему и путь синтезатор читает невнятно."""
    text = (base or "").strip()
    text = re.sub(r"^[a-z]+://", "", text, flags=re.IGNORECASE)
    host = text.split("/")[0]
    return host or (base or "сервис")


def _is_local_base(base: str) -> bool:
    """Модель на этой машине: 127.0.0.1, localhost, ::1.

    Для такого адреса системный прокси не нужен и только вредит: запрос
    к петлевому порту через прокси либо отклоняется, либо идёт лишним кругом.
    """
    host = _host_label(base).lower()
    return (host.startswith("127.") or host.startswith("localhost")
            or host.startswith("[::1]") or host.startswith("::1"))


def _models_exhausted_reason(last_error: str) -> str:
    """Почему не ответила ни одна модель — коротко, без названий моделей.

    Сообщения ``_TryNextModel`` содержат имя модели и английский текст
    сервиса. Произносить это вслух бессмысленно, поэтому сводим к причине.
    """
    lowered = (last_error or "").lower()
    if "лимит" in lowered:
        return "исчерпан лимит запросов по всем моделям, нужно подождать"
    if "не ответила за" in lowered:
        return "модель не ответила вовремя"
    if "не найдена" in lowered:
        return "такой модели у сервиса нет"
    if "недоступна" in lowered:
        return "ни одна из настроенных моделей недоступна этому ключу"
    if "временно недоступен" in lowered:
        return "сервер сервиса временно недоступен"
    if last_error:
        return ru_reason(last_error) or last_error.rstrip(".")
    return "ни одна модель не ответила"


class BrainUnavailable(RuntimeError):
    """LLM недоступна: нет ключа, сети или лимита.

    Кроме текста для журнала исключение несёт ``reason`` — короткую причину
    по-русски, которую можно произнести вслух, и ``detail`` — то, что
    буквально ответил сервис. Раньше наружу уходила общая фраза «проверьте
    интернет и прокси», и на любую поломку — DNS, TLS, неверную модель —
    ассистент советовал включить VPN.
    """

    def __init__(self, message: str, *, reason: str = "", detail: str = "",
                 status: int | None = None):
        super().__init__(message)
        self.reason = (reason or message or "").strip()
        self.detail = (detail or "").strip()
        self.status = status


class _TryNextModel(RuntimeError):
    """Внутренний сигнал: эта модель не подошла, есть смысл взять запасную."""


class Brain:
    def __init__(self, model: str | None = None, *, provider: str | None = None,
                 base: str | None = None, key: str | None = None,
                 fallbacks: list | None = None):
        """Мозг на одном сервисе.

        Параметры нужны для второй, локальной модели: у неё свой адрес
        (``127.0.0.1:11434``), своя модель и ключ-заглушка. Без них всё
        берётся из настроек, как раньше.
        """
        self.provider = (provider or _provider()).strip().lower()
        self.model = model or _default_model(self.provider)
        self.api_base = (base.rstrip("/") if base else _resolve_base(self.provider))
        #: Пусто — брать из настроек; строка — свой ключ (у Ollama он любой).
        self._key = key
        #: Список запасных моделей. Пустой список — «запасных нет», это
        #: важно для локальной модели: имена от Mistral ей не подходят.
        self.fallbacks = fallbacks
        self.history: deque = deque(maxlen=config.LLM_HISTORY_SIZE)
        self._session = requests.Session()
        # Локальной модели прокси только мешает: 127.0.0.1 через прокси —
        # это либо отказ, либо лишний круг. Внешнему сервису прокси нужен.
        self._session.trust_env = not _is_local_base(self.api_base)
        self._session.headers.update({"User-Agent": _BROWSER_UA})
        # Запасной сеанс без прокси. Создаётся только если прокси не ответил.
        self._direct: requests.Session | None = None
        self._available: bool | None = None
        self._models: list = []
        self._probe_after = 0.0
        self._last_error = ""
        # Заполняется preload(): отвечает ли сервер вообще (см. _warm_loop).
        self.preload_reachable = False
        # Некоторые модели (например, flash-lite) не принимают thinkingConfig.
        # После первого отказа запоминаем это и больше не мешаем запрос.
        self._thinking_supported = True

    def _direct_session(self) -> requests.Session:
        """Сеанс в обход прокси — создаётся при первом обращении."""
        if self._direct is None:
            session = requests.Session()
            session.trust_env = False      # игнорировать HTTPS_PROXY и настройки Windows
            session.headers.update({"User-Agent": _BROWSER_UA})
            self._direct = session
        return self._direct

    def _send(self, method: str, url: str, **kwargs):
        """Запрос с запасным путём: если прокси не ответил — идём напрямую.

        ``requests`` берёт прокси из переменных окружения (``HTTPS_PROXY``) и
        системных настроек Windows. Если прокси-сервер выключили, а настройка
        осталась, каждый запрос падает с ``ProxyError`` — хотя шлюз напрямую
        прекрасно доступен. «Не достучались до самого прокси» означает, что
        прокси мёртв, поэтому обход — не риск, а единственный шанс ответить.
        """
        try:
            return self._session.request(method, url, **kwargs)
        except requests.exceptions.ProxyError:
            pass
        return self._direct_session().request(method, url, **kwargs)

    # ------------------------------------------------------------------
    #  Ключ и доступность
    # ------------------------------------------------------------------
    @property
    def api_key(self) -> str:
        if self._key is not None:
            return self._key
        if self.provider == "openai":
            key = str(getattr(config, "LLM_API_KEY", "") or "").strip()
            if key:
                return key
        return str(getattr(config, "GEMINI_API_KEY", "") or "").strip()

    def key_present(self) -> bool:
        return bool(self.api_key)

    def _require_key(self) -> str:
        key = self.api_key
        if not key:
            raise BrainUnavailable(
                "Ключ LLM не задан. Впишите GEMINI_API_KEY (или LLM_API_KEY) "
                "в pyatnitsa_settings.json либо задайте переменную окружения.",
                reason="ключ нейросети не задан в настройках",
            )
        return key

    def available_models(self, force: bool = False) -> list:
        """Список моделей, доступных этому ключу. Кэшируется на GEMINI_RECHECK_SEC."""
        if not self.key_present():
            self._available = False
            self._models = []
            self._last_error = (
                "Ключ LLM не задан. Впишите GEMINI_API_KEY (или LLM_API_KEY) "
                "в pyatnitsa_settings.json."
            )
            return []
        if (not force and self._available is not None
                and time.monotonic() < self._probe_after):
            return self._models
        if self.provider == "openai":
            return self._available_models_openai()
        try:
            response = self._send(
                "GET",
                f"{self.api_base}/models",
                params={"key": self.api_key},
                timeout=10,
            )
        except Exception as exc:  # noqa: BLE001
            self._available = False
            self._models = []
            cause = describe_network_error(exc)
            self._last_error = (
                f"Нет связи с Gemini: {cause}. "
                "Проверьте интернет и прокси."
            )
            self._schedule_recheck()
            return []

        if response.status_code in (400, 401, 403):
            self._available = False
            self._models = []
            if _is_region_block(response.text or ""):
                self._last_error = REGION_BLOCK_HINT
            else:
                self._last_error = (
                    "Ключ Gemini неверный или отозван. Получите новый в Google AI Studio "
                    "и обновите GEMINI_API_KEY."
                )
            self._schedule_recheck()
            return []
        if response.status_code >= 400:
            self._available = False
            self._models = []
            self._last_error = f"Gemini вернула ошибку {response.status_code}."
            self._schedule_recheck()
            return []

        try:
            payload = response.json()
        except ValueError:
            self._available = False
            self._models = []
            self._last_error = "Gemini вернула некорректный ответ."
            self._schedule_recheck()
            return []

        self._models = [
            str(item.get("name", "")).removeprefix("models/")
            for item in payload.get("models", [])
            if "generateContent" in (item.get("supportedGenerationMethods") or [])
        ]
        self._available = True
        self._last_error = ""
        # Успешный ответ тоже кэшируем: иначе каждое «статус» заново ходило бы
        # в сеть за списком моделей (проверка занимала ~0,1–0,2 с на вызов).
        self._schedule_recheck()
        return self._models

    def _available_models_openai(self) -> list:
        """То же для OpenAI-совместимого шлюза: GET {base}/models + Bearer."""
        try:
            response = self._send(
                "GET",
                f"{self.api_base}/models",
                headers={"Authorization": f"Bearer {self.api_key}"},
                timeout=10,
            )
        except Exception as exc:  # noqa: BLE001
            self._available = False
            self._models = []
            cause = describe_network_error(exc)
            self._last_error = (
                f"Нет связи с {self.api_base}: {cause}. "
                "Проверьте адрес шлюза, интернет и прокси."
            )
            self._schedule_recheck()
            return []

        if response.status_code in (401, 403):
            self._available = False
            self._models = []
            self._last_error = (
                f"Шлюз {self.api_base} не принял ключ "
                f"({_error_text(response)}). Проверьте LLM_API_KEY."
            )
            self._schedule_recheck()
            return []
        if response.status_code >= 400:
            self._available = False
            self._models = []
            self._last_error = (
                f"Шлюз {self.api_base} ответил ошибкой {response.status_code}: "
                f"{_error_text(response)}"
            )
            self._schedule_recheck()
            return []

        try:
            payload = response.json()
        except ValueError:
            self._available = False
            self._models = []
            self._last_error = "Шлюз вернул некорректный список моделей."
            self._schedule_recheck()
            return []

        items = payload.get("data") if isinstance(payload, dict) else payload
        self._models = [
            str(item.get("id", "")) for item in (items or [])
            if isinstance(item, dict) and item.get("id")
        ]
        self._available = True
        self._last_error = ""
        self._schedule_recheck()
        return self._models

    def _schedule_recheck(self) -> None:
        recheck = float(getattr(config, "GEMINI_RECHECK_SEC", 30) or 30)
        self._probe_after = time.monotonic() + recheck

    def is_available(self) -> bool:
        if self._available is None:
            self.available_models()
        return bool(self._available)

    def model_present(self) -> bool:
        if not self._models:
            self.available_models()
        return self.model in self._models

    def check(self, force: bool = False) -> tuple:
        """Возвращает (ок: bool, сообщение: str) — для стартовой диагностики."""
        if not self.key_present():
            return False, (
                "Ключ LLM не задан. Впишите GEMINI_API_KEY (или LLM_API_KEY) "
                "в pyatnitsa_settings.json либо задайте переменную окружения."
            )
        models = self.available_models(force=force)
        if not models:
            return False, self._last_error or "LLM не отвечает."
        if self.model not in models:
            preview = ", ".join(models[:5]) or "нет"
            return False, (
                f"Модель «{self.model}» недоступна для этого ключа. "
                f"Доступны, например: {preview}."
            )
        if self.provider == "openai":
            return True, f"Шлюз {self.api_base} готов, модель «{self.model}»."
        return True, f"Gemini готова, модель «{self.model}»."

    def preload(self, timeout: float | None = None) -> bool:
        """Загружает модель в память, не тратя квоту на настоящий ответ.

        ``warmup`` только спрашивает список моделей. Локальному серверу
        (Ollama) этого мало: веса читаются с диска при первом запросе —
        это 4-7 ГБ и несколько секунд, и всё это ждал бы первый вопрос.
        Здесь уходит запрос на один токен: сервер поднимает модель и
        держит её горячей (``OLLAMA_KEEP_ALIVE``).
        """
        if self.provider != "openai":
            return False
        # Сервер вообще отвечает? Если нет — имеет смысл повторить позже:
        # Ollama может стартовать из автозагрузки одновременно с Пятницей.
        self.preload_reachable = False
        url = f"{self.api_base}/chat/completions"
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 1,
            "temperature": 0,
            "stream": False,
        }
        started = time.monotonic()
        try:
            response = self._send(
                "POST", url,
                headers={"Authorization": f"Bearer {self.api_key}"},
                json=payload,
                timeout=float(timeout if timeout is not None
                              else max(60.0, float(config.GEMINI_TIMEOUT))),
            )
        except requests.exceptions.RequestException as exc:
            log(f"Модель «{self.model}» не прогрелась: "
                f"{describe_network_error(exc)}", "warn")
            return False
        took = time.monotonic() - started
        self.preload_reachable = True
        if response.status_code >= 400:
            log(f"Модель «{self.model}» не прогрелась: "
                f"{response.status_code} {_error_text(response)}", "warn")
            return False
        log(f"Модель «{self.model}» загружена за {took:.1f} с — "
            "дальше отвечает без задержки.", "info")
        return True

    def warmup(self) -> bool:
        """Проверяет ключ и модель. Генерацию не запускает — не тратит квоту."""
        ok, message = self.check()
        if ok:
            log(f"Мозг готов: {message}", "debug")
        else:
            log(message, "warn")
        return ok

    # ------------------------------------------------------------------
    #  Диалог
    # ------------------------------------------------------------------
    def reset(self) -> None:
        self.history.clear()

    def _contents(self, prompt: str, image_b64: str | None = None,
                  image_mime: str = "image/png") -> list:
        contents = []
        for question, answer in self.history:
            contents.append({"role": "user", "parts": [{"text": question}]})
            contents.append({"role": "model", "parts": [{"text": answer}]})

        parts: list = []
        if prompt:
            parts.append({"text": prompt})
        if image_b64:
            parts.append({"inline_data": {"mime_type": image_mime, "data": image_b64}})
        contents.append({"role": "user", "parts": parts})
        return contents

    def _payload(self, prompt: str, *, image_b64: str | None,
                 image_mime: str, temperature: float | None) -> dict:
        payload: dict = {"contents": self._contents(prompt, image_b64, image_mime)}

        system_prompt = str(getattr(config, "LLM_SYSTEM_PROMPT", "") or "").strip()
        if system_prompt:
            payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}

        generation: dict = {
            "temperature": (config.GEMINI_TEMPERATURE if temperature is None
                            else float(temperature)),
            "maxOutputTokens": int(config.GEMINI_MAX_TOKENS),
        }
        budget = getattr(config, "GEMINI_THINKING_BUDGET", None)
        if budget is not None and self._thinking_supported:
            generation["thinkingConfig"] = {"thinkingBudget": int(budget)}
        payload["generationConfig"] = generation
        return payload

    def _post(self, model: str, payload: dict) -> dict:
        """Один запрос к Gemini с понятными ошибками.

        Raises:
            _TryNextModel: модель не найдена или не ответила вовремя.
            BrainUnavailable: проблема с ключом, лимитом или сетью.
        """
        key = self._require_key()
        url = f"{self.api_base}/models/{model}:generateContent"
        try:
            response = self._send(
                "POST", url, params={"key": key}, json=payload,
                timeout=float(config.GEMINI_TIMEOUT),
            )
        except requests.exceptions.Timeout as exc:
            raise _TryNextModel(
                f"Модель «{model}» не ответила за {config.GEMINI_TIMEOUT} с."
            ) from exc
        except requests.exceptions.RequestException as exc:
            cause = describe_network_error(exc)
            raise BrainUnavailable(
                f"Нет связи с Gemini: {cause}. Проверьте интернет.",
                reason=f"соединение с Gemini не устанавливается: {cause}",
                detail=str(exc),
            ) from exc

        if response.status_code == 429:
            # Бесплатный тариф считает запросы в минуту: короткая пауза помогает.
            time.sleep(1.5)
            try:
                response = self._send(
                    "POST", url, params={"key": key}, json=payload,
                    timeout=float(config.GEMINI_TIMEOUT),
                )
            except requests.exceptions.RequestException as exc:
                cause = describe_network_error(exc)
                raise BrainUnavailable(
                    f"Нет связи с Gemini: {cause}.",
                    reason=f"соединение с Gemini не устанавливается: {cause}",
                    detail=str(exc),
                ) from exc
            if response.status_code == 429:
                raise BrainUnavailable(
                    "Бесплатный лимит Gemini исчерпан. Подождите минуту и повторите.",
                    reason="исчерпан лимит запросов, нужно подождать минуту",
                    detail=_error_text(response),
                    status=429,
                )

        if response.status_code == 404:
            raise _TryNextModel(f"Модель «{model}» недоступна для этого ключа.")
        if response.status_code in (400, 401, 403):
            detail = _error_text(response)
            # Часть моделей (flash-lite) не принимает thinkingConfig и отвечает
            # просто «invalid argument». Повторяем без параметра — это безопасно:
            # если дело было в другом, второй запрос вернёт ту же ошибку.
            if (response.status_code == 400
                    and "thinkingConfig" in payload.get("generationConfig", {})):
                self._thinking_supported = False
                log(f"«{model}» не приняла thinkingConfig — повторяю без него.",
                    "debug")
                retry_payload = dict(payload)
                generation = dict(retry_payload["generationConfig"])
                generation.pop("thinkingConfig", None)
                retry_payload["generationConfig"] = generation
                return self._post(model, retry_payload)
            if _is_region_block(detail):
                raise BrainUnavailable(
                    REGION_BLOCK_HINT,
                    reason="сервис блокирует этот регион",
                    detail=detail,
                    status=response.status_code,
                )
            if response.status_code in (401, 403) or "api key" in detail.lower():
                raise BrainUnavailable(
                    "Ключ Gemini неверный или отозван. Обновите GEMINI_API_KEY.",
                    reason="ключ не принят: сервис его не узнал",
                    detail=detail,
                    status=response.status_code,
                )
            raise BrainUnavailable(
                f"Gemini отклонила запрос: {detail}",
                reason=error_reason(response.status_code, detail),
                detail=detail,
                status=response.status_code,
            )
        if response.status_code >= 500:
            raise _TryNextModel(f"Сервис Gemini временно недоступен ({response.status_code}).")

        try:
            return response.json()
        except ValueError as exc:
            raise BrainUnavailable(
                "Gemini вернула некорректный ответ.",
                reason="сервис вернул ответ не в том формате",
            ) from exc

    # ------------------------------------------------------------------
    #  OpenAI-совместимый шлюз
    # ------------------------------------------------------------------
    def _messages_openai(self, prompt: str, image_b64: str | None,
                         image_mime: str) -> list:
        """История + текущий вопрос в формате chat/completions."""
        messages: list = []
        system_prompt = str(getattr(config, "LLM_SYSTEM_PROMPT", "") or "").strip()
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        for question, answer in self.history:
            messages.append({"role": "user", "content": question})
            messages.append({"role": "assistant", "content": answer})
        if image_b64:
            content = [
                {"type": "text", "text": prompt or "Что на этом изображении?"},
                {"type": "image_url",
                 "image_url": {"url": f"data:{image_mime};base64,{image_b64}"}},
            ]
            messages.append({"role": "user", "content": content})
        else:
            messages.append({"role": "user", "content": prompt})
        return messages

    def _post_openai(self, model: str, messages: list,
                     temperature: float | None) -> dict:
        """Один запрос к /chat/completions. Ошибки — как у Gemini-ветки."""
        key = self._require_key()
        url = f"{self.api_base}/chat/completions"
        headers = {"Authorization": f"Bearer {key}"}
        payload = {
            "model": model,
            "messages": messages,
            "max_tokens": int(config.GEMINI_MAX_TOKENS),
            "temperature": (config.GEMINI_TEMPERATURE if temperature is None
                            else float(temperature)),
        }

        def send():
            return self._send(
                "POST", url, headers=headers, json=payload,
                timeout=float(config.GEMINI_TIMEOUT),
            )

        try:
            response = send()
        except requests.exceptions.Timeout as exc:
            raise _TryNextModel(
                f"Модель «{model}» не ответила за {config.GEMINI_TIMEOUT} с."
            ) from exc
        except requests.exceptions.RequestException as exc:
            cause = describe_network_error(exc)
            raise BrainUnavailable(
                f"Нет связи с {self.api_base}: {cause}. "
                "Проверьте интернет, адрес шлюза и прокси.",
                reason=f"соединение с {_host_label(self.api_base)} не устанавливается: {cause}",
                detail=str(exc),
            ) from exc

        if response.status_code == 429:
            time.sleep(1.5)
            try:
                response = send()
            except requests.exceptions.RequestException as exc:
                cause = describe_network_error(exc)
                raise BrainUnavailable(
                    f"Нет связи с {self.api_base}: {cause}.",
                    reason=f"соединение с {_host_label(self.api_base)} не устанавливается: {cause}",
                    detail=str(exc),
                ) from exc
            if response.status_code == 429:
                # Лимит считается отдельно для каждой модели, поэтому занятая
                # модель — повод взять запасную, а не сдаваться. Иначе на
                # бесплатном тарифе (2 запроса в минуту) ассистент замолкал бы
                # уже на второй реплике разговора.
                raise _TryNextModel(f"Лимит модели «{model}» исчерпан.")

        if response.status_code in (401, 403):
            detail = _error_text(response)
            # 401 — это всегда «ключ не принят». 403 бывает и про регион,
            # и про запрет модели, поэтому там сначала смотрим текст.
            if response.status_code == 401:
                cause = "ключ не принят"
            else:
                cause = ru_reason(detail) or "ключ не принят"
                if cause == "сервис считает запрос некорректным":
                    cause = "ключ не принят"
            raise BrainUnavailable(
                f"Шлюз не принял ключ ({detail}). Проверьте LLM_API_KEY.",
                reason=cause,
                detail=detail,
                status=response.status_code,
            )
        if response.status_code == 404:
            raise _TryNextModel(f"Модель «{model}» не найдена на этом шлюзе.")
        if response.status_code == 400:
            detail = _error_text(response)
            # 400 «модель не найдена» — повод взять запасную, а не сдаваться.
            if "model" in detail.lower() and model.lower() in detail.lower():
                raise _TryNextModel(f"Модель «{model}» не найдена: {detail}")
            raise BrainUnavailable(
                f"Шлюз отклонил запрос: {detail}",
                reason=error_reason(response.status_code, detail),
                detail=detail,
                status=response.status_code,
            )
        if response.status_code >= 500:
            raise _TryNextModel(
                f"Шлюз временно недоступен ({response.status_code})."
            )
        if response.status_code >= 400:
            detail = _error_text(response)
            lowered = detail.lower()
            if response.status_code == 402 or "balance" in lowered or "средств" in lowered:
                raise BrainUnavailable(
                    f"На счету шлюза нет средств: {detail}",
                    reason="на счету сервиса нет денег",
                    detail=detail,
                    status=response.status_code,
                )
            raise BrainUnavailable(
                f"Шлюз отклонил запрос ({response.status_code}): {detail}",
                reason=error_reason(response.status_code, detail),
                detail=detail,
                status=response.status_code,
            )

        try:
            return response.json()
        except ValueError as exc:
            raise BrainUnavailable(
                "Шлюз вернул некорректный ответ.",
                reason="сервис вернул ответ не в том формате",
            ) from exc

    def ask(self, prompt: str, *, remember: bool = True,
            image_b64: str | None = None, image_mime: str = "image/png",
            model: str | None = None, temperature: float | None = None) -> str:
        """Отправляет запрос в LLM и возвращает ответ.

        Raises:
            BrainUnavailable: нет ключа, сети, квоты или модель недоступна.
        """
        self._require_key()
        if not prompt and not image_b64:
            raise BrainUnavailable("Пустой запрос: нечего отправлять в LLM.",
                                   reason="пустой запрос")

        target = model or self.model
        candidates = [target]
        fallbacks = self.fallbacks
        if fallbacks is None:
            fallbacks = config.GEMINI_FALLBACK_MODELS or []
        if isinstance(fallbacks, str):
            # В настройках легко случайно указать строку вместо списка —
            # иначе цикл пошёл бы по буквам и пробовал модели «g», «e», «m»...
            fallbacks = [fallbacks]
        for fallback in fallbacks:
            if fallback and fallback not in candidates:
                candidates.append(fallback)

        last_error = ""
        data = None
        used_model = target
        for candidate in candidates:
            if self.provider == "openai":
                messages = self._messages_openai(prompt, image_b64, image_mime)

                def attempt(model=candidate):
                    """Запрос к OpenAI-совместимому шлюзу с выбранной моделью."""
                    return self._post_openai(model, messages, temperature)
            else:
                payload = self._payload(prompt, image_b64=image_b64,
                                        image_mime=image_mime, temperature=temperature)

                def attempt(model=candidate):
                    """Запрос к Gemini с выбранной моделью."""
                    return self._post(model, payload)
            try:
                data = attempt()
                used_model = candidate
                break
            except _TryNextModel as exc:
                last_error = str(exc)
                log(f"{exc} Пробую запасную модель.", "debug")

        if data is None:
            raise BrainUnavailable(
                last_error or "Ни одна модель не ответила. Попробуйте позже.",
                reason=_models_exhausted_reason(last_error),
            )

        if self.provider == "openai":
            answer = plain_text(_extract_openai_text(data))
        else:
            answer = plain_text(_extract_text(data))
        if not answer:
            reason = "" if self.provider == "openai" else _block_reason(data)
            if reason:
                answer = f"Сэр, Gemini отклонила запрос: {reason}."
            else:
                answer = "Сэр, модель вернула пустой ответ."
            log(f"Пустой ответ LLM ({used_model}).", "warn")
            return answer

        if remember:
            self.history.append((prompt, answer))
        return answer

    # ------------------------------------------------------------------
    #  Потоковый ответ
    # ------------------------------------------------------------------
    def ask_stream(self, prompt: str, *, model: str | None = None,
                   temperature: float | None = None):
        """Отдаёт ответ кусками по мере генерации.

        Голосовому ассистенту важен не общий срок ответа, а когда звучит
        первое слово. Обычный :meth:`ask` возвращает текст целиком: три
        предложения — это 2-4 секунды полной тишины, и ассистент кажется
        тупым. Здесь шлюз присылает ``data: {...}`` построчно, и первое
        предложение можно озвучить через 0.5-1 с, пока модель дописывает.

        Родной протокол Gemini потока не поддерживает — там отдаём ответ
        целиком одним куском, чтобы не дублировать разбор их формата.

        Raises:
            BrainUnavailable: нет ключа, сети, квоты или модель недоступна.
        """
        self._require_key()
        if not prompt:
            raise BrainUnavailable("Пустой запрос: нечего отправлять в LLM.",
                                   reason="пустой запрос")
        if self.provider != "openai":
            yield self.ask(prompt, model=model, temperature=temperature)
            return

        candidates = [model or self.model]
        fallbacks = self.fallbacks
        if fallbacks is None:
            fallbacks = config.GEMINI_FALLBACK_MODELS or []
        if isinstance(fallbacks, str):
            fallbacks = [fallbacks]
        for fallback in fallbacks:
            if fallback and fallback not in candidates:
                candidates.append(fallback)

        key = self._require_key()
        url = f"{self.api_base}/chat/completions"
        headers = {"Authorization": f"Bearer {key}"}
        messages = self._messages_openai(prompt, None, "image/png")
        last_error = ""

        for candidate in candidates:
            payload = {
                "model": candidate,
                "messages": messages,
                "max_tokens": int(config.GEMINI_MAX_TOKENS),
                "temperature": (config.GEMINI_TEMPERATURE if temperature is None
                                else float(temperature)),
                "stream": True,
            }
            try:
                response = self._send("POST", url, headers=headers, json=payload,
                                      timeout=float(config.GEMINI_TIMEOUT),
                                      stream=True)
            except requests.exceptions.RequestException as exc:
                cause = describe_network_error(exc)
                raise BrainUnavailable(
                    f"Нет связи с {self.api_base}: {cause}.",
                    reason=(f"соединение с {_host_label(self.api_base)} "
                            f"не устанавливается: {cause}"),
                    detail=str(exc),
                ) from exc

            if response.status_code != 200:
                detail = _error_text(response)
                status = response.status_code
                response.close()
                # 404 и «модель не найдена» — повод взять запасную, пока
                # ничего не озвучено: для слушателя это просто пауза.
                if status == 404 or (status == 400 and "model" in detail.lower()):
                    last_error = f"Модель «{candidate}» не найдена: {detail}"
                    continue
                if status in (401, 403):
                    reason = "ключ не принят"
                elif (status == 402 or "balance" in detail.lower()
                      or "средств" in detail.lower()):
                    reason = "на счету сервиса нет денег"
                else:
                    reason = error_reason(status, detail)
                raise BrainUnavailable(
                    f"Шлюз отклонил запрос ({status}): {detail}",
                    reason=reason, detail=detail, status=status,
                )

            got = False
            try:
                for line in response.iter_lines():
                    if not line:
                        continue
                    if line.startswith(b"data:"):
                        body = line[5:].strip()
                    else:
                        continue
                    if body == b"[DONE]":
                        break
                    try:
                        chunk = json.loads(body)
                    except ValueError:
                        continue
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    piece = (choices[0].get("delta") or {}).get("content") or ""
                    if piece:
                        got = True
                        yield piece
            except requests.exceptions.RequestException as exc:
                cause = describe_network_error(exc)
                raise BrainUnavailable(
                    f"Поток прервался: {cause}.",
                    reason=f"соединение прервалось: {cause}",
                    detail=str(exc),
                ) from exc
            finally:
                response.close()

            if not got:
                raise BrainUnavailable(
                    f"Шлюз вернул пустой поток ({candidate}).",
                    reason="модель вернула пустой ответ",
                )
            return

        raise BrainUnavailable(
            last_error or "Ни одна модель не ответила.",
            reason=_models_exhausted_reason(last_error),
        )

    # ------------------------------------------------------------------
    #  Видение
    # ------------------------------------------------------------------
    @property
    def vision_enabled(self) -> bool:
        if self.provider == "openai":
            return bool(self.model)
        return bool(config.GEMINI_VISION_MODEL)

    def vision_available(self) -> bool:
        return self.vision_enabled and self.key_present()

    def ask_with_image(self, prompt: str, image_path: Path) -> str:
        if not self.vision_enabled:
            raise BrainUnavailable(
                "Модель для анализа изображений не задана. "
                "Укажите GEMINI_VISION_MODEL, например «gemini-3.5-flash».",
                reason="модель для работы с картинками не настроена",
            )
        image_b64, mime = _prepare_image(Path(image_path))
        # У шлюза отдельной «зрительной» модели обычно нет: берём основную.
        vision_model = (self.model if self.provider == "openai"
                        else config.GEMINI_VISION_MODEL)
        return self.ask(prompt, image_b64=image_b64, image_mime=mime,
                        model=vision_model, remember=False)


# =====================================================================
#  Вспомогательные функции
# =====================================================================
def _error_text(response) -> str:
    """Достаёт человекочитаемое сообщение из ответа об ошибке.

    Формат у шлюзов разный: OpenAI — ``{"error": {"message": ...}}``,
    aiai.by — ``{"error": "insufficient balance..."}`` (строка), кто-то
    отвечает просто текстом. Строку раньше не разбирали, и на 402 «нет
    средств» ассистент падал с AttributeError вместо внятной фразы.
    """
    try:
        data = response.json()
    except ValueError:
        data = None
    message = ""
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict):
            message = str(error.get("message") or error.get("code") or "")
        elif isinstance(error, str):
            message = error
        if not message:
            message = str(data.get("message") or data.get("detail") or "")
    elif isinstance(data, str):
        message = data
    message = message.strip() or (response.text or "").strip()[:200]
    return message[:300] or f"ошибка {response.status_code}"


REGION_BLOCK_HINT = (
    "Gemini недоступен из этой сети: Google блокирует регион "
    "(«User location is not supported»). Ключ при этом рабочий — включите "
    "VPN или прокси и повторите."
)


def _is_region_block(text: str) -> bool:
    """Google отказывает по географии, а не из-за ключа.

    Такой ответ приходит с кодом 400 и легко маскируется под «неверный ключ».
    """
    lowered = (text or "").lower()
    return "location is not supported" in lowered or "failed_precondition" in lowered


def _extract_text(data: dict) -> str:
    candidates = data.get("candidates") or []
    if not candidates:
        return ""
    parts = ((candidates[0].get("content") or {}).get("parts") or [])
    chunks = []
    for part in parts:
        if part.get("thought"):
            continue
        text = part.get("text")
        if text:
            chunks.append(str(text))
    return "".join(chunks).strip()


def _provider() -> str:
    """Какой протокол использовать: "gemini" (по умолчанию) или "openai"."""
    value = str(getattr(config, "LLM_PROVIDER", "gemini") or "gemini").strip().lower()
    return value if value in ("gemini", "openai") else "gemini"


def _default_model(provider: str) -> str:
    """Модель по умолчанию: LLM_MODEL для шлюза, GEMINI_MODEL для Google."""
    if provider == "openai":
        return (str(getattr(config, "LLM_MODEL", "") or "").strip()
                or str(getattr(config, "GEMINI_MODEL", "") or ""))
    return str(getattr(config, "GEMINI_MODEL", "") or "")


def _resolve_base(provider: str) -> str:
    """Адрес API без хвостового слэша и без лишнего /chat/completions."""
    if provider == "openai":
        base = str(getattr(config, "LLM_API_BASE", "") or "").strip()
    else:
        base = str(getattr(config, "GEMINI_API_BASE", "") or "").strip()
    base = base.rstrip("/")
    for tail in ("/chat/completions", "/completions"):
        if base.endswith(tail):
            base = base[: -len(tail)]
    return base


def _extract_openai_text(data: dict) -> str:
    """Текст ответа chat/completions. content бывает строкой или списком частей."""
    choices = data.get("choices") or []
    if not choices:
        return ""
    content = ((choices[0].get("message") or {}).get("content"))
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        chunks = []
        for part in content:
            if isinstance(part, dict):
                text = part.get("text") or part.get("content")
                if text:
                    chunks.append(str(text))
        return "".join(chunks).strip()
    return ""


def _block_reason(data: dict) -> str:
    feedback = data.get("promptFeedback") or {}
    reason = str(feedback.get("blockReason") or "")
    if reason:
        return reason
    candidates = data.get("candidates") or []
    if candidates:
        finish = str(candidates[0].get("finishReason") or "")
        if finish in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST"):
            return finish
    return ""


def _prepare_image(image_path: Path) -> tuple[str, str]:
    """Готовит картинку к отправке: всегда уменьшает и сжимает.

    Скриншот 1920×1080 в PNG весит ~5 МБ, а в токенах это под 350 000 — на
    таком запросе улетает весь баланс ключа, и шлюз отвечает 402. Поэтому
    картинку всегда прогоняем через PIL: ужимаем длинную сторону до 1280 px и
    сохраняем в JPEG. Текст на скриншоте при этом остаётся читаемым, а запрос
    стоит ~1 500 токенов вместо 350 000.

    Если PIL нет или файл не читается — отправляем как есть (лучше дорого,
    чем никак).
    """
    image_path = Path(image_path)
    data = image_path.read_bytes()
    mime = mimetypes.guess_type(str(image_path))[0] or "image/png"

    try:
        from PIL import Image

        with Image.open(image_path) as image:
            width, height = image.size
            longest = max(width, height)
            if longest > _MAX_IMAGE_SIDE:
                image.thumbnail((_MAX_IMAGE_SIDE, _MAX_IMAGE_SIDE),
                                Image.LANCZOS)
            # PNG без прозрачности смысла не имеет: JPEG в разы легче.
            if image.mode not in ("RGB", "L"):
                image = image.convert("RGB")
            buffer = io.BytesIO()
            image.save(buffer, "JPEG", quality=85, optimize=True)
        prepared = buffer.getvalue()
        # Если PNG и так был крошечным, перекодирование могло сделать хуже.
        if len(prepared) < len(data) or len(data) > _MAX_INLINE_IMAGE_BYTES:
            log(f"Картинка сжата для отправки: {len(data) // 1024} КБ -> "
                f"{len(prepared) // 1024} КБ, {image.size[0]}×{image.size[1]}.",
                "debug")
            return base64.b64encode(prepared).decode("ascii"), "image/jpeg"
    except Exception as exc:  # noqa: BLE001
        log(f"Не удалось сжать картинку: {exc}", "debug")

    return base64.b64encode(data).decode("ascii"), mime
