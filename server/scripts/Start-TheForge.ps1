# Start The Forge with one click: ComfyUI, then the server, then the browser.
# The installer points the "The Forge" desktop icon here. Anything already
# running is left alone, so clicking twice is harmless.
# -NoBrowser: start everything but open no browser (the desktop app uses this).
param([switch]$NoBrowser)
$ErrorActionPreference = 'SilentlyContinue'
$ProgressPreference = 'SilentlyContinue'

$server = Split-Path -Parent $PSScriptRoot
$launch = Join-Path $server 'data\launch.json'
$cfg = if (Test-Path $launch) { Get-Content $launch -Raw | ConvertFrom-Json } else { $null }
$comfyUrl = if ($cfg -and $cfg.comfy_url) { $cfg.comfy_url } else { 'http://127.0.0.1:8188' }
$forgeUrl = if ($cfg -and $cfg.forge_url) { $cfg.forge_url } else { 'http://127.0.0.1:7860' }

function Test-Up([string]$Url) {
    try { Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 2 | Out-Null; return $true } catch { return $false }
}

# 1. ComfyUI (only one the installer made has a start script)
if ($cfg -and $cfg.comfy_start -and (Test-Path $cfg.comfy_start) -and -not (Test-Up "$comfyUrl/system_stats")) {
    Start-Process -FilePath $cfg.comfy_start -WorkingDirectory (Split-Path $cfg.comfy_start) -WindowStyle Minimized
}

# 2. The Forge server
if (-not (Test-Up $forgeUrl)) {
    Start-Process -FilePath (Join-Path $server 'start-forge.cmd') -WorkingDirectory $server -WindowStyle Minimized
}

# 3. The browser, once the server answers (first start can take a minute)
for ($i = 0; $i -lt 120; $i++) {
    if (Test-Up $forgeUrl) { break }
    Start-Sleep -Seconds 2
}
if (-not $NoBrowser) { Start-Process $forgeUrl }
