#!/bin/zsh
# Double-click to open Restaurant Scout. The first run sets everything up (a few minutes).
cd "$(dirname "$0")"

if [[ ! -x .venv/bin/python ]] || ! .venv/bin/python -c "import playwright, bs4, lxml, requests" 2>/dev/null; then
  echo "First run: installing what Restaurant Scout needs (this takes a few minutes)..."
  python3 -m venv .venv || { echo "Python 3 is required: install it from python.org"; read "?Press Enter to close."; exit 1; }
  .venv/bin/pip install -q --upgrade pip
  .venv/bin/pip install -q -r requirements.txt && .venv/bin/python -m playwright install chromium
  echo
fi

.venv/bin/python -W ignore app.py
