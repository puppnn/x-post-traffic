@echo off
setlocal
if not exist "%~dp0.venv\Scripts\pythonw.exe" (
  echo Create the project .venv and install requirements.txt first.
  pause
  exit /b 1
)
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0app.py" --gui
