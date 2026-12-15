@echo off
setlocal
title Image Atelier MCP - Credentials
call "%~dp0start-chatgpt.cmd" --set-credentials
if errorlevel 1 exit /b 1
pause
