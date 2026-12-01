@echo off
REM ===========================================================================
REM Prompt Factory  -  Web UI launcher
REM
REM Double-click this file (or run from a terminal). Uses official CPython via
REM the Windows "py" launcher. Anaconda / Miniconda are rejected (same policy
REM as EHMerge - conda breaks some binary wheels and mixes badly with system
REM Python).
REM
REM Does NOT start ComfyUI. Point config.yaml paths.comfy_url at a running
REM Comfy (default http://127.0.0.1:8188). Optional: use Tailscale for remote UI.
REM ===========================================================================

setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"

set "EXITCODE=0"
set "PYCMD="
set "HOST_HINT=127.0.0.1"
set "PORT_HINT=7860"

echo.
echo ============================================================
echo   Prompt Factory  -  Web UI
echo   Generate  ^|  Gallery  ^|  Detail  ^|  LTX Anim  ^|  Character
echo ============================================================
echo.

REM --- Locate official CPython 3.11+ (prefer py launcher, reject conda) -----
set "PYOK=import struct,sys,pathlib;p=pathlib.Path(sys.base_prefix);raise SystemExit(0 if (3,11)<=sys.version_info[:2]<=(3,13) and struct.calcsize('P')==8 and 'conda' not in sys.version.lower() and 'anaconda' not in str(p).lower() and 'miniconda' not in str(p).lower() and not (p/'conda-meta').is_dir() else 1)"

where py >nul 2>nul
if not errorlevel 1 (
    for %%V in (3.11 3.12 3.13) do (
        if not defined PYCMD (
            py -%%V -c "!PYOK!" >nul 2>nul
            if not errorlevel 1 set "PYCMD=py -%%V"
        )
    )
)

if not defined PYCMD (
    where python >nul 2>nul
    if not errorlevel 1 (
        python -c "!PYOK!" >nul 2>nul
        if not errorlevel 1 set "PYCMD=python"
    )
)

if not defined PYCMD (
    echo ERROR: No compatible 64-bit CPython 3.11-3.13 found.
    echo.
    echo Install from https://www.python.org/downloads/
    echo   - Check "Add python.exe to PATH" OR install the py launcher
    echo   - Do NOT use Anaconda/Miniconda for this app
    echo.
    echo Then:  py -3.11 -m pip install -r requirements.txt
    set "EXITCODE=1"
    goto :end
)

echo Using: %PYCMD%
%PYCMD% -c "import sys; print(' ', sys.executable); print(' ', sys.version.split()[0])"
echo.

REM --- Config ---------------------------------------------------------------
if not exist "config.yaml" (
    if exist "config.example.yaml" (
        echo config.yaml missing - copying from config.example.yaml
        copy /Y "config.example.yaml" "config.yaml" >nul
    ) else (
        echo ERROR: config.yaml and config.example.yaml not found.
        set "EXITCODE=1"
        goto :end
    )
)

REM Read serve host/port hints from config via temp file.
REM Do not use for /f with a live python -c command: parentheses in the
REM python source break cmd FOR parsing. File-based for /f is safe.
set "HINT_FILE=%TEMP%\pf_serve_hint_%RANDOM%.txt"
%PYCMD% -c "from prompt_factory.config import load_config; c=load_config(); s=c.get('serve') or {}; print((s.get('host') or '127.0.0.1') + ' ' + str(int(s.get('port') or 7860)))" > "!HINT_FILE!" 2>nul
if exist "!HINT_FILE!" (
    for /f "usebackq tokens=1,2" %%H in ("!HINT_FILE!") do (
        set "HOST_HINT=%%H"
        set "PORT_HINT=%%I"
    )
    del /q "!HINT_FILE!" >nul 2>nul
)
if not defined HOST_HINT set "HOST_HINT=127.0.0.1"
if not defined PORT_HINT set "PORT_HINT=7860"

REM --- Light dependency check -----------------------------------------------
%PYCMD% -c "import fastapi, uvicorn, yaml, PIL, requests, ultralytics" >nul 2>nul
if errorlevel 1 (
    echo Missing Python packages. Installing requirements.txt ^(includes ultralytics^)...
    %PYCMD% -m pip install -r requirements.txt
    if errorlevel 1 (
        echo ERROR: pip install failed.
        set "EXITCODE=1"
        goto :end
    )
    echo.
)

REM --- Comfy status (non-fatal) ---------------------------------------------
%PYCMD% -m prompt_factory comfy-status
if errorlevel 1 (
    echo.
    echo NOTE: ComfyUI is offline. UI will still start.
    echo       Live Generate / Detail / LTX need Comfy on paths.comfy_url
    echo.
) else (
    echo.
)

echo Starting Prompt Factory UI ...
echo   Open in browser:
echo     http://%HOST_HINT%:%PORT_HINT%
echo     http://127.0.0.1:%PORT_HINT%   ^(if bind allows^)
echo.
echo Press Ctrl+C to stop the server.
echo ============================================================
echo.

REM Forge prints arrows and emoji. If its output is captured to a file the
REM old Windows codepage cannot encode them and Python dies on startup.
set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"

REM Already serving? Say so and close, instead of failing to bind and then
REM sitting on a "press any key" prompt behind a Forge that is working fine.
netstat -ano | findstr /C:"LISTENING" | findstr /C:"127.0.0.1:%PORT_HINT%" >nul 2>nul
if not errorlevel 1 (
    echo.
    echo The Forge is ALREADY running on port %PORT_HINT%.
    echo Open http://127.0.0.1:%PORT_HINT%
    endlocal ^& exit /b 0
)

%PYCMD% -m prompt_factory serve
set "EXITCODE=%ERRORLEVEL%"

:end
if not "%EXITCODE%"=="0" (
    echo.
    echo Launcher exited with code %EXITCODE%. Closing in 6 seconds...
    REM No pause here, ever. A window waiting on "press any key" keeps the
    REM "Prompt factory" task alive, and schtasks /run refuses to start a
    REM task that is already running - so Forge could never come back until
    REM the window was closed by hand.
    timeout /t 6 /nobreak >nul
)
endlocal & exit /b %EXITCODE%
