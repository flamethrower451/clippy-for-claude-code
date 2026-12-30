@echo off
cd /d "%~dp0"
if exist "python\pythonw.exe" (start "" "python\pythonw.exe" -B clippy.pyw) else (start "" pythonw -B clippy.pyw)
