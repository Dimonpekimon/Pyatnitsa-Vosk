@echo off
rem Запуск Пятницы с окном (тестовая версия): мост + прозрачное окно поверх
rem рабочего стола. Electron берётся из рабочей версии (..\app\desktop),
rem если его нет — откроется окно браузера с той же страницей.
chcp 65001 >nul
cd /d "%~dp0"

set "PY=%LOCALAPPDATA%\Programs\Python\Python314\python.exe"
if not exist "%PY%" set "PY=python"

"%PY%" -m ui.launcher %*
if errorlevel 1 pause
