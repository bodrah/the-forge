"""Download / extract official ComfyUI Windows portable builds by GPU.

AMD Windows: builder chooses **ROCm** (official amd.7z) vs **DirectML**
(git + torch-directml) via system_scan.pick_amd_windows_backend.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

# Official Comfy-Org portable builds (latest)
COMFY_PORTABLE = {
    "amd": {
        "url": "https://github.com/Comfy-Org/ComfyUI/releases/latest/download/ComfyUI_windows_portable_amd.7z",
        "label": "Windows portable (AMD / ROCm 7.x)",
        "archive": "ComfyUI_windows_portable_amd.7z",
        "backend": "rocm",
        "launcher": "run_amd_gpu.bat",
    },
    "nvidia": {
        "url": "https://github.com/Comfy-Org/ComfyUI/releases/latest/download/ComfyUI_windows_portable_nvidia.7z",
        "label": "Windows portable (NVIDIA CUDA — RTX / modern)",
        "archive": "ComfyUI_windows_portable_nvidia.7z",
        "backend": "cuda",
        "launcher": "run_nvidia_gpu.bat",
    },
    "nvidia_cu126": {
        "url": "https://github.com/Comfy-Org/ComfyUI/releases/latest/download/ComfyUI_windows_portable_nvidia_cu126.7z",
        "label": "Windows portable (NVIDIA CUDA 12.6 — GTX 10-series or older)",
        "archive": "ComfyUI_windows_portable_nvidia_cu126.7z",
        "backend": "cuda",
        "launcher": "run_nvidia_gpu.bat",
    },
    "intel": {
        "url": "https://github.com/Comfy-Org/ComfyUI/releases/latest/download/ComfyUI_windows_portable_intel.7z",
        "label": "Windows portable (Intel)",
        "archive": "ComfyUI_windows_portable_intel.7z",
        "backend": "intel",
        "launcher": "run_intel_gpu.bat",
    },
    # No official DirectML .7z — handled specially in install_comfy_portable
    "directml": {
        "url": "https://github.com/comfyanonymous/ComfyUI.git",
        "label": "Windows DirectML (git + torch-directml)",
        "archive": "",
        "backend": "directml",
        "launcher": "run_directml.bat",
    },
}


def nvidia_is_10_series_or_older(gpu_name: str) -> bool:
    """
    True → use nvidia_cu126 portable.
    False → use modern nvidia portable (RTX / 16-series+).
    """
    n = (gpu_name or "").lower()
    if not n or "nvidia" not in n and "geforce" not in n and "rtx" not in n and "gtx" not in n and "quadro" not in n and "tesla" not in n:
        # unknown name but vendor nvidia — assume modern
        return False
    # Modern: any RTX, or Ada/Hopper/Blackwell marketing
    if "rtx" in n or "ada" in n or "blackwell" in n or "hopper" in n:
        return False
    # GTX 16-series is Turing (not 10-series) → modern package
    if re.search(r"gtx\s*16\d{2}", n) or "gtx 16" in n:
        return False
    # Explicit 20/30/40/50 series GTX/RTX already handled; GTX 1650 etc above
    if re.search(r"\b(20|30|40|50)\d{2}\b", n):
        return False
    # 10-series: 10xx
    if re.search(r"gtx\s*10\d{2}", n) or re.search(r"\b10[3-8]0\b", n) or "gtx 10" in n:
        return True
    # 9-series and older
    if re.search(r"gtx\s*[7-9]\d{2}", n) or re.search(r"gtx\s*6\d{2}", n):
        return True
    if "titan x" in n or "titan xp" in n or "pascal" in n:
        return True
    # Quadro P / M series often older
    if re.search(r"quadro\s*p\d", n) or re.search(r"quadro\s*m\d", n):
        return True
    # Default modern if we can't tell (safer for new cards)
    return False


def pick_portable_key(
    gpu_vendor: str,
    gpu_name: str = "",
    *,
    backend: str | None = None,
) -> str:
    """Return COMFY_PORTABLE key for this GPU / backend decision."""
    v = (gpu_vendor or "unknown").lower()
    be = (backend or "").lower().strip()

    if v == "amd" or be in ("rocm", "directml"):
        if be == "directml":
            return "directml"
        if be == "rocm":
            return "amd"
        # Auto: ROCm vs DirectML from GPU name (Windows)
        if sys.platform == "win32":
            try:
                from prompt_factory.install.system_scan import pick_amd_windows_backend

                chosen, _ = pick_amd_windows_backend(gpu_name)
                return "directml" if chosen == "directml" else "amd"
            except Exception:
                return "amd"
        return "amd"
    if v == "intel":
        return "intel"
    if v == "nvidia":
        if nvidia_is_10_series_or_older(gpu_name):
            return "nvidia_cu126"
        return "nvidia"
    # Unknown GPU on Windows: default modern NVIDIA build (most common)
    if sys.platform == "win32":
        return "nvidia"
    return "nvidia"


def portable_info(
    gpu_vendor: str,
    gpu_name: str = "",
    *,
    backend: str | None = None,
) -> dict[str, str]:
    key = pick_portable_key(gpu_vendor, gpu_name, backend=backend)
    info = dict(COMFY_PORTABLE[key])
    info["key"] = key
    return info


def _find_7z() -> str | None:
    for name in ("7z", "7z.exe", "7za", "7za.exe"):
        p = shutil.which(name)
        if p:
            return p
    # Common Windows installs
    for p in (
        Path(r"C:\Program Files\7-Zip\7z.exe"),
        Path(r"C:\Program Files (x86)\7-Zip\7z.exe"),
    ):
        if p.is_file():
            return str(p)
    return None


def _extract_7z(archive: Path, dest_dir: Path) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    seven = _find_7z()
    if seven:
        # x = extract with full paths; -y = yes
        r = subprocess.run(
            [seven, "x", str(archive), f"-o{dest_dir}", "-y"],
            capture_output=True,
            text=True,
            timeout=3600,
            check=False,
        )
        if r.returncode != 0:
            raise RuntimeError(f"7z extract failed: {r.stderr or r.stdout}")
        return
    # Fallback: py7zr if installed
    try:
        import py7zr  # type: ignore
    except ImportError as e:
        raise RuntimeError(
            "Need 7-Zip (7z.exe) on PATH or: pip install py7zr\n"
            "Download 7-Zip: https://www.7-zip.org/"
        ) from e
    with py7zr.SevenZipFile(archive, mode="r") as z:
        z.extractall(path=dest_dir)


def download_with_progress(url: str, dest: Path, timeout: int = 600) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "PromptFactory-Build/0.3"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        total = resp.headers.get("Content-Length")
        total_i = int(total) if total and total.isdigit() else None
        chunk = 1024 * 1024
        got = 0
        with dest.open("wb") as f:
            while True:
                buf = resp.read(chunk)
                if not buf:
                    break
                f.write(buf)
                got += len(buf)
                if total_i:
                    pct = 100.0 * got / total_i
                    print(f"\r    {got / (1024**2):.0f} / {total_i / (1024**2):.0f} MB ({pct:.0f}%)", end="", flush=True)
                else:
                    print(f"\r    {got / (1024**2):.0f} MB…", end="", flush=True)
        print()


def _portable_already_present(dest_root: Path) -> bool:
    return (
        (dest_root / "run_nvidia_gpu.bat").is_file()
        or (dest_root / "run_amd_gpu.bat").is_file()
        or (dest_root / "run_directml.bat").is_file()
        or (dest_root / "run_cpu.bat").is_file()
        or (dest_root / "ComfyUI" / "main.py").is_file()
        or (dest_root / "main.py").is_file()
    )


def install_comfy_directml_git(install_root: Path, *, force: bool = False) -> dict[str, Any]:
    """
    Clone ComfyUI + write run_directml.bat for older AMD GPUs on Windows.
    User must have git + a system Python; torch-directml installs into a venv.
    """
    dest_root = install_root / "ComfyUI_windows_portable"
    info = dict(COMFY_PORTABLE["directml"])
    if not force and _portable_already_present(dest_root):
        return {
            "ok": True,
            "path": str(dest_root),
            "key": "directml",
            "url": info["url"],
            "backend": "directml",
            "message": f"already present: {dest_root}",
            "skipped": True,
        }

    git = shutil.which("git")
    if not git:
        return {
            "ok": False,
            "path": None,
            "key": "directml",
            "url": info["url"],
            "backend": "directml",
            "message": "git not on PATH (required for DirectML Comfy clone)",
            "manual": (
                "DirectML setup (older AMD on Windows):\n"
                "  git clone https://github.com/comfyanonymous/ComfyUI.git ComfyUI_windows_portable\n"
                "  cd ComfyUI_windows_portable\n"
                "  py -3.11 -m venv venv\n"
                "  venv\\Scripts\\pip install torch-directml\n"
                "  venv\\Scripts\\pip install -r requirements.txt\n"
                "  venv\\Scripts\\python main.py --directml\n"
            ),
        }

    try:
        if dest_root.exists() and force:
            shutil.rmtree(dest_root, ignore_errors=True)
        if not dest_root.exists():
            print("  Cloning ComfyUI for DirectML…")
            subprocess.run(
                [git, "clone", "--depth", "1", info["url"], str(dest_root)],
                check=True,
                timeout=600,
            )
        # Launcher
        launcher = dest_root / "run_directml.bat"
        launcher.write_text(
            "\r\n".join(
                [
                    "@echo off",
                    "cd /d \"%~dp0\"",
                    "if not exist \"venv\\Scripts\\python.exe\" (",
                    "  echo Creating venv + torch-directml…",
                    "  py -3.11 -m venv venv 2>nul || python -m venv venv",
                    "  call venv\\Scripts\\python.exe -m pip install -U pip",
                    "  call venv\\Scripts\\pip install torch-directml",
                    "  call venv\\Scripts\\pip install -r requirements.txt",
                    ")",
                    "echo Starting ComfyUI with --directml",
                    "call venv\\Scripts\\python.exe main.py --directml %*",
                    "pause",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        readme = dest_root / "PF_DIRECTML_README.txt"
        readme.write_text(
            "Prompt Factory selected DirectML for this AMD GPU (not ROCm-class).\n"
            "Double-click run_directml.bat once to create venv and install torch-directml.\n"
            "If ROCm is available on your card, delete this folder and re-run build.bat.\n",
            encoding="utf-8",
        )
        return {
            "ok": True,
            "path": str(dest_root),
            "key": "directml",
            "url": info["url"],
            "backend": "directml",
            "launcher": "run_directml.bat",
            "message": f"DirectML scaffold → {dest_root} (run_directml.bat)",
            "skipped": False,
        }
    except Exception as e:
        return {
            "ok": False,
            "path": None,
            "key": "directml",
            "url": info["url"],
            "backend": "directml",
            "message": str(e),
            "manual": info.get("url", ""),
        }


def install_comfy_portable(
    install_root: Path,
    *,
    gpu_vendor: str,
    gpu_name: str = "",
    force: bool = False,
    backend: str | None = None,
) -> dict[str, Any]:
    """
    Download + extract official portable into install_root/ComfyUI_windows_portable.
    AMD: backend rocm → amd.7z; backend directml → git + torch-directml launcher.
    Returns dict with path, key, url, ok, message, backend.
    """
    if sys.platform != "win32":
        return {
            "ok": False,
            "path": None,
            "message": "Official .7z portables listed are Windows-only; on Linux install Comfy from git.",
        }

    info = portable_info(gpu_vendor, gpu_name, backend=backend)
    dest_root = install_root / "ComfyUI_windows_portable"

    if info["key"] == "directml":
        print(f"  Backend:  DirectML (AMD card not on ROCm Windows list)")
        print(f"  Plan:     {info['label']}")
        return install_comfy_directml_git(install_root, force=force)

    # Already installed?
    if not force and _portable_already_present(dest_root):
        return {
            "ok": True,
            "path": str(dest_root),
            "key": info["key"],
            "url": info["url"],
            "backend": info.get("backend", ""),
            "launcher": info.get("launcher", ""),
            "message": f"already present: {dest_root}",
            "skipped": True,
        }

    cache = install_root / "data" / "_downloads"
    cache.mkdir(parents=True, exist_ok=True)
    archive = cache / info["archive"]

    print(f"  Portable: {info['label']}")
    print(f"  Backend:  {info.get('backend', '?')}")
    print(f"  URL:      {info['url']}")
    print(f"  Target:   {dest_root}")
    if info.get("launcher"):
        print(f"  Launcher: {info['launcher']}")

    try:
        if not archive.is_file() or archive.stat().st_size < 1_000_000:
            print("  Downloading portable ComfyUI (large)…")
            download_with_progress(info["url"], archive)
        else:
            print(f"  Using cached archive {archive.name}")

        # Extract to a temp folder then normalize name
        extract_to = install_root / "_comfy_extract_tmp"
        if extract_to.exists():
            shutil.rmtree(extract_to, ignore_errors=True)
        extract_to.mkdir(parents=True, exist_ok=True)
        print("  Extracting .7z…")
        _extract_7z(archive, extract_to)

        # Archive may contain a single top-level folder
        children = [p for p in extract_to.iterdir()]
        if len(children) == 1 and children[0].is_dir():
            src = children[0]
        else:
            src = extract_to

        if dest_root.exists():
            shutil.rmtree(dest_root, ignore_errors=True)
        shutil.move(str(src), str(dest_root))
        shutil.rmtree(extract_to, ignore_errors=True)

        return {
            "ok": True,
            "path": str(dest_root),
            "key": info["key"],
            "url": info["url"],
            "backend": info.get("backend", ""),
            "launcher": info.get("launcher", ""),
            "message": f"installed → {dest_root}",
            "skipped": False,
        }
    except Exception as e:
        return {
            "ok": False,
            "path": None,
            "key": info["key"],
            "url": info["url"],
            "backend": info.get("backend", ""),
            "message": str(e),
            "manual": (
                f"Download manually:\n  {info['url']}\n"
                f"Extract to:\n  {dest_root}\n"
                f"Requires 7-Zip: https://www.7-zip.org/"
            ),
        }
