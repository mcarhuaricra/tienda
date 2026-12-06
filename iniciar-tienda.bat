@echo off
rem Inicia la tienda con guardado en el proyecto y la abre en el navegador.
rem Para detener el servidor, cierra esta ventana.
title Mi Tienda - servidor
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo No se encontro Python. Instalalo desde https://www.python.org/downloads/
  echo y marca la opcion "Add python.exe to PATH" durante la instalacion.
  pause
  exit /b 1
)

python servidor.py --abrir
pause
