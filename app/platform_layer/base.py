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


class SpeechCancelled(Exception):
    """Фразу отменили: воспроизведение остановлено намеренно.

    Исключение общее для платформ: ``tts.py`` ловит именно его, чтобы
    отмена не выглядела как сбой вывода звука.
    """


# =====================================================================
#  ГРУППЫ
# =====================================================================
@runtime_checkable
class Paths(Protocol):
    """Каталоги приложения: настройки, данные, кэш и папки пользователя."""

    def config_dir(self) -> Path:
        """Каталог настроек: рядом с программой или ~/.config/pyatnitsa."""

    def data_dir(self) -> Path:
        """Каталог данных: модели, кэш озвучки, заметки, лог."""

    def cache_dir(self) -> Path:
        """Кэш, который не жалко потерять: сгенерированная озвучка."""

    def documents_dir(self) -> Path:
        """«Документы» пользователя: сюда пишется список команд."""

    def screenshots_dir(self) -> Path:
        """Папка для снимков экрана."""

    def ensure_dirs(self) -> None:
        """Создаёт каталоги приложения. Повторный вызов безопасен."""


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

    def desktop_dir(self) -> Path:
        """Рабочий стол пользователя: туда кладётся ярлык.

        На Windows это ``Desktop`` (в том числе переехавший в OneDrive), на
        Linux — ``$XDG_DESKTOP_DIR``, а если он не задан — ``~/Desktop``.
        """

    def create_shortcut(self, link: Path, target: Path, arguments: str = "",
                        working_dir: Path | None = None,
                        description: str = "") -> bool:
        """Создаёт ярлык на рабочем столе: ``.lnk`` на Windows, ``.desktop``
        на Linux. False — не получилось.

        Путь к ярлыку передаёт вызывающий: он же решает, что это рабочий стол
        (см. ``paths.desktop_dir``), — платформа только пишет файл.
        """


@runtime_checkable
class Media(Protocol):
    """Экран, звук, яркость и мультимедийные клавиши."""

    def can_grab(self) -> bool:
        """Есть ли чем снять экран прямо сейчас.

        Нужно общей логике: без этого она проверяла бы только Pillow, а на
        Linux снимок делают системные утилиты, и Pillow там ни при чём.
        """

    def grab(self, path: Path) -> bool:
        """Снимает экран в файл. False — снять не удалось.

        Имя, папку и таймаут выбирает общая логика (``Actions.screenshot``):
        платформе остаётся только сам захват.
        """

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

    def show_message(self, title: str, message: str, error: bool = False) -> None:
        """Модальное окно с сообщением: лаунчеру нужно показать ошибку.

        Отдельно от ``notify``: уведомление исчезает само и его можно не
        заметить, а окно ждёт нажатия — для «не запустилось» это важно.
        """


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


@runtime_checkable
class System(Protocol):
    """Железо, процессы и мелочи вроде заголовка консоли."""

    def processor(self) -> str:
        """Имя процессора. Пустая строка — прочитать не удалось."""

    def memory_usage(self) -> tuple[int, float, float]:
        """(загрузка_%, занято_ГБ, всего_ГБ). Нули — прочитать не удалось."""

    def cpu_load(self, sample: float = 0.15) -> int:
        """Загрузка процессора в процентах. -1 — прочитать не удалось."""

    def uptime_seconds(self) -> int:
        """Секунды с момента загрузки. 0 — прочитать не удалось."""

    def running_processes(self) -> list[tuple[str, int, int]]:
        """Процессы: [(имя, экземпляров, память_КБ)]."""

    def empty_trash(self) -> str:
        """Очищает корзину. Ответ — готовая фраза для голоса."""

    def set_console_title(self, title: str) -> None:
        """Меняет заголовок окна консоли. Молча, если не получилось."""


@runtime_checkable
class WindowManager(Protocol):
    """Окна: список, активация, закрытие, сворачивание, рабочий стол."""

    def handles(self) -> list[tuple[str, str]]:
        """Пары (дескриптор, заголовок) видимых окон в Z-порядке.

        Дескриптор — строка: на Windows это hwnd, на Linux — id окна wmctrl.
        Общая логика его не разбирает, только передаёт назад в ``activate``.
        """

    def foreground_title(self) -> str:
        """Заголовок активного окна. Пустая строка — узнать не удалось."""

    def activate(self, handle: str) -> bool:
        """Выводит окно вперёд. False — не получилось."""

    def close_active(self) -> bool:
        """Закрывает активное окно."""

    def minimize_active(self) -> bool:
        """Сворачивает активное окно."""

    def maximize_active(self) -> bool:
        """Разворачивает активное окно на весь экран."""

    def show_desktop(self) -> str:
        """Сворачивает все окна. Ответ — готовая фраза для голоса."""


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
    system: System
    window_manager: WindowManager
