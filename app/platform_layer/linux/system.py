# -*- coding: utf-8 -*-
"""System для Linux: /proc, ps, gio, заголовок терминала.

Всё читается из стандартных мест Linux — никаких зависимостей и вызовов
дистрибутив-специфичных утилит, кроме ``ps`` и ``gio``.
"""

from __future__ import annotations

import shutil
import sys
import time
from pathlib import Path

from .._failures import note_failure as _fail
from ._run import first_available, run

#: Сколько секунд между двумя замерами /proc/stat для загрузки процессора.
CPU_SAMPLE_SEC = 0.15

#: Пользовательские корзины по XDG: файлы, которые можно удалить.
TRASH_DIRS = ("Trash/files", "Trash/expunged")


class LinuxSystem:
    """Контракт ``System``: /proc и стандартные утилиты."""

    def processor(self) -> str:
        """Имя процессора из ``/proc/cpuinfo``: «AMD Ryzen 7 5800X…»."""
        try:
            for line in Path("/proc/cpuinfo").read_text(errors="replace").splitlines():
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip()
        except OSError as exc:
            _fail("процессор", f"Не удалось прочитать /proc/cpuinfo: {exc}")
        return ""

    def memory_usage(self) -> tuple[int, float, float]:
        """(загрузка_%, занято_ГБ, всего_ГБ) из ``/proc/meminfo``."""
        try:
            info = self._meminfo()
        except OSError as exc:
            _fail("память", f"Не удалось прочитать /proc/meminfo: {exc}")
            return (0, 0.0, 0.0)
        total_kb = info.get("MemTotal", 0)
        available_kb = info.get("MemAvailable", info.get("MemFree", 0))
        if total_kb <= 0:
            return (0, 0.0, 0.0)
        used_kb = max(0, total_kb - available_kb)
        total = total_kb / (1024 ** 2)
        used = used_kb / (1024 ** 2)
        return (int(round(100 * used_kb / total_kb)), used, total)

    def cpu_load(self, sample: float = CPU_SAMPLE_SEC) -> int:
        """Загрузка процессора по двум замерам ``/proc/stat``."""
        try:
            idle_before, total_before = self._cpu_times()
            time.sleep(max(0.05, min(float(sample), 1.0)))
            idle_after, total_after = self._cpu_times()
        except OSError as exc:
            _fail("процессор", f"Не удалось прочитать /proc/stat: {exc}")
            return -1
        total = total_after - total_before
        if total <= 0:
            return -1
        busy = total - (idle_after - idle_before)
        return max(0, min(100, round(100 * busy / total)))

    def uptime_seconds(self) -> int:
        """Секунды с момента загрузки из ``/proc/uptime``."""
        try:
            return int(float(Path("/proc/uptime").read_text().split()[0]))
        except (OSError, ValueError, IndexError) as exc:
            _fail("время работы", f"Не удалось прочитать /proc/uptime: {exc}")
            return 0

    def running_processes(self) -> list[tuple[str, int, int]]:
        """Процессы через ``ps``: [(имя, экземпляров, память_КБ)]."""
        ok, output = run(["ps", "-eo", "comm=,rss="], timeout=10.0)
        if not ok:
            _fail("процессы", "ps не ответил")
            return []
        totals: dict[str, tuple[int, int]] = {}
        for line in output.splitlines():
            parts = line.split()
            if len(parts) < 2:
                continue
            name = Path(parts[0]).name
            try:
                memory = int(parts[-1])
            except ValueError:
                continue
            count, total = totals.get(name, (0, 0))
            totals[name] = (count + 1, total + memory)
        return [(name, count, memory) for name, (count, memory) in totals.items()]

    def empty_trash(self) -> str:
        """Очищает корзину через ``gio`` — по спецификации XDG."""
        if first_available(("gio",)):
            if run(["gio", "trash", "--empty"], timeout=60.0)[0]:
                return "Корзина очищена."
        removed = self._empty_trash_dirs()
        if removed:
            return "Корзина очищена."
        return "Корзина уже пуста или очистка недоступна."

    def set_console_title(self, title: str) -> None:
        """Заголовок терминала — управляющая последовательность ANSI.

        Работает в любом терминале, кроме совсем старых; в фоне (без tty)
        ничего не делает, чтобы не мусорить в логе.
        """
        if not sys.stdout.isatty():
            return
        try:
            sys.stdout.write(f"\033]0;{title}\007")
            sys.stdout.flush()
        except (OSError, ValueError):
            pass

    # ---------------- ВНУТРЕННЕЕ ----------------
    @staticmethod
    def _meminfo() -> dict[str, int]:
        """Пары «поле → килобайты» из /proc/meminfo."""
        values: dict[str, int] = {}
        for line in Path("/proc/meminfo").read_text(errors="replace").splitlines():
            name, _, rest = line.partition(":")
            digits = rest.strip().split()
            if name and digits:
                try:
                    values[name] = int(digits[0])
                except ValueError:
                    continue
        return values

    @staticmethod
    def _cpu_times() -> tuple[int, int]:
        """(простой, всего) по первой строке ``cpu`` в /proc/stat."""
        for line in Path("/proc/stat").read_text(errors="replace").splitlines():
            if not line.startswith("cpu "):
                continue
            fields = [int(value) for value in line.split()[1:] if value.isdigit()]
            if len(fields) < 4:
                break
            # user nice system idle iowait irq softirq steal — простой это
            # idle + iowait, всё вместе — сумма.
            idle = fields[3] + (fields[4] if len(fields) > 4 else 0)
            return idle, sum(fields)
        raise OSError("/proc/stat без строки cpu")

    @staticmethod
    def _empty_trash_dirs() -> int:
        """Удаляет содержимое корзин XDG. Сколько файлов убрали."""
        removed = 0
        for relative in TRASH_DIRS:
            directory = Path.home() / ".local" / "share" / relative
            if not directory.is_dir():
                continue
            for item in directory.iterdir():
                try:
                    if item.is_dir() and not item.is_symlink():
                        shutil.rmtree(item, ignore_errors=True)
                    else:
                        item.unlink()
                    removed += 1
                except OSError:
                    continue
        return removed
