"""Linux ComfyUI install helpers (Comfy CLI or manual clone).

Parsed from:
  https://comfyui-wiki.com/en/install/install-comfyui/install-comfyui-on-linux

Re-check torch CUDA/ROCm index URLs when the wiki or PyTorch site bumps versions.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Literal

Method = Literal["cli", "manual", "auto"]

# Wiki mid-2025 / guide snapshot — verify before major releases
TORCH_INSTALL = {
    "nvidia": (
        "pip install torch torchvision torchaudio "
        "--extra-index-url https://download.pytorch.org/whl/cu130"
    ),
    "amd": (
        "pip install torch torchvision torchaudio "
        "--index-url https://download.pytorch.org/whl/rocm7.2"
    ),
    "intel": (
        "pip install torch torchvision torchaudio "
        "--extra-index-url https://download.pytorch.org/whl/cu130"
    ),
    "unknown": "pip install torch torchvision torchaudio",
}

WIKI = "https://comfyui-wiki.com/en/install/install-comfyui/install-comfyui-on-linux"
COMFY_GIT = "https://github.com/comfyanonymous/ComfyUI.git"


def torch_install_cmd(gpu_vendor: str) -> str:
    v = (gpu_vendor or "unknown").lower()
    if v not in TORCH_INSTALL:
        v = "unknown"
    return TORCH_INSTALL[v]


def _run(cmd: list[str], *, cwd: Path | None = None, env: dict | None = None) -> int:
    print("  $", " ".join(cmd))
    r = subprocess.run(cmd, cwd=str(cwd) if cwd else None, env=env)
    return int(r.returncode)


def find_linux_comfy(root: Path) -> Path | None:
    """Locate an existing ComfyUI tree usable on Linux."""
    env = os.environ.get("COMFYUI_PATH") or os.environ.get("COMFY_PATH")
    candidates = []
    if env:
        candidates.append(Path(env))
    candidates.extend(
        [
            root / "ComfyUI",
            root / "ComfyUI_linux",
            Path.home() / "ComfyUI",
            Path.home() / "comfy" / "ComfyUI",
        ]
    )
    for p in candidates:
        if not p:
            continue
        p = Path(p).expanduser()
        if (p / "main.py").is_file():
            return p
        if (p / "ComfyUI" / "main.py").is_file():
            return p / "ComfyUI"
    # comfy-cli default is often ~/comfy/ComfyUI or similar
    home_comfy = Path.home() / "comfy"
    if home_comfy.is_dir():
        for sub in home_comfy.rglob("main.py"):
            if sub.parent.name.lower() in ("comfyui", "comfy"):
                return sub.parent
    return None


def install_via_cli(root: Path, *, yes: bool = False) -> dict[str, Any]:
    """
    Wiki: pip install comfy-cli && comfy install && comfy launch
    We only install; user launches separately.
    """
    py = sys.executable
    print("\n[comfy-linux] Method: Comfy CLI (recommended by wiki)")
    print(f"  wiki: {WIKI}")
    if _run([py, "-m", "pip", "install", "--upgrade", "comfy-cli"]) != 0:
        return {"ok": False, "message": "pip install comfy-cli failed", "method": "cli"}

    # comfy install into ./ComfyUI under project when possible
    env = os.environ.copy()
    dest = root / "ComfyUI"
    # comfy-cli uses `comfy --workspace` in some versions; try common flags
    attempts = [
        [py, "-m", "comfy_cli", "install", "--skip-manager"],
        ["comfy", "install"],
    ]
    # Prefer installing into project root workspace
    if not dest.exists():
        attempts.insert(
            0,
            ["comfy", "--workspace", str(root), "install"],
        )
        attempts.insert(
            0,
            [py, "-m", "comfy_cli", "--workspace", str(root), "install"],
        )

    code = 1
    for cmd in attempts:
        if shutil.which(cmd[0]) is None and cmd[0] not in (py, sys.executable):
            # bare `comfy` missing — try next
            if cmd[0] == "comfy":
                continue
        code = _run(cmd, cwd=root, env=env)
        if code == 0:
            break

    found = find_linux_comfy(root)
    if found:
        return {
            "ok": True,
            "path": str(found),
            "method": "cli",
            "message": f"ComfyUI ready at {found} (start with: comfy launch  OR  python main.py)",
        }
    if code == 0:
        return {
            "ok": True,
            "path": None,
            "method": "cli",
            "message": "comfy install exited 0 but main.py not found — run `comfy launch` once or set COMFYUI_PATH",
        }
    return {
        "ok": False,
        "method": "cli",
        "message": "comfy install failed — try: --comfy-method manual",
        "manual": (
            f"See {WIKI}\n"
            f"  pip install comfy-cli && comfy install && comfy launch\n"
        ),
    }


def install_manual(
    root: Path,
    *,
    gpu_vendor: str = "nvidia",
    yes: bool = False,
) -> dict[str, Any]:
    """
    Wiki manual path:
      git clone → python3 -m venv .venv → torch → requirements.txt → python main.py
    """
    print("\n[comfy-linux] Method: manual clone + venv")
    print(f"  wiki: {WIKI}")
    dest = root / "ComfyUI"
    if (dest / "main.py").is_file():
        return {"ok": True, "path": str(dest), "method": "manual", "message": f"Already present: {dest}"}

    if not shutil.which("git"):
        return {
            "ok": False,
            "method": "manual",
            "message": "git not found — install: sudo apt install git  (or pacman -S git)",
        }

    if dest.exists() and not (dest / "main.py").is_file():
        return {"ok": False, "method": "manual", "message": f"{dest} exists but has no main.py"}

    if _run(["git", "clone", "--depth", "1", COMFY_GIT, str(dest)]) != 0:
        return {"ok": False, "method": "manual", "message": "git clone failed"}

    venv_py = dest / ".venv" / "bin" / "python"
    if not venv_py.is_file():
        if _run([sys.executable, "-m", "venv", str(dest / ".venv")]) != 0:
            return {"ok": False, "method": "manual", "message": "python -m venv failed"}

    pip = [str(venv_py), "-m", "pip"]
    _run(pip + ["install", "--upgrade", "pip"])
    # Torch first (wiki order)
    torch_cmd = torch_install_cmd(gpu_vendor)
    print(f"  torch: {torch_cmd}")
    parts = torch_cmd.split()
    if parts[0] == "pip":
        _run(pip + parts[1:])
    req = dest / "requirements.txt"
    if req.is_file():
        _run(pip + ["install", "-r", str(req)])

    return {
        "ok": True,
        "path": str(dest),
        "method": "manual",
        "message": (
            f"ComfyUI at {dest}\n"
            f"  Activate: source {dest}/.venv/bin/activate\n"
            f"  Launch:   python main.py\n"
            f"  UI:       http://127.0.0.1:8188"
        ),
    }


def install_comfy_linux(
    root: Path,
    *,
    gpu_vendor: str = "nvidia",
    method: Method = "auto",
    yes: bool = False,
) -> dict[str, Any]:
    """Install ComfyUI on Linux if missing."""
    existing = find_linux_comfy(root)
    if existing:
        return {
            "ok": True,
            "path": str(existing),
            "method": "existing",
            "message": f"Found existing ComfyUI: {existing}",
        }

    m: Method = method
    if m == "auto":
        m = "cli"  # wiki recommended

    if m == "cli":
        result = install_via_cli(root, yes=yes)
        if result.get("ok"):
            return result
        print(f"  CLI path failed: {result.get('message')} — falling back to manual")
        return install_manual(root, gpu_vendor=gpu_vendor, yes=yes)

    return install_manual(root, gpu_vendor=gpu_vendor, yes=yes)


def linux_help_text(gpu_vendor: str = "nvidia") -> str:
    return (
        f"Linux ComfyUI (wiki: {WIKI})\n"
        "  Recommended:\n"
        "    pip install comfy-cli && comfy install && comfy launch\n"
        "  Manual:\n"
        "    sudo apt install git python3 python3-pip python3-venv -y   # Debian/Ubuntu\n"
        f"    git clone {COMFY_GIT} && cd ComfyUI\n"
        "    python3 -m venv .venv && source .venv/bin/activate\n"
        f"    {torch_install_cmd(gpu_vendor)}\n"
        "    pip install -r requirements.txt\n"
        "    python main.py\n"
        "  UI: http://127.0.0.1:8188\n"
    )
