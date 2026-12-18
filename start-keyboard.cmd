@echo off
setlocal
cd /d "%~dp0"
".venv\Scripts\python.exe" spatial_keyboard.py %*
if errorlevel 1 pause
