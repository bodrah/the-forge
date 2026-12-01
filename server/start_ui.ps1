# Prompt Factory Web UI launcher (PowerShell)
# Prefer start.bat for double-click; this script is for terminals / Task Scheduler.

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
Set-Location $Root

function Invoke-Py {
    param([string[]]$PyCmd, [Parameter(ValueFromRemainingArguments = $true)][string[]]$Args)
    if ($PyCmd.Count -eq 1) {
        & $PyCmd[0] @Args
    } else {
        & $PyCmd[0] $PyCmd[1] @Args
    }
}

function Test-OfficialCPython {
    param([string[]]$PyCmd)
    $code = @'
import struct, sys, pathlib
p = pathlib.Path(sys.base_prefix)
ok = (
    (3, 11) <= sys.version_info[:2] <= (3, 13)
    and struct.calcsize("P") == 8
    and "conda" not in sys.version.lower()
    and "anaconda" not in str(p).lower()
    and "miniconda" not in str(p).lower()
    and not (p / "conda-meta").is_dir()
)
raise SystemExit(0 if ok else 1)
'@
    Invoke-Py $PyCmd -c $code 2>$null | Out-Null
    return ($LASTEXITCODE -eq 0)
}

$PyCmd = $null
if (Get-Command py -ErrorAction SilentlyContinue) {
    foreach ($v in @("3.11", "3.12", "3.13")) {
        $try = @("py", "-$v")
        if (Test-OfficialCPython $try) { $PyCmd = $try; break }
    }
}
if (-not $PyCmd) {
    foreach ($c in @(
        "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
        "python"
    )) {
        if ($c -eq "python") {
            if (-not (Get-Command python -ErrorAction SilentlyContinue)) { continue }
            if (Test-OfficialCPython @("python")) { $PyCmd = @("python"); break }
        } elseif (Test-Path $c) {
            if (Test-OfficialCPython @($c)) { $PyCmd = @($c); break }
        }
    }
}

if (-not $PyCmd) {
    Write-Host "ERROR: Need official 64-bit CPython 3.11-3.13 (not Anaconda)." -ForegroundColor Red
    exit 1
}

Write-Host "Using: $($PyCmd -join ' ')"
Invoke-Py $PyCmd -c "import sys; print(sys.executable); print(sys.version)"

if (-not (Test-Path "$Root\config.yaml")) {
    if (Test-Path "$Root\config.example.yaml") {
        Copy-Item "$Root\config.example.yaml" "$Root\config.yaml"
        Write-Host "Created config.yaml from example."
    } else {
        throw "config.yaml missing"
    }
}

Invoke-Py $PyCmd -c "import fastapi, uvicorn, yaml, PIL, requests, ultralytics" 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Installing requirements.txt (includes ultralytics for Detail)..."
    Invoke-Py $PyCmd -m pip install -r requirements.txt
}

Write-Host "Comfy status:"
Invoke-Py $PyCmd -m prompt_factory comfy-status

$hostPort = Invoke-Py $PyCmd -c "from prompt_factory.config import load_config; c=load_config(); s=c.get('serve') or {}; print(f\"{(s.get('host') or '127.0.0.1')}:{(s.get('port') or 7860)}\")"
Write-Host ""
Write-Host "Open:  http://$hostPort"
Write-Host "Tip: for remote access on a private network, install Tailscale and set serve.host: auto"
Write-Host "Press Ctrl+C to stop."
Write-Host ""

Invoke-Py $PyCmd -m prompt_factory serve
exit $LASTEXITCODE
