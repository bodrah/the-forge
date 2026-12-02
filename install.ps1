<#
    The Forge - Windows installer. One command, for everyone.

    Run this in PowerShell (no admin needed):

        irm https://raw.githubusercontent.com/bodrah/the-forge/main/install.ps1 | iex

    Or, from a downloaded copy of this repository:

        powershell -ExecutionPolicy Bypass -File install.ps1

    What it does, in order:
      1. Installs git and Python 3.12 if they are missing (with winget).
      2. Gets The Forge into %USERPROFILE%\TheForge.
      3. Finds the graphics card and its VRAM, then installs ComfyUI with a
         template that fits it (NVIDIA CUDA with low-VRAM settings, AMD ROCm,
         DirectML or CPU). A ComfyUI you already have is used instead.
      4. Installs the desktop app and puts a "The Forge" icon on the desktop.
         Opening it starts everything in the background; closing it stops it.

    It asks two things at most: press Enter to start, and which drive (default C:).

    Settings (optional environment variables):
      FORGE_DIR        where to put The Forge     (default: %USERPROFILE%\TheForge)
      FORGE_ADVANCED   set to 1 for every question (keys, folders, templates)
      FORGE_DESKTOP    set to 0 to skip the desktop app (the icon then opens the browser)
      FORGE_REPO       GitHub owner/name          (default: bodrah/the-forge)
      FORGE_BRANCH     branch to install          (default: main)
#>

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # Invoke-WebRequest is 10x faster without the bar

$Repo     = if ($env:FORGE_REPO)   { $env:FORGE_REPO }   else { 'bodrah/the-forge' }
$Branch   = if ($env:FORGE_BRANCH) { $env:FORGE_BRANCH } else { 'main' }
$Advanced = $env:FORGE_ADVANCED -eq '1'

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

function Update-PathFromRegistry {
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
}

function New-Shortcut {
    param([string]$Path, [string]$Target, [string]$Arguments, [string]$WorkDir, [string]$Icon = '')
    New-Item -ItemType Directory -Force -Path (Split-Path $Path) | Out-Null
    $sh = New-Object -ComObject WScript.Shell
    $lnk = $sh.CreateShortcut($Path)
    $lnk.TargetPath = $Target
    if ($Arguments) { $lnk.Arguments = $Arguments }
    $lnk.WorkingDirectory = $WorkDir
    if ($Icon -and (Test-Path $Icon)) { $lnk.IconLocation = $Icon }
    $lnk.Save()
}

# ── 1. where it goes ─────────────────────────────────────────────────────
function Select-InstallFolder {
    if ($env:FORGE_DIR) { return $env:FORGE_DIR }
    $userDir = [IO.Path]::Combine($env:USERPROFILE, 'TheForge')
    $drives = @([IO.DriveInfo]::GetDrives() | Where-Object { $_.DriveType -eq 'Fixed' -and $_.IsReady })

    # A copy from an earlier run: keep using it, so running again carries on.
    $spots = @($userDir) + @($drives | ForEach-Object { [IO.Path]::Combine($_.RootDirectory.FullName, 'TheForge') })
    foreach ($s in $spots) {
        if (Test-Path -LiteralPath ([IO.Path]::Combine($s, 'server', 'requirements.txt'))) { return $s }
    }
    if ($drives.Count -le 1) { return $userDir }

    $letters = @($drives | ForEach-Object { $_.Name.Substring(0, 1).ToUpper() })
    $default = if ($letters -contains 'C') { 'C' } else { $env:SystemDrive.Substring(0, 1).ToUpper() }
    Write-Step "Which drive should The Forge go on?"
    Write-Host "  The programs need about 10 GB. Picture models need more (often 2-7 GB each)."
    foreach ($d in $drives) {
        $label = if ($d.VolumeLabel) { "  ($($d.VolumeLabel))" } else { '' }
        Write-Host ("    {0}:  {1,6} GB free{2}" -f $d.Name.Substring(0, 1).ToUpper(), [math]::Round($d.AvailableFreeSpace / 1GB), $label)
    }
    while ($true) {
        $pick = (Read-Host "  Drive letter [$default]").Trim().TrimEnd(':', '\').ToUpper()
        if (-not $pick) { $pick = $default }
        if ($letters -notcontains $pick) { Write-Warn "there is no drive $pick`: on this PC"; continue }
        $free = ($drives | Where-Object { $_.Name.Substring(0, 1).ToUpper() -eq $pick }).AvailableFreeSpace / 1GB
        if ($free -lt 25) {
            Write-Warn ("only {0:N0} GB free on {1}:" -f $free, $pick)
            if (-not (Ask-YesNo "Use it anyway?" 'n')) { continue }
        }
        break
    }
    # The Windows drive keeps the usual place in the user folder.
    if ($pick -eq $env:SystemDrive.Substring(0, 1).ToUpper()) { return $userDir }
    return "${pick}:\TheForge"
}

# ── 2. get the code ──────────────────────────────────────────────────────
function Get-ForgeCode {
    if ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot 'server\requirements.txt'))) {
        Write-Ok "using this copy: $PSScriptRoot"
        return $PSScriptRoot
    }
    $root = Select-InstallFolder
    Write-Step "Getting The Forge into $root"

    # git makes updates easy; install it when it is missing.
    if (-not (Get-Command git -ErrorAction SilentlyContinue) -and (Get-Command winget -ErrorAction SilentlyContinue)) {
        Write-Info "installing git (a minute)..."
        & winget install -e --id Git.Git --accept-package-agreements --accept-source-agreements --silent | Out-Null
        Update-PathFromRegistry
        $gitCmd = [IO.Path]::Combine($env:ProgramFiles, 'Git', 'cmd')
        if (-not (Get-Command git -ErrorAction SilentlyContinue) -and (Test-Path -LiteralPath $gitCmd)) {
            $env:Path = "$env:Path;$gitCmd"
        }
    }

    if (Test-Path (Join-Path $root 'server\requirements.txt')) {
        if ((Test-Path (Join-Path $root '.git')) -and (Get-Command git -ErrorAction SilentlyContinue)) {
            # Out-Host: git's own text must go to the screen, not into the
            # function's result (that would turn the folder path into garbage).
            git -C $root pull --ff-only | Out-Host
            if ($LASTEXITCODE -ne 0) {
                # Files of The Forge edited by hand block the update. Keep a copy
                # in server\data\local-changes-<time>\, reset them, try again.
                $changed = @(git -C $root diff --name-only | Where-Object { $_ })
                if ($changed.Count -gt 0) {
                    $keep = [IO.Path]::Combine($root, 'server', 'data', "local-changes-$(Get-Date -Format 'yyyyMMdd-HHmmss')")
                    foreach ($f in $changed) {
                        $src = [IO.Path]::Combine($root, $f)
                        if (Test-Path -LiteralPath $src) {
                            $dst = [IO.Path]::Combine($keep, $f)
                            New-Item -ItemType Directory -Force -Path (Split-Path $dst) | Out-Null
                            Copy-Item -LiteralPath $src -Destination $dst -Force
                        }
                    }
                    git -C $root checkout -- @changed | Out-Host
                    Write-Info "your own changes to $($changed.Count) file(s) were saved in $keep"
                    git -C $root pull --ff-only | Out-Host
                }
            }
            if ($LASTEXITCODE -ne 0) { throw "Could not update the copy in $root (see the git lines above)." }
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
        git clone --depth 1 --branch $Branch "https://github.com/$Repo.git" $root | Out-Host
        if ($LASTEXITCODE -ne 0) { throw "git clone failed." }
        Write-Ok "downloaded with git"
    } else {
        Write-Info "git is not installed, so the ZIP is used (updates will need a new download)"
        $zip = Join-Path $env:TEMP "the-forge-$Branch.zip"
        $tmp = Join-Path $env:TEMP "the-forge-unzip-$(Get-Random)"
        Invoke-WebRequest "https://github.com/$Repo/archive/refs/heads/$Branch.zip" -OutFile $zip
        Expand-Archive $zip -DestinationPath $tmp | Out-Null
        $inner = Get-ChildItem $tmp -Directory | Select-Object -First 1
        Move-Item $inner.FullName $root
        Remove-Item $zip, $tmp -Recurse -Force -ErrorAction SilentlyContinue
        Write-Ok "downloaded the ZIP"
    }
    return $root
}

# ── desktop app ──────────────────────────────────────────────────────────
# On Windows the desktop app is the on/off switch: opening it starts The Forge
# and ComfyUI (hidden), closing it stops them. Returns the exe, or '' if missing.
function Install-Desktop {
    param([string]$Root)
    Write-Step "Desktop app (The Forge Desk)"
    $dir = Join-Path $Root 'desktop-app'
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $exe = Join-Path $dir 'ForgeDesk.exe'
    try {
        # Three tries: one failed download must not leave an icon that opens the browser.
        for ($try = 1; $try -le 3; $try++) {
            try {
                Invoke-WebRequest "https://github.com/$Repo/releases/latest/download/ForgeDesk-windows.exe" -OutFile "$exe.part"
                break
            } catch {
                if ($try -eq 3) { throw }
                Write-Warn "the desktop app download failed (try $try of 3); trying again in 20 seconds"
                Start-Sleep -Seconds 20
            }
        }
        if (Test-Path -LiteralPath $exe) {
            # a running copy can be renamed, not overwritten
            Remove-Item "$exe.old" -Force -ErrorAction SilentlyContinue
            Rename-Item -LiteralPath $exe -NewName 'ForgeDesk.exe.old' -ErrorAction SilentlyContinue
        }
        Move-Item "$exe.part" $exe -Force
        Write-Ok "desktop app installed"
        return $exe
    } catch {
        Remove-Item "$exe.part" -Force -ErrorAction SilentlyContinue
        if (Test-Path -LiteralPath $exe) { Write-Warn "could not get the newest desktop app; keeping the one already there"; return $exe }
        Write-Warn "could not get the desktop app; the icon opens The Forge in the browser instead"
        return ''
    }
}

# ── main ─────────────────────────────────────────────────────────────────
Write-Host ""
Write-Host "  The Forge installer" -ForegroundColor Magenta
Write-Host "  Make pictures on your own PC. Everything stays on this computer." -ForegroundColor DarkGray
Write-Host ""
Write-Host "  This downloads about 10 GB of programs"
Write-Host "  and can take 30 minutes or more. You can use the PC meanwhile."
Write-Host ""
$null = Read-Host "  Press Enter to start (or close this window to stop)"

$root = Get-ForgeCode
$server = Join-Path $root 'server'

Write-Step "Setting up"
# pip keeps a download cache of several GB. Keep it on the chosen drive, not on C:.
$env:PIP_CACHE_DIR = [IO.Path]::Combine($root, '.cache', 'pip')
# A child PowerShell, so a policy that blocks scripts in this window does not block it.
$a = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $server 'scripts\Install-Forge.ps1'))
if (-not $Advanced) { $a += '-Quick' }
& powershell.exe @a
if ($LASTEXITCODE -ne 0) { throw "The setup stopped (exit code $LASTEXITCODE). Run the same command again to continue." }

# One icon. With the desktop app: the app (it starts and stops everything).
# Without it: the starter, which opens the browser.
$ps = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$startArgs = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$(Join-Path $server 'scripts\Start-TheForge.ps1')`""
$icon = Join-Path $root 'art\forge.ico'
$app = ''
if ($env:FORGE_DESKTOP -ne '0') { $app = Install-Desktop $root }

# Older installs started The Forge at every login. The app does that job now.
Remove-Item (Join-Path ([Environment]::GetFolderPath('Startup')) 'The Forge.lnk') -Force -ErrorAction SilentlyContinue

$lnks = @((Join-Path ([Environment]::GetFolderPath('Desktop')) 'The Forge.lnk'),
          (Join-Path ([Environment]::GetFolderPath('Programs')) 'The Forge\The Forge.lnk'))
foreach ($l in $lnks) {
    if ($app) { New-Shortcut $l $app '' (Split-Path $app) $icon }
    else { New-Shortcut $l $ps $startArgs $server $icon }
}
Remove-Item (Join-Path ([Environment]::GetFolderPath('Programs')) 'The Forge\The Forge Desk.lnk') -Force -ErrorAction SilentlyContinue
Write-Ok "a 'The Forge' icon is on the desktop and in the Start menu"

# Start it now.
if ($app) { Start-Process -FilePath $app -WorkingDirectory (Split-Path $app) }
else { Start-Process -FilePath $ps -ArgumentList $startArgs -WorkingDirectory $server }

Write-Step "All done"
Write-Host ""
if ($app) {
    Write-Host "  The Forge is opening now. Next time: double-click " -NoNewline; Write-Host "The Forge" -ForegroundColor White -NoNewline; Write-Host " on the desktop."
    Write-Host "  Opening the app starts everything in the background; closing the app stops it."
    Write-Host "  The first start takes a minute or two. Then make your own login (name + password)."
} else {
    Write-Host "  The Forge is starting now. Your browser opens it in a minute or two."
    Write-Host "  The first visit asks you to make your own login (name + password)."
    Write-Host "  Next time: double-click " -NoNewline; Write-Host "The Forge" -ForegroundColor White -NoNewline; Write-Host " on the desktop."
}
Write-Host ""
Write-Host "  Picture models are not included. Put your model files (.safetensors) in:"
if (Test-Path -LiteralPath ([IO.Path]::Combine($root, 'ComfyUI', 'models', 'checkpoints'))) { Write-Host "      $([IO.Path]::Combine($root, 'ComfyUI', 'models', 'checkpoints'))" -ForegroundColor White }
Write-Host "  or download them in The Forge: The Vault > The Grimoire > The Summoning Circle."
Write-Host ""
Write-Host "  To make a picture: open " -NoNewline; Write-Host "Quick Conjure" -ForegroundColor White -NoNewline; Write-Host ", type what you want, press Conjure."
Write-Host ""
Write-Host "  Next steps (download keys, models, first picture):" -NoNewline; Write-Host " https://github.com/$Repo#after-installing-first-steps" -ForegroundColor White
Write-Host ""
Write-Info "Android app: https://github.com/$Repo/releases/latest"
Write-Host ""
