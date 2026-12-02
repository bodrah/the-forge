# Stop The Forge and its ComfyUI. The desktop app runs this when it closes.
#
# Only processes that belong to THIS install are stopped: the program that
# listens on the port, or one of its parents, must live in this folder (the
# venv python, or the start script). A ComfyUI or Forge anywhere else is left alone.
$ErrorActionPreference = 'SilentlyContinue'

$server = Split-Path -Parent $PSScriptRoot
$root = Split-Path -Parent $server
$launch = Join-Path $server 'data\launch.json'
$cfg = if (Test-Path $launch) { Get-Content $launch -Raw | ConvertFrom-Json } else { $null }

function Get-Port([string]$Url, [int]$Default) {
    try { $u = [Uri]$Url; if ($u.Port -gt 0) { return $u.Port } } catch { }
    return $Default
}
$ports = @(
    (Get-Port $(if ($cfg) { $cfg.forge_url }) 7860),
    (Get-Port $(if ($cfg) { $cfg.comfy_url }) 8188)
) | Select-Object -Unique

function Test-Mine($p) {
    if (-not $p) { return $false }
    if ($p.ExecutablePath -and $p.ExecutablePath.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)) { return $true }
    return ($p.CommandLine -and $p.CommandLine.IndexOf($root, [StringComparison]::OrdinalIgnoreCase) -ge 0)
}

foreach ($port in $ports) {
    $owners = @(Get-NetTCPConnection -LocalPort $port -State Listen | Select-Object -ExpandProperty OwningProcess -Unique)
    foreach ($procId in $owners) {
        # Climb from the listening process to the highest parent of this install
        # (a venv python is a small launcher with the real python as its child).
        $top = $null
        $cur = $procId
        for ($i = 0; $i -lt 6 -and $cur; $i++) {
            $p = Get-CimInstance Win32_Process -Filter "ProcessId=$cur"
            if (-not $p) { break }
            if (Test-Mine $p) { $top = $p.ProcessId }
            $cur = $p.ParentProcessId
        }
        if ($top) { & taskkill.exe /PID $top /T /F | Out-Null }
    }
}
# Everything is stopped: forget "ComfyUI is starting", so the next start starts it at once.
Remove-Item -LiteralPath (Join-Path $server 'data\comfy_starting.txt') -Force
