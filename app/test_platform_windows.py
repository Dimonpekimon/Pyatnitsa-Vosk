# -*- coding: utf-8 -*-
"""Windows-адаптеры: перенесённый код ведёт себя как прежний.

Тесты платформенно-независимы: системные вызовы подменяются, поэтому модуль
проходит и на Linux — иначе Windows-ветку в ubuntu-CI проверить нечем.

Проверяется именно перенос (этап 1): команды те же, ответы те же, побочных
эффектов на реальную машину нет.
"""

from __future__ import annotations

import subprocess
import unittest
from pathlib import Path
from unittest import mock

from platform_layer.base import POWER_DELAY_SEC
from platform_layer.windows import apps as windows_apps
from platform_layer.windows import media as windows_media
from platform_layer.windows import notify as windows_notify
from platform_layer.windows import power as windows_power


def _fake_windll(**libraries) -> mock.MagicMock:
    """Подмена ``ctypes.windll`` с нужными «библиотеками» внутри."""
    return mock.MagicMock(**libraries)


class PowerTests(unittest.TestCase):
    """Питание: та же команда, тот же ответ."""

    def setUp(self):
        self.power = windows_power.WindowsPower()

    def _fake_run(self, returncode: int = 0) -> list:
        """Подменяет ``subprocess.run`` и отдаёт список выполненных команд."""
        commands: list = []

        def fake_run(command, **_kwargs):
            commands.append(command)
            return subprocess.CompletedProcess(command, returncode)

        patcher = mock.patch.object(windows_power.subprocess, "run", fake_run)
        patcher.start()
        self.addCleanup(patcher.stop)
        return commands

    def test_shutdown_schedules_with_delay(self):
        commands = self._fake_run()
        self.assertIn("через 15 секунд", self.power.shutdown())
        self.assertEqual(commands, [["shutdown", "/s", "/t", str(POWER_DELAY_SEC)]])

    def test_reboot_uses_reboot_flag_and_reason(self):
        commands = self._fake_run()
        answer = self.power.reboot(reason="после обновления")
        self.assertIn("после обновления", answer)
        self.assertEqual(commands[0][1], "/r")

    def test_cancel_shutdown_reads_return_code(self):
        self._fake_run(returncode=0)
        self.assertEqual(self.power.cancel_shutdown(), "Отменил выключение, сэр.")

    def test_cancel_without_timer(self):
        self._fake_run(returncode=1)
        self.assertIn("Нечего отменять", self.power.cancel_shutdown())

    def test_lock_screen_calls_winapi(self):
        user32 = mock.MagicMock()
        with mock.patch("ctypes.windll", _fake_windll(user32=user32), create=True):
            self.assertIn("заблокирована", self.power.lock_screen())
        user32.LockWorkStation.assert_called_once_with()

    def test_monitor_off_sends_syscommand(self):
        user32 = mock.MagicMock()
        with mock.patch("ctypes.windll", _fake_windll(user32=user32), create=True):
            self.assertIn("Гашу экран", self.power.monitor_off())
        args = user32.SendMessageW.call_args.args
        self.assertEqual(args[:3], (0xFFFF, 0x0112, 0xF170))

    def test_battery_reads_power_status(self):
        def fake_status(reference):
            reference._obj.BatteryLifePercent = 87
            reference._obj.ACLineStatus = 1
            return 1

        kernel32 = mock.MagicMock()
        kernel32.GetSystemPowerStatus.side_effect = fake_status
        with mock.patch("ctypes.windll", _fake_windll(kernel32=kernel32), create=True):
            answer = self.power.battery()
        self.assertIn("87", answer)
        self.assertIn("от сети", answer)


class _FakeVolume:
    """Подмена COM-интерфейса громкости: те же методы, что у pycaw."""

    def __init__(self, level: float = 0.5, muted: bool = False) -> None:
        self.level = level
        self.muted = muted

    def GetMasterVolumeLevelScalar(self) -> float:
        return self.level

    def SetMasterVolumeLevelScalar(self, value: float, _context) -> None:
        self.level = value

    def GetMute(self) -> bool:
        return self.muted

    def SetMute(self, value: int, _context) -> None:
        self.muted = bool(value)


class MediaTests(unittest.TestCase):
    """Звук и медиа-клавиши."""

    def setUp(self):
        self.media = windows_media.WindowsMedia()
        self.volume = _FakeVolume()
        patcher = mock.patch.object(windows_media.WindowsMedia, "_volume_interface",
                                    return_value=self.volume)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_up_raises_by_step(self):
        self.assertIn("60 процентов", self.media.volume("up", 0.1))
        self.assertAlmostEqual(self.volume.level, 0.6)

    def test_down_lowers_by_step(self):
        self.assertIn("40 процентов", self.media.volume("down", 0.1))
        self.assertAlmostEqual(self.volume.level, 0.4)

    def test_level_is_clamped(self):
        self.media.volume(level=150)
        self.assertAlmostEqual(self.volume.level, 1.0)

    def test_mute_and_unmute(self):
        self.assertEqual(self.media.volume("mute"), "Звук отключён, сэр.")
        self.assertTrue(self.volume.muted)
        self.assertEqual(self.media.volume("unmute"), "Звук снова включён.")
        self.assertFalse(self.volume.muted)

    def test_change_unmutes(self):
        """Громкость подняли — звук должен включиться сам."""
        self.volume.muted = True
        self.media.volume("up")
        self.assertFalse(self.volume.muted)

    def test_media_key_presses_and_releases(self):
        user32 = mock.MagicMock()
        with mock.patch("ctypes.windll", _fake_windll(user32=user32), create=True):
            self.media.media_key(0xB3)
        flags = [call.args[2] for call in user32.keybd_event.call_args_list]
        self.assertEqual(flags, [0, 2])


class NotifyTests(unittest.TestCase):
    """Уведомление: PowerShell запускается с тем же скриптом."""

    def test_notify_spawns_powershell(self):
        with mock.patch.object(windows_notify.subprocess, "Popen") as popen:
            self.assertTrue(windows_notify.WindowsNotify().notify("Заголовок", "Текст"))
        command = popen.call_args.args[0]
        self.assertEqual(command[0], "powershell")
        self.assertIn("ShowBalloonTip", command[-1])
        self.assertIn("Заголовок", command[-1])


class AppsTests(unittest.TestCase):
    """Открытие файлов и URI системным обработчиком."""

    def test_open_path_calls_startfile(self):
        path = Path("C:/tmp/report.pdf")
        with mock.patch("os.startfile", create=True) as startfile:
            answer = windows_apps.WindowsApps().open_path(path)
        startfile.assert_called_once_with(str(path))
        self.assertEqual(answer, "Открыл report.pdf.")

    def test_open_path_uses_label_in_answer(self):
        with mock.patch("os.startfile", create=True):
            answer = windows_apps.WindowsApps().open_path(Path("C:/tmp/Telegram.exe"), "Telegram")
        self.assertEqual(answer, "Открыл Telegram.")

    def test_open_uri_reports_failure(self):
        with mock.patch("os.startfile", side_effect=OSError("нет обработчика"), create=True):
            with mock.patch.object(windows_apps, "_fail") as fail:
                self.assertFalse(windows_apps.WindowsApps().open_uri("ms-settings:"))
        fail.assert_called_once()

    def test_open_uri_success(self):
        with mock.patch("os.startfile", create=True) as startfile:
            self.assertTrue(windows_apps.WindowsApps().open_uri("tg://"))
        startfile.assert_called_once_with("tg://")


if __name__ == "__main__":
    unittest.main()
