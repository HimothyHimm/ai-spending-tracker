@echo off
REM One-step launcher for Windows. First run creates the venv and installs deps.
if not exist .venv (
    echo Setting up for the first time...
    python -m venv .venv
    call .venv\Scripts\activate
    pip install -r requirements.txt
) else (
    call .venv\Scripts\activate
)
start "" http://127.0.0.1:8000
python webapp.py
