@echo off
rem Double-click this file to start Bao OS on Windows.
setlocal
title Bao OS
cd /d "%~dp0"
set "CHECK=import sys; sys.exit(sys.version_info[:2] < (3, 9))"
set "PY="
py -3 -c "%CHECK%" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "%CHECK%" >nul 2>nul && set "PY=python"
if not defined PY (
  echo.
  echo   Bao OS needs Python 3.9 or newer, and it was not found on this computer.
  echo   1. Open https://www.python.org/downloads/ and install Python.
  echo      Tick "Add python.exe to PATH" on the first page.
  echo   2. Double-click this file again.
  echo.
  pause
  exit /b 1
)
echo   Bao OS is running. Your browser opens by itself; if not, open the address below.
echo   Keep this window open. Close it to stop Bao OS.
echo.
%PY% -B -m bao_os %*
set "CODE=%ERRORLEVEL%"
if not "%CODE%"=="0" (
  echo.
  echo   Bao OS stopped with an error. The text above says why.
  pause
)
exit /b %CODE%
