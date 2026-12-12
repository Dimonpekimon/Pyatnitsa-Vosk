# -*- coding: utf-8 -*-
"""Контракты платформенного слоя.

Группа — это ``typing.Protocol``: реализация обязана повторить сигнатуры, но
не обязана наследоваться от протокола. Так адаптер остаётся обычным классом,
а проверка соответствия — статической (mypy/pyright) и runtime
(``isinstance``, протоколы помечены ``runtime_checkable``).

Методы описаны строго по уже существующим операциям ``actions/*.py``,
``tts.py`` и ``vision.py`` — без «задела на будущее». Добавить сюда метод
значит признать, что он уже работает в Windows-версии; иначе это
проектирование вслепую.

Строки-ответы пока такие же, как у ``Actions`` (готовые фразы для голоса):
этап 0 ничего не меняет в поведении, адаптеры просто делегируют вызовы.
Нейтральные контракты без готовых фраз — задача этапа 1 (см. PORTING.md).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

#: Задержка перед выключением и перезагрузкой, секунды.
#: Совпадает с ``actions.system.POWER_DELAY_SEC``. Своя константа здесь нужна,
#: чтобы контракт не тянул за собой ``actions``: его импорт читает настройки и
#: создаёт папки, а платформенный слой обязан импортироваться «бесплатно».
#: Этап 5 сведёт оба значения в одно место.
POWER_DELAY_SEC = 15

#: Задержка перед уходом в сон, секунды (как в ``Actions.sleep_mode``).
SLEEP_DELAY_SEC = 1.5


# =====================================================================
#  ГРУППЫ
# =====================================================================
@runtime_checkable
class Paths(Protocol):
    """Каталоги приложения: настройки, данные, кэш."""

    def config_dir(self) -> Path:
        """Каталог настроек: %APPDATA%\\Pyatnitsa или ~/.config/pyatnitsa."""

    def data_dir(self) -> Path:
        """Каталог данных: модели, кэш озвучки, заметки, лог."""

    def cache_dir(self) -> Path:
        """Кэш, который не жалко потерять: сгенерированная озвучка."""

    def ensure_dirs(self) -> None:
        """Создаёт все три каталога. Повторный вызов безопасен."""


@runtime_checkable
class Apps(Protocol):
    """Запуск программ, открытие ссылок и папок."""

    def launch(self, target: str, args: list[str] | None = None) -> bool:
        """Запускает команду без окна консоли. False — не нашлась."""

    def open_path(self, path: Path, label: str = "") -> str:
        """Открывает файл или ярлык тем приложением, что назначено в системе."""

    def open_uri(self, uri: str) -> bool:
        """Открывает URI системным обработчиком (``ms-settings:``, ``tg://``)."""

    def open_url(self, url: str) -> str:
        """Открывает ссылку в браузере по умолчанию."""

    def open_app(self, name: str) -> str:
        """Ищет и запускает программу по имени (в том числе русскому)."""

    def open_terminal(self) -> str:
        """Открывает системный терминал."""

    def open_settings(self, raw: str = "") -> str:
        """Открывает системные настройки, сразу нужный раздел, если он назван."""

    def open_common_folder(self, raw: str) -> str:
        """Открывает стандартную папку пользователя: «загрузки», «документы»."""

    def find_shortcut(self, name: str) -> Path | None:
        """Путь к ярлыку программы в меню «Пуск». None — не нашёлся."""


@runtime_checkable
class Media(Protocol):
    """Экран, звук, яркость и мультимедийные клавиши."""

    def screenshot(self, prefix: str = "Screenshot") -> Path | None:
        """Снимок всех экранов в файл. None — снять не удалось."""

    def media_key(self, vk_code: int) -> None:
        """Нажимает мультимедийную клавишу (play/pause, next, prev)."""

    def volume(self, direction: str = "up", step: float = 0.1,
               level: int | None = None) -> str:
        """Меняет громкость: up/down/mute/unmute либо точный уровень."""

    def brightness(self, direction: str = "up", step: int = 10,
                   level: int | None = None) -> str:
        """Меняет яркость экрана: up/down либо точный уровень."""


@runtime_checkable
class Power(Protocol):
    """Питание, сессия и заряд батареи."""

    def lock_screen(self) -> str:
        """Блокирует рабочую станцию."""

    def shutdown(self, delay: int = POWER_DELAY_SEC) -> str:
        """Выключает компьютер с задержкой — время передумать."""

    def reboot(self, delay: int = POWER_DELAY_SEC, reason: str = "") -> str:
        """Перезагружает компьютер с задержкой."""

    def cancel_shutdown(self) -> str:
        """Отменяет запланированные выключение или перезагрузку."""

    def sleep_mode(self, delay: float = SLEEP_DELAY_SEC) -> str:
        """Переводит компьютер в спящий режим."""

    def monitor_off(self) -> str:
        """Гасит экран, не блокируя компьютер."""

    def battery(self) -> str:
        """Заряд батареи и источник питания."""


@runtime_checkable
class Notify(Protocol):
    """Всплывающие уведомления системы."""

    def notify(self, title: str, message: str) -> bool:
        """Показывает уведомление. False — не получилось."""


@runtime_checkable
class Clipboard(Protocol):
    """Буфер обмена."""

    def get(self) -> str:
        """Содержимое буфера готовой фразой для голоса (как clipboard_get)."""

    def set(self, text: str) -> str:
        """Кладёт текст в буфер. Ответ — фраза для голоса."""

    def raw(self) -> str:
        """Содержимое буфера как есть, без обрезки. Пустая строка — пусто."""


@runtime_checkable
class Ocr(Protocol):
    """Распознавание текста на изображении."""

    def recognize(self, image_path: Path) -> str:
        """Текст с картинки. Пустая строка — распознать не удалось."""


@runtime_checkable
class TtsPlayback(Protocol):
    """Воспроизведение готового аудиофайла."""

    def play(self, path: Path, on_level=None, cancel=None) -> None:
        """Проигрывает файл. on_level(0..1) — «пульс» для интерфейса,
        cancel — событие отмены (threading.Event)."""

    def stop(self) -> None:
        """Немедленно глушит любой активный вывод звука."""


# =====================================================================
#  СОБРАННАЯ ПЛАТФОРМА
# =====================================================================
@dataclass(frozen=True)
class Platform:
    """Набор реализаций для одной ОС.

    Ровно один экземпляр на процесс: его выдаёт ``get_platform()``.
    Поля необязательные по смыслу не бывают — заглушка обязана реализовать
    все группы, пусть и отказом.
    """

    name: str
    paths: Paths
    apps: Apps
    media: Media
    power: Power
    notify: Notify
    clipboard: Clipboard
    ocr: Ocr
    tts: TtsPlayback
