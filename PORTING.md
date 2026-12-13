# Портирование «Пятницы» на Linux

Цель — та же Пятница, те же команды и голос, но на Linux. Стратегия простая и
скучная: **сначала Windows, потом Linux**. Фича делается и проверяется на
windows-latest, и только потом переводится на Linux по фиксированному порядку.
Так не бывает состояния «сломали Windows, чтобы починить Linux».

## Состояние на 13.12.2026

Все девять этапов закрыты: WinAPI живёт только в `platform_layer/windows/`,
Linux-реализации есть у всех групп контракта, настройки и данные — в XDG,
окно Electron запускается и гасится по-линуксовому, упаковка собирается в CI.
Прогон `e91f3d6` — зелёный по всем четырём job'ам (`ruff`, `unittest`,
`unittest (linux, platform)`, `packaging (linux)`), 586 тестов на Python 3.14.

Что **не** проверено и почему: ни одна Linux-команда не запускалась на живой
Linux-машине. CI проверяет импорт, контракты, раскладку пакетов и то, что
адаптеры вызывают правильные утилиты, но не то, что `grim` снимает экран, а
`pactl` меняет громкость на конкретном дистрибутиве. Это следующий шаг —
ручной прогон на Arch и Ubuntu, см. «Риски и что не проверено локально».

## Правило закрытия этапа

Следующий этап не начинается, пока предыдущий не закрыт в CI **обеих** ОС:
`windows-latest` (ruff + все тесты) и `ubuntu-latest` (платформенные тесты).
«Работает у меня» этап не закрывает — только зелёный CI.

## Таблица этапов

| Этап | Модуль | Контракт | Windows | Linux | Тесты | Статус |
|---|---|---|---|---|---|---|
| 0. Фундамент | `app/platform_layer/` (`base`, `paths`, `windows/`, `linux/`, `stub`), `requirements.txt`, `ci.yml` | `Paths`, `Apps`, `Media`, `Power`, `Notify`, `Clipboard`, `Ocr`, `TtsPlayback` | адаптеры-делегаты в `Actions`/`tts`/`vision`; поведение не изменилось | пути XDG работают по-настоящему; остальные группы — заглушки `NotImplementedError` | `test_platform_paths`, `test_platform_contract`, `test_platform_guard` | закрыт: CI обеих ОС зелёный |
| 1. Контракты и перенос WinAPI | `actions/*.py`, `tts.py`, `vision.py`, `launcher.py`, `make_shortcut.py`, `pyatnitsa_core.py`, `platform_layer/` | `System`, `WindowManager`, `Apps.create_shortcut/desktop_dir`, `Notify.show_message`, `Media.grab/can_grab`, общий `SpeechCancelled` | весь WinAPI — в `platform_layer/windows/`; поведение и тексты ответов те же | **все группы реализованы** через системные утилиты (см. таблицу ниже) | `test_platform_windows` (38), `test_platform_contract` + `test_platform_paths` + `test_platform_guard` (38), allowlist пуст | закрыт: CI обеих ОС зелёный (run #10) |
| 2. Ссылки, файлы, приложения, уведомления | `actions/apps.py`, `actions/system.py`, `make_shortcut.py` | `Apps`, `Notify` | `os.startfile`, меню «Пуск», PowerShell-уведомление, `.lnk` через `WScript.Shell` | `xdg-open`, `.desktop`-файлы, `notify-send` + zenity/kdialog/yad | `test_platform_windows.AppsTests/NotifyTests`, `test_platform_contract.LinuxPlatformTests` | сделано вместе с этапом 1 |
| 3. Буфер обмена, скриншоты, OCR | `actions/media.py`, `vision.py` | `Clipboard`, `Media.grab`, `Ocr` | `pyperclip`, `ImageGrab`, `Windows.Media.Ocr` | `wl-clipboard`/`xclip`/`xsel`, `grim`/`gnome-screenshot`/`spectacle`/`import`/`scrot`, `tesseract` | `test_platform_windows.MediaTests`, `test_platform_contract.LinuxPlatformTests` | сделано вместе с этапом 1 |
| 4. Громкость, медиа-клавиши, яркость | `actions/system.py`, `actions/media.py` | `Media.volume/brightness/media_key` | `pycaw`, `keybd_event`, `screen-brightness-control` | `pactl`, `playerctl`, `brightnessctl` | `test_platform_windows.MediaTests` | сделано вместе с этапом 1 |
| 5. Питание и сессия | `actions/system.py` | `Power`, `System`, `WindowManager` | `LockWorkStation`, `shutdown.exe`, `SetSuspendState`, `GetSystemPowerStatus`, `/proc`-аналоги через WinAPI | `loginctl`, `systemctl`, `xset`/`swaymsg`, `/sys/class/power_supply`, `/proc`, `wmctrl`/`xdotool` | `test_platform_windows.PowerTests/SystemTests`, `test_platform_contract` | сделано вместе с этапом 1 |
| 6. TTS-плейбек и настройки | `tts.py`, `config.py`, `pyatnitsa_settings.json` | `TtsPlayback`, `Paths.documents_dir/screenshots_dir` | MCI/`winsound` — в адаптере; настройки и данные рядом с программой, как было | `paplay`/`aplay`/`ffplay`; настройки в XDG, миграция из папки программы | `test_tts`, `test_platform_paths` (20) | закрыт |
| 7. UI: overlay, лаунчер, автозапуск | `overlay.py`, `launcher.py`, `desktop/` | — (UI вне контрактов) | `taskkill /T`, поиск Node в `Program Files`/nvm, обход `--disable-gpu-sandbox` | группа процессов через `killpg`, поиск Node в `/usr/bin`/nvm/fnm/asdf, обход `--no-sandbox` | `test_overlay` (11) | закрыт: Electron кроссплатформенный, `setShape` не используется; лаунчер — Windows-only с понятным сообщением; автозапуска нет и на Windows |
| 8. Упаковка | `packaging/` (`install.sh`, `build_tarball.sh`, `build_deb.sh`, `PKGBUILD`, `README.md`) | — | PyInstaller + Inno Setup, как было | `install.sh` + `venv` при первом запуске; tar.gz, `.deb`, `PKGBUILD` | job `packaging-linux`: сборка и раскладка пакетов | закрыт: AppImage и PyInstaller сознательно не делаются (см. `packaging/README.md`) |

## Пакет `app/platform_layer/`

```
app/platform_layer/
├── __init__.py          get_platform(), reset_platform(), выбор по sys.platform
├── base.py              Protocol-контракты групп + Platform
├── paths.py             %APPDATA% / XDG, AppDirs с ensure_dirs()
├── stub.py              рабочая заглушка для тестов и незнакомых ОС
├── _failures.py         счётчик сбоев: платформа не тянет actions при импорте
├── _tesseract.py        общий запасной OCR через pytesseract
├── windows/
│   ├── __init__.py      build_platform()
│   ├── _actions.py      один общий экземпляр Actions
│   ├── apps.py          launch, open_path, open_url, open_app, open_terminal,
│   │                    open_settings, open_common_folder, find_shortcut,
│   │                    desktop_dir, create_shortcut
│   ├── media.py         can_grab, grab, media_key, volume, brightness
│   ├── power.py         lock_screen, shutdown, reboot, cancel_shutdown,
│   │                    sleep_mode, monitor_off, battery
│   ├── notify.py        notify, show_message
│   ├── clipboard.py     get, set, raw
│   ├── system.py        processor, memory_usage, cpu_load, uptime_seconds,
│   │                    running_processes, empty_trash, set_console_title
│   ├── window_manager.py handles, foreground_title, activate, close_active,
│   │                    minimize_active, maximize_active, show_desktop
│   ├── ocr.py           recognize (Windows.Media.Ocr)
│   └── tts_playback.py  play, stop (MCI / winsound)
└── linux/
    ├── __init__.py      build_platform()
    ├── _run.py          run(), spawn(), first_available()
    └── apps.py, media.py, power.py, notify.py, clipboard.py, ocr.py,
        system.py, window_manager.py, tts_playback.py
```

Ключевые решения:

* **Имя пакета — `platform_layer`, не `platform`.** При запуске из `app/` в
  проекте живут плоские импорты (`import config`, `from actions import Actions`),
  и пакет `platform` затмил бы stdlib-модуль `platform`. Тогда сломались бы
  `pip`, `logging` и всё, что его использует. Внутри пакета — только
  относительные импорты, поэтому он импортируется и как `platform_layer`, и
  как `app.platform_layer`.
* **Импорт дешёвый.** `get_platform()` не тянет `config`, `actions`, `tts`,
  `vision`: импорт `config` читает настройки и создаёт папки, а платформенный
  слой не должен этого делать. Импорты — внутри методов адаптеров, это
  проверяет `test_platform_contract.ImportIsolationTests`.
* **Один контракт — две реализации.** Windows-адаптер делает то же, что делал
  код до порта (те же команды, те же тексты ответов). Linux-адаптер делает то
  же самое системными утилитами. Общая логика про платформу не знает ничего,
  кроме `get_platform().name` там, где формат файла правда разный.
* **Молчаливый no-op опаснее ошибки.** Если инструмента нет, адаптер
  возвращает готовую фразу для голоса («для звука нужен pactl») и пишет
  причину в счётчик сбоев — а не делает вид, что всё сработало.
* **Пути на Linux — не заглушка.** XDG — это переменные окружения, а не
  системный API, поэтому Linux получает рабочие каталоги настроек и кэша.

Пути:

| | Windows | Linux |
|---|---|---|
| Настройки | рядом с программой (как было) | `$XDG_CONFIG_HOME/pyatnitsa` (fallback `~/.config/pyatnitsa`) |
| Данные | `<программа>\data` (как было) | `$XDG_DATA_HOME/pyatnitsa` (fallback `~/.local/share/pyatnitsa`) |
| Кэш | `<программа>\data\tts_cache` (как было) | `$XDG_CACHE_HOME/pyatnitsa` (fallback `~/.cache/pyatnitsa`) |
| Скриншоты | `<Документы>\Скриншоты Пятницы` | `<Изображения>/Скриншоты Пятницы` |
| Список команд | `<Документы>\Пятница — команды.txt` | `<Документы>/Пятница — команды.txt` |

Пустая переменная считается незаданной, относительный путь — недопустимым
(так требует спецификация XDG). `~` и `$HOME` в начале раскрываются вручную:
`xdg-user-dirs` пишет локализованные пути именно так (`$HOME/Изображения`).

Windows **не** переехал в `%APPDATA%`: у уже установленной версии файл настроек
лежал рядом с программой, и перенос потерял бы его вместе с ключом нейросети.
Установочная раскладка (`windows_dirs()` без `root`) остаётся готовой веткой для
этапа 8 — переезд возможен только вместе с миграцией. На Linux миграция есть:
если рядом с программой нашёлся `pyatnitsa_settings.json` (или старый
`jarvis_settings.json`), он копируется в XDG-каталог при первом запуске.

## Guard-тест

`test_platform_guard` сканирует `app/` по AST и падает, если `ctypes.windll`,
`win32gui`, `win32con`, `win32api`, `win32com`, `winreg`, `winrt`, `pycaw`,
`comtypes`, `winsound` или `os.startfile` встречаются вне
`app/platform_layer/windows/`. Строки и комментарии не считаются: в проекте
много текста вида «pip install pywin32» и ключей `"winrt.windows.media.ocr"`.

`ALLOWED_LEGACY` (список исключений) с этапа 1 **пуст**: весь WinAPI перенят.
Любая запись, появившаяся там, означает регресс — и `test_allowlist_is_honest`
ловит и обратное: устаревшую запись, которой больше нечего разрешать.

## Этап 1: что сделано

Перенесено целиком — и на Windows, и на Linux:

| Что | Было (Windows-код) | Стало |
|---|---|---|
| Питание: блокировка, выключение, перезагрузка, отмена, сон, экран, батарея | `actions/system.py` | `windows/power.py` + `linux/power.py` |
| Громкость | `actions/system.py` (pycaw/comtypes) | `windows/media.py` + `linux/media.py` (pactl) |
| Медиа-клавиши | `actions/media.py` (`keybd_event`) | `windows/media.py` + `linux/media.py` (playerctl/pactl) |
| Яркость | `actions/system.py` (`screen-brightness-control`) | `windows/media.py` + `linux/media.py` (brightnessctl) |
| Уведомления | `actions/system.py` (PowerShell + NotifyIcon) | `windows/notify.py` + `linux/notify.py` (notify-send) |
| Модальное окно ошибки | `launcher.py` (`MessageBoxW`) | `windows/notify.py` + `linux/notify.py` (zenity/kdialog/yad) |
| Открытие файлов | `actions/apps.py` (`os.startfile`) | `windows/apps.py` + `linux/apps.py` (xdg-open) |
| Открытие URI (`ms-settings:`, `tg://`) | `actions/system.py`, `actions/apps.py` | `windows/apps.py` (`open_uri`) + `linux/apps.py` |
| Настройки системы (`ms-settings:` по русскому слову) | `actions/system.py` (`_SETTINGS_PAGES`) | `windows/apps.py` (`SETTINGS_PAGES`) + `linux/apps.py` (gnome-control-center/systemsettings) |
| Стандартные папки («открой загрузки») | `actions/system.py` | `windows/apps.py` + `linux/apps.py` (`COMMON_FOLDERS`) |
| Ярлык на рабочем столе | `make_shortcut.py` (`win32com`) | `windows/apps.py` (`.lnk`) + `linux/apps.py` (`.desktop`) |
| Рабочий стол | `make_shortcut.py` | `windows/apps.py` + `linux/apps.py` (`desktop_dir`) |
| Заголовок консоли | `pyatnitsa_core.py` (`SetConsoleTitleW`) | `windows/system.py` + `linux/system.py` (ANSI) |
| Процессор, память, CPU, аптайм, процессы | `actions/system.py` (`winreg`, `GlobalMemoryStatusEx`, `tasklist`) | `windows/system.py` + `linux/system.py` (`/proc`, `ps`) |
| Корзина | `actions/system.py` (`Clear-RecycleBin`) | `windows/system.py` + `linux/system.py` (`gio trash`) |
| Окна: список, активация, закрытие, свернуть, развернуть, рабочий стол | `actions/system.py` (`win32gui`) | `windows/window_manager.py` + `linux/window_manager.py` (`wmctrl`/`xdotool`) |
| OCR | `vision.py` (`winrt`) | `windows/ocr.py` + `linux/ocr.py` (`tesseract`) |
| Буфер обмена | `actions/media.py` (`pyperclip`) | `windows/clipboard.py` + `linux/clipboard.py` (wl-clipboard/xclip/xsel) |
| Снимок экрана | `actions/media.py` (`ImageGrab`) | `windows/media.py` + `linux/media.py` (grim/gnome-screenshot/spectacle/import/scrot) |
| Воспроизведение озвучки | `tts.py` (MCI, `winsound`) | `windows/tts_playback.py` + `linux/tts_playback.py` (paplay/aplay/ffplay) |
| Отмена фразы | `tts._SpeechCancelled` | общее `base.SpeechCancelled` |

`Actions` и `Vision` остались тонкими: три строки с `platform_call`/
`platform_flag` из `actions/platform_bridge.py`. Обёртки нужны ради Linux —
неготовая операция возвращает готовый текст для голоса, а не падает посреди
разговора.

## Linux: чем что делается

Ни одной новой зависимости Python: только системные пакеты, и каждый адаптер
сам проверяет, что установлено (`shutil.which`), и пробует инструменты по
порядку.

| Группа | Инструменты | Пакеты (Arch / Debian) |
|---|---|---|
| Пути | XDG | — |
| Приложения | `xdg-open`, `.desktop`, `webbrowser` | `xdg-utils` / `xdg-utils` |
| Уведомления | `notify-send`; окна — `zenity`, `kdialog`, `yad` | `libnotify` / `libnotify-bin`, `zenity` / `zenity` |
| Звук | `pactl` (PipeWire-pulse и PulseAudio) | `libpulse` / `pulseaudio-utils` |
| Медиа-клавиши | `playerctl`, `pactl` | `playerctl` / `playerctl` |
| Яркость | `brightnessctl` | `brightnessctl` / `brightnessctl` |
| Снимок экрана | `grim` (Wayland), `gnome-screenshot`, `spectacle`, `import`, `scrot` | по вкусу / по вкусу |
| Буфер обмена | `wl-copy`/`wl-paste`, `xclip`, `xsel` | `wl-clipboard`, `xclip` / `wl-clipboard`, `xclip` |
| OCR | `tesseract` + `pytesseract`, язык `rus+eng` | `tesseract`, `tesseract-data-rus` / `tesseract-ocr`, `tesseract-ocr-rus` |
| Питание | `loginctl`, `systemctl`, `xset`, `swaymsg`, `/sys/class/power_supply` | `systemd` / `systemd` |
| Железо | `/proc/cpuinfo`, `/proc/meminfo`, `/proc/stat`, `/proc/uptime`, `ps` | — |
| Окна | `wmctrl`, `xdotool` | `wmctrl`, `xdotool` / `wmctrl`, `xdotool` |
| Озвучка | `paplay`, `aplay`, `ffplay` | `libpulse`, `alsa-utils`, `ffmpeg` |
| Корзина | `gio trash --empty` | `glib2` / `libglib2.0-bin` |
| Окно (Electron) | Node.js 20+ (только для сборки), сам Electron тянет GTK/NSS | `gtk3`, `nss`, `libxss`, `libasound2` / `libgtk-3-0`, `libnss3`, `libxss1`, `libasound2` |

## Импорт ядра на Linux

Отдельная проверка `test_platform_imports` импортирует всё ядро
(`config`, `actions`, `tts`, `vision`, `speech`, `asr`, `api`, `telegram_bot`,
`overlay`, `pyatnitsa_core`, `launcher`, `make_shortcut`) в процессе, где
`pywin32`, `pycaw`, `comtypes`, `winrt`, `winsound`, `winreg`, `pyautogui`,
`pyttsx3` и `pyperclip` **заблокированы**. Это модель чужой ОС: на Windows она
ловит ровно то, что сломается на Linux.

С этапа 1 проверка проходит: ни один модуль не тянет Windows-пакеты на этапе
импорта. Значит `main.py` на Linux доходит до загрузки моделей, и остаются
только задачи этапов 7–8 (UI и упаковка), а не «импорт падает на pywin32».

## CI

* `lint` — ruff на windows-latest;
* `tests` — существующие тесты на windows-latest по шагу на файл;
* `tests-linux` — ubuntu-latest, Python 3.14, `apt-get install libportaudio2`,
  `pip install -r app/requirements.txt`, затем из `app/`:
  `python -m unittest -v test_platform_paths test_platform_contract test_platform_guard test_platform_windows test_platform_imports test_overlay`.
  Первый прогон (12.12.2026) — зелёный за 38 с: маркеры PEP 508 действительно
  пропускают Windows-пакеты, платформенные тесты проходят на Linux.
  Прогон этапа 1 — зелёный за 26 с; до этого job ловил настоящую ошибку: два
  теста Windows-адаптера полагались на то, что в домашнем каталоге раннера есть
  «Загрузки» и «Рабочий стол». Теперь домашний каталог в тестах подменяется
  временным — проверяется адаптер, а не содержимое машины.
  Следующий прогон поймал вторую: на раннере нет звукового сервера, и
  `import sounddevice` падал с `PortAudioError` — это не `ImportError`, поэтому
  прежняя защита в `tts.py` и `speech.py` его не ловила, и не импортировались
  `tts`, `speech` и `pyatnitsa_core`. Теперь импорт звука ловится шире, без
  звука озвучка уходит на запасной путь платформы, а на это есть отдельный тест
  `AudioUnavailableTests`.
* `packaging-linux` — ubuntu-latest: `sh -n` для всех скриптов, затем
  `build_tarball.sh` и `build_deb.sh`, проверка раскладки внутри архива и
  `.deb` (`dpkg-deb -c`) и установка во временный префикс. Живой запуск
  ассистента в CI невозможен: нет ни звуковой карты, ни графической сессии.

## Упаковка

`packaging/` — один установщик и три способа его вызвать: архив (любой
дистрибутив), `.deb` (Debian/Ubuntu) и `PKGBUILD` (Arch). Раскладка в системе
у всех одна, потому что все три зовут `install.sh`:

| | Куда |
|---|---|
| Программа | `$PREFIX/lib/pyatnitsa` (в пакетах — `/usr/lib/pyatnitsa`) |
| Запуск | `$PREFIX/bin/pyatnitsa` |
| Ярлык | `$PREFIX/share/applications/pyatnitsa.desktop` + иконка в `hicolor` |

Зависимости Python ставятся при **первом запуске**: обёртка создаёт `venv` и
выполняет `pip install -r requirements.txt`. Поэтому установка пакета не
требует сети и не может «зависнуть на середине», оставив систему в
неопределённом состоянии. Плата — первый запуск занимает несколько минут.

AppImage и сборка PyInstaller сознательно не делаются. AppImage требует
`appimagetool` и FUSE, а выигрыша над архивом почти нет: зависимости всё равно
ставятся через pip. PyInstaller пришлось бы учить нативным колёсам
(`sherpa-onnx`, `piper-tts`, `av`) и Electron — риск получить нерабочий архив
выше пользы. Причины записаны в `packaging/README.md`, чтобы это не выглядело
забывчивостью.

Windows-only пакеты в `requirements.txt` помечены `; sys_platform == "win32"`
(pywin32, pycaw, comtypes, семь `winrt-*`). На Linux pip их пропускает —
установка не падает на пакетах, у которых нет колёс под Linux.

`test_platform_windows` включён в оба job: он подменяет системные вызовы, а не
вызывает их, поэтому одинаково проходит и на Windows, и на Linux. Это и есть
способ проверять Windows-ветку в ubuntu-CI.

## Как проверить локально

```bash
cd app
python -m unittest -v test_platform_paths test_platform_contract test_platform_guard test_platform_windows
python -m ruff check .
```

Полный прогон (Windows, без `test_error_reason` — он требует настоящего ключа
LLM в `pyatnitsa_settings.json`):

```bash
python -m unittest test_utils_regression test_scheduler test_llm_provider test_api \
  test_power test_screen_report test_launcher test_telegram test_asr \
  test_platform_paths test_platform_contract test_platform_guard test_platform_windows \
  test_music test_tts test_streaming test_updates test_scenarios test_local_engine
```

Проверить маркеры зависимостей без Linux-машины:

```bash
python - <<'PY'
from pip._vendor.packaging.requirements import Requirement
linux = {"sys_platform": "linux", "platform_system": "Linux", "os_name": "posix"}
for line in open("app/requirements.txt", encoding="utf-8"):
    line = line.split("#", 1)[0].strip()
    if line:
        req = Requirement(line)
        print(f"{req.name:32} linux={req.marker is None or req.marker.evaluate(linux)}")
PY
```

## Дистрибутивы: что значит «под все»

Порт опирается не на дистрибутив, а на общие слои: XDG (каталоги), D-Bus
(уведомления, logind), PipeWire/PulseAudio (звук), `/proc` и `/sys` (железо,
батарея, яркость). Всё это одинаково работает в Arch, Debian/Ubuntu, Fedora,
openSUSE — разница только в том, чем ставить пакеты и как их называть.

Поэтому:

* **код** пишется один на все дистрибутивы, без `if distro == ...`;
* **упаковка** — этап 8: `tar.gz` (любой дистрибутив), `.deb` для
  Debian/Ubuntu, `PKGBUILD` для Arch — все три через один `install.sh`, чтобы
  раскладка не расходилась. AppImage не делается: см. раздел «Упаковка»;
* **проверка** — на ubuntu-latest в CI (он же Debian-подобный) плюс ручной
  прогон на Arch: там самые свежие Python и PipeWire, поэтому Arch раньше всех
  показывает, что порт сломался на обновлении.

## Риски и что не проверено локально

* **Ни одна Linux-команда не запускалась на настоящем Linux.** Все адаптеры
  написаны и покрыты тестами на уровне контракта (что вернётся при отсутствии
  инструмента, что запишется в `.desktop`), но реальный `grim`, `pactl`,
  `wmctrl` в работе не проверены — проверять негде. Первый прогон на живой
  системе (Arch + Ubuntu) — обязательный шаг перед этапом 7.
* `ruff` на `main` падал на `E731` в `app/brain.py` (lambda вместо `def`), и это
  блокировало DoD «windows-latest зелёный» на любом этапе. Починено отдельным
  коммитом на ветке порта, поведение не менялось; в `main` правка попадёт при
  слиянии.
* `test_tts.ToneCacheTests.test_profile_change_clears_again` зависел от
  окружения: он полагался на активный голос из настроек, а у некоторых голосов
  каталога профиль тембра — `off`, и «смена на off» ничего не меняла. Тест
  теперь задаёт начальный профиль явно.
* `test_error_reason` требует настоящего ключа LLM из `pyatnitsa_settings.json`,
  поэтому в CI не запускается и в свежем worktree падает — это состояние
  окружения, а не логика.
* Колёса под Python 3.14 на Linux для `sherpa-onnx`, `piper-tts`, `av` — первый
  прогон `tests-linux` покажет. Если какое-то не собирается, это отдельная
  задача: пин версии или отложенный импорт, но не «убрать из requirements».
* `sounddevice` на Linux требует системный PortAudio (`libportaudio2`), а он —
  ещё и работающий звуковой сервер (PipeWire/PulseAudio). На headless-машине
  `import sounddevice` падает с `PortAudioError`; это учтено: `tts.py` и
  `speech.py` ловят не только `ImportError`, и приложение поднимается без звука,
  а озвучка уходит на `paplay`/`aplay`. Проверяется тестом
  `test_platform_imports.AudioUnavailableTests`.
* Реальный запуск `main.py` на Linux не проверялся: машины нет. Импорт ядра
  без Windows-пакетов уже проходит (`test_platform_imports`), настройки и данные
  уезжают в XDG (`test_platform_paths.ConfigPathsTests`), поэтому остаются
  этапы 7–8: UI (overlay, автозапуск) и упаковка.
