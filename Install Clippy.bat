@echo off
cd /d "%~dp0"
rem Actually runs it: Windows has a pretend "python" that only opens the Microsoft Store
python -c "import sys, tkinter; sys.exit(sys.version_info < (3, 12))" >nul 2>nul
if errorlevel 1 (
  echo This way of installing needs Python 3.12 or newer, which this PC does not have ready.
  echo.
  echo The easy way: get Clippy-Setup.exe, which has everything in it, from
  echo https://github.com/flamethrower451/clippy-for-claude-code/releases/latest
  echo.
  echo Or get Python from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
  pause
  exit /b 1
)
python setup.py
pause
