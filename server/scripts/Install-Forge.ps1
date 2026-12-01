<#
.SYNOPSIS
    The Forge - Windows installer.

.DESCRIPTION
    Run it from inside the Forge folder:

        powershell -ExecutionPolicy Bypass -File scripts\Install-Forge.ps1 [-Quick]

    What it does, in order:
      1. Checks Python (with -Quick: installs Python 3.12 and git when missing).
      2. Hunts for ComfyUI - first anything already running, then on disk.
      3. If there is none, installs one from a template that fits the graphics
         card (scripts\comfy_setup.py: NVIDIA CUDA, AMD ROCm frozen, AMD ROCm
         current, DirectML, CPU). The card and its VRAM are found first.
      4. Offers a free starter model, so pictures can be made at once.
      5. Writes config.yaml (model folders, ComfyUI address, VRAM size).
      6. Asks for the optional CivitAI and Hugging Face keys (not with -Quick).

    -Quick asks only what cannot be guessed: it is for people who just want it
    to work. Nothing is overwritten without a backup.

    This is a plain script on purpose. A packaged .exe would need a code-signing
    certificate to avoid a SmartScreen warning. You can read every line of it.

.PARAMETER Check
    Look around and report what would be used, then stop. Writes nothing.

.PARAMETER Quick
    As few questions as possible; take what was found.
#>
[CmdletBinding()]
param(
    [switch]$Check,
    [switch]$Quick
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$ForgeDir  = Split-Path -Parent $PSScriptRoot          # ...\server
$ForgeRoot = Split-Path -Parent $ForgeDir              # ...\ (the repo folder)
$Venv      = Join-Path $ForgeDir '.venv'
$Config    = Join-Path $ForgeDir 'config.yaml'
$Quick     = [bool]$Quick -or ($env:FORGE_QUICK -eq '1')

# Ports a ComfyUI is commonly found on. 8188 is the stock one; the rest are
# what SwarmUI and other launchers hand out.
$ProbePorts = @(8188, 8189, 8190, 7821, 7822, 7823, 7824, 8288, 8888)

# Free starter models: on Hugging Face, no login, CreativeML OpenRAIL-M,
# both fit an 8 GB card.
$StarterModels = [ordered]@{
    '1' = @{ Name = 'Juggernaut XL v9 - realistic photos and general art'; GB = 6.6
             File = 'Juggernaut-XL_v9_RunDiffusionPhoto_v2.safetensors'
             Url  = 'https://huggingface.co/RunDiffusion/Juggernaut-XL-v9/resolve/main/Juggernaut-XL_v9_RunDiffusionPhoto_v2.safetensors'
             Steps = 30; Cfg = 4.5; Sampler = 'dpmpp_2m'; Scheduler = 'karras' }
    '2' = @{ Name = 'Illustrious XL v2.0 - anime and illustration'; GB = 6.5
             File = 'Illustrious-XL-v2.0.safetensors'
             Url  = 'https://huggingface.co/OnomaAIResearch/Illustrious-XL-v2.0/resolve/main/Illustrious-XL-v2.0.safetensors'
             Steps = 28; Cfg = 5.5; Sampler = 'euler_ancestral'; Scheduler = 'normal' }
}

$script:ComfyDir    = ''
$script:ComfyUrl    = ''
$script:ComfyStart  = ''
$script:ComfyModels = ''
$script:ExtraRoots  = @()
$script:Python      = ''
$script:CivitaiKey  = ''
$script:HfToken     = ''
$script:VramGb      = 0
$script:GpuText     = ''
$script:Starter     = @()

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

function Update-PathFromRegistry {
    $m = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $u = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = "$m;$u"
}

function Install-WithWinget {
    param([string]$Id, [string]$Label, [string[]]$Extra = @())
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        Fail "$Label is missing, and this PC has no winget to install it. Install $Label by hand, then run this again."
    }
    Write-Info "installing $Label (a minute or two)..."
    $wa = @('install', '-e', '--id', $Id, '--accept-package-agreements', '--accept-source-agreements', '--silent') + $Extra
    & winget @wa | Out-Null
    Update-PathFromRegistry
}

# ── 1. python and git ────────────────────────────────────────────────────
function Get-PythonPath {
    # Full path of a Python 3.10+ (3.12 first: the AMD and Windows builds need it).
    $tries = @(@('py', '-3.12'), @('python3.12'), @('python'), @('python3'), @('py', '-3'))
    $local = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'
    if (Test-Path $local) { $tries = @(, @($local)) + $tries }
    foreach ($t in $tries) {
        $exe = $t[0]
        if (-not (Test-Path $exe) -and -not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
        $rest = @($t | Select-Object -Skip 1)
        try {
            $info = & $exe @rest -c "import sys; print('%d.%d|%s' % (sys.version_info[0], sys.version_info[1], sys.executable))" 2>$null
        } catch { continue }
        if ($info -match '^3\.(\d+)\|(.+)$' -and [int]$Matches[1] -ge 10) {
            # The Windows Store stub "python" lives in WindowsApps and does nothing useful.
            if ($Matches[2] -like '*\WindowsApps\*') { continue }
            return @{ Path = $Matches[2].Trim(); Minor = [int]$Matches[1] }
        }
    }
    return $null
}

function Test-Python {
    Write-Step "Checking Python"
    $p = Get-PythonPath
    if ($Quick -and (-not $p -or $p.Minor -ne 12)) {
        if (-not $p) { Write-Warn "no Python found" } else { Write-Info "Python 3.$($p.Minor) found; 3.12 works best" }
        Install-WithWinget 'Python.Python.3.12' 'Python 3.12' @('--scope', 'user')
        $p = Get-PythonPath
    }
    if (-not $p) {
        Write-Info "Get it from https://www.python.org/downloads/ (3.12 recommended)."
        Write-Info "Tick 'Add python.exe to PATH' during setup, then run this again."
        Fail "Python is missing."
    }
    Write-Ok "Python 3.$($p.Minor): $($p.Path)"
    $script:Python = $p.Path
}

function Test-Git {
    if (Get-Command git -ErrorAction SilentlyContinue) { return }
    if ($Quick) {
        Install-WithWinget 'Git.Git' 'git'
        if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
            $g = [IO.Path]::Combine($env:ProgramFiles, 'Git', 'cmd')
            if (Test-Path -LiteralPath $g) { $env:Path = "$env:Path;$g" }
        }
    }
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        Fail "git is needed to install ComfyUI. Get it from https://git-scm.com/download/win and run this again."
    }
    Write-Ok "git is installed"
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
        # Ask Windows which process owns the port, then read its command line.
        try {
            $conn = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction Stop | Select-Object -First 1
            $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$($conn.OwningProcess)" -ErrorAction Stop
            if ($proc.CommandLine -match '(?i)"?([A-Z]:\\[^"]*?)\\main\.py') {
                $dir = $Matches[1]
                if (Test-Path (Join-Path $dir 'comfy')) { $script:ComfyDir = (Resolve-Path $dir).Path }
            }
            if (-not $script:ComfyDir -and $proc.ExecutablePath) {
                $guess = Split-Path (Split-Path (Split-Path $proc.ExecutablePath -Parent) -Parent) -Parent
                if ($guess -and (Test-Path (Join-Path $guess 'comfy'))) { $script:ComfyDir = (Resolve-Path $guess).Path }
            }
            if ($script:ComfyDir) { Write-Ok "it lives in $($script:ComfyDir)" }
        } catch { }
        return $true
    }
    Write-Info "nothing answered on the usual ports"
    return $false
}

# ── 3. find ComfyUI on disk ──────────────────────────────────────────────
function Test-LooksLikeComfy {
    param([string]$Path)
    if (-not $Path) { return $false }
    # Never let a missing drive or folder stop the installer: no drive layout is assumed.
    try {
        if (-not (Test-Path -LiteralPath $Path -PathType Container)) { return $false }
        return ((Test-Path -LiteralPath ([IO.Path]::Combine($Path, 'main.py'))) -and
                (Test-Path -LiteralPath ([IO.Path]::Combine($Path, 'comfy'))))
    } catch { return $false }
}

function Get-LocalDriveRoots {
    # The fixed disks this PC really has (C:\, maybe D:\, E:\ ...). Network and
    # removable drives are skipped: they can be slow or not there.
    try {
        return @([IO.DriveInfo]::GetDrives() | Where-Object { $_.DriveType -eq 'Fixed' -and $_.IsReady } |
                 ForEach-Object { $_.RootDirectory.FullName })
    } catch { return @() }
}

function Find-ComfyOnDisk {
    Write-Step "Looking for ComfyUI on disk"
    $docs = [Environment]::GetFolderPath('MyDocuments')
    $candidates = @(
        [IO.Path]::Combine($ForgeRoot, 'ComfyUI'),
        [IO.Path]::Combine($env:USERPROFILE, 'ComfyUI'),
        [IO.Path]::Combine($env:USERPROFILE, 'SwarmUI', 'dlbackend', 'ComfyUI'),
        [IO.Path]::Combine($env:USERPROFILE, 'StabilityMatrix', 'Packages', 'ComfyUI'),
        [IO.Path]::Combine($ForgeDir, 'ComfyUI')
    )
    if ($docs) { $candidates += [IO.Path]::Combine($docs, 'ComfyUI') }
    foreach ($root in Get-LocalDriveRoots) {
        $candidates += [IO.Path]::Combine($root, 'ComfyUI')
        $candidates += [IO.Path]::Combine($root, 'ComfyUI_windows_portable', 'ComfyUI')
    }
    foreach ($c in $candidates) {
        if (Test-LooksLikeComfy $c) {
            $start = [IO.Path]::Combine($c, 'start-comfyui.cmd')
            # Our own ComfyUI without its start script = an earlier run stopped
            # half way. Leave it to Install-Comfy, which carries on from there.
            if ($c -eq [IO.Path]::Combine($ForgeRoot, 'ComfyUI') -and -not (Test-Path -LiteralPath $start)) {
                Write-Info "found an unfinished ComfyUI from an earlier run - it will be finished"
                return $false
            }
            $script:ComfyDir = (Resolve-Path -LiteralPath $c).Path
            Write-Ok "found $($script:ComfyDir)"
            if (Test-Path -LiteralPath $start) { $script:ComfyStart = $start }
            return $true
        }
    }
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
    Write-Info "no ComfyUI on disk either"
    return $false
}

# ── 4. install ComfyUI from a template ───────────────────────────────────
function Install-Comfy {
    param([string]$Target)
    Test-Git
    $result = Join-Path $env:TEMP "forge-comfy-$(Get-Random).json"
    $a = @((Join-Path $PSScriptRoot 'comfy_setup.py'), 'install', '--target', $Target, '--result', $result)
    if ($Quick) { $a += '--auto' }
    & $script:Python @a
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $result)) { Fail "ComfyUI could not be installed (see the lines above)." }
    $r = Get-Content $result -Raw | ConvertFrom-Json
    Remove-Item $result -Force -ErrorAction SilentlyContinue
    $script:ComfyDir   = $r.comfy_dir
    $script:ComfyUrl   = $r.comfy_url
    $script:ComfyStart = $r.start_script
    if ($r.vram_gb) { $script:VramGb = [double]$r.vram_gb }
    $script:GpuText = $r.gpu
    Write-Ok "ComfyUI installed: $($r.template), $($r.vram_mode) VRAM mode"
    if (-not $r.gpu_ok) { Write-Warn "PyTorch could not use the graphics card yet (see above)." }
}

function Resolve-Comfy {
    if (Find-RunningComfy) {
        if ($script:ComfyDir) { return }
        Write-Warn "it is running, but its folder could not be worked out"
    }
    if (-not $script:ComfyDir) {
        if (Find-ComfyOnDisk) { return }
    }
    if ($Check) { return }

    $default = Join-Path $ForgeRoot 'ComfyUI'
    if ($Quick) {
        Write-Step "Installing ComfyUI (it makes the pictures)"
        Install-Comfy $default
        return
    }
    Write-Step "No ComfyUI found"
    Write-Host "  The Forge needs ComfyUI to make anything. Choose:"
    Write-Host ""
    Write-Host "    1) Install it now, with a template that fits this graphics card"
    Write-Host "    2) I already have it - let me type where"
    Write-Host "    3) Skip for now (the Forge installs, but cannot render yet)"
    Write-Host ""
    switch (Ask "Choose 1-3" "1") {
        '1' { Install-Comfy (Ask "Install it where" $default) }
        '2' {
            while ($true) {
                $p = Ask "Full path to your ComfyUI folder" ''
                if ($p -and (Test-LooksLikeComfy $p)) {
                    $script:ComfyDir = (Resolve-Path $p).Path
                    Write-Ok "using $($script:ComfyDir)"
                    break
                }
                Write-Warn "$p does not look like ComfyUI (no main.py and comfy\ inside)"
                if (-not (AskYesNo "Try again?" 'y')) { break }
            }
        }
        default { Write-Warn "skipping ComfyUI - set paths.comfy_url in config.yaml later" }
    }
}

# ── 5. graphics card (for the Forge's VRAM size) ─────────────────────────
function Get-GpuInfo {
    if ($script:VramGb -gt 0) { return }
    try {
        $j = & $script:Python (Join-Path $PSScriptRoot 'comfy_setup.py') detect --json | Out-String | ConvertFrom-Json
        $script:VramGb = [double]$j.vram_gb
        $script:GpuText = "$($j.name) - $($j.vram_gb) GB VRAM"
        Write-Step "Graphics card"
        Write-Ok $script:GpuText
    } catch { }
}

# ── 6. model folders ─────────────────────────────────────────────────────
function Resolve-ModelPaths {
    Write-Step "Working out where the models live"
    $comfyModelDir = if ($script:ComfyDir) { Join-Path $script:ComfyDir 'models' } else { $null }
    if ($comfyModelDir -and (Test-Path $comfyModelDir)) {
        $script:ComfyModels = $comfyModelDir
        Write-Ok "using ComfyUI's own models folder: $($script:ComfyModels)"
    } else {
        $script:ComfyModels = Join-Path $ForgeDir 'models'
        if ($Check) {
            Write-Info "no ComfyUI models folder; the Forge would make its own at $($script:ComfyModels)"
        } else {
            foreach ($sub in @('checkpoints','loras','vae','embeddings','upscale_models','llm_gguf')) {
                New-Item -ItemType Directory -Force -Path (Join-Path $script:ComfyModels $sub) | Out-Null
            }
            Write-Ok "no ComfyUI models folder, so the Forge made its own: $($script:ComfyModels)"
        }
    }
    if (-not $script:ComfyUrl) { $script:ComfyUrl = 'http://127.0.0.1:8188' }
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

# ── 7. a starter model ───────────────────────────────────────────────────
function Get-StarterModel {
    $ckpt = Join-Path $script:ComfyModels 'checkpoints'
    New-Item -ItemType Directory -Force -Path $ckpt | Out-Null
    $have = @(Get-ChildItem $ckpt -File -Include *.safetensors, *.ckpt -Recurse -ErrorAction SilentlyContinue)
    if ($have.Count -gt 0 -and -not $Quick) {
        Write-Step "Models"
        Write-Ok "$($have.Count) picture model(s) already there"
        return
    }
    Write-Step "A picture model (needed to make anything)"
    Write-Host "  What do you want to make?"
    Write-Host "    1) Realistic photos and general art   (Juggernaut XL, 6.6 GB)"
    Write-Host "    2) Anime and illustration             (Illustrious XL, 6.5 GB)"
    Write-Host "    3) Both                               (13 GB)"
    Write-Host "    4) Nothing now - I will add models myself"
    $pick = Ask "Choose 1-4" "1"
    $keys = switch ($pick) { '2' { @('2') } '3' { @('1', '2') } '4' { @() } default { @('1') } }
    foreach ($k in $keys) {
        $m = $StarterModels[$k]
        $dest = Join-Path $ckpt $m.File
        $script:Starter += $m
        if (Test-Path $dest) { Write-Ok "$($m.File) is already there"; continue }
        $free = -1
        try { $free = [math]::Round(([IO.DriveInfo]::new([IO.Path]::GetPathRoot($ckpt))).AvailableFreeSpace / 1GB, 1) } catch { }
        if ($free -ge 0 -and $free -lt ($m.GB + 2)) { Write-Warn "only $free GB free there - skipping $($m.Name)"; continue }
        Write-Info "downloading $($m.Name) ($($m.GB) GB). This can take a while."
        & curl.exe -L --fail --retry 5 --retry-delay 5 -C - -o "$dest.part" $m.Url
        if ($LASTEXITCODE -eq 0) {
            Move-Item "$dest.part" $dest -Force
            Write-Ok "$($m.File) downloaded"
        } else {
            Write-Warn "the download stopped. Run the installer again to continue where it stopped."
        }
    }
}

# ── 8. keys ──────────────────────────────────────────────────────────────
function Get-Keys {
    Write-Step "Download keys (both optional - press Enter to skip)"
    Write-Host ""
    Write-Host "  CivitAI" -ForegroundColor White -NoNewline
    Write-Host " - for downloading checkpoints and LoRAs."
    Write-Info "https://civitai.com/user/account"
    $script:CivitaiKey = Ask "CivitAI API key" ''
    if ($script:CivitaiKey) { Write-Ok "CivitAI key saved" } else { Write-Info "no CivitAI key - add it later in The Vault" }
    Write-Host ""
    Write-Host "  Hugging Face" -ForegroundColor White -NoNewline
    Write-Host " - for gated models such as LTX video."
    Write-Info "https://huggingface.co/settings/tokens"
    $script:HfToken = Ask "Hugging Face token" ''
    if ($script:HfToken) { Write-Ok "Hugging Face token saved" } else { Write-Info "no Hugging Face token - add it later in The Vault" }
}

# ── 9. install the Forge ─────────────────────────────────────────────────
function Install-Forge {
    Write-Step "Installing The Forge"
    $req = Join-Path $ForgeDir 'requirements.txt'
    if (-not (Test-Path $req)) { Fail "requirements.txt is missing. Run this script from inside the Forge folder." }
    if (Test-Path $Venv) {
        Write-Ok "virtual environment already there"
    } else {
        & $script:Python -m venv $Venv
        Write-Ok "virtual environment built"
    }
    $py = Join-Path $Venv 'Scripts\python.exe'
    & $py -m pip install --quiet --upgrade pip
    Write-Info "installing the Forge's packages (a few minutes)..."
    & $py -m pip install --quiet -r $req
    if ($LASTEXITCODE -ne 0) { Fail "Dependency install failed." }
    Write-Ok "packages installed"
    New-Item -ItemType Directory -Force -Path (Join-Path $ForgeDir 'data')    | Out-Null
    New-Item -ItemType Directory -Force -Path (Join-Path $ForgeDir 'outputs') | Out-Null
}

# ── 10. config ───────────────────────────────────────────────────────────
function Write-ForgeConfig {
    Write-Step "Writing config.yaml"
    if (Test-Path $Config) {
        $backup = "$Config.bak-$(Get-Date -Format 'yyyyMMdd_HHmmss')"
        Copy-Item $Config $backup -Force
        Write-Ok "existing config backed up to $(Split-Path $backup -Leaf)"
    }
    $models = $script:ComfyModels -replace '\\', '/'
    $lines = New-Object System.Collections.Generic.List[string]
    $lines.Add("# Written by Install-Forge.ps1 on $(Get-Date -Format 'yyyy-MM-dd HH:mm')")
    if ($script:GpuText) { $lines.Add("# Graphics card: $($script:GpuText)") }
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
    if ($script:Starter.Count -gt 0) {
        $m = $script:Starter[0]
        $lines.Add("generation:")
        $lines.Add("  checkpoint: $($m.File)")
        $lines.Add("  width: 832")
        $lines.Add("  height: 1216")
        $lines.Add("  steps: $($m.Steps)")
        $lines.Add("  cfg: $($m.Cfg)")
        $lines.Add("  sampler_name: $($m.Sampler)")
        $lines.Add("  scheduler: $($m.Scheduler)")
        $lines.Add("  seed_mode: fixed")
        $lines.Add("  timeout: 900")
        $lines.Add("")
    }
    if ($script:VramGb -gt 0) {
        $lines.Add("# Found by the installer. The video settings size themselves from it.")
        $lines.Add("ltx:")
        $lines.Add("  vram_gb: $($script:VramGb)")
        $lines.Add("")
    }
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
    [System.IO.File]::WriteAllLines($Config, $lines, (New-Object System.Text.UTF8Encoding($false)))
    Write-Ok "config.yaml written"

    # Keys go in their own file, never in config.yaml.
    if ($script:CivitaiKey -or $script:HfToken) {
        $keyfile = Join-Path $ForgeDir 'data\download_keys.json'
        $json = @{ civitai_api_key = $script:CivitaiKey; hf_token = $script:HfToken } | ConvertTo-Json
        [System.IO.File]::WriteAllText($keyfile, $json, (New-Object System.Text.UTF8Encoding($false)))
        Write-Ok "keys written to data\download_keys.json"
    }
}

# ── 11. ways to start it ─────────────────────────────────────────────────
function Write-Launcher {
    $launcher = Join-Path $ForgeDir 'start-forge.cmd'
    $body = @(
        '@echo off',
        'REM Start The Forge server. Written by the installer.',
        'cd /d "%~dp0"',
        '.venv\Scripts\python.exe -m prompt_factory serve %*'
    )
    [System.IO.File]::WriteAllText($launcher, ($body -join "`r`n") + "`r`n", (New-Object System.Text.ASCIIEncoding))
    Write-Ok "start-forge.cmd created"

    # What scripts\Start-TheForge.ps1 (the one-click start) needs to know.
    $launch = @{ comfy_url = $script:ComfyUrl; comfy_start = $script:ComfyStart; forge_url = 'http://127.0.0.1:7860' } | ConvertTo-Json
    [System.IO.File]::WriteAllText((Join-Path $ForgeDir 'data\launch.json'), $launch, (New-Object System.Text.UTF8Encoding($false)))
}

# ── main ─────────────────────────────────────────────────────────────────
Show-Banner

if ($Check) {
    Write-Host "  Check only. Nothing will be installed or changed." -ForegroundColor White
    $p = Get-PythonPath
    if ($p) { $script:Python = $p.Path; Write-Ok "Python 3.$($p.Minor)" } else { Write-Warn "no Python 3.10+ found" }
    if ($script:Python) {
        Write-Step "Graphics card"
        & $script:Python (Join-Path $PSScriptRoot 'comfy_setup.py') detect
    }
    Resolve-Comfy
    Resolve-ModelPaths
    Write-Step "What the installer would use"
    Write-Host "  ComfyUI folder : $(if ($script:ComfyDir) { $script:ComfyDir } else { '<none - would install one>' })"
    Write-Host "  ComfyUI URL    : $(if ($script:ComfyUrl) { $script:ComfyUrl } else { '<none>' })"
    Write-Host "  Models folder  : $(if ($script:ComfyModels) { $script:ComfyModels } else { '<none>' })"
    foreach ($r in $script:ExtraRoots) { Write-Host "  Extra root     : $r" }
    Write-Host "  Config would go to: $Config"
    Write-Host ""
    exit 0
}

if (-not $Quick) {
    Write-Host "  This sets up The Forge in:"
    Write-Host "      $ForgeDir" -ForegroundColor White
    Write-Host ""
    if (-not (AskYesNo "Carry on?" 'y')) { Write-Host "  Nothing done."; exit 0 }
}

Test-Python
Resolve-Comfy
Get-GpuInfo
Resolve-ModelPaths
Get-StarterModel
if (-not $Quick) { Get-Keys }
Install-Forge
Write-ForgeConfig
Write-Launcher

Write-Step "Done"
if ($script:ComfyStart) { Write-Info "ComfyUI starts with: $($script:ComfyStart)" }
Write-Info "The Forge starts with: $ForgeDir\start-forge.cmd"
exit 0
