# Guide: Parse ComfyUI Linux install docs → update `build.sh`

**Source of truth (re-check when updating):**  
[ComfyUI Wiki — Install on Linux](https://comfyui-wiki.com/en/install/install-comfyui/install-comfyui-on-linux)

**Official repo (steps change):**  
[github.com/comfyanonymous/ComfyUI](https://github.com/comfyanonymous/ComfyUI)

**Prompt Factory entrypoints:**

| File | Role |
|------|------|
| `build.sh` | Linux/macOS launcher → `scripts/pf_build.py` |
| `build.bat` / `build.ps1` | Windows launchers (same Python installer) |
| `scripts/pf_build.py` | Shared installer logic (tiers, models, Comfy, DB) |
| `prompt_factory/install/comfy_portable.py` | **Windows** portable `.7z` only |
| `prompt_factory/install/comfy_linux.py` | **Linux** Comfy (CLI or manual clone) |

---

## 1. How to *parse* the wiki page

When the wiki (or Comfy release notes) changes, extract these **blocks** only:

### A. System requirements → build preflight

| Wiki claim | What to put in `build.sh` / scan |
|------------|----------------------------------|
| Python **3.12 or 3.13** (3.13 recommended) | Prefer `python3.13` → `3.12` → `3.11` (PF still supports 3.11) |
| NVIDIA CUDA / AMD ROCm / Intel Arc | GPU vendor branch for PyTorch index URL |
| RAM 8 GB min / 16 GB rec | Soft warn in scan (already in `system_scan`) |
| Disk 20 GB bare / 50–100+ models | Tier size checks (`demo` / `essential` / `full_ltx`) |

### B. Install method → which code path

Wiki lists **two** Linux methods (Desktop not supported on Linux):

| Method | Wiki steps | PF mapping |
|--------|------------|------------|
| **1. Comfy CLI (recommended)** | `pip install comfy-cli` → `comfy install` → `comfy launch` | `comfy_linux.install_via_cli()` |
| **2. Manual** | apt/pacman deps → `git clone` → `venv` → torch + `requirements.txt` → `python main.py` | `comfy_linux.install_manual()` |

**Windows still uses Comfy-Org portable `.7z`** — do **not** use Linux steps on Windows.

### C. PyTorch lines → `torch_hint` / install commands

Copy **exact** `pip install torch …` lines from the wiki when they bump CUDA/ROCm:

| GPU | Typical wiki pattern (verify on page) |
|-----|----------------------------------------|
| NVIDIA | `--extra-index-url https://download.pytorch.org/whl/cu130` (CUDA version **will** change) |
| AMD | `--index-url https://download.pytorch.org/whl/rocm7.2` |
| Intel | extra-index + Arc notes (often same CUDA wheel index + xpu docs) |

Update:

1. `prompt_factory/install/system_scan.py` → `torch_hint` string  
2. `prompt_factory/install/comfy_linux.py` → `TORCH_INSTALL` map  
3. Re-test one clean venv

### D. Launch / URL → run scripts

| Wiki | PF |
|------|-----|
| `comfy launch` or `python main.py` | User starts Comfy separately |
| `http://127.0.0.1:8188` | `paths.comfy_url` in `config.yaml` |
| Custom nodes / models next steps | LTX nodes: GGUF, LTXVideo, VHS; models via manifests |

### E. What *not* to put in `build.sh`

- Full model download lists (those live in `manifests/*.json`)  
- Hard-coded CUDA versions in the shell wrapper only — keep versions in Python so Windows + Linux share logic  
- Desktop installer steps (Linux unsupported)

---

## 2. Mental model of `build.sh`

```text
build.sh
  ├─ pick Python (3.13 > 3.12 > 3.11 > python3)
  ├─ optional: create .venv for PF itself
  ├─ ensure pip + venv package (apt/pacman hint)
  └─ exec: python scripts/pf_build.py "$@"
              ├─ system scan (GPU/VRAM)
              ├─ tier choice (demo/essential/full_ltx)
              ├─ pip requirements + torch hint
              ├─ Comfy: Windows portable OR Linux CLI/manual
              ├─ wire extra_model_paths.yaml
              ├─ download essentials from manifests
              └─ DB + tag CSV import
```

**Rule:** Keep `build.sh` thin. Parse the wiki into **Python install helpers**; shell only picks interpreter and OS packages.

---

## 3. Checklist when updating after a wiki change

1. Open the wiki; note date/CUDA/ROCm numbers.  
2. Diff against `comfy_linux.py` / `system_scan.py` torch URLs.  
3. Update TORCH map + comments with the wiki URL + date.  
4. On a Linux box (or WSL):  
   ```bash
   chmod +x build.sh
   ./build.sh --tier demo --yes --skip-comfy   # PF only
   ./build.sh --tier essential --yes           # + models + Comfy attempt
   ```
5. Confirm Comfy at `:8188` and PF `run.sh` at `:7860`.  
6. Bump a one-line note in `QUICKSTART.md` § Linux if user-facing.

---

## 4. Current wiki → our flags (as of guide write)

| Wiki step | PF flag / behavior |
|-----------|-------------------|
| Python 3.12/3.13 | `build.sh` prefers 3.13/3.12 |
| `comfy-cli` / `comfy install` | Linux default if Comfy missing (`--comfy-method cli`) |
| Manual clone + venv | `--comfy-method manual` |
| Skip Comfy | `--skip-comfy` |
| PyTorch CUDA/ROCm | Printed + optional install from scan `torch_hint` |
| Models / LoRAs / emb | `manifests/essential_*.json`, `embeddings_*.json`, `loras_*.json` |

---

## 5. Example: bump CUDA index

**Wiki says:** `pip install torch … --extra-index-url …/cu130`

**You change:**

```python
# prompt_factory/install/comfy_linux.py
TORCH_INSTALL["nvidia"] = (
    "pip install torch torchvision torchaudio "
    "--extra-index-url https://download.pytorch.org/whl/cu130"
)
```

and the same string in `system_scan` if it builds `torch_hint` separately.

**Do not** bake `cu130` into `build.sh` unless you also update the Python path.

---

## 6. Commands (copy/paste)

```bash
# From Prompt Factory root
chmod +x build.sh run.sh 2>/dev/null || true

# Interactive full install
./build.sh

# Non-interactive essential stills + auto Comfy on Linux
./build.sh --tier essential --yes

# Full LTX pack, manual Comfy method
./build.sh --tier full_ltx --yes --comfy-method manual

# PF only (user already has Comfy)
./build.sh --tier demo --yes --skip-comfy
```

Windows:

```bat
build.bat --tier essential --yes
```

---

## 7. Related docs

- `QUICKSTART.md` — end-user install  
- `manifests/essential_stills.json` / `essential_ltx.json` — download URLs  
- `docs/LTX23_ANIMATED_WEBP.md` — LTX weights / nodes  
- Outline: user `Documents/outline for the build batch file.txt`
