@echo off
setlocal
cd /d "%~dp0"
if not exist ".e2e-deps\python\Scripts\python.exe" (
  echo Please use Docker Compose or set up the local Windows tools first.
  exit /b 1
)
".e2e-deps\python\Scripts\python.exe" -B -X utf8 tests\windows_demo.py %*
