#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")"
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m playwright install chromium
test -f muse-selectors.json || cp muse-selectors.example.json muse-selectors.json
printf '%s\n' "Done. Start with .venv/bin/python run.py"
