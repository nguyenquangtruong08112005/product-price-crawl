@echo off
setlocal

cd /d "%~dp0\.."

if not exist ".venv\Scripts\python.exe" (
    echo Python virtual environment not found at .venv\Scripts\python.exe
    echo Run: py -m venv .venv
    echo Then: .\.venv\Scripts\python.exe -m pip install -e ".[dev]"
    exit /b 1
)

".venv\Scripts\python.exe" app.py
