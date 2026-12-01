# Download Python deps, tag lists, Gemma E4B GGUF; wire multi-root models.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Py = "C:\Users\TestBench\AppData\Local\Programs\Python\Python311\python.exe"
if (-not (Test-Path $Py)) { $Py = "python" }

Write-Host "=== pip install ==="
& $Py -m pip install -U pip wheel
& $Py -m pip install -r requirements.txt
& $Py -m pip install huggingface_hub

$TagDir = Join-Path $Root "data\tag_lists"
New-Item -ItemType Directory -Force -Path $TagDir | Out-Null

Write-Host "=== Tag lists (dbr-e621 archive) ==="
# Known good merged + note to prefer separate lists; download recent CSVs via huggingface-style raw github
$tagUrls = @(
  # Merged convenience list (pt25, aliases, spc) — large but works out of the box
  "https://raw.githubusercontent.com/DraconicDragon/dbr-e621-lists-archive/main/tag-lists/danbooru_e621_merged/danbooru_e621_merged_2024-12-22_pt25-ia-dd-ed_spc.csv"
)

foreach ($url in $tagUrls) {
  $name = Split-Path $url -Leaf
  $dest = Join-Path $TagDir $name
  if (Test-Path $dest) {
    Write-Host "  exists $name"
    continue
  }
  Write-Host "  downloading $name ..."
  try {
    Invoke-WebRequest -Uri $url -OutFile $dest -UseBasicParsing
    Write-Host "  saved $dest ($([math]::Round((Get-Item $dest).Length/1MB,1)) MB)"
  } catch {
    Write-Host "  FAILED $url : $_"
  }
}

Write-Host "=== Gemma E4B GGUF → F:\models\llm_gguf\Gemma-E4B ==="
$LlmDir = "F:\models\llm_gguf\Gemma-E4B"
New-Item -ItemType Directory -Force -Path $LlmDir | Out-Null

& $Py -c @"
from pathlib import Path
from huggingface_hub import hf_hub_download

dest = Path(r'$LlmDir')
dest.mkdir(parents=True, exist_ok=True)
repo = 'HauhauCS/Gemma-4-E4B-Uncensored-HauhauCS-Aggressive'
files = [
    'Gemma-4-E4B-Uncensored-HauhauCS-Aggressive-Q5_K_P.gguf',
    'mmproj-Gemma-4-E4B-Uncensored-HauhauCS-Aggressive-f16.gguf',
]
for f in files:
    target = dest / f
    if target.is_file() and target.stat().st_size > 1_000_000:
        print('exists', f, target.stat().st_size)
        continue
    print('downloading', f, '...')
    path = hf_hub_download(repo_id=repo, filename=f, local_dir=str(dest), local_dir_use_symlinks=False)
    print('saved', path)
print('LLM dir:', dest)
"@

Write-Host "=== Symlink helper: G Comfy embeddings Lazy/Wai if missing ==="
# Comfy already maps F:/models via extra_model_paths.yaml — no full copy needed.
# Optional junction for local G embeddings folder convenience:
$GEmb = Join-Path $env:USERPROFILE "ComfyUI\models\embeddings"
$FEmb = "F:\models\embeddings"
if ((Test-Path $FEmb) -and (Test-Path $GEmb)) {
  foreach ($name in @("Lazy")) {
    $link = Join-Path $GEmb $name
    $target = Join-Path $FEmb $name
    if ((Test-Path $target) -and -not (Test-Path $link)) {
      Write-Host "  junction $link -> $target"
      cmd /c mklink /J "$link" "$target"
    } else {
      Write-Host "  skip $name (exists or no target)"
    }
  }
  # WaiIL lives at F:\models\embeddings\WaiIL25PosC.* — link single file if needed
  $waiSrc = Join-Path $FEmb "WaiIL25PosC.safetensors"
  $waiDst = Join-Path $GEmb "WaiIL25PosC.safetensors"
  if ((Test-Path $waiSrc) -and -not (Test-Path $waiDst)) {
    Write-Host "  hardlink/copy WaiIL25PosC to G embeddings"
    try {
      New-Item -ItemType HardLink -Path $waiDst -Target $waiSrc -ErrorAction Stop | Out-Null
    } catch {
      Copy-Item $waiSrc $waiDst -Force
    }
  }
}

Write-Host "=== Rebuild DB + multi-root scan ==="
# schema changed — recreate clean DB
$db = Join-Path $Root "data\factory.db"
if (Test-Path $db) {
  Remove-Item $db -Force
  Remove-Item "$db-*" -Force -ErrorAction SilentlyContinue
}
& $Py -m prompt_factory init
& $Py -m prompt_factory tags-import

Write-Host "=== DONE ==="
& $Py -c @"
import sqlite3
from pathlib import Path
c = sqlite3.connect(r'$Root\data\factory.db')
print('assets', c.execute('select count(*) from assets').fetchone()[0])
print('loras', c.execute("select count(*) from assets where kind='lora'").fetchone()[0])
print('embeddings', c.execute("select count(*) from assets where kind='embedding'").fetchone()[0])
print('base_stack', c.execute('select count(*) from assets where is_base_stack=1').fetchone()[0])
print('tags', c.execute('select count(*) from tags').fetchone()[0])
print('roots', list(c.execute('select distinct root_path from assets')))
"@
