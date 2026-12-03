; ============================================================================
;  Пятница 4.0 — установщик «всё внутри» с выбором компонентов (offline)
; ============================================================================
;
;  Идея: пользователь дважды щёлкает по установщику, принимает лицензию,
;  галочками отмечает, что ему нужно, и получает работающего ассистента.
;  Ни одного сетевого запроса: Python, pip-пакеты, модель распознавания, голоса Piper,
;  Electron-окно и Node.js лежат внутри установщика.
;
;  Компоненты (страница «Выборочная установка»):
;    core      — код, лаунчер, ярлыки                 (обязательно)
;    python    — встроенный Python 3.14 + библиотеки  (обязательно)
;    asr       — модель распознавания речи (Sherpa-ONNX Zipformer Streaming)
;    voices    — голоса Piper, по галочке на голос
;    electron  — окно ассистента
;    node      — портативный Node.js (пересборка окна)
;
;  Сборка:   ISCC.exe Pyatnitsa.iss        (или Compile в Inno Setup Compiler)
;  Подготовка файлов: python prepare_vendor.py   (см. BUILD.md)
;
;  Структура папки installer\ (всё это должно существовать ДО компиляции):
;    Pyatnitsa.iss
;    app\                          файлы проекта (код, Пятница.exe, desktop\dist, LICENSE)
;    assets\icon.ico               иконка установщика
;    vendor\python-embed.zip       python-3.14-embed-amd64.zip с python.org
;    vendor\get-pip.py             bootstrap.pypa.io/get-pip.py
;    vendor\wheels\                все .whl (pip download -r requirements.txt)
;    vendor\models\sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16\
;    vendor\voices\                ru_RU-<голос>-medium.onnx + .onnx.json (mari, sova200)
;    vendor\electron\              package.json + dist\ от npm-пакета electron
;    vendor\node\node-win-x64.zip  портативный Node.js (плоский архив)
;    output\                       сюда ляжет готовый установщик
;
;  Требуется Inno Setup 6.3 или новее (проверено на 6.7.3).
; ============================================================================

#define MyAppName "Пятница"
#define MyAppVersion "4.0"
#define MyAppPublisher "Dimonpekimon"
#define MyAppURL "https://github.com/Dimonpekimon/Pyatnitsa-Vosk"
#define MyExeName "Пятница.exe"

; ---------------------------------------------------------------------------
;  Голос Piper, который получает свежая установка.
;
;  Должен совпадать с тем, что prepare_vendor.py положил в vendor\voices\
;  (ключ --voice). У владельца проекта Пятница говорит голосом mari — именно
;  он прописывается в настройки при установке. Шаблон настроек обещает
;  sova200, поэтому одно только копирование файлов голос бы не вернуло:
;  PIPER_VOICE всё равно остался бы чужим. См. WriteSettings.
; ---------------------------------------------------------------------------
#define AppVoice "mari"

; ---------------------------------------------------------------------------
;  Проверки на этапе компиляции: без этих файлов установщик бессмысленен.
;  Сообщения специально человеческие — их увидит разработчик, а не пользователь.
; ---------------------------------------------------------------------------
#if !FileExists("app\LICENSE")
  #error "Нет файла app\LICENSE — положите туда текст проприетарной лицензии."
#endif
#if !FileExists("app\main.py")
  #error "Нет app\main.py — сначала запустите prepare_vendor.bat (он наполнит app\)."
#endif
#if !FileExists("app\" + MyExeName)
  #error "Нет app\Пятница.exe — соберите лаунчер: python build_exe.py"
#endif
#if !FileExists("vendor\python-embed.zip")
  #error "Нет vendor\python-embed.zip — скачайте python-3.14-embed-amd64.zip с python.org."
#endif
#if !FileExists("vendor\get-pip.py")
  #error "Нет vendor\get-pip.py — скачайте с https://bootstrap.pypa.io/get-pip.py"
#endif
#if !FileExists("vendor\models\sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16\encoder.int8.onnx")
  #error "Нет vendor\models\sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16 — запустите python prepare_vendor.py"
#endif
#if !FileExists("vendor\voices\ru_RU-" + AppVoice + "-medium.onnx")
  #error "Нет голоса AppVoice в vendor\voices — запустите python prepare_vendor.py"
#endif
#if !FileExists("vendor\voices\ru_RU-sova200-medium.onnx")
  #error "Нет второго голоса sova200 в vendor\voices — запустите python prepare_vendor.py"
#endif
#if !FileExists("vendor\electron\dist\electron.exe")
  #error "Нет vendor\electron\dist\electron.exe — окно не запустится без Node.js."
#endif
#if !FileExists("vendor\node\node-win-x64.zip")
  #error "Нет vendor\node\node-win-x64.zip — запустите python prepare_vendor.py"
#endif

[Setup]
; AppId — постоянный идентификатор продукта. НЕ меняйте между версиями,
; иначе новая версия встанет рядом со старой, а не обновится поверх.
AppId={{8F3C2A14-7B6E-4D2A-9C1F-5E7A9D3B6C21}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
AppUpdatesURL={#MyAppURL}/releases

; --- Куда ставим -----------------------------------------------------------
;  %LOCALAPPDATA%\Pyatnitsa, а не Program Files. Причины:
;   1. embedded Python ставит пакеты сам (pip install пишет внутрь runtime\),
;      а data\ (модели, кэш озвучки, логи) пишется при каждом запуске.
;      В Program Files для этого нужны права администратора — и не только
;      при установке, но и при каждом запуске ассистента.
;   2. PrivilegesRequired=lowest => НЕТ запроса UAC вообще. Для «тупого»
;      пользователя это важнее, чем «красивая» папка: одно окно меньше.
;   3. Установка per-user не ломается на машинах с политиками, запрещающими
;      запись в Program Files.
;  Минус: ассистент ставится только для текущего пользователя. Для домашней
;  машины это ровно то, что нужно.
DefaultDirName={localappdata}\Pyatnitsa
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
DisableDirPage=no
AllowUNCPath=no

; --- Права ----------------------------------------------------------------
;  lowest = без UAC. См. комментарий выше.
PrivilegesRequired=lowest
UsedUserAreasWarning=no

; --- Платформа ------------------------------------------------------------
;  Windows 10/11 x64. Встроенный Python и Electron — 64-битные.
MinVersion=10.0
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

; --- Лицензия -------------------------------------------------------------
;  Файл показывается на отдельной странице мастера; Inno сам блокирует
;  «Далее», пока не выбрано «Я принимаю условия соглашения».
LicenseFile=app\LICENSE

; --- Внешний вид ----------------------------------------------------------
WizardStyle=modern
SetupIconFile=assets\icon.ico
UninstallDisplayIcon={app}\assets\icon.ico
UninstallDisplayName={#MyAppName} {#MyAppVersion}
DisableWelcomePage=no

; --- Сборка ---------------------------------------------------------------
;  lzma2/max даёт максимальное сжатие без запредельного времени компиляции.
;  Готовый установщик ожидается 200–400 МБ — это нормально, внутри лежит
;  Electron (~250 МБ в распакованном виде) и модель распознавания.
Compression=lzma2/max
SolidCompression=yes
OutputDir=output
OutputBaseFilename=Pyatnitsa-{#MyAppVersion}-x64-setup
SetupLogging=yes
; Закрывать работающую Пятницу перед обновлением (файлы заняты).
CloseApplications=yes
RestartApplications=no
CloseApplicationsFilter=*.exe,*.dll,*.py
VersionInfoVersion=4.0.0.0
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription={#MyAppName} — установщик (всё внутри, offline)
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion=4.0.0.0
VersionInfoCopyright=Copyright (c) 2026 {#MyAppPublisher}

[Languages]
; Русский интерфейс целиком: кнопки, подсказки, сообщения об ошибках Inno.
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Types]
; Два готовых набора плюс выборочная установка. Флаг iscustom обязателен:
; без него Inno игнорирует и страницу галочек, и ключ /COMPONENTS в тихой
; установке (проверено: с ним /COMPONENTS работает, без него ставится всё).
Name: "full"; Description: "Полная установка: окно, Node.js и два голоса (~1,1 ГБ)"
Name: "compact"; Description: "Компактная: без окна, Node.js и второго голоса (~600 МБ)"
Name: "custom"; Description: "Выборочная установка — отметить нужное галочками"; Flags: iscustom

[Components]
; core и python помечены fixed: без них установка бессмысленна (ассистенту
; нечем работать). Остальное — настоящие галочки.
;
; ВАЖНО: если снять «Окно», ассистент останется голосовым (окно не запустится,
; но команды и озвучка работают). Если снять голоса — Пятница скачает голос
; при первом запуске (нужен интернет). Если снять распознавание — голосовой
; ввод не заработает. Всё это пишется в data\install.log.
Name: "core"; Description: "Ядро Пятницы: код, лаунчер, ярлыки"; Types: full compact custom; Flags: fixed
Name: "python"; Description: "Встроенный Python 3.14 и библиотеки проекта (обязательно)"; Types: full compact custom; Flags: fixed
Name: "asr"; Description: "Распознавание речи: Sherpa-ONNX Zipformer, русский (~25 МБ)"; Types: full compact custom
Name: "voices"; Description: "Голоса Piper для озвучки"; Types: full compact custom
Name: "voices\mari"; Description: "Голос «Мари» — женский, основной (~61 МБ)"; Types: full compact custom
Name: "voices\sova200"; Description: "Голос «Сова» — женский, запасной (~61 МБ)"; Types: full custom
Name: "electron"; Description: "Окно ассистента на Electron (~250 МБ)"; Types: full custom
Name: "node"; Description: "Node.js 22 — чтобы пересобирать окно (~36 МБ)"; Types: full custom

[Tasks]
; Единственный необязательный пункт — ярлык на рабочем столе (по умолчанию включён).
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
; --- Код проекта ----------------------------------------------------------
; Всё, что prepare_vendor.bat положил в app\. Исключения — на случай, если
; папку собирали руками: данные пользователя, git, кэш, виртуальные окружения.
Source: "app\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Components: core; Excludes: "*.pyc,*.log,*.bak,*.bak-*,pyatnitsa_settings.json,__pycache__\*,data\*,data\*/*,.git\*,.git\*/*,.venv\*,venv\*,env\*,build\*,build\*/*,node_modules\*,node_modules\*/*,desktop\node_modules\*,desktop\node_modules\*/*"
; LICENSE из app\ попадает в {app}\LICENSE этим же правилом — отдельная запись
; не нужна (иначе Inno предупредит о дубликате). Текст лицензии в установщике
; берётся из [Setup] LicenseFile=app\LICENSE.

; --- Electron: готовое окно без Node.js -----------------------------------
; npm-пакет electron — это, по сути, готовый electron.exe + ресурсы.
; Кладём его как {app}\desktop\node_modules\electron: именно там его ищет
; overlay.py (electron_path()). Ставится только если отмечена галочка «Окно».
Source: "vendor\electron\*"; DestDir: "{app}\desktop\node_modules\electron"; Flags: ignoreversion recursesubdirs createallsubdirs; Components: electron

; --- Голоса Piper ---------------------------------------------------------
; По записи на голос: снятая галочка = файла нет, и приложение либо молчит,
; либо скачивает голос само (voices.ensure).
Source: "vendor\voices\ru_RU-mari-medium.onnx"; DestDir: "{app}\data\voices"; Flags: ignoreversion; Components: voices\mari
Source: "vendor\voices\ru_RU-mari-medium.onnx.json"; DestDir: "{app}\data\voices"; Flags: ignoreversion; Components: voices\mari
Source: "vendor\voices\ru_RU-sova200-medium.onnx"; DestDir: "{app}\data\voices"; Flags: ignoreversion; Components: voices\sova200
Source: "vendor\voices\ru_RU-sova200-medium.onnx.json"; DestDir: "{app}\data\voices"; Flags: ignoreversion; Components: voices\sova200

; --- pip: установщик pip внутри встроенного Python -------------------------
Source: "vendor\get-pip.py"; DestDir: "{app}\runtime"; Flags: ignoreversion; Components: python

; --- Колёса pip: во временную папку ---------------------------------------
; Ставим из {tmp}, а не из {app}: после установки 200 МБ колёс пользователю
; не нужны, а место на диске у людей бывает разным. Inno сам чистит {tmp}.
Source: "vendor\wheels\*"; DestDir: "{tmp}\wheels"; Flags: ignoreversion recursesubdirs createallsubdirs; Components: python

; --- Архивы, которые распаковываются кодом --------------------------------
; dontcopy = файл лежит внутри установщика, но на диск попадает только когда
; его явно попросят через ExtractTemporaryFile (см. [Code]). Поэтому
; ExtractTemporaryFile вызывается ТОЛЬКО для выбранных компонентов.
Source: "vendor\python-embed.zip"; DestDir: "{tmp}"; Flags: dontcopy; Components: python
Source: "vendor\models\sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16\*"; DestDir: "{app}\data\models\sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16"; Flags: ignoreversion recursesubdirs createallsubdirs; Components: asr
Source: "vendor\node\node-win-x64.zip"; DestDir: "{tmp}"; Flags: dontcopy; Components: node

[Icons]
; Ярлыки ведут на Пятница.exe — лаунчер сам находит встроенный Python
; в runtime\python и запускает main.py --background без консоли.
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\assets\icon.ico"
Name: "{group}\Удалить Пятницу"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\assets\icon.ico"; Tasks: desktopicon

[Run]
; Флажок «Запустить Пятница» на последней странице. skipifsilent — при
; тихой установке ничего не запускаем.
Filename: "{app}\{#MyExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent

[Registry]
; Немного служебной информации для диагностики и для будущих обновлений.
Root: HKCU; Subkey: "Software\{#MyAppPublisher}\Pyatnitsa"; ValueType: string; ValueName: "InstallPath"; ValueData: "{app}"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\{#MyAppPublisher}\Pyatnitsa"; ValueType: string; ValueName: "Version"; ValueData: "{#MyAppVersion}"
Root: HKCU; Subkey: "Software\{#MyAppPublisher}\Pyatnitsa"; ValueType: string; ValueName: "InstallLog"; ValueData: "{app}\data\install.log"

[UninstallDelete]
; То, чего нет в списке установленных файлов: распакованный Python, колеса,
; кэш. Данные пользователя (data\) удаляются только с его согласия — см.
; CurUninstallStepChanged в [Code].
Type: filesandordirs; Name: "{app}\runtime"
Type: filesandordirs; Name: "{app}\desktop\node_modules"
Type: filesandordirs; Name: "{app}\desktop\dist"
Type: filesandordirs; Name: "{app}\tools"
Type: files; Name: "{app}\data\install.log"
Type: dirifempty; Name: "{app}"

[Code]
const
  NL = #13#10;
  PY_DIR = '\runtime\python';

var
  ApiKeyPage: TInputQueryWizardPage;
  ApiKeyLink: TNewStaticText;
  ProgressPage: TOutputProgressWizardPage;
  PipFailed: Boolean;
  StepNo: Integer;
  StepTotal: Integer;

{ ==========================================================================
  ЖУРНАЛ УСТАНОВКИ
  Пишем каждый шаг в data\install.log рядом с программой. Если что-то
  упало — этот файл единственный источник правды: окно установщика он
  закроет, а лог останется. Дублируем в штатный лог Inno через Log().
  ========================================================================== }

procedure AddLog(const Line: String);
var
  Path, Text: String;
begin
  Log(Line);                                   { штатный лог Inno Setup }
  Path := ExpandConstant('{app}\data\install.log');
  ForceDirectories(ExpandConstant('{app}\data'));
  Text := GetDateTimeString('yyyy-mm-dd hh:nn:ss', '-', ':') + '  ' + Line + NL;
  { Append=True. Если файл недоступен — не падаем: лог не важнее установки. }
  if not SaveStringToFile(Path, Text, True) then
    Log('ВНИМАНИЕ: не удалось записать ' + Path);
end;

{ ==========================================================================
  ПРОГРЕСС
  Одна страница TOutputProgressWizardPage, содержимое которой меняется на
  каждом шаге. Пользователь видит, что установщик жив, и не закрывает окно.
  ========================================================================== }

procedure Step(const Title: String; Percent: Integer);
begin
  Inc(StepNo);
  if ProgressPage <> nil then
  begin
    ProgressPage.SetText(Title, Format('Шаг %d из %d', [StepNo, StepTotal]));
    ProgressPage.SetProgress(Percent, 100);
  end;
  AddLog('ШАГ ' + IntToStr(StepNo) + '/' + IntToStr(StepTotal) + ': ' + Title);
  { Даём окну перерисоваться перед долгой операцией. }
  Sleep(120);
end;

{ ==========================================================================
  ЗАПУСК ВНЕШНИХ КОМАНД
  Всё через cmd.exe: нужен вывод в файл лога. Кавычки: конструкция
  /c ""exe" args >> "log" 2>&1" — единственная надёжная для путей с пробелами.
  ========================================================================== }

function RunLogged(const Exe, Args, WorkDir, LogPath: String): Integer;
var
  CmdLine: String;
  Code: Integer;
begin
  CmdLine := '/c ""' + Exe + '" ' + Args + ' >> "' + LogPath + '" 2>&1"';
  if not Exec(ExpandConstant('{cmd}'), CmdLine, WorkDir, SW_HIDE,
              ewWaitUntilTerminated, Code) then
  begin
    AddLog('ОШИБКА: не удалось запустить ' + Exe);
    Result := -1;
    Exit;
  end;
  Result := Code;
end;

{ ==========================================================================
  РАСПАКОВКА ZIP
  В Inno Setup 6 нет встроенного unzip, а тянуть DLL не хочется: установщик
  должен быть автономным. Используем tar.exe из Windows 10 1803+/11 — он
  понимает zip и не требует прав. Если tar отсутствует или упал (бывает на
  урезанных сборках Windows), пробуем PowerShell Expand-Archive.
  Оба варианта работают БЕЗ интернета.
  ========================================================================== }

function ExtractZip(const ZipPath, DestDir: String): Boolean;
var
  Code: Integer;
  Params: String;
begin
  Result := False;
  if not FileExists(ZipPath) then
  begin
    AddLog('ОШИБКА: архив не найден: ' + ZipPath);
    Exit;
  end;
  ForceDirectories(DestDir);

  { Вариант 1: tar.exe (System32). }
  Params := '-xf "' + ZipPath + '" -C "' + DestDir + '"';
  if Exec(ExpandConstant('{sys}\tar.exe'), Params, DestDir, SW_HIDE,
          ewWaitUntilTerminated, Code) then
    if Code = 0 then
    begin
      AddLog('распаковано tar.exe: ' + ExtractFileName(ZipPath));
      Result := True;
      Exit;
    end;
  AddLog('tar.exe не справился (код ' + IntToStr(Code) + '), пробую PowerShell');

  { Вариант 2: PowerShell. Кавычки внутри команды — через #39 (апостроф),
    чтобы не путаться с экранированием в Pascal Script. }
  Params := '-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command ' +
            '"Expand-Archive -LiteralPath ' + #39 + ZipPath + #39 +
            ' -DestinationPath ' + #39 + DestDir + #39 + ' -Force"';
  if Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
          Params, DestDir, SW_HIDE, ewWaitUntilTerminated, Code) then
    Result := (Code = 0);

  if Result then
    AddLog('распаковано PowerShell: ' + ExtractFileName(ZipPath))
  else
    AddLog('ОШИБКА: не удалось распаковать ' + ZipPath);
end;

{ ==========================================================================
  НАСТРОЙКА EMBEDDED PYTHON
  Главная тонкость: в embeddable-сборке файл python314._pth по умолчанию
  содержит закомментированный «#import site». Пока он закомментирован,
  site-packages не подхватывается и pip install «проходит успешно», но
  пакеты не видны. Раскомментируем и явно добавляем Lib\site-packages.
  ========================================================================== }

function FindPthFile: String;
var
  FindRec: TFindRec;
  Dir: String;
begin
  Result := '';
  Dir := ExpandConstant('{app}') + PY_DIR;
  if not DirExists(Dir) then
    Exit;
  { Обычный случай — python314._pth. Но имя зависит от версии, поэтому
    на всякий случай ищем по маске. }
  if FileExists(Dir + '\python314._pth') then
  begin
    Result := Dir + '\python314._pth';
    Exit;
  end;
  if FindFirst(Dir + '\python3*._pth', FindRec) then
  try
    repeat
      if (FindRec.Attributes and FILE_ATTRIBUTE_DIRECTORY) = 0 then
      begin
        Result := Dir + '\' + FindRec.Name;
        Break;
      end;
    until not FindNext(FindRec);
  finally
    FindClose(FindRec);
  end;
end;

function PatchEmbeddedPth: Boolean;
var
  Pth: String;
  Lines: TArrayOfString;
  I, Count: Integer;
  HasSite, HasLib: Boolean;
begin
  Result := False;
  Pth := FindPthFile;
  if Pth = '' then
  begin
    AddLog('ОШИБКА: не найден *. _pth в ' + ExpandConstant('{app}') + PY_DIR);
    Exit;
  end;
  if not LoadStringsFromFile(Pth, Lines) then
  begin
    AddLog('ОШИБКА: не удалось прочитать ' + Pth);
    Exit;
  end;

  HasSite := False;
  HasLib := False;
  Count := GetArrayLength(Lines);
  for I := 0 to Count - 1 do
  begin
    if CompareText(Trim(Lines[I]), '#import site') = 0 then
    begin
      Lines[I] := 'import site';
      HasSite := True;
    end
    else if CompareText(Trim(Lines[I]), 'import site') = 0 then
      HasSite := True
    else if CompareText(Trim(Lines[I]), 'Lib\site-packages') = 0 then
      HasLib := True;
  end;

  if not HasLib then
  begin
    SetArrayLength(Lines, Count + 1);
    Lines[Count] := 'Lib\site-packages';
    Inc(Count);
  end;
  if not HasSite then
  begin
    SetArrayLength(Lines, Count + 1);
    Lines[Count] := 'import site';
  end;

  Result := SaveStringsToFile(Pth, Lines, False);
  if Result then
    AddLog('python._pth настроен (import site + Lib\site-packages): ' + ExtractFileName(Pth))
  else
    AddLog('ОШИБКА: не удалось записать ' + Pth);
end;

{ ==========================================================================
  PIP БЕЗ ИНТЕРНЕТА
  get-pip.py по умолчанию СКАЧИВАЕТ pip с PyPI. Нам это не подходит, поэтому
  запускаем его с --no-index --find-links: pip, setuptools и wheel уже лежат
  в vendor\wheels. Если и это не сработало (например, get-pip.py другой
  версии), распаковываем колесо pip прямо в site-packages — этого достаточно
  для «python -m pip».
  ========================================================================== }

function InstallPipManually(const WheelsDir, SitePackages: String): Boolean;
var
  FindRec: TFindRec;
  Whl: String;
  Code: Integer;
begin
  Result := False;
  if not FindFirst(WheelsDir + '\pip-*.whl', FindRec) then
  begin
    AddLog('ОШИБКА: в колёсах нет pip-*.whl — pip поставить неоткуда');
    Exit;
  end;
  try
    Whl := WheelsDir + '\' + FindRec.Name;
  finally
    FindClose(FindRec);
  end;

  ForceDirectories(SitePackages);
  AddLog('ставлю pip вручную из ' + ExtractFileName(Whl));
  if Exec(ExpandConstant('{sys}\tar.exe'),
          '-xf "' + Whl + '" -C "' + SitePackages + '"',
          SitePackages, SW_HIDE, ewWaitUntilTerminated, Code) then
    Result := (Code = 0);
  if not Result then
    AddLog('ОШИБКА: ручная установка pip не удалась (код ' + IntToStr(Code) + ')');
end;

{ ==========================================================================
  НАСТРОЙКИ
  Шаблон pyatnitsa_settings.example.json копируется побайтово (FileCopy), а не
  читается строковыми функциями: Inno работает с ANSI, и кириллица в
  комментариях шаблона (он в UTF-8) превратилась бы в кракозябры.

  Ключ Gemini вписывается настоящим JSON-парсером через встроенный Python:
  правка текста руками ломается на экранировании, а набор ключей в шаблоне
  меняется от версии к версии. Скрипт-однострочник пишем во временную
  папку — он чисто
  ASCII, поэтому ANSI-запись его не портит.
  ========================================================================== }

function WriteSettings(const PythonExe, ApiKey: String): Boolean;
var
  Template, Target, Helper, Script, LogPath, Voice: String;
  Code: Integer;
begin
  Result := False;
  Template := ExpandConstant('{app}\pyatnitsa_settings.example.json');
  Target := ExpandConstant('{app}\pyatnitsa_settings.json');
  LogPath := ExpandConstant('{app}\data\install.log');

  { Голос в настройках должен соответствовать отмеченным галочкам:
    иначе при снятой «Мари» и оставленной «Сове» Пятница попыталась бы
    скачать отсутствующий mari вместо того, чтобы говорить уже скачанной
    «Совой». Если сняты оба — оставляем основной, приложение скачает его
    при первом запуске (и честно об этом скажет). }
  if IsComponentSelected('voices\mari') then
    Voice := '{#AppVoice}'
  else if IsComponentSelected('voices\sova200') then
    Voice := 'sova200'
  else
    Voice := '{#AppVoice}';

  if FileExists(Target) then
  begin
    { Обновление поверх установленной версии: настройки пользователя
      (ключ, голос, напоминания) не трогаем. }
    AddLog('настройки уже существуют — оставляю как есть: ' + Target);
    Result := True;
    Exit;
  end;
  if not FileExists(Template) then
  begin
    AddLog('ОШИБКА: нет шаблона настроек ' + Template);
    Exit;
  end;

  { FileCopy, а не CopyFile: второе имя появилось только в Inno 6.7,
    а скрипт должен собираться и на 6.3. На 6.7 компилятор подсказывает
    «renamed» — это подсказка, не ошибка. }
  if not FileCopy(Template, Target, False) then
  begin
    AddLog('ОШИБКА: не удалось скопировать шаблон настроек в ' + Target);
    Exit;
  end;
  AddLog('настройки созданы из шаблона: ' + Target);

  { Голос прописываем всегда, ключ — только если введён.
    Раньше при пустом ключе функция выходила здесь, и в настройках оставался
    PIPER_VOICE=sova200 из шаблона — свежая установка говорила не тем
    голосом, каким говорит Пятница у владельца. }
  Helper := ExpandConstant('{tmp}\pyatnitsa_settings.py');
  Script :=
    'import json, sys' + NL +
    'path, voice, key = sys.argv[1], sys.argv[2], sys.argv[3]' + NL +
    'with open(path, encoding="utf-8") as handle:' + NL +
    '    data = json.load(handle)' + NL +
    'data["PIPER_VOICE"] = voice' + NL +
    'if key:' + NL +
    '    data["GEMINI_API_KEY"] = key' + NL +
    'with open(path, "w", encoding="utf-8") as handle:' + NL +
    '    json.dump(data, handle, ensure_ascii=False, indent=2)' + NL +
    '    handle.write("\n")' + NL;
  if not SaveStringToFile(Helper, Script, False) then
  begin
    AddLog('ОШИБКА: не удалось подготовить скрипт записи настроек');
    Exit;
  end;

  Code := RunLogged(PythonExe,
    '"' + Helper + '" "' + Target + '" "' + Voice + '" "' + ApiKey + '"',
    ExpandConstant('{app}'), LogPath);
  if Code = 0 then
  begin
    if ApiKey <> '' then
      AddLog('голос ' + Voice + ' и ключ Gemini записаны в настройки')
    else
      AddLog('голос ' + Voice + ' записан; ключ не введён — Пятница спросит его при первом запуске');
    Result := True;
  end
  else
  begin
    AddLog('ОШИБКА: не удалось записать настройки (код ' + IntToStr(Code) + ')' +
           ' — ключ можно ввести при первом запуске');
    { Это не повод валить установку: ключ вводится и в самом приложении. }
    Result := True;
  end;
end;

{ ==========================================================================
  МЕЛОЧИ
  ========================================================================== }

{ Выбор строки по условию: в Pascal Script нет BoolToStr/IfThen. }
function StrIf(const Condition: Boolean; const WhenTrue, WhenFalse: String): String;
begin
  if Condition then
    Result := WhenTrue
  else
    Result := WhenFalse;
end;

function CountFiles(const Dir, Mask: String): Integer;
var
  FindRec: TFindRec;
begin
  Result := 0;
  if not DirExists(Dir) then
    Exit;
  if FindFirst(Dir + '\' + Mask, FindRec) then
  try
    repeat
      if (FindRec.Attributes and FILE_ATTRIBUTE_DIRECTORY) = 0 then
        Inc(Result);
    until not FindNext(FindRec);
  finally
    FindClose(FindRec);
  end;
end;

{ ==========================================================================
  ОСНОВНОЙ СЦЕНАРИЙ УСТАНОВКИ
  Вызывается из CurStepChanged(ssPostInstall): к этому моменту файлы уже
  скопированы штатным механизмом Inno, осталось «собрать» окружение.
  ========================================================================== }

procedure RunInstallSteps;
var
  AppDir, PythonExe, WheelsDir, LogPath, ModelDir: String;
  NodeDir, NodeExe: String;
  Code, Attempt, Voices: Integer;
begin
  AppDir := ExpandConstant('{app}');
  PythonExe := AppDir + PY_DIR + '\python.exe';
  WheelsDir := ExpandConstant('{tmp}\wheels');
  LogPath := AppDir + '\data\install.log';
  ModelDir := AppDir + '\data\models';
  NodeDir := AppDir + '\tools\node';
  NodeExe := NodeDir + '\node.exe';
  StepNo := 0;

  { Счётчик шагов зависит от галочек: если компонент снят, его шага нет,
    и «шаг 7 из 10» не должно появляться вместо «7 из 9». }
  StepTotal := 8;
  if IsComponentSelected('asr') then
    Inc(StepTotal);
  if IsComponentSelected('node') then
    Inc(StepTotal);

  AddLog('============================================================');
  AddLog('Пятница {#MyAppVersion}: установка начата');
  AddLog('папка: ' + AppDir);
  AddLog('ключ Gemini: ' + StrIf(ApiKeyPage.Values[0] <> '', 'введён', 'не введён'));
  AddLog('компоненты: ' +
         StrIf(IsComponentSelected('asr'), 'ASR ', '') +
         StrIf(IsComponentSelected('voices\mari'), 'mari ', '') +
         StrIf(IsComponentSelected('voices\sova200'), 'sova200 ', '') +
         StrIf(IsComponentSelected('electron'), 'окно ', '') +
         StrIf(IsComponentSelected('node'), 'Node.js', ''));

  { --- Папки данных ------------------------------------------------------ }
  ForceDirectories(AppDir + '\data');
  ForceDirectories(ModelDir);
  ForceDirectories(AppDir + '\data\voices');
  ForceDirectories(AppDir + '\data\tts_cache');

  { --- Шаг 1: встроенный Python ----------------------------------------- }
  Step('Распаковка встроенного Python 3.14...', 6);
  ExtractTemporaryFile('python-embed.zip');
  if not ExtractZip(ExpandConstant('{tmp}\python-embed.zip'), AppDir + PY_DIR) then
    RaiseException('Не удалось распаковать встроенный Python.' + NL + NL +
                   'Подробности: ' + LogPath);
  if not FileExists(PythonExe) then
    RaiseException('После распаковки нет python.exe.' + NL + NL +
                   'Подробности: ' + LogPath);

  { --- Шаг 2: включаем site-packages ------------------------------------ }
  Step('Настройка встроенного Python...', 14);
  if not PatchEmbeddedPth then
    AddLog('ВНИМАНИЕ: _pth не настроен — pip может поставить пакеты «мимо»');

  Code := RunLogged(PythonExe, '-c "import sys; print(sys.version)"',
                    AppDir, LogPath);
  if Code <> 0 then
    RaiseException('Встроенный Python не запускается (код ' + IntToStr(Code) + ').' +
                   NL + NL + 'Подробности: ' + LogPath);
  AddLog('Python работает');

  { --- Шаг 3: pip ------------------------------------------------------- }
  Step('Подготовка pip (локальные колёса, без интернета)...', 22);
  Code := RunLogged(PythonExe,
    '"' + AppDir + '\runtime\get-pip.py" --no-index --find-links="' + WheelsDir +
    '" --no-warn-script-location --no-cache-dir --disable-pip-version-check',
    AppDir + '\runtime', LogPath);
  if Code <> 0 then
  begin
    AddLog('get-pip.py завершился с кодом ' + IntToStr(Code));
    InstallPipManually(WheelsDir, AppDir + PY_DIR + '\Lib\site-packages');
  end;

  Code := RunLogged(PythonExe, '-m pip --version', AppDir, LogPath);
  if Code <> 0 then
    RaiseException('pip не установился — без него не поставить пакеты.' + NL + NL +
                   'Подробности: ' + LogPath);
  AddLog('pip готов');

  { --- Шаг 4: пакеты проекта -------------------------------------------- }
  Step('Установка пакетов Python из локальных колёс (может занять пару минут)...', 34);
  Attempt := 0;
  Code := -1;
  repeat
    Inc(Attempt);
    AddLog('pip install, попытка ' + IntToStr(Attempt));
    Code := RunLogged(PythonExe,
      '-m pip install --no-index --find-links="' + WheelsDir + '" -r "' +
      AppDir + '\requirements.txt" --no-warn-script-location --no-cache-dir ' +
      '--disable-pip-version-check',
      AppDir, LogPath);
    if Code = 0 then
      Break;
    AddLog('pip install вернул код ' + IntToStr(Code));
    if Attempt >= 3 then
      Break;
    if MsgBox('Не удалось установить пакеты Python (попытка ' + IntToStr(Attempt) + ').' + NL + NL +
              'Журнал: ' + LogPath + NL + NL +
              'Повторить попытку?', mbError, MB_RETRYCANCEL) <> IDRETRY then
      Break;
  until False;

  if Code <> 0 then
  begin
    PipFailed := True;
    AddLog('ОШИБКА: пакеты не установлены — Пятница не запустится');
    MsgBox('Пакеты Python не установились.' + NL + NL +
           'Установка продолжится, файлы будут на месте, но ассистент не запустится:' +
           ' ему не хватает библиотек.' + NL + NL +
           'Что делать: посмотрите журнал' + NL + LogPath + NL + NL +
           'и запустите установщик ещё раз.', mbError, MB_OK);
  end
  else
    AddLog('пакеты установлены');

  { --- Шаг 5: проверка импортов -----------------------------------------
    Шаг вызывается ВСЕГДА, даже если пакеты не встали: иначе счётчик шагов
    разъезжается с реальностью («шаг 9 из 8») и в журнале появляется путаница. }
  Step('Проверка библиотек...', 60);
  if PipFailed then
    AddLog('проверка импорта пропущена: пакеты не установлены')
  else
  begin
    Code := RunLogged(PythonExe,
      '-c "import numpy, requests, sounddevice, sherpa_onnx, piper, pyttsx3, comtypes, ' +
      'PIL, pyperclip, ddgs, win32com.client; print(''ok'')"',
      AppDir, LogPath);
    if Code = 0 then
      AddLog('импорт ключевых библиотек: успешно')
    else
      AddLog('ВНИМАНИЕ: часть библиотек не импортируется (код ' + IntToStr(Code) +
             ') — см. журнал выше');
  end;

  { --- Модель распознавания: только если отмечена галочка ----------------
    Файлы модели копируются обычным [Files] (папка, не архив): Inno Setup не
    умеет .tar.bz2, поэтому распаковка осталась на машине сборки. Здесь только
    проверка, что модель действительно на месте. }
  if IsComponentSelected('asr') then
  begin
    Step('Проверка модели распознавания речи...', 66);
    if FileExists(ModelDir + '\sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16\encoder.int8.onnx') then
      AddLog('модель распознавания на месте: ' + ModelDir + '\sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16')
    else
      AddLog('ВНИМАНИЕ: модель распознавания не найдена в ' + ModelDir +
             ' — приложение попробует скачать её при первом запуске');
  end
  else
    AddLog('модель распознавания не выбрана — голосовой ввод работать не будет');

  { --- Node.js: только если отмечена галочка ---------------------------- }
  if IsComponentSelected('node') then
  begin
    Step('Распаковка Node.js (для пересборки окна)...', 76);
    ExtractTemporaryFile('node-win-x64.zip');
    if ExtractZip(ExpandConstant('{tmp}\node-win-x64.zip'), NodeDir) then
    begin
      if FileExists(NodeExe) then
      begin
        AddLog('Node.js на месте: ' + NodeDir);
        Code := RunLogged(NodeExe, '--version', AppDir, LogPath);
        if Code = 0 then
          AddLog('Node.js запускается')
        else
          AddLog('ВНИМАНИЕ: node.exe не запустился (код ' + IntToStr(Code) + ')');
        if FileExists(NodeDir + '\npm.cmd') then
          AddLog('npm на месте — окно можно пересобрать')
        else
          AddLog('ВНИМАНИЕ: в архиве нет npm.cmd');
      end
      else
        AddLog('ВНИМАНИЕ: после распаковки нет node.exe — проверьте vendor\node');
    end
    else
      AddLog('ОШИБКА: Node.js не распакован — окно пересобрать не получится');
  end
  else
    AddLog('Node.js не выбран — пересборка окна недоступна (само окно работает)');

  { --- Шаг: голоса и окно ---------------------------------------------- }
  Step('Проверка голосов Piper и окна...', 86);
  Voices := CountFiles(AppDir + '\data\voices', '*.onnx');
  AddLog('голосов Piper найдено: ' + IntToStr(Voices));
  if not IsComponentSelected('voices') then
    AddLog('голоса не выбраны — Пятница скачает голос при первом запуске (нужен интернет)')
  else if Voices = 0 then
    AddLog('ВНИМАНИЕ: голосов нет — Пятница будет молчать (или скачает голос сама)');

  if not IsComponentSelected('electron') then
    AddLog('окно не выбрано — ассистент будет работать без окна (голос и команды)')
  else if FileExists(AppDir + '\desktop\node_modules\electron\dist\electron.exe') then
    AddLog('окно Electron на месте')
  else
    AddLog('ВНИМАНИЕ: нет electron.exe — окно не запустится, голос будет работать');

  { --- Шаг 8: настройки ------------------------------------------------- }
  Step('Создание настроек...', 92);
  WriteSettings(PythonExe, Trim(ApiKeyPage.Values[0]));

  { --- Итог ------------------------------------------------------------- }
  Step('Завершаю установку...', 100);
  AddLog('установка завершена' +
         StrIf(PipFailed, ' С ОШИБКАМИ (пакеты Python)', ' успешно'));
  AddLog('============================================================');
end;

{ ==========================================================================
  СОБЫТИЯ МАСТЕРА
  ========================================================================== }

procedure OpenApiKeySite(Sender: TObject);
var
  ErrorCode: Integer;
begin
  { Ссылка на Google AI Studio. Открывается в браузере по умолчанию;
    неудача (нет браузера) не должна ломать мастер — молча игнорируем. }
  ShellExec('open', 'https://aistudio.google.com/apikey', '', '',
            SW_SHOWNORMAL, ewNoWait, ErrorCode);
end;

procedure InitializeWizard;
var
  Hint: TNewStaticText;
begin
  { --- Страница ключа Gemini: единственное, что пользователь может ввести --- }
  ApiKeyPage := CreateInputQueryPage(wpSelectComponents,
    'Ключ Gemini API',
    'Мозг Пятницы работает через Gemini API',
    'Вставьте ключ, если он у вас есть. Ключ можно пропустить и добавить позже — ' +
    'Пятница попросит его при первом запуске. Всё остальное уже внутри установщика, ' +
    'интернет при установке не нужен.');
  ApiKeyPage.Add('Ключ Gemini API (необязательно):', False);

  Hint := TNewStaticText.Create(ApiKeyPage);
  Hint.Parent := ApiKeyPage.Surface;
  Hint.Left := 0;
  Hint.Top := ApiKeyPage.Edits[0].Top + ApiKeyPage.Edits[0].Height + ScaleY(10);
  Hint.AutoSize := False;
  Hint.Width := ApiKeyPage.SurfaceWidth;
  Hint.WordWrap := True;
  Hint.Caption := 'Ключ нужен только для ответов «мозга». Распознавание речи, ' +
                  'озвучка и окно работают полностью офлайн.';

  ApiKeyLink := TNewStaticText.Create(ApiKeyPage);
  ApiKeyLink.Parent := ApiKeyPage.Surface;
  ApiKeyLink.Left := 0;
  ApiKeyLink.Top := Hint.Top + ScaleY(34);
  ApiKeyLink.Caption := 'Получить бесплатный ключ в Google AI Studio →';
  ApiKeyLink.Font.Color := clBlue;
  ApiKeyLink.Font.Style := [fsUnderline];
  ApiKeyLink.Cursor := crHand;
  ApiKeyLink.OnClick := @OpenApiKeySite;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpFinished then
  begin
    if PipFailed then
    begin
      WizardForm.FinishedLabel.Caption :=
        'Файлы Пятницы установлены, но библиотеки Python поставить не удалось.' + NL +
        'Ассистент не запустится, пока вы не установите его заново.' + NL + NL +
        'Журнал установки: ' + ExpandConstant('{app}') + '\data\install.log';
      { Не предлагаем запускать то, что заведомо не стартует. }
      if WizardForm.RunList.Items.Count > 0 then
      begin
        WizardForm.RunList.Checked[0] := False;
        WizardForm.RunList.ItemEnabled[0] := False;
      end;
    end
    else
      WizardForm.FinishedLabel.Caption :=
        'Пятница установлена.' + NL + NL +
        'Скажите «Пятница», чтобы она проснулась. Окно и значок в трее — ' +
        'рядом, ярлык — на рабочем столе.' + NL + NL +
        'Журнал установки: ' + ExpandConstant('{app}') + '\data\install.log';
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  FreeMB, TotalMB: Int64;
begin
  Result := '';
  NeedsRestart := False;

  { Место: распакованная установка ~1,1 ГБ плюс временные файлы.
    Проверяем заранее — иначе пользователь увидит «не удалось скопировать»
    на середине процесса и не поймёт, что делать. }
  if GetSpaceOnDisk64(ExpandConstant('{localappdata}'), FreeMB, TotalMB) then
    if FreeMB < 2200 then
      Result := 'Недостаточно места на диске.' + NL + NL +
                'Нужно около 2 ГБ свободного места, свободно ' +
                IntToStr(FreeMB div 1024) + ' МБ.' + NL + NL +
                'Можно снять галочки «Окно» и «Node.js» — установка станет меньше.' + NL + NL +
                'Освободите место и запустите установщик снова.';
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    ProgressPage := CreateOutputProgressPage(
      'Установка компонентов Пятницы',
      'Распаковываю Python, ставлю библиотеки и готовлю модели. ' +
      'Это займёт несколько минут — окно закрывать не нужно.');
    ProgressPage.Show;
    try
      RunInstallSteps;
    finally
      ProgressPage.Hide;
    end;
  end;
end;

{ При обновлении поверх старой версии журнал копится — обрезаем его,
  чтобы файл не рос бесконечно. }
procedure CurInstallProgressChanged(CurProgress, MaxProgress: Integer);
begin
  if (CurProgress = 1) and FileExists(ExpandConstant('{app}\data\install.log')) then
    SaveStringToFile(ExpandConstant('{app}\data\install.log'), '', False);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    { Вопрос сформулирован «на сохранение»: в тихом режиме MsgBox жмёт
      кнопку по умолчанию, и «Да» здесь — это «оставить данные». Иначе
      тихое удаление стирало бы ключ, модели и настройки без спроса. }
    if MsgBox('Сохранить данные Пятницы?' + NL + NL +
              'Это модели распознавания, голоса, настройки (включая ключ), ' +
              'кэш озвучки и журналы.' + NL + NL +
              '«Да» — оставить (после переустановки всё сразу заработает).' + NL +
              '«Нет» — удалить полностью.',
              mbConfirmation, MB_YESNO) = IDNO then
    begin
      DelTree(ExpandConstant('{app}\data'), True, True, True);
      Log('данные пользователя удалены по запросу');
    end
    else
      Log('данные пользователя сохранены');
end;
