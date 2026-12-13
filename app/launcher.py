# -*- coding: utf-8 -*-
"""Пятница.exe — один файл, который запускает всё.

Зачем он нужен: раньше «Пятница.exe» была просто копией ``pythonw.exe``, и
запускалась она только с аргументами (``Пятница.exe main.py --background``) —
то есть двойной клик по ней ничего не делал. Этот лаунчер собирается
PyInstaller-ом и работает сам по себе:

  * находит папку проекта (рядом с собой или в стандартных местах);
  * находит интерпретатор Python (виртуальное окружение проекта, затем
    обычные установки, затем PATH);
  * запускает ``main.py --background`` без окна консоли и сразу выходит —
    ассистент остаётся жить в фоне, как при запуске с ярлыка.

Если что-то не найдено, показывается окно с понятным текстом, а не молчание:
запуск из Проводника не оставляет консоли, куда можно было бы написать ошибку.

Пересборка::

    python build_exe.py
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

APP_NAME = "Пятница"
MAIN_SCRIPT = "main.py"
API_HOST = "127.0.0.1"
API_HEALTH = f"http://{API_HOST}:8765/api/health"

# Флаги Windows: отдельная группа процессов и никакого окна консоли.
DETACHED_PROCESS = 0x00000008
CREATE_NO_WINDOW = 0x08000000

# Сколько ждём готовности ядра после старта. Раньше здесь было три секунды на
# проверку «процесс ещё жив», и этого не хватало: загрузка Vosk занимает 2-4 с,
# калибровка микрофона — ещё около секунды, а падение на этом этапе выглядело
# как успешный запуск. Из Проводника это видно как «щелчок по ярлыку и тишина».
READY_TIMEOUT_SEC = 30.0

# Сколько процесс должен прожить после первого ответа ядра. HTTP-сервер
# поднимается раньше, чем загружена модель Vosk, поэтому «ядро ответило» ещё не
# значит «ассистент готов»: падение на загрузке модели случается уже после
# первого успешного /api/health. Пять секунд — с запасом на этот участок.
STABLE_SEC = 5.0

# Сколько попыток запуска делаем, прежде чем показать ошибку. Быстрый
# перезапуск сразу после выключения иногда срывается на загрузке Vosk, а
# вторая попытка через паузу проходит — проверено на этой машине.
LAUNCH_ATTEMPTS = 2
RETRY_PAUSE_SEC = 3.0

# Порт ядра. Нужен, чтобы отличить «никого нет» от «порт занят зависшим
# экземпляром, который не отвечает на /api/health».
API_PORT = 8765

# Проверка «ядро живо?» — всегда напрямую: петлевой адрес, никакого прокси.
_DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

# Где ещё может лежать проект, если exe скопировали в другое место.
FALLBACK_DIRS = (
    Path.home() / "Documents" / "Pyatnitsa-Vosk",
    Path.home() / "Pyatnitsa-Vosk",
    Path("C:/Pyatnitsa-Vosk"),
)


# ------------------------------------------------------------------- журнал
#
# Из Проводника у процесса нет консоли: любая ошибка исчезает вместе с ним.
# Поэтому лаунчер пишет короткий журнал рядом с логами ассистента.

def log(message: str, root: Path | None = None) -> None:
    """Пишет строку в data/launcher.log. Молча, если файл недоступен."""
    base = root or project_root()
    if base is None:
        return
    try:
        folder = base / "data"
        folder.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with (folder / "launcher.log").open("a", encoding="utf-8") as handle:
            handle.write(f"{stamp}  {message}\n")
    except OSError:
        pass


def api_alive(timeout: float = 0.6) -> bool:
    """Уже работает другой экземпляр? Тогда второй только покажет окно.

    Запрос идёт мимо прокси. Адрес петлевой, а прокси из настроек Windows или
    из ``HTTP_PROXY`` (его часто оставляют после выключенного VPN) отвечал бы
    ошибкой — и лаунчер считал бы, что ядра нет, поднимая вторую Пятницу,
    которая дерётся с первой за микрофон. Так же поступает ``main.py`` в
    ``_local_http_json``.
    """
    try:
        with _DIRECT_OPENER.open(API_HEALTH, timeout=timeout) as response:
            return response.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def port_open(timeout: float = 0.4) -> bool:
    """Занят ли порт ядра.

    Отличает две разные беды: «никого нет» и «порт держит зависший
    экземпляр, который не отвечает на /api/health». Во втором случае новый
    запуск займёт соседний порт (ядро перебирает 8765, 8766, ...), и человек
    получит две Пятницы, которые обе слушают микрофон.
    """
    try:
        with socket.create_connection((API_HOST, API_PORT), timeout=timeout):
            return True
    except OSError:
        return False


def wait_ready(process, root: Path, seconds: float = READY_TIMEOUT_SEC):
    """Ждёт, пока ядро ответит на /api/health и останется живым.

    Возвращает True — ядро готово и держится, False — процесс умер, не дождавшись,
    None — процесс жив, но за отведённое время не ответил.
    """
    deadline = time.monotonic() + seconds
    answered = False
    stable_until = 0.0
    while time.monotonic() < deadline:
        code = process.poll()
        if code is not None:
            log(f"процесс завершился с кодом {code}", root)
            return False
        if not answered and api_alive():
            answered = True
            stable_until = time.monotonic() + STABLE_SEC
            log("ядро ответило, проверяю устойчивость", root)
        if answered and time.monotonic() >= stable_until:
            return True
        time.sleep(0.25)
    if answered:
        # Ответило, но до конца окна стабильности не дожили — считаем, что
        # запуск сорвался, иначе ошибка осталась бы незамеченной.
        return False
    return None


# --------------------------------------------------------------- поиск путей

def _exe_dir() -> Path:
    """Папка, где лежит сам exe (для onefile — не временная распаковка)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def project_root() -> Path | None:
    """Папка с main.py: рядом с exe, на уровень выше или в стандартных местах."""
    here = _exe_dir()
    for candidate in (here, here.parent, *FALLBACK_DIRS):
        try:
            if (candidate / MAIN_SCRIPT).exists():
                return candidate
        except OSError:
            continue
    return None


def _version_key(folder: Path) -> tuple[int, ...]:
    """«Python314» -> (3, 14). Нужно, чтобы 3.14 шёл раньше 3.9."""
    digits = "".join(ch if ch.isdigit() else " " for ch in folder.name).split()
    return tuple(int(part) for part in digits) if digits else (0,)


def python_candidates(root: Path):
    """Интерпретаторы в порядке предпочтения. Первым — без окна консоли."""
    # 1. Окружение самого проекта: там стоят vosk, piper и остальное.
    for venv in (".venv", "venv", "env"):
        for exe in ("pythonw.exe", "python.exe"):
            candidate = root / venv / "Scripts" / exe
            if candidate.exists():
                yield candidate

    # 2. Обычные установки Python, от новых версий к старым.
    bases: list[Path] = []
    local = os.environ.get("LOCALAPPDATA")
    if local:
        bases.append(Path(local) / "Programs" / "Python")
    for env in ("ProgramFiles", "ProgramFiles(x86)"):
        value = os.environ.get(env)
        if value:
            bases.append(Path(value) / "Python")
    installs: list[Path] = []
    for base in bases:
        try:
            if base.is_dir():
                installs.extend(p for p in base.glob("Python3*") if p.is_dir())
        except OSError:
            continue
    for folder in sorted(installs, key=_version_key, reverse=True):
        for exe in ("pythonw.exe", "python.exe"):
            candidate = folder / exe
            if candidate.exists():
                yield candidate

    # 3. Что найдётся в PATH.
    for name in ("pythonw", "python"):
        found = shutil.which(name)
        if found:
            yield Path(found)


# ------------------------------------------------------------------ сообщения

def _message(text: str, title: str = APP_NAME, error: bool = True) -> None:
    """Окно с сообщением: из Проводника консоли нет, иначе ошибка не видна.

    Окно показывает платформенный слой: на Windows это ``MessageBoxW``, на
    Linux — zenity/kdialog/yad, а если их нет — вывод в консоль.
    """
    from platform_layer import get_platform

    get_platform().notify.show_message(title, text, error)


# --------------------------------------------------------------------- запуск

def launch(root: Path, python: Path) -> bool:
    """Запускает main.py в фоне. True — ассистент работает (или уже работал).

    Попыток несколько: сорвавшийся старт (например, сразу после выключения
    прошлого экземпляра) со второй попытки проходит.
    """
    for attempt in range(1, LAUNCH_ATTEMPTS + 1):
        if _launch_once(root, python):
            return True
        if attempt < LAUNCH_ATTEMPTS:
            log(f"попытка {attempt} сорвалась, повтор через {RETRY_PAUSE_SEC:.0f} с", root)
            time.sleep(RETRY_PAUSE_SEC)
    return False


def _launch_once(root: Path, python: Path) -> bool:
    """Одна попытка: запустить процесс и дождаться, что он устоялся."""
    already = api_alive()
    command = [str(python), str(root / MAIN_SCRIPT), "--background"]
    flags = DETACHED_PROCESS | CREATE_NO_WINDOW
    log(f"запуск: {' '.join(command)} (уже работает: {already})", root)
    try:
        process = subprocess.Popen(
            command,
            cwd=str(root),
            creationflags=flags,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
    except OSError as exc:
        log(f"Popen не удался: {exc!r}", root)
        return False

    # Если экземпляр уже работал, этот процесс только покажет окно и сразу
    # выйдет — это нормальный исход, ждать его бессмысленно.
    if already:
        log(f"окно показано существующего экземпляра (pid={process.pid})", root)
        return True

    # Ждём не «процесс ещё жив», а «ядро ответило и не падает следом»: иначе
    # падение на загрузке Vosk засчитывалось как успех, и двойной клик по
    # ярлыку выглядел как молчание — ровно то, на что жалуются из Проводника.
    ready = wait_ready(process, root)
    if ready:
        log(f"ассистент запущен и готов, pid={process.pid}", root)
        return True
    if ready is None:
        # Процесс жив, но за отведённое время не ответил: возможно, машина
        # загружена. Второй запуск только помешал бы, поэтому не повторяем.
        log(f"ядро не ответило за {READY_TIMEOUT_SEC:.0f} с, pid={process.pid}", root)
        return True
    return False


def log_tail(root: Path | None, lines: int = 6) -> str:
    """Последние строки журнала ассистента.

    Нужны в окне с ошибкой: из Проверочника человек не может открыть лог, а
    причина падения (например, «не загрузилась модель Vosk») уже записана.
    """
    if root is None:
        return ""
    try:
        text = (root / "data" / "pyatnitsa.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    tail = text.strip().splitlines()[-lines:]
    return "\n".join(line.strip() for line in tail)


def _is_windows() -> bool:
    """Лаунчер собирается только под Windows (см. build_exe.py)."""
    from platform_layer import get_platform

    return get_platform().name == "windows"


def main() -> int:
    if not _is_windows():
        # Лаунчер — обёртка Windows-сборки: он ищет python.exe в реестре и в
        # стандартных местах, запускает ядро без окна консоли и ждёт ответа API.
        # На Linux ни того, ни другого не нужно: ярлык .desktop запускает
        # main.py напрямую, а консоли у него нет по построению.
        log("запуск лаунчера на не-Windows — подсказываю про main.py", None)
        print("Лаунчер — часть Windows-сборки.\n"
              "На Linux запускайте main.py или ярлык «Пятница» на рабочем столе.")
        return 1

    root = project_root()
    if root is None:
        log("не найдена папка проекта (рядом нет main.py)", None)
        _message(
            "Не нашёл папку проекта: рядом с Пятница.exe нет main.py.\n\n"
            "Положите Пятница.exe в папку Pyatnitsa-Vosk (рядом с main.py) "
            "и запустите снова."
        )
        return 1

    log("--- запуск лаунчера ---", root)

    # Порт занят, а ядро не отвечает — значит, висит прошлый экземпляр.
    # Предупреждаем сразу: иначе новый запуск уйдёт на соседний порт, и
    # получатся две Пятницы, которые обе слушают микрофон.
    zombie = port_open() and not api_alive()
    if zombie:
        log("порт занят, но ядро не отвечает — похоже, завис прошлый экземпляр", root)

    tried: list[str] = []
    for python in python_candidates(root):
        tried.append(str(python))
        if launch(root, python):
            return 0

    log(f"все интерпретаторы не подошли: {tried}", root)
    reason = log_tail(root)
    _message(
        "Не удалось запустить ассистента.\n\n"
        f"Папка проекта: {root}\n"
        f"Пробовал: {len(tried)} интерпретатор(ов)\n"
        + ("Порт 8765 занят, но ядро не отвечает: закройте зависший процесс "
           "«Пятница.exe» или «pythonw.exe» в диспетчере задач.\n\n" if zombie else "\n")
        + (f"Последние строки журнала:\n{reason}\n\n" if reason else "")
        + "Подробности — в data\\launcher.log и data\\pyatnitsa.log.\n"
          "Если Python не установлен — запустите install.bat в папке проекта."
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
