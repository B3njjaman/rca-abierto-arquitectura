@echo off
setlocal
set "PYTHONUTF8=1"
set "PYTHONNOUSERSITE=1"
set "PY="
if exist "%~dp0python\python.exe" set "PY=%~dp0python\python.exe"
if not defined PY if exist "%~dp0.venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"
if not defined PY (
  echo Primero ejecuta instalar.bat
  exit /b 1
)
"%PY%" -m rca_abierto %*
exit /b %errorlevel%
