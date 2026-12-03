# -*- coding: utf-8 -*-
"""Запуск окна Пятницы: мост + оболочка (Electron, а если её нет — браузер).

Порядок важен и выбран осознанно:

1. поднимаем мост (он мгновенный) — окну уже есть куда подключиться;
2. открываем окно — человек видит «ЗАГРУЗКА», а не пустой рабочий стол;
3. только потом грузим модели в фоне — VAD, KWS и голос занимают секунды,
   и держать окно закрытым всё это время незачем.

Окно Electron — основной путь: оно прозрачное, поверх всех и умеет
«сквозные» клики. Если Electron не установлен, открываем ту же страницу в
окне браузера: интерфейс и функции те же, кроме прозрачности и трея.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import threading
import urllib.request
import webbrowser
from dataclasses import replace
from pathlib import Path

# Запуск файлом (двойной щелчок, отладчик) кладёт в sys.path папку ui, а не
# test_version — тогда не находится ни _bootstrap, ни пакет voice. Одна строка
# чинит оба способа запуска: и `python -m ui.launcher`, и прямой файл.
if __package__ in (None, ""):  # pragma: no cover - зависит от способа запуска
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import _bootstrap  # noqa: F401,E402  — sys.path до ядра и пакета voice

from ui.events import EventBus  # noqa: E402
from ui.server import UiServer  # noqa: E402
from ui.session import AssistantSession  # noqa: E402
from utils import log  # noqa: E402
from voice.settings import load  # noqa: E402

#: Папка оболочки Electron (main.js и preload.js).
DESKTOP_DIR = Path(__file__).resolve().parent / "desktop"
#: Где искать electron.exe: рядом с рабочей версией (там он уже скачан).
ELECTRON_CANDIDATES = (
    Path(__file__).resolve().parents[2] / "app" / "desktop" / "node_modules"
    / "electron" / "dist" / "electron.exe",
    Path(__file__).resolve().parents[2] / "app" / "desktop" / "node_modules"
    / ".bin" / "electron.cmd",
)
#: Где искать браузер для резервного окна.
BROWSER_CANDIDATES = (
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
    / "Microsoft" / "Edge" / "Application" / "msedge.exe",
    Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    / "Microsoft" / "Edge" / "Application" / "msedge.exe",
    Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    / "Google" / "Chrome" / "Application" / "chrome.exe",
    Path(os.environ.get("LOCALAPPDATA", ""))
    / "Google" / "Chrome" / "Application" / "chrome.exe",
)
#: Размер окна браузера чуть больше карточки: остаются поля вокруг неё.
BROWSER_SIZE = "460x520"
#: Сколько ждём, чтобы понять, что окно не закрылось сразу после старта.
EARLY_EXIT_SEC = 2.5
#: Сколько ждать остановки сессии при выходе.
SHUTDOWN_TIMEOUT = 3.0


def _line_buffered_stdout() -> None:
    """Печатает сразу, а не блоками по 8 КБ.

    Консоль здесь — единственное окно лога: если она отстаёт на полминуты,
    человек не видит ни «окно открыто», ни ошибки и решает, что ничего не
    произошло. В терминале буферизация построчная и так, а в pipe — нет.
    """
    stream = sys.stdout
    if stream is None or not hasattr(stream, "reconfigure"):
        return
    try:
        stream.reconfigure(line_buffering=True)
    except (OSError, ValueError):  # pragma: no cover - зависит от консоли
        pass


def _ensure_streams() -> bool:
    """Чинит отсутствующие stdout/stderr. Возвращает ``True``, если консоли нет.

    Ярлык запускает ``pythonw.exe`` — у него нет ни stdout, ни stderr, и первый
    же ``print`` упал бы с ``AttributeError``. Подставляем пустой поток: печать
    никуда не идёт, но код остаётся прежним.
    """
    windowless = sys.stdout is None or sys.stderr is None
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
    return windowless


def _enable_file_log() -> None:
    """Без консоли единственный след — файл: включаем дублирование лога.

    Иначе при запуске с ярлыка от сбоя не остаётся ничего: окна нет, консоли
    нет, спросить некого.
    """
    try:
        import config

        config.LOG_TO_FILE = True
        log(f"Запуск без консоли, лог: {config.LOG_FILE}", "info")
    except Exception as exc:  # noqa: BLE001 - лог не должен мешать запуску
        print(f"Файловый лог недоступен: {exc}")


def _fatal(message: str) -> None:
    """Сообщает о фатальной ошибке так, чтобы её увидели без консоли."""
    log(message, "error")
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, "Пятница", 0x10)
    except Exception:  # noqa: BLE001 - не Windows или MessageBox недоступен
        print(message)


def build_parser() -> argparse.ArgumentParser:
    """Ключи командной строки."""
    parser = argparse.ArgumentParser(
        prog="pyatnitsa-ui",
        description="Пятница — окно ассистента (тестовая версия конвейера)",
    )
    parser.add_argument("--no-voice", action="store_true",
                        help="без микрофона: только текст из окна")
    parser.add_argument("--no-tts", action="store_true",
                        help="не озвучивать ответы")
    parser.add_argument("--no-window", action="store_true",
                        help="только мост, без окна (отладка, тесты)")
    parser.add_argument("--port", type=int, default=None,
                        help="порт моста (по умолчанию из settings.json)")
    parser.add_argument("--config", metavar="JSON", help="свой файл настроек")
    return parser


def find_electron() -> Path | None:
    """Путь к electron.exe: переменная окружения важнее поиска по папкам."""
    override = os.environ.get("PYATNITSA_ELECTRON")
    if override:
        candidate = Path(override)
        if candidate.exists():
            return candidate
        log(f"PYATNITSA_ELECTRON указывает на несуществующий файл: {override}", "warn")
    for candidate in ELECTRON_CANDIDATES:
        if candidate.exists():
            return candidate
    return None


def find_browser() -> Path | None:
    """Путь к браузеру с поддержкой режима приложения (--app)."""
    for candidate in BROWSER_CANDIDATES:
        if candidate.exists():
            return candidate
    return None


def open_electron(url: str) -> subprocess.Popen | None:
    """Открывает прозрачное окно-оверлей."""
    electron = find_electron()
    if electron is None:
        log("Electron не найден — открою окно браузера.", "warn")
        return None
    environment = {**os.environ, "PYATNITSA_UI_URL": url}
    # Приложение, запущенное из Electron-хоста, оставляет в окружении
    # ELECTRON_RUN_AS_NODE=1: с ним electron.exe работает как Node и падает на
    # require("electron"). Наследнику этот флаг не нужен ни при каких условиях.
    environment.pop("ELECTRON_RUN_AS_NODE", None)
    try:
        return subprocess.Popen([str(electron), str(DESKTOP_DIR)],
                                env=environment, cwd=str(DESKTOP_DIR))
    except OSError as exc:
        log(f"Electron не запустился: {exc}", "error")
        return None


def open_browser(url: str) -> subprocess.Popen | None:
    """Резерв: та же страница в окне браузера без адресной строки."""
    browser = find_browser()
    if browser is None:
        log("Браузер не найден — открою страницу по умолчанию.", "warn")
        webbrowser.open(url)
        return None
    try:
        return subprocess.Popen([str(browser), f"--app={url}",
                                 f"--window-size={BROWSER_SIZE}"])
    except OSError as exc:
        log(f"Браузер не запустился: {exc}", "error")
        webbrowser.open(url)
        return None


def start_session(session: AssistantSession) -> None:
    """Грузит модели в фоне: окно уже открыто и показывает «Загрузка»."""
    try:
        session.start()
    except Exception as exc:  # noqa: BLE001 - причин много: модели, звук, ядро
        log(f"Сессия не поднялась: {exc}", "error")
        session.notify(f"Не удалось запустить ассистента: {exc}")


def _survives(process: subprocess.Popen) -> bool:
    """Живёт ли процесс окна спустя :data:`EARLY_EXIT_SEC`.

    Нужно, потому что Electron и браузер умеют выходить сразу: первый — когда
    уже открыт другой экземпляр (код 0), второй — когда окно отдано уже
    запущенному браузеру. Без этой проверки лаунчер решал бы, что «окно
    закрыли», и гасил мост — снаружи это выглядело бы как «окно не появилось».
    """
    try:
        process.wait(timeout=EARLY_EXIT_SEC)
    except subprocess.TimeoutExpired:
        return True
    return False


def start_window(url: str) -> subprocess.Popen | None:
    """Открывает окно: Electron, затем браузер как резерв.

    Возвращает процесс, за которым надо следить. ``None`` — окно уже было
    открыто (или его ведёт другой процесс): мост должен работать, пока
    человек не нажмёт Ctrl+C.
    """
    process = open_electron(url)
    if process is not None:
        if _survives(process):
            return process
        if process.returncode == 0:
            # Код 0 — штатный выход: второй экземпляр не нужен, окно уже есть.
            log("Окно Пятницы уже открыто — новый экземпляр не запускаю.", "info")
            print("Окно Пятницы уже открыто.")
            return None
        log(f"Electron закрылся сразу (код {process.returncode}) — "
            "открываю окно браузера.", "warn")

    process = open_browser(url)
    if process is not None and _survives(process):
        return process
    return None


def wait_for_window(process: subprocess.Popen | None, stop: threading.Event) -> None:
    """Ждёт закрытия окна — но не дольше, чем просят остановиться.

    Окно — наблюдатель, а не владелец: его закрытие не останавливает
    ассистента. Обратное тоже верно: «Остановить Пятницу» из трея должно
    срабатывать и при открытом окне, поэтому ждём два события сразу.
    """
    if process is None:
        return
    while not stop.is_set():
        try:
            process.wait(timeout=0.3)
            return  # окно закрыли
        except subprocess.TimeoutExpired:
            continue


def wait_for_stop(stop: threading.Event) -> None:
    """Держит ассистента живым, пока не нажат Ctrl+C или окно не попросит стоп."""
    try:
        while not stop.wait(0.5):
            pass
    except KeyboardInterrupt:
        print("\nОстановка.")


def bridge_alive(url: str) -> bool:
    """Отвечает ли уже запущенный мост: ассистент работает, окно закрыто."""
    try:
        with urllib.request.urlopen(url + "api/health", timeout=1.0) as response:
            return response.status == 200
    except Exception:  # noqa: BLE001 - нет моста, порт занят чужим, таймаут
        return False


def attach_to_running(url: str, *, open_window: bool) -> int:
    """Второй запуск = «покажи окно» для уже работающего ассистента.

    Иначе повторный щелчок по ярлыку поднимал бы вторую сессию на соседнем
    порту: два микрофона, два голоса, два ответа на одну фразу.
    """
    print(f"Пятница уже работает: {url}")
    if not open_window:
        print("Окно не запрошено — выходить нечего.")
        return 0
    process = start_window(url)
    if process is None:
        print("Окно уже открыто.")
        return 0
    print("Окно открыто к работающему ассистенту. Закройте его, когда закончите.")
    try:
        process.wait()
    except KeyboardInterrupt:
        process.terminate()
    return 0


def main(argv: list[str] | None = None) -> int:
    """Точка входа: собирает мост, открывает окно, держит сессию живой."""
    windowless = _ensure_streams()
    _line_buffered_stdout()
    if windowless:
        _enable_file_log()
    args = build_parser().parse_args(argv)
    try:
        settings = load(Path(args.config) if args.config else None)
    except ValueError as exc:
        _fatal(f"Настройки не прочитаны: {exc}")
        return 2

    if args.no_tts:
        settings = replace(settings, tts=replace(settings.tts, enabled=False))

    host = settings.ui.host
    port = args.port if args.port is not None else settings.ui.port
    want_window = settings.ui.open_window and not args.no_window

    # Ассистент мог остаться работать после закрытия окна — тогда это не
    # второй экземпляр, а просьба показать окно.
    if bridge_alive(f"http://{host}:{port}/"):
        return attach_to_running(f"http://{host}:{port}/", open_window=want_window)

    bus = EventBus(settings.ui.event_history)
    session = AssistantSession(settings, bus, voice=not args.no_voice)
    #: Остановку может попросить окно (трей → «Выход»): без консоли Ctrl+C
    #: недоступен, и иначе ассистента пришлось бы гасить диспетчером задач.
    stop = threading.Event()
    server = UiServer(session, bus, host=host, port=port, on_quit=stop.set)
    if not server.start():
        _fatal("Не удалось занять порт моста — окно открывать некуда.")
        return 1

    process = start_window(server.url) if want_window else None
    threading.Thread(target=start_session, args=(session,), name="ui-start",
                     daemon=True).start()

    try:
        if process is not None:
            print(f"Окно: {server.url}")
            wait_for_window(process, stop)
            if not stop.is_set():
                print("Окно закрыто — Пятница продолжает работать. "
                      "Ctrl+C — остановить.")
        else:
            print(f"Окно не открыто. Мост: {server.url}")
        wait_for_stop(stop)
    finally:
        # Остановку могли попросить из трея: окно тогда надо закрыть за него.
        if process is not None and process.poll() is None:
            process.terminate()
        server.stop()
        session.stop()
        log("Ассистент остановлен.", "info")
    return 0


if __name__ == "__main__":
    try:
        exit_code = main()
    except KeyboardInterrupt:
        exit_code = 0
    except Exception:  # noqa: BLE001 - последний рубеж: без консоли иначе молчание
        import traceback

        traceback.print_exc()
        _fatal("Пятница не запустилась:\n\n" + traceback.format_exc(limit=4))
        exit_code = 1
    sys.exit(exit_code)
