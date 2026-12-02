# Сборка установщика «Пятница 3.7»

Установщик автономный: Python 3.14, pip-пакеты, модель распознавания, голоса Piper,
рантайм Electron и портативный Node.js лежат внутри `.exe`. Пользователю не
нужны ни интернет, ни Python, ни Node.js — всё это ставится галочками.

Интернет нужен **только здесь**, на машине сборки, и только один раз — чтобы
скачать комплектующие.

---

## 0. Что должно быть на машине сборки

| Что | Зачем | Проверка |
|---|---|---|
| Inno Setup 6.3+ | компилятор `.iss` | `ISCC.exe` в `%LOCALAPPDATA%\Programs\Inno Setup 6\` |
| Python 3.10+ | `prepare_vendor.py`, `build_exe.py` | `python --version` |
| PyInstaller | пересборка `Пятница.exe` | `python -c "import PyInstaller"` |
| Node.js 20+ | **только** чтобы один раз скачать рантайм Electron | `node --version` |
| ~3 ГБ свободного места | комплектующие + скомпилированный установщик | |

Node.js нужен на этой машине ровно для одной операции — `npm install electron`,
чтобы получить `electron.exe`. У пользователя Node.js может не быть вовсе:
для запуска окна он не нужен, а для пересборки ставится отдельной галочкой
(портативная копия внутрь `{app}\tools\node`).

---

## 1. Структура папки `installer\`

```
installer\
├─ Pyatnitsa.iss              сам скрипт установщика
├─ prepare_vendor.py          наполняет app\ и vendor\ (запускать отсюда)
├─ BUILD.md                   этот файл
├─ RELEASE.md                 как выложить релиз на GitHub
├─ PITFALLS.md                подводные камни
│
├─ app\                       ФАЙЛЫ ПРОЕКТА (копия репозитория)
│  ├─ main.py, brain.py, ...  весь код
│  ├─ Пятница.exe             лаунчер (пересобрать! см. шаг 2)
│  ├─ LICENSE                 текст проприетарной лицензии
│  ├─ requirements.txt        список pip-зависимостей
│  ├─ pyatnitsa_settings.example.json
│  ├─ assets\icon.ico
│  └─ desktop\
│     ├─ package.json         нужен Electron'у (поле main)
│     └─ dist\                собранный JS окна (main/preload/renderer/shared)
│
├─ assets\icon.ico            иконка самого установщика (SetupIconFile)
│
├─ vendor\                    ВСЁ, ЧТО ПОПАДЁТ ВНУТРЬ .EXE
│  ├─ python-embed.zip        python-3.14.0-embed-amd64.zip        ~11 МБ
│  ├─ get-pip.py              bootstrap.pypa.io                    ~2,4 МБ
│  ├─ wheels\*.whl            все зависимости + pip/setuptools/wheel ~200 МБ
│  ├─ models\
│  │  └─ sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16\
│  │     (распакованная папка: encoder/decoder/joiner)             ~28 МБ
│  ├─ voices\
│  │  ├─ ru_RU-mari-medium.onnx                                   ~61 МБ
│  │  ├─ ru_RU-mari-medium.onnx.json
│  │  ├─ ru_RU-sova200-medium.onnx                                ~61 МБ
│  │  └─ ru_RU-sova200-medium.onnx.json
│  ├─ electron\
│  │  ├─ package.json         из npm-пакета electron
│  │  └─ dist\                electron.exe + locales + dll + resources ~250 МБ
│  └─ node\
│     └─ node-win-x64.zip     портативный Node.js 22 (плоский архив)  ~36 МБ
│
└─ output\                    сюда Inno кладёт готовый установщик
   └─ Pyatnitsa-3.7-x64-setup.exe
```

> `vendor\` в git не кладётся — около 700 МБ бинарников. Наполняется одной
> командой (шаг 3). Пока папка пуста, компиляция падает с человеческим
> сообщением, а не собирает пустышку: в `Pyatnitsa.iss` стоят проверки
> `#if !FileExists`.

### Что в репозитории есть, а чего нет

| Чего нет в git | Откуда взять | Правило в `.gitignore` |
|---|---|---|
| `vendor\` (122 МБ и больше) | `python prepare_vendor.py` — шаг 3 | `vendor/*`, кроме `vendor\README.txt` |
| `app\Пятница.exe` (8,2 МБ) | `python app\build_exe.py` — шаг 2, либо GitHub Releases | `*.exe` |
| `output\*.exe` (готовый установщик) | компиляция Inno — шаг 4 | `output/` |
| `app\data\` (модели распознавания, голоса, кэш) | скачиваются при первом запуске | `app/data/` |
| `app\pyatnitsa_settings.json` | создаётся при первом запуске из `pyatnitsa_settings.example.json` | `app/pyatnitsa_settings.json` |

После `git clone` проект **не запускается двойным щелчком** — сначала шаги 2 и 3.
Так и задумано: клон весит меньше 5 МБ вместо 130.

---

## 2. Обязательный патч лаунчера (один раз)

`Пятница.exe` ищет Python в таком порядке: `.venv` → обычные установки →
`PATH`. Про `runtime\python` он ничего не знает, поэтому в установке без
системного Python не запустится.

В `launcher.py`, в самом начале `python_candidates()`, добавьте:

```python
def python_candidates(root: Path):
    """Интерпретаторы в порядке предпочтения. Первым — без окна консоли."""
    # 0. Встроенный Python установщика: {app}\runtime\python.
    #    Он главнее всего остального: установщик ставит Пятницу на машины,
    #    где системного Python может не быть вовсе.
    for exe in ("pythonw.exe", "python.exe"):
        candidate = root / "runtime" / "python" / exe
        if candidate.exists():
            yield candidate

    # 1. Окружение самого проекта: там стоят vosk, piper и остальное.
    ...
```

Затем пересоберите лаунчер:

```bat
python build_exe.py
```

`Пятница.exe` в репозитории обновится. **Без этого шага установщик поставит
нерабочий ярлык** — на машине без системного Python ассистент не стартует.

`prepare_vendor.py` это проверяет: если `Пятница.exe` старше `launcher.py`
или в исходнике нет поиска `runtime\python`, он пишет предупреждение.

---

## 3. Наполнение `app\` и `vendor\`

```bat
cd installer
python prepare_vendor.py --repo ..\pyatnitsa-src
```

Скрипт делает восемь шагов и печатает, что получилось:

1. `app\` — копия проекта без `data\`, `.git`, `__pycache__`, `node_modules`;
   из `desktop\` берётся только `dist\` и `package.json` (исходники `src\`
   убраны намеренно: иначе `overlay.py` считает сборку устаревшей и зовёт npm).
2. `vendor\python-embed.zip` — embeddable Python 3.14 с python.org.
3. `vendor\get-pip.py`.
4. `vendor\wheels\` — **все** зависимости колёсами под cp314/win_amd64.
   Пакеты, которые публикуются только исходниками (`pyautogui`, `wikipedia`),
   скрипт собирает локально в `py3-none-any` — иначе на машине пользователя
   pip полез бы их компилировать.
5. `vendor\models\sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16\` — папка модели (архив .tar.bz2 скрипт
   распаковывает сам: Inno Setup bz2 не умеет, а папку копирует обычным [Files]).
6. `vendor\voices\` — качает голоса силами самого проекта (`voices.ensure`).
   Список задан в `VOICES` (`mari` — тот, которым Пятница говорит у владельца,
   и `sova200` — голос из шаблона настроек). Каждый голос — отдельная галочка
   установщика (`voices\mari`, `voices\sova200`), поэтому файлы лежат попарно.
   Добавить ещё голос: `--voice irina` (он тоже станет галочкой, но файл
   `[Files]` для него нужно дописать в `.iss`). Имя основного голоса должно
   совпадать с `#define AppVoice` — иначе компилятор остановится.
7. `vendor\electron\` — `package.json` + `dist\` из `desktop\node_modules\electron`.
8. `vendor\node\` — портативный Node.js 22 с nodejs.org. Официальный архив
   распаковывается в папку с версией, поэтому скрипт перепаковывает его
   «плоско»: `node.exe` и `npm.cmd` в корне `node-win-x64.zip`. Иначе Inno
   не смог бы распаковать архив прямо в `{app}\tools\node`.

Если шаг 7 не проходит, в `desktop\` не установлены пакеты Node:

```bat
cd ..\pyatnitsa-src\desktop
npm install
```

Проверить комплект, ничего не скачивая:

```bat
python prepare_vendor.py --check
```

Ожидаемый вывод в конце: «Комплект полный».

---

## 4. Компиляция

Двойной щелчок по `Pyatnitsa.iss` → **Compile**, либо из консоли:

```bat
"%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" Pyatnitsa.iss
```

Итог: `installer\output\Pyatnitsa-3.7-x64-setup.exe`.

Сжатие `lzma2/max` на 700 МБ занимает несколько минут. Готовый файл —
примерно 550–650 МБ (зависит от того, сколько голосов в `vendor\voices\`).

Если компилятор ругается `#error "Нет vendor\..."` — это не поломка, а
защита: не хватает комплектующей, вернитесь к шагу 3.

---

## 5. Проверка на чистой виртуалке

Это единственный тест, который что-то доказывает. На своей машине вы
проверите только то, что всё уже стоит.

1. Чистая Windows 10 или 11 x64 (VirtualBox / Hyper-V / VMware).
2. **Убедиться, что Python не установлен:**
   ```bat
   where python & where py & where pythonw
   ```
   Все три команды должны ответить «не найдено».
3. **Убедиться, что Node.js не установлен:** `where node` → не найдено.
4. **Отключить интернет:** в VirtualBox «Сеть → Отключить сетевой адаптер»,
   в Hyper-V — «Сетевой адаптер → Отключено». Не просто выключить Wi-Fi:
   нужно, чтобы не было ни одного интерфейса.
5. Скопировать установщик в ВМ (общая папка / ISO / флешка — до отключения сети).
6. Запустить. Проверить по списку:
   - [ ] Windows SmartScreen показал «Windows защитила ваш компьютер» —
         это нормально для неподписанного установщика: «Подробнее» →
         «Всё равно запустить».
   - [ ] **Запроса UAC нет** (установка идёт в `%LOCALAPPDATA%`).
   - [ ] Страница лицензии показывает полный текст, «Далее» недоступна,
         пока не выбрано «Я принимаю условия соглашения».
   - [ ] На странице компонентов семь галочек: «Ядро» и «Python» отмечены и
         не снимаются, остальные (распознавание, два голоса, окно, Node.js) снимаются.
   - [ ] Страница ключа Gemini: поле пустое, ссылка на AI Studio открывается
         (это единственное место, где нужен браузер; ключ можно пропустить).
   - [ ] Прогресс показывает шаги 1/10 … 10/10 (без Node.js — 1/9 … 9/9,
         без распознавания — на один меньше) и не висит.
   - [ ] Установка доходит до конца без ошибок.
7. **Проверить результат вручную:**
   ```bat
   type "%LOCALAPPDATA%\Pyatnitsa\data\install.log"
   ```
   Должно быть 9–10 шагов, в конце «установка завершена успешно», а в строке
   «компоненты:» — то, что было отмечено.
   ```bat
   "%LOCALAPPDATA%\Pyatnitsa\runtime\python\python.exe" -c "import sherpa_onnx, piper, numpy; print('ok')"
   "%LOCALAPPDATA%\Pyatnitsa\tools\node\node.exe" --version
   ```
   Первая команда печатает `ok`, вторая — `v22.x`.
8. Запустить с ярлыка на рабочем столе. Ожидаемо: появляется окно Пятницы,
   значок в трее, на «Пятница» она откликается. Распознавание и озвучка
   работают **без интернета**; ответы «мозга» — только с ключом Gemini.
9. Удалить через «Параметры → Приложения». Проверить, что папка исчезла
   (кроме `data\` и `pyatnitsa_settings.json`, если согласились сохранить данные).

### Проверка галочек (второй прогон)

Поставьте поверх, сняв «Окно» и «Node.js»:

```bat
Pyatnitsa-3.7-x64-setup.exe /S /COMPONENTS="core,python,asr,voices\mari"
```

Ожидаемо: `%LOCALAPPDATA%\Pyatnitsa\desktop\node_modules` и `tools\node`
отсутствуют, `data\voices\ru_RU-mari-medium.onnx` на месте, в
`data\install.log` — «окно не выбрано» и «Node.js не выбран». Ассистент
запускается и отвечает голосом, окна нет — это штатное поведение.

### Если что-то не так

| Симптом | Где смотреть |
|---|---|
| Установка падает на шаге 3–4 | `data\install.log`: там весь вывод pip |
| «Не удалось распаковать встроенный Python» | `tar.exe` отсутствует? Проверьте `C:\Windows\System32\tar.exe` |
| Окно не открывается, голос работает | `data\pyatnitsa.log`, `data\launcher.log` |
| Ничего не происходит по ярлыку | `Пятница.exe` собран из старого `launcher.py` (шаг 2) |
| Пятница молчит | `data\voices\*.onnx` на месте? Голос скачан? |

---

## 6. Почему `%LOCALAPPDATA%`, а не `Program Files`

`DefaultDirName={localappdata}\Pyatnitsa`, `PrivilegesRequired=lowest`.

1. **Права записи.** Установщик сам делает `pip install` внутрь
   `runtime\python`, а `data\` (модели, кэш озвучки, логи) пишется при каждом
   запуске. В `Program Files` это требовало бы прав администратора не только
   при установке, но и при каждом старте ассистента.
2. **Нет UAC.** `lowest` = ни одного запроса прав. Для пользователя, который
   «просто кликает Далее», это важно: одно окно меньше — одна причина
   закрыть установщик.
3. **Не ломается на машинах с политиками**, запрещающими запись в
   `Program Files` (частая история на рабочих ноутбуках).

Минус: установка только для текущего пользователя, при удалении остаётся
`data\` (по согласию). Для домашней машины это ровно то, что нужно.

---

## 7. Почему в установщике Electron, а не только `desktop\dist`

`desktop\dist` — это **скомпилированный JavaScript**, а не приложение.
`overlay.py` запускает `desktop\node_modules\electron\dist\electron.exe` с
параметром `.` и ждёт, что рядом лежит `package.json`. То есть для окна нужен
бинарник Chromium — сам по себе `dist\` не запускается.

Поэтому в `vendor\electron\` кладётся содержимое npm-пакета `electron`
(`package.json` + `dist\`). После установки это оказывается ровно там, где
его ищет `overlay.py`:

```
{app}\desktop\node_modules\electron\dist\electron.exe
{app}\desktop\package.json          ← поле "main": "dist/main/main.js"
{app}\desktop\dist\main\main.js
```

Node.js для **запуска** окна не нужен: `electron.exe` — самостоятельный
рантайм, а зависимостей у приложения нет (`"dependencies": {}` в
`package.json`, в `dist\main\*.js` только `electron` и встроенные модули
`node:*`).

Портативный Node.js в установщике — отдельная галочка. Он нужен, если
пользователь захочет пересобрать окно (`npm install` / `npm run build`):
`overlay.py` ищет `node.exe` сначала в `{app}\tools\node`, потом в PATH и
стандартных местах установки. Без галочки окно работает, пересборка — нет.
