@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  call setup.cmd
  if errorlevel 1 exit /b 1
)
.venv\Scripts\python.exe -X utf8 launch_mcp.py --web %*
if errorlevel 1 (
  pause
  exit /b 1
)
