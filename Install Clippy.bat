@echo off
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo Clippy needs Python 3.12 or newer. Get it from https://www.python.org/downloads/
  echo Tick "Add python.exe to PATH" while installing, then run this again.
  pause
  exit /b 1
)
python setup.py
pause
