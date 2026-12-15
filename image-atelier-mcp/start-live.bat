@echo off
setlocal
title Image Atelier MCP - LIVE
call "%~dp0start-chatgpt.cmd" --live --reuse-plugin
exit /b %errorlevel%
