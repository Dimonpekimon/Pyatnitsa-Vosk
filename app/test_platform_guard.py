# -*- coding: utf-8 -*-
"""Guard-тест: WinAPI живёт только в ``app/platform_layer/windows/``.

Сканирование идёт по AST, а не по строкам. В проекте много текста, похожего на
запрещённое: «pip install pywin32», ключи возможностей вида
``"winrt.windows.media.ocr"``, сообщения об ошибках. Строковый поиск валил бы
тест на них; AST видит только настоящие импорты и обращения к атрибутам.

Правило: список ``ALLOWED_LEGACY`` обязан **только сокращаться**. Новый файл с
WinAPI вне ``windows/`` валит тест сразу, а запись, которая больше не нужна, —
тоже (иначе allowlist тихо гниёт). С этапа 1 список пуст: весь WinAPI уже в
``platform_layer/windows/``.
"""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

#: Корень сканирования — сам пакет app/.
APP_DIR = Path(__file__).resolve().parent

#: Единственный каталог, где WinAPI разрешён.
WINDOWS_DIR = "platform_layer/windows"

#: Модули, которых не должно быть в общей логике.
FORBIDDEN_MODULES = frozenset({
    "win32gui",
    "win32con",
    "win32api",
    "win32com",
    "win32process",
    "win32clipboard",
    "pythoncom",
    "winreg",
    "winrt",
    "pycaw",
    "comtypes",
    "winsound",
})

#: Обращения к атрибутам, которых не должно быть в общей логике.
#: ``ctypes`` сам по себе разрешён: структуры и типы кроссплатформенны,
#: Windows-only только ``windll``.
FORBIDDEN_ATTRS = ("ctypes.windll", "os.startfile")

#: Служебные каталоги: сборка, зависимости, кэши.
SKIP_DIRS = frozenset({"node_modules", "build", "dist", "__pycache__", ".git", "vendor", "outputs"})

#: Нарушения, доставшиеся от Windows-версии. Пусто с этапа 1 — весь WinAPI
#: перенесён в ``platform_layer/windows/``. Появившаяся здесь запись означает
#: регресс: новый код с WinAPI в общей логике.
ALLOWED_LEGACY: dict[str, str] = {}


def _dotted(node: ast.AST) -> str:
    """Собирает цепочку атрибутов обратно в строку: ``ctypes.windll.user32``."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return ""


def scan_source(text: str) -> list[tuple[int, str]]:
    """Нарушения в исходнике: [(номер строки, что именно)]."""
    found: dict[int, str] = {}
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in FORBIDDEN_MODULES:
                    found.setdefault(node.lineno, f"import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            root = module.split(".")[0]
            if root in FORBIDDEN_MODULES:
                found.setdefault(node.lineno, f"from {module} import ...")
            elif root == "ctypes":
                for alias in node.names:
                    if alias.name == "windll":
                        found.setdefault(node.lineno, "from ctypes import windll")
            elif module == "os":
                for alias in node.names:
                    if alias.name == "startfile":
                        found.setdefault(node.lineno, "from os import startfile")
        elif isinstance(node, ast.Attribute):
            chain = _dotted(node)
            for prefix in FORBIDDEN_ATTRS:
                if chain == prefix or chain.startswith(prefix + "."):
                    found.setdefault(node.lineno, chain)
    return sorted(found.items())


def iter_sources() -> list[Path]:
    """Все .py приложения, кроме windows-адаптеров и служебных каталогов."""
    sources = []
    for path in sorted(APP_DIR.rglob("*.py")):
        relative = path.relative_to(APP_DIR).as_posix()
        if any(part in SKIP_DIRS for part in Path(relative).parts):
            continue
        if relative.startswith(WINDOWS_DIR + "/"):
            continue
        sources.append(path)
    return sources


def collect_violations() -> dict[str, list[tuple[int, str]]]:
    """Нарушения по всему приложению: {путь: [(строка, что)]}."""
    violations: dict[str, list[tuple[int, str]]] = {}
    for path in iter_sources():
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:  # файл занят или удалён между обходом и чтением
            continue
        found = scan_source(text)
        if found:
            violations[path.relative_to(APP_DIR).as_posix()] = found
    return violations


class GuardTests(unittest.TestCase):
    """WinAPI не выходит за пределы windows-адаптеров."""

    def test_scan_really_covers_the_app(self):
        """Защита от «ноль файлов — ноль нарушений»."""
        self.assertGreater(len(iter_sources()), 20)

    def test_no_new_violations(self):
        violations = collect_violations()
        unexpected = {name: items for name, items in violations.items() if name not in ALLOWED_LEGACY}
        if unexpected:
            report = "\n".join(
                f"  {name}: " + ", ".join(f"строка {line} ({what})" for line, what in items)
                for name, items in sorted(unexpected.items())
            )
            self.fail(
                "WinAPI вне app/platform_layer/windows/:\n" + report +
                "\nПеренесите вызов в windows-адаптер и добавьте метод в контракт base.py.",
            )

    def test_allowlist_is_honest(self):
        """Запись из allowlist обязана быть нужной: устаревшие — убрать."""
        violations = collect_violations()
        stale = []
        for name in ALLOWED_LEGACY:
            path = APP_DIR / name
            if not path.exists():
                stale.append(f"{name} — файла больше нет")
            elif name not in violations:
                stale.append(f"{name} — нарушений больше нет")
        if stale:
            self.fail(
                "ALLOWED_LEGACY устарел, уберите записи:\n  " + "\n  ".join(stale),
            )


class ScannerTests(unittest.TestCase):
    """Сам сканер: ловит настоящее и не трогает похожее."""

    def test_detects_imports_and_calls(self):
        sample = (
            "import win32gui\n"
            "import ctypes\n"
            "ctypes.windll.user32.MessageBeep(0)\n"
            "import os\n"
            "os.startfile('report.pdf')\n"
            "from winrt.windows.media.ocr import OcrEngine\n"
            "from ctypes import windll\n"
        )
        lines = [line for line, _ in scan_source(sample)]
        self.assertEqual([1, 3, 5, 6, 7], lines)

    def test_ignores_strings_comments_and_safe_calls(self):
        """Строки, комментарии и обычный ctypes — не нарушение."""
        sample = (
            'MESSAGE = "pip install pywin32 и win32gui"\n'
            '# в комментарии winreg и winsound безобидны\n'
            'FEATURES = {"pycaw": has("pycaw"), "ocr": has("winrt.windows.media.ocr")}\n'
            "import ctypes\n"
            "size = ctypes.sizeof(ctypes.c_ulong)\n"
            "value = ctypes.c_ulonglong()\n"
        )
        self.assertEqual([], scan_source(sample))

    def test_relative_imports_are_not_confused_with_winapi(self):
        sample = "from . import actions\nfrom .actions import system\nimport platform_layer\n"
        self.assertEqual([], scan_source(sample))


if __name__ == "__main__":
    unittest.main()
