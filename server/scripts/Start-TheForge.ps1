# Start The Forge: the server (which then starts ComfyUI), and open the browser.
# Everything runs hidden in the background - there is no window to close by
# mistake. Output goes to server\data\forge.log and server\data\comfyui.log.
# Anything already running is left alone, so running this twice is harmless.
# -NoBrowser: start everything but open no browser (the desktop app uses this).
# Stop-TheForge.ps1 stops both again (the desktop app runs it when it closes).
param([switch]$NoBrowser)
$ErrorActionPreference = 'SilentlyContinue'
$ProgressPreference = 'SilentlyContinue'

$server = Split-Path -Parent $PSScriptRoot
$data = Join-Path $server 'data'
New-Item -ItemType Directory -Force -Path $data | Out-Null
$launch = Join-Path $data 'launch.json'
$cfg = if (Test-Path $launch) { Get-Content $launch -Raw | ConvertFrom-Json } else { $null }
$comfyUrl = if ($cfg -and $cfg.comfy_url) { $cfg.comfy_url } else { 'http://127.0.0.1:8188' }
$forgeUrl = if ($cfg -and $cfg.forge_url) { $cfg.forge_url } else { 'http://127.0.0.1:7860' }
$py = Join-Path $server '.venv\Scripts\python.exe'

function Test-Up([string]$Url) {
    try { Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 2 | Out-Null; return $true } catch { return $false }
}

# Is a program of this install already running from that folder (maybe still
# loading, so not answering yet)? Then do not start a second copy.
function Test-Starting([string]$Folder) {
    if (-not $Folder) { return $false }
    return @(Get-CimInstance Win32_Process | Where-Object {
        ($_.ExecutablePath -and $_.ExecutablePath.StartsWith($Folder, [StringComparison]::OrdinalIgnoreCase)) -or
        ($_.Name -eq 'cmd.exe' -and $_.CommandLine -and $_.CommandLine.IndexOf($Folder, [StringComparison]::OrdinalIgnoreCase) -ge 0)
    }).Count -gt 0
}
$comfyDir = if ($cfg -and $cfg.comfy_start) { Split-Path $cfg.comfy_start } else { '' }

if (-not (Test-Up $forgeUrl) -and -not (Test-Starting (Join-Path $server '.venv'))) {
    # The server starts ComfyUI itself when it starts (prompt_factory/comfy_autostart.py),
    # so only one of them ever starts it.
    Start-Process -FilePath $py -ArgumentList '-m', 'prompt_factory', 'serve' -WorkingDirectory $server -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $data 'forge.log') -RedirectStandardError (Join-Path $data 'forge.err.log')
} elseif ((Test-Up $forgeUrl) -and $cfg -and $cfg.comfy_start -and (Test-Path $cfg.comfy_start) -and
          -not (Test-Up "$comfyUrl/system_stats") -and -not (Test-Starting $comfyDir)) {
    # The server already runs, but ComfyUI does not (it stopped): start it, hidden.
    Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', "`"$($cfg.comfy_start)`"" -WorkingDirectory (Split-Path $cfg.comfy_start) `
        -WindowStyle Hidden -RedirectStandardOutput (Join-Path $data 'comfyui.log') -RedirectStandardError (Join-Path $data 'comfyui.err.log')
}

if ($NoBrowser) { exit 0 }
# The browser, once the server answers (first start can take a minute)
for ($i = 0; $i -lt 120; $i++) {
    if (Test-Up $forgeUrl) { break }
    Start-Sleep -Seconds 2
}
Start-Process $forgeUrl
