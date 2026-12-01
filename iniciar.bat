@echo off
setlocal
title rca-abierto
pushd "%~dp0"
call "%~dp0rca.bat" asistente %*
echo.
pause
popd
