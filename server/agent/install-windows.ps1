# Keep the Forge agent running on a Windows box, across reboots.
#
# A Scheduled Task at logon, not a service: a service would need NSSM or a
# wrapper, and it would run in session 0 where a per-user ComfyUI and its
# mapped drives are not visible. The task restarts the agent if it stops.
[CmdletBinding()]
param(
    [string]$TaskName = "Forge agent",
    [string]$Python   = ""
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$script = Join-Path $here "forge_agent.py"
$config = Join-Path $here "forge-agent.json"

if (-not (Test-Path $config)) {
    Write-Host "Not paired yet. Run this first:" -ForegroundColor Yellow
    Write-Host "  python `"$script`" pair --server https://YOUR-FORGE --code CODE --name $env:COMPUTERNAME"
    exit 1
}

if (-not $Python) {
    $cmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
    if (-not $cmd) { $cmd = Get-Command python.exe -ErrorAction SilentlyContinue }
    if (-not $cmd) { throw "No Python found. Install Python 3.11+ and try again." }
    $Python = $cmd.Source
}

# pythonw keeps the console window from appearing on every logon.
Write-Host "Python: $Python"
& $Python -c "import requests, websocket" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Installing the two dependencies..."
    & $Python -m pip install --user requests websocket-client
}

$action  = New-ScheduledTaskAction -Execute $Python `
                                   -Argument "`"$script`" run" `
                                   -WorkingDirectory $here
$trigger = New-ScheduledTaskTrigger -AtLogOn
# The agent reconnects by itself, so the only restarts that matter here are
# the ones after a crash. No execution time limit: it is meant to run for ever.
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries `
                                         -DontStopIfGoingOnBatteries `
                                         -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
                                         -ExecutionTimeLimit (New-TimeSpan -Seconds 0) `
                                         -StartWhenAvailable

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
                       -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName

Write-Host ""
Write-Host "Installed as scheduled task '$TaskName'." -ForegroundColor Green
Write-Host "  check:  schtasks /query /tn `"$TaskName`""
Write-Host "  stop:   schtasks /end   /tn `"$TaskName`""
Write-Host "  remove: schtasks /delete /tn `"$TaskName`" /f"
