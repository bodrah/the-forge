# Update The Forge from GitHub WITHOUT the server. The desktop app's loading
# screen runs this ("Update and try again") when the server does not start - the
# in-app Update button needs a running server, this does not.
# Same steps as the in-app update: git pull; files edited by hand are first
# copied to server\data\local-changes-<time>\ (nothing is lost); the Python
# packages are installed again only when requirements.txt changed.
# Output: server\data\update.log. Exit code 0 = updated (or already the newest).
$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
$server = Split-Path -Parent $PSScriptRoot
$root = Split-Path -Parent $server
$data = Join-Path $server 'data'
New-Item -ItemType Directory -Force -Path $data | Out-Null
$log = Join-Path $data 'update.log'
'' | Set-Content -LiteralPath $log -Encoding utf8
function Write-Log([string]$Text) { if ($Text) { "$(Get-Date -Format 'HH:mm:ss') $Text" | Add-Content -LiteralPath $log -Encoding utf8 } }

$git = (Get-Command git -ErrorAction SilentlyContinue).Source
if (-not $git) {
    foreach ($c in "$env:ProgramFiles\Git\cmd\git.exe", "${env:ProgramFiles(x86)}\Git\cmd\git.exe", "$env:LOCALAPPDATA\Programs\Git\cmd\git.exe") {
        if (Test-Path $c) { $git = $c; break }
    }
}
if (-not $git -or -not (Test-Path (Join-Path $root '.git'))) {
    Write-Log 'This install has no git. Run the install command once to update it.'
    exit 2
}

$req = Join-Path $server 'requirements.txt'
$before = if (Test-Path $req) { (Get-FileHash $req).Hash } else { '' }
Write-Log 'Getting the newest version from GitHub...'
Write-Log ((& $git -C $root pull --ff-only 2>&1 | ForEach-Object { "$_" } | Out-String).Trim())
$pulled = $LASTEXITCODE
if ($pulled -ne 0) {
    # Files edited by hand block the update: keep a copy, put them back, try again.
    $changed = @(& $git -C $root diff --name-only 2>$null | Where-Object { $_ })
    if ($changed.Count -gt 0) {
        $dest = Join-Path $data ('local-changes-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
        foreach ($f in $changed) {
            $src = Join-Path $root $f
            if (Test-Path -LiteralPath $src) {
                $to = Join-Path $dest $f
                New-Item -ItemType Directory -Force -Path (Split-Path $to) | Out-Null
                Copy-Item -LiteralPath $src -Destination $to -Force
            }
        }
        & $git -C $root checkout -- $changed 2>&1 | Out-Null
        Write-Log "Files edited by hand were copied to $dest"
        Write-Log ((& $git -C $root pull --ff-only 2>&1 | ForEach-Object { "$_" } | Out-String).Trim())
        $pulled = $LASTEXITCODE
    }
    if ($pulled -ne 0) { Write-Log 'The update failed (see above).'; exit 1 }
}
$after = if (Test-Path $req) { (Get-FileHash $req).Hash } else { '' }
if ($before -ne $after) {
    Write-Log 'Installing Python packages (requirements.txt changed)...'
    $env:PYTHONUTF8 = '1'
    $py = Join-Path $server '.venv\Scripts\python.exe'
    Write-Log ((& $py -m pip install --quiet --disable-pip-version-check -r $req 2>&1 | ForEach-Object { "$_" } | Out-String).Trim())
    if ($LASTEXITCODE -ne 0) { Write-Log 'Installing the packages failed (see above).'; exit 1 }
}
Write-Log 'Update done.'
exit 0
