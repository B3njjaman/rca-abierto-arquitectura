@echo off
setlocal
pushd "%~dp0"
set "PY="
py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if defined PY goto crear
python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 set "PY=python"
if defined PY goto crear
echo No se encontro Python 3.10 o superior. Instalalo y vuelve a ejecutar instalar.bat.
exit /b 1

:crear
if exist ".venv\Scripts\python.exe" goto instalar
%PY% -m venv .venv
if errorlevel 1 goto error

:instalar
".venv\Scripts\python.exe" -m pip install --no-deps -r requisitos.txt
if errorlevel 1 goto error
".venv\Scripts\python.exe" -m pip install --no-deps .
if errorlevel 1 goto error
call "%~dp0rca.bat" --help >nul
if errorlevel 1 goto error
echo.
echo Listo. Para empezar, abre iniciar.bat
exit /b 0

:error
echo.
echo No se pudo instalar. Revisa el mensaje de arriba. Si es un error de conexion, pide a TI acceso a pypi.org.
exit /b 1
