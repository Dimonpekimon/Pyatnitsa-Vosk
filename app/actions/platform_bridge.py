# -*- coding: utf-8 -*-
"""Мост между ``Actions`` и платформенным слоем.

Зачем обёртки вместо прямых вызовов:

* заглушка Linux бросает ``NotImplementedError`` с понятным русским текстом —
  ассистент должен это произнести, а не упасть посреди разговора;
* сбой платформенной операции не должен уносить всю команду.

На Windows исключение не возникает никогда, поэтому обёртки ничего не меняют
в поведении: тот же вызов, та же строка ответа, тот же побочный эффект.
"""

from __future__ import annotations

from collections.abc import Callable

from platform_layer import get_platform
from utils import log

__all__ = ["get_platform", "platform_call", "platform_flag"]


def platform_call(operation: Callable[..., str], *args: object, **kwargs: object) -> str:
    """Вызывает операцию платформы и возвращает её ответ.

    ``NotImplementedError`` (заглушка неготовой группы) превращается в текст
    заглушки: это уже готовое объяснение для голоса, его не надо сочинять
    заново.
    """
    try:
        return operation(*args, **kwargs)
    except NotImplementedError as exc:
        log(f"Платформенная операция недоступна: {exc}", "warn")
        return str(exc)


def platform_flag(operation: Callable[..., object], *args: object, **kwargs: object) -> bool:
    """То же, но для операций с ответом «получилось / нет»."""
    try:
        return bool(operation(*args, **kwargs))
    except NotImplementedError as exc:
        log(f"Платформенная операция недоступна: {exc}", "warn")
        return False
