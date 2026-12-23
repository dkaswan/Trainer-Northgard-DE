@echo off
cd /d "%~dp0"
start "" pythonw trainer_ui.py
if errorlevel 1 (
    python trainer_ui.py
    pause
)
