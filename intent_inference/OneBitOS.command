#!/bin/zsh
# Double-click me in Finder to start OneBitOS.
# (First launch: right-click -> Open if macOS warns about an unknown file.)
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo "setting up (one time)…"
  python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
fi
exec .venv/bin/python onebit_app.py
