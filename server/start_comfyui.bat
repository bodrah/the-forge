@echo off
REM ===========================================================================
REM  ComfyUI for Prompt Factory   (port 8188)
REM
REM  Launches ComfyUI on the GPU using your EXISTING ROCm / gfx1151 install
REM  (%USERPROFILE%\ComfyUI, or set COMFY_DIR first). A fresh ComfyUI would be CUDA and run CPU-only
REM  on this AMD box, so we reuse the install that already has ROCm torch.
REM
REM  This is a SEPARATE process from SwarmUI's ComfyUI (that one uses :7821).
REM  Prompt Factory's config.yaml -> comfy_url must be http://127.0.0.1:8188.
REM ===========================================================================
setlocal
if not defined COMFY_DIR set "COMFY_DIR=%USERPROFILE%\ComfyUI"
set "COMFY_PY=%COMFY_DIR%\venv\Scripts\python.exe"

if not exist "%COMFY_PY%" (
    echo ERROR: ROCm ComfyUI python not found at:
    echo   %COMFY_PY%
    pause
    exit /b 1
)

cd /d "%COMFY_DIR%"
echo ============================================================
echo   Starting ComfyUI for Prompt Factory on http://127.0.0.1:8188
echo   (GPU / ROCm build, separate from SwarmUI's :7821)
echo ============================================================
REM --database-url gives this instance its OWN db so it doesn't fight SwarmUI's
REM ComfyUI (:7821) over user\comfyui.db.
"%COMFY_PY%" -s main.py --disable-mmap --port 8188 --preview-method latent2rgb --database-url "sqlite:///%COMFY_DIR:\=/%/user/comfyui_pf.db"
pause
endlocal
