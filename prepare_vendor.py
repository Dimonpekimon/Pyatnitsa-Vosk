# -*- coding: utf-8 -*-
"""Наполнение папки installer\\ перед компиляцией установщика.

Зачем: установщик должен быть автономным — Python, pip-колёса, модель Vosk,
голоса Piper и рантайм Electron лежат ВНУТРИ .exe. Всё это добро весит
~400 МБ и в git не кладётся, поэтому собирается этим скриптом один раз
на машине разработчика (нужен интернет — здесь, не у пользователя).

Запуск::

    python prepare_vendor.py                 # собрать всё
    python prepare_vendor.py --check         # только отчёт: чего не хватает
    python prepare_vendor.py --repo D:\\Pyatnitsa-Vosk

Что делает по шагам:
    1. app\\        — копия проекта без data\\, .git, кэшей и node_modules;
    2. vendor\\python-embed.zip  — embeddable Python нужной версии;
    3. vendor\\get-pip.py        — установщик pip;
    4. vendor\\wheels\\          — все зависимости колёсами под cp314/win_amd64;
    5. vendor\\models\\          — архив модели Vosk;
    6. vendor\\voices\\          — голоса Piper;
    7. vendor\\electron\\        — готовый рантайм окна (без Node.js у клиента).
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP = ROOT / "app"
VENDOR = ROOT / "vendor"
WHEELS = VENDOR / "wheels"

#: Версия Python, под которую собираются колёса. Должна совпадать с тем,
#: что лежит в vendor\\python-embed.zip, иначе pip не увидит колёса.
PY_VERSION = "3.14"
PY_FULL = "3.14.0"

PYTHON_EMBED_URL = (f"https://www.python.org/ftp/python/{PY_FULL}/"
                    f"python-{PY_FULL}-embed-amd64.zip")
GET_PIP_URL = "https://bootstrap.pypa.io/get-pip.py"
VOSK_URL = ("https://alphacephei.com/vosk/models/"
            "vosk-model-small-ru-0.22.zip")
VOSK_ZIP = "vosk-model-small-ru-0.22.zip"

#: Голос, который кладём в установщик.
#:
#: Не «дефолт из шаблона настроек», а тот голос, которым Пятница реально
#: говорит у владельца проекта: в pyatnitsa_settings.json стоит
#: PIPER_VOICE=mari, и в логе каждый запуск пишет «Голос Piper готов:
#: ru_RU-mari-medium.onnx». Шаблон же обещает sova200 — если собрать
#: установщик по шаблону, свежая копия заговорит чужим голосом.
#: Переопределяется ключом --voice.
VOICE = "mari"

#: Что не копируем из проекта в app\\.
SKIP_DIRS = {"data", ".git", "__pycache__", ".venv", "venv", "env", "build",
             "node_modules", ".idea", ".vscode", "outputs", "web", ".workbuddy-ai"}
SKIP_FILES = {"pyatnitsa_settings.json", "jarvis_settings.json",
              # из desktop\ для запуска нужен только package.json
              "package-lock.json", "tsconfig.json", "tsconfig.main.json",
              "tsconfig.renderer.json", "vite.config.mts",
              "electron-builder.yml"}
SKIP_SUFFIX = {".pyc", ".log", ".bak"}


def say(message: str = "") -> None:
    print(message, flush=True)


def head(title: str) -> None:
    say()
    say("=" * 68)
    say(f"  {title}")
    say("=" * 68)


def size_mb(path: Path) -> float:
    if path.is_file():
        return path.stat().st_size / (1024 * 1024)
    total = sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    return total / (1024 * 1024)


def download(url: str, target: Path) -> bool:
    """Скачивает файл, если его ещё нет. True — файл на месте."""
    if target.exists() and target.stat().st_size > 1024:
        say(f"  уже есть: {target.name} ({size_mb(target):.1f} МБ)")
        return True
    target.parent.mkdir(parents=True, exist_ok=True)
    say(f"  скачиваю {url}")
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Pyatnitsa-build"})
        with urllib.request.urlopen(request, timeout=120) as response, \
                target.open("wb") as handle:
            shutil.copyfileobj(response, handle)
    except Exception as exc:  # noqa: BLE001
        say(f"  [!] не удалось скачать: {exc}")
        target.unlink(missing_ok=True)
        return False
    say(f"  готово: {target.name} ({size_mb(target):.1f} МБ)")
    return True


def run(command: list[str], cwd: Path | None = None) -> int:
    say("  $ " + " ".join(str(part) for part in command))
    return subprocess.call(command, cwd=str(cwd) if cwd else None)


# --------------------------------------------------------------------- app
def copy_app(repo: Path) -> bool:
    """Копирует проект в app\\, сохраняя уже лежащий там LICENSE."""
    head("1/7  Файлы проекта → app\\")
    if not (repo / "main.py").exists():
        say(f"  [!] в {repo} нет main.py — это не папка проекта")
        return False

    license_backup = None
    if (APP / "LICENSE").exists():
        license_backup = (APP / "LICENSE").read_bytes()

    if APP.exists():
        shutil.rmtree(APP)
    APP.mkdir(parents=True)

    def ignore(directory: str, names: list[str]) -> set[str]:
        skipped = set()
        for name in names:
            path = Path(directory) / name
            if path.is_dir() and name in SKIP_DIRS:
                skipped.add(name)
            elif name in SKIP_FILES or path.suffix in SKIP_SUFFIX:
                skipped.add(name)
        return skipped

    shutil.copytree(repo, APP, ignore=ignore, dirs_exist_ok=True)

    # desktop\\: нужен только готовый код окна + package.json.
    # src\\ и scripts\\ выкидываем осознанно: overlay.py считает сборку
    # устаревшей, если исходники новее dist\\, и пытается звать npm.
    for extra in ("desktop/src", "desktop/scripts", "desktop/node_modules"):
        target = APP / extra
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)

    if license_backup is not None:
        (APP / "LICENSE").write_bytes(license_backup)
    elif not (APP / "LICENSE").exists():
        say("  [!] в проекте нет LICENSE — положите текст в app\\LICENSE")

    say(f"  скопировано: {size_mb(APP):.1f} МБ")
    return True


def check_launcher(repo: Path) -> None:
    """Лаунчер обязан знать про runtime\\python — иначе он его не найдёт."""
    source = repo / "launcher.py"
    exe = APP / "Пятница.exe"
    if not exe.exists():
        say("  [!] нет app\\Пятница.exe — соберите: python build_exe.py")
        return
    if source.exists() and source.stat().st_mtime > exe.stat().st_mtime:
        say("  [!] Пятница.exe старше launcher.py — пересоберите: python build_exe.py")
    else:
        say("  Пятница.exe новее launcher.py — ок")
    if source.exists():
        text = source.read_text(encoding="utf-8", errors="ignore")
        if '"runtime" / "python"' not in text:
            say("  [!] launcher.py не ищет runtime\\python — лаунчер не найдёт "
                "встроенный Python. Нужен патч из BUILD.md.")


# ------------------------------------------------------------------ vendor
def fetch_python() -> bool:
    head("2/7  Встроенный Python → vendor\\python-embed.zip")
    ok = download(PYTHON_EMBED_URL, VENDOR / "python-embed.zip")
    if ok:
        with zipfile.ZipFile(VENDOR / "python-embed.zip") as archive:
            pth = [n for n in archive.namelist() if n.endswith("._pth")]
        say(f"  внутри: {', '.join(pth) or 'нет ._pth (!)'}")
    return ok


def fetch_getpip() -> bool:
    head("3/7  get-pip.py")
    return download(GET_PIP_URL, VENDOR / "get-pip.py")


def _missing_requirements(output: str) -> list[str]:
    """Вытаскивает имена пакетов, для которых pip не нашёл колеса."""
    names = []
    for match in re.finditer(r"Could not find a version that satisfies the requirement "
                             r"([A-Za-z0-9_.\-]+)", output):
        names.append(match.group(1))
    return sorted(set(names))


def fetch_wheels(repo: Path) -> bool:
    """Скачивает ВСЕ колёса под целевую версию Python, включая pip/setuptools.

    Тонкость: часть пакетов (pyautogui, wikipedia) публикуется только
    исходниками. Такие собираем в колесо локальным Python — получается
    py3-none-any, который годится и для 3.14. Иначе на машине пользователя
    pip попытался бы собрать их из исходников, а это лишний риск.
    """
    head("4/7  Колёса pip → vendor\\wheels\\")
    WHEELS.mkdir(parents=True, exist_ok=True)
    requirements = APP / "requirements.txt"
    if not requirements.exists():
        say(f"  [!] нет {requirements}")
        return False

    base = [sys.executable, "-m", "pip", "download", "-r", str(requirements),
            "-d", str(WHEELS), "--only-binary=:all:",
            "--python-version", PY_VERSION, "--platform", "win_amd64",
            "--implementation", "cp"]

    for attempt in range(1, 4):
        say(f"  попытка {attempt}: колёса под cp{PY_VERSION.replace('.', '')}/win_amd64")
        result = subprocess.run([*base, "--find-links", str(WHEELS)],
                                capture_output=True, text=True)
        if result.returncode == 0:
            break
        missing = _missing_requirements(result.stdout + result.stderr)
        if not missing:
            say("  [!] pip download упал, причину разобрать не удалось:")
            say((result.stderr or result.stdout)[-1500:])
            return False
        say(f"  нет готовых колёс: {', '.join(missing)} — собираю локально")
        for name in missing:
            run([sys.executable, "-m", "pip", "wheel", name, "-w", str(WHEELS),
                 "--no-deps"])
    else:
        say("  [!] не удалось собрать полный набор колёс")
        return False

    # pip ставит себя из get-pip.py — ему тоже нужно колесо в наборе.
    have = {p.name.split("-")[0].lower() for p in WHEELS.glob("*.whl")}
    for name in ("pip", "setuptools", "wheel"):
        if name not in have:
            run([sys.executable, "-m", "pip", "download", name, "-d", str(WHEELS),
                 "--only-binary=:all:"])

    wheels = sorted(WHEELS.glob("*.whl"))
    say(f"  колёс: {len(wheels)}, всего {size_mb(WHEELS):.1f} МБ")
    if not any(w.name.startswith("pip-") for w in wheels):
        say("  [!] в наборе нет pip-*.whl — установка pip на машине пользователя не пройдёт")
        return False
    return True


def fetch_model() -> bool:
    head("5/7  Модель Vosk → vendor\\models\\")
    return download(VOSK_URL, VENDOR / "models" / VOSK_ZIP)


def fetch_voices(repo: Path) -> bool:
    """Голоса качает сам проект (voices.py), мы только забираем результат."""
    head("6/7  Голоса Piper → vendor\\voices\\")
    target = VENDOR / "voices"
    target.mkdir(parents=True, exist_ok=True)

    if any(target.glob("*.onnx")):
        say(f"  уже есть: {len(list(target.glob('*.onnx')))} голос(ов), "
            f"{size_mb(target):.1f} МБ")
        return True

    say(f"  качаю голос «{VOICE}» средствами проекта (нужен интернет)")
    code = run([sys.executable, "-c",
                f"import voices; voices.ensure('{VOICE}')"], cwd=repo)
    if code != 0:
        say("  [!] не удалось скачать голос")
        return False

    source = repo / "data" / "voices"
    copied = 0
    for pattern in ("*.onnx", "*.onnx.json"):
        for file in source.glob(pattern):
            shutil.copy2(file, target / file.name)
            copied += 1
    say(f"  скопировано файлов: {copied}, {size_mb(target):.1f} МБ")
    return copied > 0


def copy_electron(repo: Path) -> bool:
    """Рантайм Electron: desktop\\dist — это только JS, ему нужен electron.exe."""
    head("7/7  Рантайм окна → vendor\\electron\\")
    source = repo / "desktop" / "node_modules" / "electron"
    target = VENDOR / "electron"

    if not (source / "dist" / "electron.exe").exists():
        say(f"  [!] нет {source / 'dist' / 'electron.exe'}")
        say("      выполните в desktop\\:  npm install")
        return False

    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    shutil.copy2(source / "package.json", target / "package.json")
    shutil.copytree(source / "dist", target / "dist")
    say(f"  скопировано: {size_mb(target):.1f} МБ")
    return True


# ------------------------------------------------------------------- check
CHECKS = [
    ("app\\main.py", "файлы проекта"),
    ("app\\LICENSE", "текст лицензии"),
    ("app\\Пятница.exe", "лаунчер"),
    ("app\\desktop\\dist\\main\\main.js", "собранное окно (JS)"),
    ("vendor\\python-embed.zip", "встроенный Python"),
    ("vendor\\get-pip.py", "установщик pip"),
    ("vendor\\models\\" + VOSK_ZIP, "модель Vosk"),
    ("vendor\\electron\\dist\\electron.exe", "рантайм Electron"),
]


def check() -> int:
    head("Проверка комплекта installer\\")
    problems = 0
    for relative, title in CHECKS:
        path = ROOT / relative
        if path.exists():
            say(f"  [ok]   {title:26} {size_mb(path):7.1f} МБ  {relative}")
        else:
            say(f"  [НЕТ]  {title:26} {'':7}     {relative}")
            problems += 1

    wheels = sorted(WHEELS.glob("*.whl"))
    if wheels:
        say(f"  [ok]   {'колёса pip':26} {size_mb(WHEELS):7.1f} МБ  "
            f"({len(wheels)} файлов)")
    else:
        say(f"  [НЕТ]  {'колёса pip':26} {'':7}     vendor\\wheels\\*.whl")
        problems += 1

    voices = sorted((VENDOR / "voices").glob("*.onnx"))
    if voices:
        say(f"  [ok]   {'голоса Piper':26} {size_mb(VENDOR / 'voices'):7.1f} МБ  "
            f"({len(voices)} шт.)")
    else:
        say(f"  [НЕТ]  {'голоса Piper':26} {'':7}     vendor\\voices\\*.onnx")
        problems += 1

    say()
    if problems:
        say(f"  Не хватает {problems} компонент(ов) — компиляция не пройдёт.")
        say("  Запустите:  python prepare_vendor.py")
    else:
        say("  Комплект полный. Компилируйте: ISCC Pyatnitsa.iss")
        say(f"  Ожидаемый размер установщика: "
            f"~{size_mb(VENDOR) + size_mb(APP):.0f} МБ (сжатие lzma2 даст меньше).")
    return problems


def main() -> int:
    global VOICE
    parser = argparse.ArgumentParser(description="Подготовка installer\\")
    parser.add_argument("--check", action="store_true", help="только отчёт")
    parser.add_argument("--repo", type=Path, default=None, help="папка проекта")
    parser.add_argument("--skip-app", action="store_true", help="не трогать app\\")
    parser.add_argument("--voice", default=VOICE,
                        help=f"голос Piper в установщик (по умолчанию {VOICE}; "
                             "sova200, irina, kat580, mari)")
    args = parser.parse_args()

    VOICE = args.voice.strip().lower()
    if not (ROOT / "vendor" / "voices").exists() and not VOICE:
        say("[!] Пустое имя голоса")
        return 1

    if args.check:
        return 1 if check() else 0

    repo = args.repo or ROOT.parent / "pyatnitsa-src"
    if not (repo / "main.py").exists():
        say(f"[!] Не нашёл проект в {repo}")
        say("    Укажите путь: python prepare_vendor.py --repo D:\\Pyatnitsa-Vosk")
        return 1

    say(f"Проект: {repo}")
    say(f"Python сборки: {sys.version.split()[0]}")
    if not sys.version.startswith(PY_VERSION):
        say(f"[!] Колёса собираются под Python {PY_VERSION}, а запущено "
            f"{sys.version.split()[0]}. Это допустимо (сборка идёт с --python-version), "
            f"но проверьте результат через --check.")

    ok = True
    if not args.skip_app:
        ok = copy_app(repo) and ok
        check_launcher(repo)
    ok = fetch_python() and ok
    ok = fetch_getpip() and ok
    ok = fetch_wheels(repo) and ok
    ok = fetch_model() and ok
    ok = fetch_voices(repo) and ok
    ok = copy_electron(repo) and ok

    say()
    check()
    say()
    if ok:
        say("Готово. Дальше: ISCC Pyatnitsa.iss  (или Compile в Inno Setup)")
    else:
        say("Часть шагов не удалась — смотрите [!] выше.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
