@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  uv venv --cache-dir .uv-cache --python 3.12 .venv
  if errorlevel 1 exit /b 1
)
uv pip install --cache-dir .uv-cache --python .venv\Scripts\python.exe -r requirements.txt
if errorlevel 1 exit /b 1
.venv\Scripts\python.exe -X utf8 build_plugin.py --local
