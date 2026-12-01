#!/usr/bin/env python3
"""Find the graphics card, then install ComfyUI from a matching template.

The Forge installers (Install-Forge.ps1, install-forge-linux.sh) call this.
It only needs the Python standard library, so it runs before any venv exists.

Templates
  cuda          NVIDIA. Official PyTorch CUDA build, picked from the card's age
                and the driver. VRAM mode (normal / low / very low) from the card.
  rocm-frozen   AMD. The exact set The Forge was tested on, frozen in time:
                ComfyUI 639c8fa + ROCm 7.10.0 + torch 2.9.1 (all from AMD's
                official repo.amd.com) + every package version locked.
                Strix Halo (gfx1151), Strix Point (gfx1150), RX 9000 (gfx120X).
  rocm-current  AMD. AMD's newest official ROCm build for the card. Newer, less tested.
  directml      AMD / Intel on Windows without ROCm support. Slow, but runs on most cards.
  cpu           No usable graphics card. Very slow.

Usage
  python comfy_setup.py detect [--json]
  python comfy_setup.py install --target DIR [--result FILE] [--port 8188]
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
IS_WIN = os.name == "nt"

COMFY_REPO = "https://github.com/comfyanonymous/ComfyUI"
FROZEN_COMMIT = "639c8fa788916dc1c6ecd0fb5d65fa2c00e323fb"
FROZEN_ROCM = "7.10.0"
FROZEN_PKGS = ["torch==2.9.1+rocm7.10.0", "torchvision==0.24.0+rocm7.10.0", "torchaudio==2.9.0+rocm7.10.0"]
FROZEN_FAMILIES = {"gfx1151", "gfx1150", "gfx120X-all"}
FROZEN_CONSTRAINTS = HERE / "comfy_profiles" / "rocm-frozen-7.10.constraints.txt"
AMD_INDEX = "https://repo.amd.com/rocm/whl/{family}/"
TORCH_INDEX = "https://download.pytorch.org/whl/{tag}"
APU_FAMILIES = {"gfx1150", "gfx1151", "gfx1152"}

# Windows card names -> AMD wheel family (Linux reads the real gfx id instead).
AMD_NAME_FAMILY = [
    (r"8060S|8050S|8040S|Strix Halo|AI Max", "gfx1151"),
    (r"\b890M\b|\b880M\b", "gfx1150"),
    (r"\b860M\b|\b840M\b|\b820M\b", "gfx1152"),
    (r"RX 9\d{3}|AI PRO R9\d{3}", "gfx120X-all"),
    (r"RX 7\d{3}|PRO W7\d{3}|\b7[0-9]0M\b", "gfx110X-all"),
    (r"RX 6\d{3}|PRO W6\d{3}|\b6[0-9]0M\b", "gfx103X-all"),
]

TEMPLATES = {
    "cuda": "NVIDIA CUDA",
    "rocm-frozen": "AMD ROCm, frozen (the tested Strix Halo set: ROCm 7.10.0, torch 2.9.1)",
    "rocm-current": "AMD ROCm, current (AMD's newest official build)",
    "directml": "AMD / Intel DirectML (Windows; slow, works on most cards)",
    "cpu": "CPU only (very slow)",
}

VRAM_MODES = {
    "high": ("Big VRAM: keep models loaded", ["--highvram"]),
    "normal": ("Normal", []),
    "low": ("Low VRAM (--lowvram)", ["--lowvram"]),
    "tiny": ("Very low VRAM (--novram)", ["--novram"]),
}


# ── small helpers ─────────────────────────────────────────────────────────
def say(msg: str = "") -> None:
    print(msg, flush=True)


def run(cmd: list[str], cwd: Path | None = None, check: bool = True) -> int:
    say("      $ " + " ".join(cmd))
    r = subprocess.run(cmd, cwd=str(cwd) if cwd else None)
    if check and r.returncode != 0:
        raise SystemExit(f"error: this step failed (exit {r.returncode}).")
    return r.returncode


def out(cmd: list[str], timeout: int = 15) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.stdout if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def ask(prompt: str, default: str = "") -> str:
    hint = f" [{default}]" if default else ""
    try:
        r = input(f"  {prompt}{hint}: ").strip()
    except EOFError:
        r = ""
    return r or default


# ── detection ─────────────────────────────────────────────────────────────
def _nvidia() -> list[dict]:
    exe = shutil.which("nvidia-smi")
    if not exe and IS_WIN:
        cand = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvidia-smi.exe"
        exe = str(cand) if cand.is_file() else None
    if not exe:
        return []
    txt = out([exe, "--query-gpu=name,memory.total,compute_cap,driver_version",
               "--format=csv,noheader,nounits"])
    gpus = []
    for line in txt.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 2:
            continue
        try:
            vram = round(float(parts[1]) / 1024, 1)
        except ValueError:
            vram = 0.0
        cc = parts[2] if len(parts) > 2 else ""
        drv = parts[3] if len(parts) > 3 else ""
        gpus.append({"vendor": "nvidia", "name": parts[0], "vram_gb": vram,
                     "compute_cap": cc, "driver": drv, "family": ""})
    return gpus


def _windows_adapters() -> list[dict]:
    import winreg  # noqa: PLC0415 - Windows only

    base = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    gpus = []
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base)
    except OSError:
        return gpus
    i = 0
    while True:
        try:
            sub = winreg.EnumKey(root, i)
        except OSError:
            break
        i += 1
        if not sub.isdigit():
            continue
        try:
            k = winreg.OpenKey(root, sub)
        except OSError:
            continue

        def val(name):
            try:
                return winreg.QueryValueEx(k, name)[0]
            except OSError:
                return None

        name = str(val("DriverDesc") or "")
        dev = str(val("MatchingDeviceId") or "").upper()
        mem = val("HardwareInformation.qwMemorySize")
        if mem is None:
            mem = val("HardwareInformation.MemorySize")
        if isinstance(mem, (bytes, bytearray)):
            mem = int.from_bytes(mem[:8], "little")
        vram = round(int(mem or 0) / 1024 ** 3, 1)
        vendor = ("nvidia" if "VEN_10DE" in dev else "amd" if "VEN_1002" in dev
                  else "intel" if "VEN_8086" in dev else "")
        if not vendor or not name:
            continue
        family = ""
        if vendor == "amd":
            for pat, fam in AMD_NAME_FAMILY:
                if re.search(pat, name, re.I):
                    family = fam
                    break
        gpus.append({"vendor": vendor, "name": name, "vram_gb": vram,
                     "compute_cap": "", "driver": "", "family": family})
    return gpus


def _gfx_family(gfx: str) -> str:
    g = gfx.lower()
    if g in ("gfx1150", "gfx1151", "gfx1152"):
        return g
    if g.startswith("gfx110"):
        return "gfx110X-all"
    if g.startswith("gfx120"):
        return "gfx120X-all"
    if g.startswith("gfx103"):
        return "gfx103X-all"
    return ""


def _linux_adapters() -> list[dict]:
    gpus = []
    gfx_ids = []
    for props in sorted(Path("/sys/class/kfd/kfd/topology/nodes").glob("*/properties")):
        try:
            m = re.search(r"gfx_target_version\s+(\d+)", props.read_text())
        except OSError:
            continue
        if m and int(m.group(1)) > 0:
            v = int(m.group(1))
            gfx_ids.append(f"gfx{v // 10000}{(v // 100) % 100:x}{v % 100:x}")
    for card in sorted(Path("/sys/class/drm").glob("card[0-9]")):
        dev = card / "device"
        try:
            vendor_id = (dev / "vendor").read_text().strip().lower()
        except OSError:
            continue
        vendor = {"0x1002": "amd", "0x10de": "nvidia", "0x8086": "intel"}.get(vendor_id, "")
        if vendor != "amd":
            continue  # NVIDIA comes from nvidia-smi, Intel is not used
        try:
            vram = round(int((dev / "mem_info_vram_total").read_text()) / 1024 ** 3, 1)
        except (OSError, ValueError):
            vram = 0.0
        name = ""
        try:
            name = (dev / "product_name").read_text().strip()
        except OSError:
            pass
        gfx = gfx_ids.pop(0) if gfx_ids else ""
        gpus.append({"vendor": "amd", "name": name or f"AMD GPU ({gfx or 'unknown'})",
                     "vram_gb": vram, "compute_cap": "", "driver": "",
                     "family": _gfx_family(gfx), "gfx": gfx})
    return gpus


def detect() -> dict:
    """The best graphics card on this PC, or a 'cpu' entry."""
    gpus = _nvidia()
    others = _windows_adapters() if IS_WIN else _linux_adapters()
    for g in others:
        if g["vendor"] == "nvidia":
            continue  # nvidia-smi already gave the better numbers
        gpus.append(g)
    if not gpus:
        return {"vendor": "none", "name": "no graphics card found", "vram_gb": 0.0,
                "compute_cap": "", "driver": "", "family": ""}
    rank = {"nvidia": 3, "amd": 2, "intel": 1}
    gpus.sort(key=lambda g: (rank.get(g["vendor"], 0), g["vram_gb"]), reverse=True)
    best = gpus[0]
    best["all"] = [f'{g["name"]} ({g["vram_gb"]} GB)' for g in gpus]
    return best


def cuda_tag(gpu: dict) -> str:
    """Which PyTorch CUDA build fits this card and driver."""
    try:
        cc = float(gpu.get("compute_cap") or 0)
    except ValueError:
        cc = 0.0
    try:
        drv = float(".".join(str(gpu.get("driver") or "0").split(".")[:2]))
    except ValueError:
        drv = 0.0
    if cc >= 12.0 or re.search(r"RTX 50\d\d", gpu.get("name", "")):
        return "cu130" if drv >= 580 else "cu128"
    if cc >= 7.5 and drv >= 580:
        return "cu130"
    return "cu126"


def recommend(gpu: dict) -> str:
    v = gpu["vendor"]
    if v == "nvidia":
        return "cuda"
    if v == "amd":
        fam = gpu.get("family", "")
        if fam in FROZEN_FAMILIES:
            return "rocm-frozen"
        if fam:
            return "rocm-current"
        return "directml" if IS_WIN else "cpu"
    if v == "intel" and IS_WIN:
        return "directml"
    return "cpu"


def vram_mode_for(vram: float, apu: bool) -> str:
    if apu:
        return "high" if vram >= 24 else "normal"
    if vram <= 0:
        return "normal"
    if vram < 6:
        return "tiny"
    if vram < 10:
        return "low"
    if vram >= 24:
        return "high"
    return "normal"


# ── install ───────────────────────────────────────────────────────────────
def find_python(need_312: bool) -> list[str]:
    if need_312:
        if IS_WIN and shutil.which("py"):
            if out(["py", "-3.12", "-c", "print(1)"]).strip() == "1":
                return ["py", "-3.12"]
        for c in ("python3.12", "python3", "python"):
            exe = shutil.which(c)
            if exe and out([exe, "-c", "import sys;print('%d.%d'%sys.version_info[:2])"]).strip() == "3.12":
                return [exe]
        return []
    return [sys.executable]


def venv_python(target: Path) -> Path:
    return target / "venv" / ("Scripts/python.exe" if IS_WIN else "bin/python")


def get_comfy(target: Path, frozen: bool) -> None:
    if not shutil.which("git"):
        raise SystemExit("error: git is needed to get ComfyUI. Install git, then run the installer again.")
    if (target / "main.py").is_file() and (target / "comfy").is_dir():
        say("  ComfyUI was already downloaded here (an earlier run stopped) - continuing.")
        return
    if target.exists() and any(target.iterdir()):
        raise SystemExit(f"error: {target} already exists and is not empty. Empty it, or pick another folder.")
    target.mkdir(parents=True, exist_ok=True)
    if frozen:
        run(["git", "init", "-q"], cwd=target)
        run(["git", "remote", "add", "origin", COMFY_REPO], cwd=target)
        run(["git", "fetch", "--depth", "1", "origin", FROZEN_COMMIT], cwd=target)
        run(["git", "checkout", "-q", "FETCH_HEAD"], cwd=target)
    else:
        run(["git", "clone", "--depth", "1", COMFY_REPO, str(target)])


def install(target: Path, gpu: dict, template: str, mode: str, port: int) -> dict:
    frozen = template == "rocm-frozen"
    amd = template.startswith("rocm")
    py = find_python(need_312=frozen or (amd and IS_WIN))
    if not py:
        raise SystemExit("error: this template needs Python 3.12. Install Python 3.12 "
                         "(python.org), then run the installer again.")
    say("\n==> Getting ComfyUI" + (f" (frozen at {FROZEN_COMMIT[:7]})" if frozen else " (newest)"))
    get_comfy(target, frozen)

    say("\n==> Building ComfyUI's Python environment")
    if not venv_python(target).is_file():
        run(py + ["-m", "venv", str(target / "venv")])
    vpy = str(venv_python(target))
    pip = [vpy, "-m", "pip", "install"]
    run(pip + ["--upgrade", "pip"])

    say("\n==> Installing PyTorch for " + TEMPLATES[template])
    fam = gpu.get("family", "")
    if template == "cuda":
        run(pip + ["torch", "torchvision", "torchaudio", "--index-url", TORCH_INDEX.format(tag=cuda_tag(gpu))])
    elif frozen:
        run(pip + ["--index-url", AMD_INDEX.format(family=fam), f"rocm[libraries]=={FROZEN_ROCM}"] + FROZEN_PKGS)
    elif template == "rocm-current":
        run(pip + ["--index-url", AMD_INDEX.format(family=fam), "rocm[libraries]", "torch", "torchvision", "torchaudio"])
    elif template == "directml":
        run(pip + ["torch-directml"])
    else:
        run(pip + ["torch", "torchvision", "torchaudio", "--index-url", TORCH_INDEX.format(tag="cpu")])

    say("\n==> Installing ComfyUI's other packages")
    req = ["-r", str(target / "requirements.txt")]
    if frozen and FROZEN_CONSTRAINTS.is_file():
        req += ["-c", str(FROZEN_CONSTRAINTS)]
    run(pip + req)

    # ── how ComfyUI starts ──
    flags = ["--port", str(port)]
    env: dict[str, str] = {}
    if amd:
        # ROCm reports "out of memory" with plenty free unless this is set.
        env["PYTORCH_HIP_ALLOC_CONF"] = "expandable_segments:True"
        if fam in APU_FAMILIES:
            flags.append("--disable-mmap")  # APUs: mmap of big files is slow or broken
    if template == "directml":
        flags.append("--directml")
    elif template == "cpu":
        flags.append("--cpu")
    else:
        flags += VRAM_MODES[mode][1]
    start = write_start_script(target, template, flags, env)
    gpu_ok = check_torch(vpy, template, env)
    return {"comfy_dir": str(target), "comfy_url": f"http://127.0.0.1:{port}",
            "start_script": str(start), "flags": flags, "env": env, "gpu_ok": gpu_ok}


def check_torch(vpy: str, template: str, env: dict) -> bool:
    """Load PyTorch once and ask it for the graphics card."""
    say("\n==> Checking that PyTorch can use the graphics card")
    if template == "cpu":
        code = "import torch; print('CPU', torch.__version__)"
    elif template == "directml":
        code = "import torch_directml as d; print('DirectML', d.device_name(0))"
    else:
        code = ("import torch; ok = torch.cuda.is_available(); "
                "print(('GPU ' + torch.cuda.get_device_name(0)) if ok else 'NO GPU'); "
                "raise SystemExit(0 if ok else 3)")
    r = subprocess.run([vpy, "-c", code], capture_output=True, text=True,
                       env=dict(os.environ, **env), timeout=600)
    text = (r.stdout + r.stderr).strip()
    if r.returncode == 0:
        say(f"  OK  {text.splitlines()[-1] if text else 'PyTorch loads'}")
        return True
    say("  !   PyTorch could not use the graphics card.")
    if "4551" in text or "Application Control" in text:
        say("      Windows Smart App Control blocked it. Fix: Settings > System > For developers >")
        say("      turn on Developer Mode, restart the PC, then start The Forge again.")
    else:
        last = text.splitlines()[-3:] if text else []
        for line in last:
            say(f"      {line[:200]}")
        say("      Update the graphics driver, restart the PC, then start The Forge again.")
    return False


def write_start_script(target: Path, template: str, flags: list[str], env: dict) -> Path:
    if IS_WIN:
        p = target / "start-comfyui.cmd"
        lines = ["@echo off", f"REM Start ComfyUI for The Forge. Template: {template}. Written by the installer.",
                 'cd /d "%~dp0"']
        lines += [f"set {k}={v}" for k, v in env.items()]
        lines.append(r"venv\Scripts\python.exe -s main.py " + " ".join(flags) + " %*")
        p.write_text("\r\n".join(lines) + "\r\n", encoding="ascii")
    else:
        p = target / "start-comfyui.sh"
        lines = ["#!/usr/bin/env bash", f"# Start ComfyUI for The Forge. Template: {template}. Written by the installer.",
                 'cd "$(dirname "${BASH_SOURCE[0]}")"']
        lines += [f"export {k}={v}" for k, v in env.items()]
        lines.append("exec venv/bin/python -s main.py " + " ".join(flags) + ' "$@"')
        p.write_text("\n".join(lines) + "\n", encoding="ascii")
        p.chmod(0o755)
    return p


# ── interactive flow ──────────────────────────────────────────────────────
def describe(gpu: dict) -> str:
    if gpu["vendor"] == "none":
        return "no graphics card found"
    extra = f", {gpu['family']}" if gpu.get("family") else ""
    vram = f"{gpu['vram_gb']} GB VRAM" if gpu["vram_gb"] else "VRAM size unknown"
    return f"{gpu['name']} - {vram}{extra}"


def choose(gpu: dict, auto: bool = False) -> tuple[dict, str, str]:
    say("\n==> Looking at the graphics card")
    say(f"  Found: {describe(gpu)}")
    for other in gpu.get("all", [])[1:]:
        say(f"  (also: {other})")

    if auto:
        # No questions: take what was found. Ask only what cannot be guessed.
        template = recommend(gpu)
        if template.startswith("rocm") and not gpu.get("family"):
            template = "directml" if IS_WIN else "cpu"
        apu = gpu.get("family", "") in APU_FAMILIES
        mode = vram_mode_for(gpu["vram_gb"], apu) if template not in ("directml", "cpu") else "normal"
        say(f"  Template: {TEMPLATES[template]}")
        if template not in ("directml", "cpu"):
            say(f"  VRAM mode: {VRAM_MODES[mode][0]}")
        return gpu, template, mode

    # VRAM: shown first, the user only types when it is wrong.
    if gpu["vendor"] != "none":
        typed = ask("VRAM in GB (Enter keeps what was found)", str(gpu["vram_gb"] or ""))
        try:
            gpu["vram_gb"] = float(typed)
        except ValueError:
            pass

    rec = recommend(gpu)
    keys = list(TEMPLATES)
    say("\n  ComfyUI templates:")
    for i, k in enumerate(keys, 1):
        mark = "   <- recommended" if k == rec else ""
        say(f"    {i}) {TEMPLATES[k]}{mark}")
    if gpu["vendor"] == "amd" and gpu.get("family") not in FROZEN_FAMILIES:
        say("    (the frozen set only exists for Strix Halo, Strix Point and RX 9000 cards)")
    pick = ask("Choose 1-5", str(keys.index(rec) + 1))
    template = keys[int(pick) - 1] if pick.isdigit() and 1 <= int(pick) <= len(keys) else rec
    if template == "rocm-frozen" and gpu.get("family") not in FROZEN_FAMILIES:
        say("  ! The frozen set has no build for this card. Using AMD ROCm, current.")
        template = "rocm-current"
    if template.startswith("rocm") and not gpu.get("family"):
        fam_keys = ["gfx1151", "gfx1150", "gfx1152", "gfx120X-all", "gfx110X-all", "gfx103X-all"]
        say("  Which AMD family is the card? 1) Strix Halo  2) Strix Point  3) Krackan  "
            "4) RX 9000  5) RX 7000 / 780M  6) RX 6000")
        f = ask("Choose 1-6", "5")
        gpu["family"] = fam_keys[int(f) - 1] if f.isdigit() and 1 <= int(f) <= 6 else "gfx110X-all"

    mode = "normal"
    if template not in ("directml", "cpu"):
        rec_mode = vram_mode_for(gpu["vram_gb"], gpu.get("family", "") in APU_FAMILIES)
        mkeys = list(VRAM_MODES)
        say("\n  VRAM mode:")
        for i, k in enumerate(mkeys, 1):
            mark = "   <- recommended" if k == rec_mode else ""
            say(f"    {i}) {VRAM_MODES[k][0]}{mark}")
        m = ask("Choose 1-4", str(mkeys.index(rec_mode) + 1))
        mode = mkeys[int(m) - 1] if m.isdigit() and 1 <= int(m) <= 4 else rec_mode
    return gpu, template, mode


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("detect")
    d.add_argument("--json", action="store_true")
    i = sub.add_parser("install")
    i.add_argument("--target", required=True)
    i.add_argument("--result", default="")
    i.add_argument("--port", type=int, default=8188)
    i.add_argument("--auto", action="store_true", help="no questions: use what was found")
    a = ap.parse_args()

    gpu = detect()
    if a.cmd == "detect":
        gpu["recommended"] = recommend(gpu)
        gpu["vram_mode"] = vram_mode_for(gpu["vram_gb"], gpu.get("family", "") in APU_FAMILIES)
        if gpu["vendor"] == "nvidia":
            gpu["cuda_build"] = cuda_tag(gpu)
        say(json.dumps(gpu, indent=1) if a.json else f"{describe(gpu)}  ->  {TEMPLATES[gpu['recommended']]}")
        return 0

    gpu, template, mode = choose(gpu, auto=a.auto)
    res = install(Path(a.target).expanduser().resolve(), gpu, template, mode, a.port)
    res.update({"template": template, "vram_mode": mode, "gpu": describe(gpu),
                "vram_gb": gpu["vram_gb"], "family": gpu.get("family", "")})
    if a.result:
        Path(a.result).write_text(json.dumps(res, indent=1), encoding="utf-8")
    say("\n  OK  ComfyUI is ready. Start it with:")
    say(f"      {res['start_script']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
