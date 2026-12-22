@echo off
setlocal EnableExtensions

set "SELF=%~f0"
set "DAYZDIR=%~1"
set "PROFILEDIR=%~2"
set "MISSION=%~3"
if "%MISSION%"=="" set "MISSION=dayzOffline.chernarusplus"

rem Sin bloques entre parentesis: los cierra una ruta como C:\Program Files (x86)\...
net session >nul 2>&1
if not errorlevel 1 goto :admin
echo Se necesitan permisos de administrador. Abriendo una ventana elevada...
rem Se eleva cmd.exe y no este fichero: si no, Windows pierde las carpetas por las comillas.
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -Verb RunAs -FilePath $env:COMSPEC -ArgumentList ('/c \"\"{0}\" \"{1}\" \"{2}\" \"{3}\"\"' -f $env:SELF, $env:DAYZDIR, $env:PROFILEDIR, $env:MISSION)"
exit /b 0

:admin
rem Con el panel ya instalado no se pregunta nada: se actualiza y panel.toml queda como esta.
if "%DAYZDIR%"=="" if exist "C:\SGPanel\panel.toml" goto :update

if "%DAYZDIR%"=="" set /p "DAYZDIR=Carpeta del servidor DayZ (ej. C:\DayZServer): "
if "%PROFILEDIR%"=="" set /p "PROFILEDIR=Carpeta de perfiles de DayZ (la de -profiles=): "
if "%DAYZDIR%"=="" goto :missing
if "%PROFILEDIR%"=="" goto :missing

echo Instalando SimpleGroup Panel...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-windows.ps1" -DayZDir "%DAYZDIR%" -ProfileDir "%PROFILEDIR%" -Mission "%MISSION%"
goto :done

:update
echo Actualizando SimpleGroup Panel...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-windows.ps1"

:done
set "RC=%ERRORLEVEL%"
echo.
if not "%RC%"=="0" echo El instalador termino con errores (codigo %RC%).
pause
exit /b %RC%

:missing
echo Faltan la carpeta del servidor DayZ o la de perfiles.
pause
exit /b 1
