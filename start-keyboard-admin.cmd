@echo off
setlocal
set "KEYBOARD_ROOT=%~dp0"
if not exist "%KEYBOARD_ROOT%.venv\Scripts\python.exe" (
    echo Keyboard Python environment not found.
    pause
    exit /b 1
)
echo Close the existing keyboard first. Windows will ask for administrator consent.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -Command "$ErrorActionPreference = 'Stop'; Start-Process -FilePath (Join-Path $env:KEYBOARD_ROOT '.venv\Scripts\python.exe') -ArgumentList 'spatial_keyboard.py' -WorkingDirectory $env:KEYBOARD_ROOT -Verb RunAs"
if errorlevel 1 pause
