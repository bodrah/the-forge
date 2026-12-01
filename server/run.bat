@echo off
REM Prompt Factory - daily launcher
setlocal EnableExtensions
cd /d "%~dp0"

if not exist "config.yaml" (
  echo config.yaml missing. Run build.bat first.
  if exist "config.example.yaml" copy /Y "config.example.yaml" "config.yaml" >nul
)

REM Prefer existing start.bat behavior
if exist "start.bat" (
  call start.bat
  exit /b %ERRORLEVEL%
)

set "PYCMD=python"
where py >nul 2>nul
if not errorlevel 1 set "PYCMD=py -3.11"

%PYCMD% -m prompt_factory serve --host 127.0.0.1
REM no pause - see start.bat: a paused window wedges the scheduled task
