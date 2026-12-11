#!/bin/bash
# Odoo Helper linked to Odoo (Mac): double-click this file.
# Blocked by macOS? Open Terminal and type:  bash "<this folder>/Connect to Odoo.command"
cd "$(dirname "$0")" || exit 1
finish() { echo ""; read -r -p " Press Enter to close this window..." _; exit "${1:-0}"; }
ok_python() { "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; }
if [ ! -x ".venv/bin/python" ]; then
  PY=""
  for c in /Library/Frameworks/Python.framework/Versions/Current/bin/python3 \
           /opt/homebrew/bin/python3 /usr/local/bin/python3 python3.13 python3.12 python3.11 python3.10 python3; do
    p="$(command -v "$c" 2>/dev/null)" || continue
    if [ "$p" = "/usr/bin/python3" ] && ! xcode-select -p >/dev/null 2>&1; then continue; fi
    if ok_python "$p"; then PY="$p"; break; fi
  done
  if [ -z "$PY" ]; then
    echo " Python 3.10 or newer is needed. The download page opens now: install it, then double-click this file again."
    open "https://www.python.org/downloads/macos/"
    finish 1
  fi
  echo " Preparing Odoo Helper (first time only)..."
  "$PY" -m venv .venv && ".venv/bin/python" -m pip install -q -r odoo_link/requirements.txt certifi \
    || { echo " [FAILED] Could not install what Odoo Helper needs."; finish 1; }
fi
".venv/bin/python" -m odoo_link.helper_app
finish 0
