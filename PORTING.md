# Портирование «Пятницы» на Linux

Цель — та же Пятница, те же команды и голос, но на Linux. Стратегия простая и
скучная: **сначала Windows, потом Linux**. Фича делается и проверяется на
windows-latest, и только потом переводится на Linux по фиксированному порядку.
Так не бывает состояния «сломали Windows, чтобы починить Linux».

## Правило закрытия этапа

Следующий этап не начинается, пока предыдущий не закрыт в CI **обеих** ОС:
`windows-latest` (ruff + все тесты) и `ubuntu-latest` (платформенные тесты).
«Работает у меня» этап не закрывает — только зелёный CI.

## Таблица этапов

| Этап | Модуль | Контракт | Windows | Linux | Тесты | Статус |
|---|---|---|---|---|---|---|
| 0. Фундамент | `app/platform_layer/` (`base`, `paths`, `windows/`, `linux/`, `stub`), `requirements.txt`, `ci.yml` | `Paths`, `Apps`, `Media`, `Power`, `Notify`, `Clipboard`, `Ocr`, `TtsPlayback` — по существующим операциям | адаптеры-делегаты в `Actions`/`tts`/`vision`; поведение не изменилось | пути XDG работают по-настоящему; остальные группы — заглушки `NotImplementedError` | `test_platform_paths`, `test_platform_contract`, `test_platform_guard` | закрыт: CI обеих ОС зелёный |
| 1. Контракты и перенос WinAPI | `actions/system.py`, `actions/media.py`, `actions/apps.py`, `platform_layer/windows/` | `Power`, `Media.volume/media_key`, `Notify`, `Apps.open_path/open_uri` | питание, громкость, медиа-клавиши, уведомления, открытие файлов и URI — в адаптере; команды и ответы те же | те же группы — заглушки `NotImplementedError` | `test_platform_windows` (18 тестов), `test_power`, `test_screen_report` | в работе: перенесена половина; осталось — окна и железо, OCR, TTS, лаунчер, ярлыки |
| 2. Ссылки, файлы, приложения, уведомления | `actions/apps.py`, `actions/system.py` (`notify`, `open_settings`), `make_shortcut.py` | `Apps`, `Notify` | `os.startfile`, меню «Пуск», PowerShell-уведомление — в адаптере | `xdg-open`, `.desktop`-файлы, `notify-send` через D-Bus | `test_platform_apps` (новый), guard | не начат |
| 3. Буфер обмена, скриншоты, OCR | `actions/media.py`, `vision.py` | `Clipboard`, `Media.screenshot`, `Ocr` | `pyperclip`, `ImageGrab`, `winrt` OCR — в адаптере | `wl-clipboard`/`xclip`, `grim`/`import`, `tesseract` | `test_platform_clipboard`, `test_platform_ocr` (новые) | не начат |
| 4. Громкость, медиа-клавиши, яркость | `actions/system.py`, `actions/media.py` | `Media.volume/brightness/media_key` | `pycaw`, `keybd_event`, `screen-brightness-control` — в адаптере | `pactl`/`wpctl`, `brightnessctl`, `playerctl` | `test_platform_media` (новый) | не начат |
| 5. Питание и сессия | `actions/system.py` | `Power` | `LockWorkStation`, `shutdown.exe`, `SetSuspendState`, `GetSystemPowerStatus` — в адаптере | `loginctl lock-session/suspend`, `systemctl poweroff`, `/sys/class/power_supply` | `test_platform_power` (новый) | не начат |
| 6. TTS-плейбек и настройки | `tts.py`, `config.py`, `pyatnitsa_settings.json` | `TtsPlayback`, `Paths` | MCI/`winsound` уезжают в адаптер; реестр → JSON | `sounddevice` + PipeWire/PulseAudio; JSON в `~/.config/pyatnitsa` | `test_tts`, `test_platform_settings` (новый) | не начат |
| 7. UI: overlay, лаунчер, автозапуск | `overlay.py`, `launcher.py`, `desktop/` | — (UI вне контрактов) | `setShape`, `MessageBoxW` — в адаптере | Electron без `setShape` (прозрачное окно), `.desktop`-автозапуск | ручная проверка + `test_launcher` | не начат |
| 8. Упаковка | `build_exe.py`, `Pyatnitsa.iss`, новый `packaging/` | — | PyInstaller + Inno Setup, как сейчас | PyInstaller + AppImage (универсально), `.deb`, `tar.gz`, `PKGBUILD` для Arch | сборка в CI, smoke-запуск | не начат |

## Этап 0: что сделано

Пакет `app/platform_layer/`:

```
app/platform_layer/
├── __init__.py          get_platform(), reset_platform(), выбор по sys.platform
├── base.py              Protocol-контракты групп + Platform
├── paths.py             %APPDATA% / XDG, AppDirs с ensure_dirs()
├── stub.py              рабочая заглушка для тестов и незнакомых ОС
├── windows/
│   ├── __init__.py      build_platform()
│   ├── _actions.py      один общий экземпляр Actions
│   ├── apps.py          launch, open_path, open_url, open_app, open_terminal,
│   │                    open_settings, open_common_folder, find_shortcut
│   ├── media.py         screenshot, media_key, volume, brightness
│   ├── power.py         lock_screen, shutdown, reboot, cancel_shutdown,
│   │                    sleep_mode, monitor_off, battery
│   ├── notify.py        notify
│   ├── clipboard.py     get, set, raw
│   ├── ocr.py           recognize (Windows.Media.Ocr)
│   └── tts_playback.py  play, stop
└── linux/
    ├── __init__.py      build_platform()
    ├── _stub.py         общая часть заглушек
    └── apps.py, media.py, power.py, notify.py, clipboard.py, ocr.py, tts_playback.py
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
* **Адаптеры ничего не переписывают.** Каждый метод зовёт существующую функцию
  (`Actions.open_path`, `tts.play_audio_file`, `Vision._ocr_windows`). Этап 0
  не меняет поведение Windows-версии — это его главное требование.
* **Заглушки Linux падают, а не молчат.** Молчаливый no-op опаснее ошибки:
  ассистент ответил бы «готово», ничего не сделав.
* **Пути на Linux — не заглушка.** XDG — это переменные окружения, а не
  системный API, поэтому этап 0 уже даёт Linux рабочие каталоги настроек и кэша.

Пути:

| | Windows | Linux |
|---|---|---|
| Настройки | `%APPDATA%\Pyatnitsa` | `$XDG_CONFIG_HOME/pyatnitsa` (fallback `~/.config/pyatnitsa`) |
| Данные | `%LOCALAPPDATA%\Pyatnitsa` | `$XDG_DATA_HOME/pyatnitsa` (fallback `~/.local/share/pyatnitsa`) |
| Кэш | `%LOCALAPPDATA%\Pyatnitsa\cache` | `$XDG_CACHE_HOME/pyatnitsa` (fallback `~/.cache/pyatnitsa`) |

Пустая переменная считается незаданной, относительный путь — недопустимым
(так требует спецификация XDG). Существующие пути в `config.py` пока **не**
переключены: это этап 6, вместе с переносом настроек из реестра в JSON.

Guard-тест `test_platform_guard` сканирует `app/` по AST и падает, если
`ctypes.windll`, `win32gui`, `win32con`, `winreg`, `winrt`, `pycaw`, `comtypes`,
`os.startfile` или `winsound` встречаются вне `app/platform_layer/windows/`.
Строки и комментарии не считаются: в проекте много текста вида
«pip install pywin32» и ключей `"winrt.windows.media.ocr"`.

Нарушения, доставшиеся от Windows-версии, перечислены в `ALLOWED_LEGACY`
(`test_platform_guard.py`) с этапом переноса:

| Файл | Что нарушает | Уедет на этапе |
|---|---|---|
| `actions/system.py` | `win32gui`, `winreg`, `ctypes.windll` — окна, железо | 5, 7 |
| `pyatnitsa_core.py` | `win32api`, `SetConsoleTitleW` | 1 |
| `make_shortcut.py` | `win32com` | 2 |
| `vision.py` | `winrt` | 3 |
| `tts.py` | `winsound`, MCI | 6 |
| `launcher.py` | `MessageBoxW` | 7 |

Список обязан только сокращаться. Новый файл с WinAPI вне `windows/` валит
тест сразу; запись, которая больше не нужна, — тоже (`test_allowlist_is_honest`).

## Этап 1: что уже перенесено

Половина этапа 1 закрыта — та, что не требует новых контрактов:

| Что | Было | Стало |
|---|---|---|
| Питание: блокировка, выключение, перезагрузка, отмена, сон, экран, батарея | `actions/system.py` | `platform_layer/windows/power.py` |
| Громкость (pycaw/comtypes) | `actions/system.py` | `platform_layer/windows/media.py` |
| Медиа-клавиши (`keybd_event`) | `actions/media.py` | `platform_layer/windows/media.py` |
| Уведомления (PowerShell + NotifyIcon) | `actions/system.py` | `platform_layer/windows/notify.py` |
| Открытие файлов (`os.startfile`) | `actions/apps.py` | `platform_layer/windows/apps.py` |
| Открытие URI (`ms-settings:`, `tg://`) | `actions/system.py`, `actions/apps.py` | `platform_layer/windows/apps.py` (`open_uri`) |

`Actions` остались тонкими: три строки с `platform_call`/`platform_flag` из
`actions/platform_bridge.py`. Обёртки нужны ради Linux — заглушка бросает
`NotImplementedError`, и ассистент должен это произнести, а не упасть.

Файлы `actions/apps.py` и `actions/media.py` из allowlist убраны: WinAPI в них
больше нет. Осталось на этап 1: окна и железо в `actions/system.py`, заголовок
консоли в `pyatnitsa_core.py`, OCR в `vision.py`, MCI/winsound в `tts.py`,
`MessageBoxW` в `launcher.py`, ярлыки в `make_shortcut.py`.

## Что этап 0 сознательно не делает

* не переключает `config.py` на новый слой путей;
* не трогает `actions/*.py`, `tts.py`, `vision.py` — поведение Windows-версии
  остаётся байт в байт;
* не запускает старые тесты на Linux (они Windows-зависимы — этап 1);
* не добавляет Linux-реализаций, кроме путей.

## CI

* `lint` — ruff на windows-latest (как было);
* `tests` — все существующие тесты на windows-latest (как было);
* `tests-linux` — ubuntu-latest, Python 3.14, `pip install -r app/requirements.txt`,
  затем из `app/`: `python -m unittest -v test_platform_paths test_platform_contract test_platform_guard test_platform_windows`.
  Первый прогон (12.12.2026) — зелёный за 38 с: маркеры PEP 508 действительно
  пропускают Windows-пакеты, платформенные тесты проходят на Linux.

Windows-only пакеты в `requirements.txt` помечены `; sys_platform == "win32"`
(pywin32, pycaw, comtypes, семь `winrt-*`). На Linux pip их пропускает —
установка не падает на пакетах, у которых нет колёс под Linux.

## Как проверить локально

```bash
cd app
python -m unittest -v test_platform_paths test_platform_contract test_platform_guard test_platform_windows
python -m ruff check .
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
(уведомления, logind), PipeWire/PulseAudio (звук), `/sys` (батарея, яркость).
Всё это одинаково работает в Arch, Debian/Ubuntu, Fedora, openSUSE — разница
только в том, чем ставить пакеты и как их называть.

Поэтому:

* **код** пишется один на все дистрибутивы, без `if distro == ...`;
* **упаковка** — этап 8: AppImage (универсальный, работает везде), `.deb` для
  Debian/Ubuntu, `tar.gz` как запасной вариант, `PKGBUILD` для Arch;
* **проверка** — на ubuntu-latest в CI (он же Debian-подобный) плюс ручной
  прогон на Arch: там самые свежие Python и PipeWire, поэтому Arch раньше всех
  показывает, что порт сломался на обновлении.

## Риски и что не проверено локально

* `ruff` на `main` падал на `E731` в `app/brain.py` (lambda вместо `def`), и это
  блокировало DoD «windows-latest зелёный» на любом этапе. Починено отдельным
  коммитом на ветке порта, поведение не менялось; в `main` правка попадёт при
  слиянии.
* Колёса под Python 3.14 на Linux для `sherpa-onnx`, `piper-tts`, `av` — первый
  прогон `tests-linux` покажет. Если какое-то не собирается, это отдельная
  задача: пин версии или отложенный импорт, но не «убрать из requirements».
* `sounddevice` на Linux требует системный PortAudio (`libportaudio2`). Для
  платформенных тестов он не нужен: они не импортируют `tts`. Если понадобится
  на следующих этапах — добавляется `apt-get install -y libportaudio2`.
* Реальный запуск на Linux пока невозможен: `main.py` тянет `config`, `actions`,
  `tts`, а они Windows-зависимы. Это и есть содержание этапов 1–7.
