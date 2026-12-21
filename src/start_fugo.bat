@echo off
rem FUGO: starts the modified Artisan from source using the Python virtual environment.
rem Put this file in the src folder (next to artisan.py) and double click it.
cd /d "%~dp0"
set "PY="
if exist "..\venv\Scripts\python.exe" set "PY=..\venv\Scripts\python.exe"
if exist "venv\Scripts\python.exe" set "PY=venv\Scripts\python.exe"
if exist "..\.venv\Scripts\python.exe" set "PY=..\.venv\Scripts\python.exe"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if exist "..\..\venv\Scripts\python.exe" set "PY=..\..\venv\Scripts\python.exe"
if "%PY%"=="" (
  echo Cannot find the Python virtual environment ^(venv^) near this folder.
  echo Looked in: venv, .venv, ..\venv, ..\.venv, ..\..\venv
  pause
  exit /b 1
)
"%PY%" artisan.py
if errorlevel 1 pause
