@echo off
title Odoo Helper - connect to Odoo
cd /d "%~dp0"
set "PY="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1 && set "PY=py -3"
if not defined PY (
  python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1 && set "PY=python"
)
if not defined PY (
  echo.
  echo  Python 3.10 or newer is needed and was not found.
  echo  The Python download page will open now. Install it and TICK the box
  echo  "Add python.exe to PATH" on the first screen. Then double-click this file again.
  echo.
  start "" "https://www.python.org/downloads/"
  pause
  exit /b 1
)
%PY% -c "import openpyxl" >nul 2>&1 || (
  echo  Installing what Odoo Helper needs, first time only...
  %PY% -m pip install -q -r odoo_link\requirements.txt
)
set "OH_LAUNCHER=%~f0"
%PY% -m odoo_link.helper_app
echo.
pause
