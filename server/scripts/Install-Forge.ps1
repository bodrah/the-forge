<#
.SYNOPSIS
    The Forge — Windows installer.

.DESCRIPTION
    Run it from inside the Forge folder:

        powershell -ExecutionPolicy Bypass -File scripts\Install-Forge.ps1

    What it does, in order:
      1. Checks Python.
      2. Hunts for ComfyUI — first anything already running, then on disk.
      3. If it cannot find one, offers to install it or to be told where it is.
      4. Writes config.yaml with model folders taken from whichever ComfyUI won.
      5. Asks for the CivitAI and Hugging Face keys, with the links to get them.

    Nothing is overwritten without asking. An existing config.yaml is backed up.

    This is a plain script on purpose. A packaged .exe would need a code-signing
    certificate to avoid a SmartScreen warning, and even then the warning stays
    until the certificate earns reputation. A script has no such problem, and
    you can read every line of it before running it.

.PARAMETER Check
    Look around and report what would be used, then stop. Writes nothing.
#>
[CmdletBinding()]
param(
    [switch]$Check
)

$ErrorActionPreference = 'Stop'

$ForgeDir = Split-Path -Parent $PSScriptRoot
$Venv     = Join-Path $ForgeDir '.venv'
$Config   = Join-Path $ForgeDir 'config.yaml'

# Ports a ComfyUI is commonly found on. 8188 is the stock one; the rest are
# what SwarmUI hands its backends.
$ProbePorts = @(8188, 8189, 8190, 7821, 7822, 7823, 7824, 8288, 8888)

$script:ComfyDir    = ''
$script:ComfyUrl    = ''
$script:ComfyModels = ''
$script:ExtraRoots  = @()
$script:Python      = ''
$script:CivitaiKey  = ''
$script:HfToken     = ''

# ── looks ────────────────────────────────────────────────────────────────
function Write-Step { param($m) Write-Host ""; Write-Host "==> " -ForegroundColor Magenta -NoNewline; Write-Host $m -ForegroundColor White }
function Write-Ok   { param($m) Write-Host "  " -NoNewline; Write-Host "OK" -ForegroundColor Green -NoNewline; Write-Host "  $m" }
function Write-Warn { param($m) Write-Host "  " -NoNewline; Write-Host "!" -ForegroundColor Yellow -NoNewline; Write-Host "   $m" }
function Write-Info { param($m) Write-Host "      $m" -ForegroundColor DarkGray }
function Fail       { param($m) Write-Host ""; Write-Host "error: $m" -ForegroundColor Red; exit 1 }

function Ask {
    param([string]$Prompt, [string]$Default = '')
    if ($Default) {
        $r = Read-Host "  $Prompt [$Default]"
        if ([string]::IsNullOrWhiteSpace($r)) { return $Default }
        return $r
    }
    return (Read-Host "  $Prompt")
}

function AskYesNo {
    param([string]$Question, [string]$Default = 'y')
    $hint = if ($Default -eq 'y') { 'Y/n' } else { 'y/N' }
    $r = Read-Host "  $Question [$hint]"
    if ([string]::IsNullOrWhiteSpace($r)) { $r = $Default }
    return ($r -match '^(y|yes)$')
}

function Show-Banner {
    Write-Host ""
    Write-Host '   _____ _          ___                   ' -ForegroundColor Magenta
    Write-Host '  |_   _| |_  ___  | __|__ _ _ __ _ ___   ' -ForegroundColor Magenta
    Write-Host '    | | | '' \/ -_) | _/ _ \ ''_/ _` / -_)  ' -ForegroundColor Magenta
    Write-Host '    |_| |_||_\___| |_|\___/_| \__, \___|  ' -ForegroundColor Magenta
    Write-Host '                              |___/       ' -ForegroundColor Magenta
    Write-Host ""
    Write-Host "              T H E   F O R G E            " -ForegroundColor White
    Write-Host ""
}

# ── 1. python ────────────────────────────────────────────────────────────
function Test-Python {
    Write-Step "Checking Python"

    $found = $null
    foreach ($c in @('python', 'python3', 'py')) {
        $cmd = Get-Command $c -ErrorAction SilentlyContinue
        if (-not $cmd) { continue }
        try {
            $v = & $c -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        } catch { continue }
        if ($v -match '^(\d+)\.(\d+)$') {
            $maj = [int]$Matches[1]; $min = [int]$Matches[2]
            if ($maj -eq 3 -and $min -ge 10) { $found = $c; $ver = $v; break }
        }
    }

    if (-not $found) {
        Write-Warn "No suitable Python found (3.10 or newer is needed)."
        Write-Info "Get it from https://www.python.org/downloads/"
        Write-Info "Tick 'Add python.exe to PATH' during setup, then run this again."
        Fail "Python is missing."
    }

    Write-Ok "$found is Python $ver"
    $script:Python = $found
}

# ── 2. find a running ComfyUI ────────────────────────────────────────────
function Test-ComfyUrl {
    param([string]$Url)
    try {
        $r = Invoke-RestMethod -Uri "$Url/system_stats" -TimeoutSec 3 -ErrorAction Stop
        return ($null -ne $r.system)
    } catch { return $false }
}

function Find-RunningComfy {
    Write-Step "Looking for a ComfyUI that is already running"

    foreach ($port in $ProbePorts) {
        $url = "http://127.0.0.1:$port"
        if (-not (Test-ComfyUrl $url)) { continue }

        $script:ComfyUrl = $url
        Write-Ok "found one answering on port $port"

        # Ask Windows which process owns the port, then read its command line —
        # that gives the real folder instead of guessing at paths.
        try {
            $conn = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction Stop | Select-Object -First 1
            $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$($conn.OwningProcess)" -ErrorAction Stop
            if ($proc.CommandLine -match '(?i)"?([A-Z]:\\[^"]*?)\\main\.py') {
                $dir = $Matches[1]
                if (Test-Path (Join-Path $dir 'comfy')) {
                    $script:ComfyDir = (Resolve-Path $dir).Path
                    Write-Ok "it lives in $($script:ComfyDir)"
                }
            }
            if (-not $script:ComfyDir -and $proc.ExecutablePath) {
                # A venv python sits in <install>\venv\Scripts\python.exe
                $guess = Split-Path (Split-Path (Split-Path $proc.ExecutablePath -Parent) -Parent) -Parent
                if ($guess -and (Test-Path (Join-Path $guess 'comfy'))) {
                    $script:ComfyDir = (Resolve-Path $guess).Path
                    Write-Ok "it lives in $($script:ComfyDir)"
                }
            }
        } catch { }
        return $true
    }

    Write-Warn "nothing answered on any of the usual ports"
    return $false
}

# ── 3. find ComfyUI on disk ──────────────────────────────────────────────
function Test-LooksLikeComfy {
    param([string]$Path)
    if (-not $Path) { return $false }
    return ((Test-Path (Join-Path $Path 'main.py')) -and (Test-Path (Join-Path $Path 'comfy')))
}

function Find-ComfyOnDisk {
    Write-Step "Looking for ComfyUI on disk"

    $candidates = @(
        (Join-Path $env:USERPROFILE 'ComfyUI'),
        (Join-Path $env:USERPROFILE 'comfyui'),
        (Join-Path $env:USERPROFILE 'Documents\ComfyUI'),
        (Join-Path $env:USERPROFILE 'SwarmUI\dlbackend\ComfyUI'),
        (Join-Path $env:USERPROFILE 'StabilityMatrix\Packages\ComfyUI'),
        (Join-Path $ForgeDir 'ComfyUI'),
        'C:\ComfyUI',
        'D:\ComfyUI'
    )
    foreach ($c in $candidates) {
        if (Test-LooksLikeComfy $c) {
            $script:ComfyDir = (Resolve-Path $c).Path
            Write-Ok "found $($script:ComfyDir)"
            return $true
        }
    }

    # Nothing obvious — sweep the profile folder, kept shallow so this does not
    # turn into a minutes-long crawl of every drive.
    Write-Info "checking a little wider..."
    try {
        $hit = Get-ChildItem -Path $env:USERPROFILE -Directory -Filter 'comfy' -Recurse -Depth 4 `
                   -ErrorAction SilentlyContinue | Select-Object -First 20
        foreach ($d in $hit) {
            if (Test-LooksLikeComfy $d.Parent.FullName) {
                $script:ComfyDir = $d.Parent.FullName
                Write-Ok "found $($script:ComfyDir)"
                return $true
            }
        }
    } catch { }

    Write-Warn "no ComfyUI on disk either"
    return $false
}

# ── 4. install ComfyUI ───────────────────────────────────────────────────
function Install-Comfy {
    param([string]$Target)

    Write-Step "Installing ComfyUI into $Target"
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        Fail "git is needed to install ComfyUI. Get it from https://git-scm.com/download/win and run this again."
    }
    if ((Test-Path $Target) -and (Get-ChildItem $Target -Force -ErrorAction SilentlyContinue)) {
        Fail "$Target already exists and is not empty. Empty it, or pick another folder."
    }

    git clone --depth 1 https://github.com/comfyanonymous/ComfyUI $Target
    if ($LASTEXITCODE -ne 0) { Fail "Download failed." }
    Write-Ok "source downloaded"

    Write-Info "building its virtual environment (this takes a few minutes)..."
    & $script:Python -m venv (Join-Path $Target 'venv')
    $pip = Join-Path $Target 'venv\Scripts\pip.exe'
    & $pip install --quiet --upgrade pip

    # PyTorch is the big one and the wheel depends on the graphics card. Ask
    # rather than guess — the wrong build either fails or silently runs on CPU.
    Write-Host ""
    Write-Host "  Which graphics card will run this?"
    Write-Host "    1) NVIDIA        (CUDA)"
    Write-Host "    2) AMD           (DirectML)"
    Write-Host "    3) None / CPU    (slow, but it works)"
    switch (Ask "Choose 1-3" "1") {
        '2' { & $pip install torch-directml; & $pip install torch torchvision }
        '3' { & $pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu }
        default { & $pip install torch torchvision --index-url https://download.pytorch.org/whl/cu124 }
    }
    & $pip install --quiet -r (Join-Path $Target 'requirements.txt')

    # DISTRIBUTION SAFETY POLICY (2026-08-19): everything this installer puts
    # on someone's PC must be official/mainstream — official ComfyUI repo,
    # official PyTorch wheels, mainstream deps only. Niche compiled wheels
    # (mypyc builds, private GPU wheels) get blocked by Windows Smart App
    # Control on end-user machines, which kills the app with no explanation.
    # This installer therefore NEVER installs custom nodes, ComfyUI-Manager,
    # or third-party wheels. Builders verify a venv with:
    #     python scripts\audit_native_deps.py <venv>
    if ($env:PF_BUILD_AUDIT -eq '1') {
        Write-Step "Builder audit: native binaries in the new venv"
        & $script:Python (Join-Path $PSScriptRoot 'audit_native_deps.py') (Join-Path $Target 'venv')
    }

    $script:ComfyDir = (Resolve-Path $Target).Path
    $script:ComfyUrl = 'http://127.0.0.1:8188'
    Write-Ok "ComfyUI installed"
    Write-Info "Start it later with:"
    Write-Info "    cd `"$($script:ComfyDir)`" ; .\venv\Scripts\python.exe main.py"
}

# ── 5. decide what to do about ComfyUI ───────────────────────────────────
function Resolve-Comfy {
    if (Find-RunningComfy) {
        if ($script:ComfyDir) { return }
        Write-Warn "it is running, but its folder could not be worked out"
    }
    if (-not $script:ComfyDir) {
        if (Find-ComfyOnDisk) { return }
    }
    if ($Check) { return }

    Write-Step "No ComfyUI found"
    Write-Host "  The Forge needs ComfyUI to make anything. Choose:"
    Write-Host ""
    Write-Host "    1) Install it now, in its own folder"
    Write-Host "    2) I already have it - let me type where"
    Write-Host "    3) Skip for now (the Forge installs, but cannot render yet)"
    Write-Host ""

    switch (Ask "Choose 1-3" "1") {
        '1' {
            $t = Ask "Install it where" (Join-Path $env:USERPROFILE 'ComfyUI')
            Install-Comfy $t
        }
        '2' {
            while ($true) {
                $p = Ask "Full path to your ComfyUI folder" ''
                if (-not $p) {
                    Write-Warn "nothing typed"
                } elseif (Test-LooksLikeComfy $p) {
                    $script:ComfyDir = (Resolve-Path $p).Path
                    Write-Ok "using $($script:ComfyDir)"
                    break
                } else {
                    Write-Warn "$p does not look like ComfyUI (no main.py and comfy\ inside)"
                }
                if (-not (AskYesNo "Try again?" 'y')) { break }
            }
        }
        default {
            Write-Warn "skipping ComfyUI - set paths.comfy_url in config.yaml later"
        }
    }
}

# ── 6. work out the model folders ────────────────────────────────────────
function Resolve-ModelPaths {
    Write-Step "Working out where the models live"

    $comfyModelDir = if ($script:ComfyDir) { Join-Path $script:ComfyDir 'models' } else { $null }
    if ($comfyModelDir -and (Test-Path $comfyModelDir)) {
        $script:ComfyModels = $comfyModelDir
        Write-Ok "using ComfyUI's own models folder: $($script:ComfyModels)"
    } else {
        $script:ComfyModels = Join-Path $ForgeDir 'models'
        if ($Check) {
            Write-Warn "no ComfyUI models folder; the Forge would make its own at $($script:ComfyModels)"
        } else {
            foreach ($sub in @('checkpoints','loras','vae','embeddings','upscale_models','llm_gguf')) {
                New-Item -ItemType Directory -Force -Path (Join-Path $script:ComfyModels $sub) | Out-Null
            }
            Write-Ok "no ComfyUI models folder, so the Forge made its own: $($script:ComfyModels)"
        }
    }

    if (-not $script:ComfyUrl) { $script:ComfyUrl = 'http://127.0.0.1:8188' }

    # ComfyUI can be told about extra model folders in a side file. If one is
    # there, those folders hold models too and the Forge should scan them.
    if ($script:ComfyDir) {
        $extra = Join-Path $script:ComfyDir 'extra_model_paths.yaml'
        if (Test-Path $extra) {
            $roots = Select-String -Path $extra -Pattern '^\s+base_path:\s*(.+)$' -ErrorAction SilentlyContinue |
                     ForEach-Object { $_.Matches[0].Groups[1].Value.Trim().Trim('"').Trim("'") } |
                     Where-Object { $_ -and (Test-Path $_) }
            if ($roots) {
                $script:ExtraRoots = @($roots)
                Write-Ok "picked up $($script:ExtraRoots.Count) extra model root(s)"
            }
        }
    }
}

# ── 7. keys ──────────────────────────────────────────────────────────────
function Get-Keys {
    Write-Step "Download keys (both optional - press Enter to skip)"

    Write-Host ""
    Write-Host "  CivitAI" -ForegroundColor White -NoNewline
    Write-Host " - for downloading checkpoints and LoRAs."
    Write-Host "  Get a key here (sign in, then Add API key):"
    Write-Info "https://civitai.com/user/account"
    $script:CivitaiKey = Ask "CivitAI API key" ''
    if ($script:CivitaiKey) { Write-Ok "CivitAI key saved" } else { Write-Warn "no CivitAI key - add it later in The Vault" }

    Write-Host ""
    Write-Host "  Hugging Face" -ForegroundColor White -NoNewline
    Write-Host " - for gated models such as LTX video."
    Write-Host "  Make a token here (type: Read):"
    Write-Info "https://huggingface.co/settings/tokens"
    $script:HfToken = Ask "Hugging Face token" ''
    if ($script:HfToken) { Write-Ok "Hugging Face token saved" } else { Write-Warn "no Hugging Face token - add it later in The Vault" }
}

# ── 8. install the Forge ─────────────────────────────────────────────────
function Install-Forge {
    Write-Step "Installing The Forge"

    $req = Join-Path $ForgeDir 'requirements.txt'
    if (-not (Test-Path $req)) {
        Fail "requirements.txt is missing. Run this script from inside the Forge folder."
    }

    if (Test-Path $Venv) {
        Write-Ok "virtual environment already there"
    } else {
        & $script:Python -m venv $Venv
        Write-Ok "virtual environment built"
    }

    $pip = Join-Path $Venv 'Scripts\pip.exe'
    & $pip install --quiet --upgrade pip
    Write-Info "installing dependencies (a few minutes)..."
    & $pip install --quiet -r $req
    if ($LASTEXITCODE -ne 0) { Fail "Dependency install failed." }
    Write-Ok "dependencies installed"

    New-Item -ItemType Directory -Force -Path (Join-Path $ForgeDir 'data')    | Out-Null
    New-Item -ItemType Directory -Force -Path (Join-Path $ForgeDir 'outputs') | Out-Null
}

# ── 9. write the config ──────────────────────────────────────────────────
function Write-ForgeConfig {
    Write-Step "Writing config.yaml"

    if (Test-Path $Config) {
        $backup = "$Config.bak-$(Get-Date -Format 'yyyyMMdd_HHmmss')"
        Copy-Item $Config $backup -Force
        Write-Ok "existing config backed up to $(Split-Path $backup -Leaf)"
    }

    # YAML wants forward slashes; Windows backslashes would need escaping.
    $models = $script:ComfyModels -replace '\\', '/'

    $lines = New-Object System.Collections.Generic.List[string]
    $lines.Add("# Written by Install-Forge.ps1 on $(Get-Date -Format 'yyyy-MM-dd HH:mm')")
    $lines.Add("")
    $lines.Add("paths:")
    $lines.Add("  comfy_models: $models")
    $lines.Add("  comfy_url: $($script:ComfyUrl)")
    $lines.Add("  model_roots:")
    $lines.Add("    - $models")
    foreach ($r in $script:ExtraRoots) { $lines.Add("    - $($r -replace '\\', '/')") }
    $lines.Add("  db: data/factory.db")
    $lines.Add("  tag_lists_dir: data/tag_lists")
    $lines.Add("  outputs: outputs")
    $lines.Add("  character_file: data/character.yaml")
    $lines.Add("  llm_dir: $models/llm_gguf")
    $lines.Add("")
    $lines.Add("# Local only by default. To reach it from a phone or tablet, put the")
    $lines.Add("# machine on a VPN such as Tailscale and set host to that address.")
    $lines.Add("serve:")
    $lines.Add('  host: "127.0.0.1"')
    $lines.Add("  port: 7860")
    $lines.Add("")
    $lines.Add("output:")
    $lines.Add("  format: webp")
    $lines.Add("  webp:")
    $lines.Add("    lossless: true")
    $lines.Add("    quality: 100")
    $lines.Add("    method: 6")
    $lines.Add("  keep_temp_png: false")
    $lines.Add("")
    $lines.Add("batch:")
    $lines.Add("  jobs_per_round: 10")
    $lines.Add("  images_per_job: 4")
    $lines.Add("")
    $lines.Add("ai_limits:")
    $lines.Add("  max_loras: 2")
    $lines.Add("  max_embeddings: 1")
    $lines.Add("")
    $lines.Add("character:")
    $lines.Add("  unlock_policy: after_round_complete")
    $lines.Add("")
    $lines.Add("downloads:")
    $lines.Add("  models_root: $models")
    $lines.Add("  max_concurrent: 2")

    # No BOM: some YAML readers choke on it.
    [System.IO.File]::WriteAllLines($Config, $lines, (New-Object System.Text.UTF8Encoding($false)))
    Write-Ok "config.yaml written"

    # Keys go in their own file, never in config.yaml — that way the config can
    # be shared or pasted into a bug report without leaking anything.
    if ($script:CivitaiKey -or $script:HfToken) {
        $keyfile = Join-Path $ForgeDir 'data\download_keys.json'
        $json = @{ civitai_api_key = $script:CivitaiKey; hf_token = $script:HfToken } | ConvertTo-Json
        [System.IO.File]::WriteAllText($keyfile, $json, (New-Object System.Text.UTF8Encoding($false)))
        Write-Ok "keys written to data\download_keys.json"
    }
}

# ── 10. a way to start it ────────────────────────────────────────────────
function Write-Launcher {
    $launcher = Join-Path $ForgeDir 'start-forge.cmd'
    $body = @(
        '@echo off',
        'REM Start The Forge. Written by the installer.',
        'cd /d "%~dp0"',
        '.venv\Scripts\python.exe -m prompt_factory serve %*'
    )
    # .cmd files need CRLF or cmd mis-parses them.
    [System.IO.File]::WriteAllText($launcher, ($body -join "`r`n") + "`r`n", (New-Object System.Text.ASCIIEncoding))
    Write-Ok "start-forge.cmd created"
}

# ── main ─────────────────────────────────────────────────────────────────
Show-Banner

if ($Check) {
    Write-Host "  Check only. Nothing will be installed or changed." -ForegroundColor White
    Test-Python
    Resolve-Comfy
    Resolve-ModelPaths
    Write-Step "What the installer would use"
    Write-Host "  ComfyUI folder : $(if ($script:ComfyDir) { $script:ComfyDir } else { '<none>' })"
    Write-Host "  ComfyUI URL    : $(if ($script:ComfyUrl) { $script:ComfyUrl } else { '<none>' })"
    Write-Host "  Models folder  : $(if ($script:ComfyModels) { $script:ComfyModels } else { '<none>' })"
    foreach ($r in $script:ExtraRoots) { Write-Host "  Extra root     : $r" }
    if (Test-Path (Join-Path $ForgeDir 'requirements.txt')) {
        Write-Host "  Config would go to: $Config"
    } else {
        Write-Warn "This script is not inside a Forge folder, so there is nothing to"
        Write-Warn "install into. Copy it to the Forge folder and run it from there."
    }
    Write-Host ""
    exit 0
}

Write-Host "  This sets up The Forge in:"
Write-Host "      $ForgeDir" -ForegroundColor White
Write-Host ""
if (-not (AskYesNo "Carry on?" 'y')) { Write-Host "  Nothing done."; exit 0 }

Test-Python
Resolve-Comfy
Resolve-ModelPaths
Get-Keys
Install-Forge
Write-ForgeConfig
Write-Launcher

Write-Step "Done"
Write-Host ""
Write-Host "  Start the Forge:"
Write-Host "      $ForgeDir\start-forge.cmd" -ForegroundColor White
Write-Host ""
Write-Host "  Then open:  http://127.0.0.1:7860" -ForegroundColor White
if ($script:ComfyDir) {
    Write-Host ""
    Write-Host "  ComfyUI must be running too:"
    Write-Info "cd `"$($script:ComfyDir)`" ; .\venv\Scripts\python.exe main.py"
} else {
    Write-Host ""
    Write-Warn "No ComfyUI is set up. Nothing will render until you add one"
    Write-Warn "in The Vault, or run this installer again."
}
Write-Host ""
