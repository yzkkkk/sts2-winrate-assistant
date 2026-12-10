@echo off
cd /d "%~dp0"
where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw run_assistant.py
) else (
    start "" python run_assistant.py
)
