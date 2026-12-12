# -*- coding: utf-8 -*-
"""Windows-адаптеры: перенесённый код ведёт себя как прежний.

Тесты платформенно-независимы: системные вызовы подменяются, поэтому модуль
проходит и на Linux — иначе Windows-ветку в ubuntu-CI проверить нечем.

Проверяется именно перенос (этап 1): команды те же, ответы те же, побочных
эффектов на реальную машину нет.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from platform_layer.base import POWER_DELAY_SEC
from platform_layer.windows import apps as windows_apps
from platform_layer.windows import media as windows_media
from platform_layer.windows import notify as windows_notify
from platform_layer.windows import power as windows_power
from platform_layer.windows import system as windows_system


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
    """Звук, яркость, экран и медиа-клавиши."""

    def setUp(self):
        self.media = windows_media.WindowsMedia()
        self.volume = _FakeVolume()
        patcher = mock.patch.object(windows_media.WindowsMedia, "_volume_interface",
                                    return_value=self.volume)
        patcher.start()
        self.addCleanup(patcher.stop)
        # Возможности задаём сами: на Linux-раннере pycaw и Pillow нет, а
        # тест про перенос кода, а не про состав пакетов на машине.
        self.features = {"pycaw": True, "PIL": True, "screen_brightness_control": True}
        features_patcher = mock.patch("config.FEATURES", self.features)
        features_patcher.start()
        self.addCleanup(features_patcher.stop)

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

    def test_volume_without_pycaw_explains_what_to_install(self):
        """Нет pycaw — фраза про установку, а не «не удалось изменить»."""
        self.features["pycaw"] = False
        self.assertIn("pip install pycaw", self.media.volume("up"))

    def test_brightness_without_package_explains_what_to_install(self):
        self.features["screen_brightness_control"] = False
        self.assertIn("pip install screen-brightness-control",
                      self.media.brightness("up"))

    def test_media_key_presses_and_releases(self):
        user32 = mock.MagicMock()
        with mock.patch("ctypes.windll", _fake_windll(user32=user32), create=True):
            self.media.media_key(0xB3)
        flags = [call.args[2] for call in user32.keybd_event.call_args_list]
        self.assertEqual(flags, [0, 2])

    def test_can_grab_follows_pillow(self):
        """Без Pillow снимать нечем — общая логика это увидит до захвата."""
        self.features["PIL"] = False
        self.assertFalse(self.media.can_grab())
        self.features["PIL"] = True
        self.assertTrue(self.media.can_grab())

    def test_grab_saves_image(self):
        """Захват идёт через ``ImageGrab`` и сохраняет файл."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "shot.png"
            fake_image = mock.MagicMock()
            with mock.patch("PIL.ImageGrab.grab", return_value=fake_image) as grab:
                self.assertTrue(self.media.grab(path))
            grab.assert_called_once_with(all_screens=True)
            fake_image.save.assert_called_once_with(path)

    def test_grab_failure_is_reported(self):
        with mock.patch("PIL.ImageGrab.grab", side_effect=OSError("экран занят")):
            with mock.patch.object(windows_media, "_fail") as fail:
                self.assertFalse(self.media.grab(Path("C:/tmp/shot.png")))
        fail.assert_called_once()


class NotifyTests(unittest.TestCase):
    """Уведомление: PowerShell запускается с тем же скриптом."""

    def test_notify_spawns_powershell(self):
        with mock.patch.object(windows_notify.subprocess, "Popen") as popen:
            self.assertTrue(windows_notify.WindowsNotify().notify("Заголовок", "Текст"))
        command = popen.call_args.args[0]
        self.assertEqual(command[0], "powershell")
        self.assertIn("ShowBalloonTip", command[-1])
        self.assertIn("Заголовок", command[-1])

    def test_show_message_uses_messagebox(self):
        """Лаунчеру нужно модальное окно: ``MessageBoxW`` с нужным значком."""
        user32 = mock.MagicMock()
        with mock.patch("ctypes.windll", _fake_windll(user32=user32), create=True):
            windows_notify.WindowsNotify().show_message("Пятница", "не запустилось", error=True)
        args = user32.MessageBoxW.call_args.args
        self.assertEqual(args[0], None)
        self.assertEqual(args[1], "не запустилось")
        self.assertEqual(args[2], "Пятница")
        self.assertEqual(args[3], 0x10)          # MB_ICONERROR

    def test_show_message_info_icon(self):
        user32 = mock.MagicMock()
        with mock.patch("ctypes.windll", _fake_windll(user32=user32), create=True):
            windows_notify.WindowsNotify().show_message("Пятница", "готово", error=False)
        self.assertEqual(user32.MessageBoxW.call_args.args[3], 0x40)   # MB_ICONINFORMATION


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

    def test_desktop_dir_is_the_desktop(self):
        """Ярлык кладётся на рабочий стол, а не в домашний каталог."""
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "Desktop").mkdir()
            with mock.patch("pathlib.Path.home", return_value=home):
                desktop = windows_apps.WindowsApps().desktop_dir()
        self.assertEqual(desktop, home / "Desktop")

    def test_open_settings_picks_the_page_by_russian_word(self):
        """«блютуз» открывает раздел Bluetooth, а не корень настроек."""
        with mock.patch.object(windows_apps.WindowsApps, "open_uri",
                               return_value=True) as open_uri:
            answer = windows_apps.WindowsApps().open_settings("включи блютуз")
        self.assertEqual(open_uri.call_args.args[0], "ms-settings:bluetooth")
        self.assertEqual(answer, "Открываю настройки Bluetooth.")

    def test_open_settings_falls_back_to_root(self):
        with mock.patch.object(windows_apps.WindowsApps, "open_uri",
                               return_value=True) as open_uri:
            answer = windows_apps.WindowsApps().open_settings("")
        self.assertEqual(open_uri.call_args.args[0], "ms-settings:")
        self.assertEqual(answer, "Открываю параметры Windows.")

    def test_open_settings_reports_failure(self):
        with mock.patch.object(windows_apps.WindowsApps, "open_uri", return_value=False):
            self.assertEqual(windows_apps.WindowsApps().open_settings("звук"),
                             "Не удалось открыть настройки, сэр.")

    def test_open_common_folder_opens_downloads(self):
        """Домашний каталог подменяем: на чистом раннере папки «Загрузки» нет."""
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "Downloads").mkdir()
            with mock.patch("pathlib.Path.home", return_value=home), \
                    mock.patch.object(windows_apps.WindowsApps, "open_uri",
                                      return_value=True) as open_uri:
                answer = windows_apps.WindowsApps().open_common_folder("открой загрузки")
        self.assertEqual(open_uri.call_args.args[0], str(home / "Downloads"))
        self.assertEqual(answer, "Открываю папку «Загрузки».")

    def test_open_common_folder_reports_missing_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("pathlib.Path.home", return_value=Path(tmp)):
                answer = windows_apps.WindowsApps().open_common_folder("загрузки")
        self.assertEqual(answer, "Папка «Загрузки» не найдена, сэр.")

    def test_open_common_folder_asks_which_one(self):
        answer = windows_apps.WindowsApps().open_common_folder("абракадабра")
        self.assertIn("Какую папку открыть", answer)

    def test_create_shortcut_fills_lnk_fields(self):
        """Ярлык — .lnk через ``WScript.Shell``: те же поля, что были в скрипте."""
        link = Path("C:/tmp/Пятница.lnk")
        target = Path("C:/tmp/Пятница.exe")
        fake_shortcut = mock.MagicMock()
        fake_shell = mock.MagicMock()
        fake_shell.CreateShortcut.return_value = fake_shortcut
        fake_client = mock.MagicMock()
        fake_client.Dispatch.return_value = fake_shell
        # Пакет и подмодуль — один и тот же макет: `import win32com.client`
        # отдаёт атрибут родителя, а не запись из sys.modules.
        fake_package = mock.MagicMock()
        fake_package.client = fake_client
        modules = {"win32com": fake_package, "win32com.client": fake_client}

        with mock.patch.dict(sys.modules, modules):
            ok = windows_apps.WindowsApps().create_shortcut(
                link, target, "main.py --background", Path("C:/tmp"), "Пятница",
            )

        self.assertTrue(ok)
        fake_shell.CreateShortcut.assert_called_once_with(str(link))
        self.assertEqual(fake_shortcut.TargetPath, str(target))
        self.assertEqual(fake_shortcut.Arguments, "main.py --background")
        self.assertEqual(fake_shortcut.WorkingDirectory, str(Path("C:/tmp")))
        self.assertEqual(fake_shortcut.WindowStyle, 7)
        fake_shortcut.Save.assert_called_once_with()

    def test_create_shortcut_without_pywin32(self):
        """Нет pywin32 — честный отказ и запись в журнал сбоев, а не падение."""
        with mock.patch.dict(sys.modules, {"win32com": None, "win32com.client": None}):
            with mock.patch.object(windows_apps, "_fail") as fail:
                ok = windows_apps.WindowsApps().create_shortcut(
                    Path("C:/tmp/x.lnk"), Path("C:/tmp/x.exe"),
                )
        self.assertFalse(ok)
        fail.assert_called_once()


class SystemTests(unittest.TestCase):
    """Железо, процессы и заголовок консоли."""

    def setUp(self):
        self.system = windows_system.WindowsSystem()

    def test_set_console_title_calls_kernel32(self):
        kernel32 = mock.MagicMock()
        with mock.patch("ctypes.windll", _fake_windll(kernel32=kernel32), create=True):
            self.system.set_console_title("Пятница")
        kernel32.SetConsoleTitleW.assert_called_once_with("Пятница")

    def test_set_console_title_never_raises(self):
        """Заголовок — косметика: его отсутствие не должно ломать запуск."""
        with mock.patch("ctypes.windll", side_effect=OSError("нет windll"), create=True):
            self.system.set_console_title("Пятница")   # не должно бросить

    def test_running_processes_parses_tasklist(self):
        """Разбор ``tasklist`` остаётся общим: адаптер только зовёт его."""
        fake = mock.MagicMock()
        fake.stdout = b'"chrome.exe","1234","Console","1","12 345 \xca\xc2"\r\n'
        with mock.patch.object(windows_system.subprocess, "run", return_value=fake), \
                mock.patch.object(windows_system.WindowsSystem, "_oem_encoding",
                                  return_value="cp866"):
            processes = self.system.running_processes()
        self.assertEqual(processes, [("chrome.exe", 1, 12345)])

    def test_uptime_uses_64_bit_counter(self):
        """``GetTickCount64`` без restype обнулялся бы через 24,9 суток."""
        func = mock.MagicMock(return_value=3_600_000)
        kernel32 = mock.MagicMock(GetTickCount64=func)
        with mock.patch("ctypes.windll", _fake_windll(kernel32=kernel32), create=True):
            self.assertEqual(self.system.uptime_seconds(), 3600)
        self.assertIs(func.restype, windows_system.ctypes.c_ulonglong)


if __name__ == "__main__":
    unittest.main()
