#!/usr/bin/env bash
# One-step launcher for macOS/Linux. First run creates the venv and installs deps.
set -e
if [ ! -d ".venv" ]; then
    echo "Setting up for the first time..."
    python3 -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt
else
    source .venv/bin/activate
fi
python webapp.py
