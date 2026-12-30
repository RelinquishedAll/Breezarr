@echo off
title Breezarr SSH tunnel
rem Opens an SSH tunnel from this Windows computer to Breezarr on a Raspberry Pi.
rem Double-click it, or run:  Open_Breezarr_SSH_tunnel.bat user@address [local port] [port on the Pi]
rem Needs the OpenSSH client that comes with Windows 10 and 11.
setlocal

where ssh >nul 2>nul
if errorlevel 1 (
  echo.
  echo Windows' SSH client was not found. It is included with Windows 10 and 11:
  echo Settings, Apps, Optional features, then add OpenSSH Client.
  echo.
  pause
  exit /b 1
)

set "TARGET=%~1"
if "%TARGET%"=="" set /p "TARGET=Login on the Pi, as user@address (the Pi's user name, then @, then its IP address or name): "
set "LOCAL=%~2"
if "%LOCAL%"=="" set "LOCAL=8765"
set "REMOTE=%~3"
if "%REMOTE%"=="" set "REMOTE=8765"
echo.
echo Connecting to %TARGET% ...
echo Enter the password for that user when asked.
echo After that this window stays empty. That means the tunnel is open.
echo Then open  http://127.0.0.1:%LOCAL%  in your browser.
echo.
echo To close the SSH tunnel to Breezarr: close this window,
echo or press Ctrl+C and answer Y when Windows asks "Terminate batch job".
echo.
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -L %LOCAL%:127.0.0.1:%REMOTE% %TARGET%
echo.
echo The tunnel is closed. If that was not on purpose, run this again.
pause
