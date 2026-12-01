<#
    The Forge - Windows installer.

    Run this in PowerShell (no admin needed):

        irm https://raw.githubusercontent.com/bodrah/the-forge/main/install.ps1 | iex

    Or, from a downloaded copy of this repository:

        powershell -ExecutionPolicy Bypass -File install.ps1

    What it does, in order:
      1. Gets The Forge (git clone, or the ZIP when git is not installed).
      2. Runs server\scripts\Install-Forge.ps1: Python environment, ComfyUI
         (finds yours or installs it), config.yaml and download keys.
      3. Offers the desktop app, from the latest GitHub release.
      4. Adds Start menu shortcuts.

    Settings (optional environment variables):
      FORGE_DIR      where to put The Forge     (default: %USERPROFILE%\TheForge)
      FORGE_REPO     GitHub owner/name          (default: bodrah/the-forge)
      FORGE_BRANCH   branch to install          (default: main)

    Nothing is deleted. An existing config.yaml is backed up before it changes.
#>

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # Invoke-WebRequest is 10x faster without the bar

$Repo   = if ($env:FORGE_REPO)   { $env:FORGE_REPO }   else { 'bodrah/the-forge' }
$Branch = if ($env:FORGE_BRANCH) { $env:FORGE_BRANCH } else { 'main' }

function Write-Step { param($m) Write-Host ""; Write-Host "==> " -ForegroundColor Magenta -NoNewline; Write-Host $m -ForegroundColor White }
function Write-Ok   { param($m) Write-Host "  OK  " -ForegroundColor Green -NoNewline; Write-Host $m }
function Write-Warn { param($m) Write-Host "  !   " -ForegroundColor Yellow -NoNewline; Write-Host $m }
function Write-Info { param($m) Write-Host "      $m" -ForegroundColor DarkGray }

function Ask-YesNo {
    param([string]$Question, [string]$Default = 'y')
    $hint = if ($Default -eq 'y') { 'Y/n' } else { 'y/N' }
    $r = Read-Host "  $Question [$hint]"
    if ([string]::IsNullOrWhiteSpace($r)) { $r = $Default }
    return ($r -match '^(y|yes)$')
}

function New-Shortcut {
    param([string]$Name, [string]$Target, [string]$WorkDir, [string]$Icon = '')
    $menu = Join-Path ([Environment]::GetFolderPath('Programs')) 'The Forge'
    New-Item -ItemType Directory -Force -Path $menu | Out-Null
    $sh = New-Object -ComObject WScript.Shell
    $lnk = $sh.CreateShortcut((Join-Path $menu "$Name.lnk"))
    $lnk.TargetPath = $Target
    $lnk.WorkingDirectory = $WorkDir
    if ($Icon) { $lnk.IconLocation = $Icon }
    $lnk.Save()
}

# ── 1. get the code ──────────────────────────────────────────────────────
function Get-ForgeCode {
    # Run from inside a copy of the repo? Then use that copy.
    if ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot 'server\requirements.txt'))) {
        Write-Ok "using this copy: $PSScriptRoot"
        return $PSScriptRoot
    }

    $root = if ($env:FORGE_DIR) { $env:FORGE_DIR } else { Join-Path $env:USERPROFILE 'TheForge' }
    Write-Step "Getting The Forge into $root"

    if (Test-Path (Join-Path $root 'server\requirements.txt')) {
        if ((Test-Path (Join-Path $root '.git')) -and (Get-Command git -ErrorAction SilentlyContinue)) {
            git -C $root pull --ff-only
            Write-Ok "updated the copy that was already there"
        } else {
            Write-Ok "a copy is already there; using it as it is"
        }
        return $root
    }
    if ((Test-Path $root) -and (Get-ChildItem $root -Force -ErrorAction SilentlyContinue)) {
        throw "$root exists and is not empty. Set FORGE_DIR to another folder, or empty it."
    }

    if (Get-Command git -ErrorAction SilentlyContinue) {
        git clone --depth 1 --branch $Branch "https://github.com/$Repo.git" $root
        if ($LASTEXITCODE -ne 0) { throw "git clone failed." }
        Write-Ok "downloaded with git"
    } else {
        Write-Info "git is not installed, so the ZIP is used (updates will need a new download)"
        $zip = Join-Path $env:TEMP "the-forge-$Branch.zip"
        $tmp = Join-Path $env:TEMP "the-forge-unzip-$(Get-Random)"
        Invoke-WebRequest "https://github.com/$Repo/archive/refs/heads/$Branch.zip" -OutFile $zip
        Expand-Archive $zip -DestinationPath $tmp
        $inner = Get-ChildItem $tmp -Directory | Select-Object -First 1
        Move-Item $inner.FullName $root
        Remove-Item $zip, $tmp -Recurse -Force -ErrorAction SilentlyContinue
        Write-Ok "downloaded the ZIP"
    }
    return $root
}

# ── 3. desktop app ───────────────────────────────────────────────────────
function Install-Desktop {
    param([string]$Root)
    Write-Step "Desktop app (The Forge Desk)"
    if (-not (Ask-YesNo "Install the desktop app too?" 'y')) { Write-Info "skipped"; return }

    $dir = Join-Path $Root 'desktop-app'
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $exe = Join-Path $dir 'ForgeDesk.exe'
    $url = "https://github.com/$Repo/releases/latest/download/ForgeDesk-windows.exe"
    try {
        Invoke-WebRequest $url -OutFile "$exe.part"
        Move-Item "$exe.part" $exe -Force
        Write-Ok "downloaded to $exe"
        New-Shortcut 'The Forge Desk' $exe $dir $exe
        Write-Ok "Start menu: The Forge > The Forge Desk"
    } catch {
        Remove-Item "$exe.part" -Force -ErrorAction SilentlyContinue
        Write-Warn "no desktop app in the latest release yet"
        Write-Info "Build it yourself with Godot 4.4 or newer: see desktop\README.md"
    }
}

# ── main ─────────────────────────────────────────────────────────────────
Write-Host ""
Write-Host "  The Forge installer" -ForegroundColor Magenta
Write-Host "  Image and video making on your own PC, driven by ComfyUI." -ForegroundColor DarkGray

$root = Get-ForgeCode
$server = Join-Path $root 'server'

Write-Step "Setting up the server"
# A child PowerShell, so the policy that blocks scripts in this window does not
# block the server installer.
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $server 'scripts\Install-Forge.ps1')
if ($LASTEXITCODE -ne 0) { throw "The server setup stopped (exit code $LASTEXITCODE)." }

$start = Join-Path $server 'start-forge.cmd'
if (Test-Path $start) {
    New-Shortcut 'The Forge (server)' $start $server
    Write-Ok "Start menu: The Forge > The Forge (server)"
}

if (-not $env:FORGE_NO_DESKTOP) { Install-Desktop $root }

Write-Step "Done"
Write-Host ""
Write-Host "  1. Start the server:  " -NoNewline; Write-Host "$start" -ForegroundColor White
Write-Host "  2. Open:              " -NoNewline; Write-Host "http://127.0.0.1:7860" -ForegroundColor White
Write-Host "  3. The first visit asks you to make the owner login."
Write-Host ""
Write-Host "  Android app: get TheForge-android.apk from"
Write-Info "https://github.com/$Repo/releases/latest"
Write-Info "(or build it yourself: android\README.md)"
Write-Host ""
