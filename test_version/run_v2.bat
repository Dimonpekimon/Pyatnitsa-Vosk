@echo off
rem Запуск тестовой версии Пятницы (конвейер VAD -> KWS -> STT -> NLU -> TTS).
rem Ядро 3.7 остаётся в ..\app и не копируется: тест использует его как есть.
chcp 65001 >nul
cd /d "%~dp0"

set "PY=%LOCALAPPDATA%\Programs\Python\Python314\python.exe"
if not exist "%PY%" set "PY=python"

"%PY%" pyatnitsa_v2.py %*
if errorlevel 1 pause
