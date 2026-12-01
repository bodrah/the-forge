"""Hardware / software scan for installer recommendations."""
from __future__ import annotations

import json
import platform
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class GpuInfo:
    name: str = "unknown"
    vram_gb: float = 0.0
    vendor: str = "unknown"  # nvidia | amd | intel | unknown
    detail: str = ""
    # compute backend for Comfy/torch (builder picks portable from this)
    backend: str = "unknown"  # cuda | rocm | directml | cpu | unknown
    backend_reason: str = ""


@dataclass
class SystemReport:
    os: str
    arch: str
    python: str
    ram_gb: float | None
    disk_free_gb: float | None
    gpu: GpuInfo
    has_ffmpeg: bool
    has_py_launcher: bool
    recommend_tier: str
    vram_message: str
    torch_hint: str
    notes: list[str] = field(default_factory=list)
    comfy_backend: str = "unknown"
    comfy_backend_message: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return d


def _disk_free_gb(path: Path) -> float | None:
    try:
        usage = shutil.disk_usage(path)
        return round(usage.free / (1024**3), 1)
    except Exception:
        return None


def _ram_gb() -> float | None:
    try:
        if sys.platform == "win32":
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return round(stat.ullTotalPhys / (1024**3), 1)
        # Linux
        meminfo = Path("/proc/meminfo")
        if meminfo.is_file():
            for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("MemTotal:"):
                    kb = int(line.split()[1])
                    return round(kb / (1024**2), 1)
    except Exception:
        pass
    return None


def _gpu_nvidia() -> GpuInfo | None:
    try:
        r = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        if r.returncode != 0 or not r.stdout.strip():
            return None
        line = r.stdout.strip().splitlines()[0]
        parts = [p.strip() for p in line.split(",")]
        name = parts[0] if parts else "NVIDIA GPU"
        # nvidia-smi memory.total is MiB (e.g. 24564)
        try:
            mi = float(parts[1]) if len(parts) > 1 else 0.0
            vram = mi / 1024.0
        except Exception:
            vram = 0.0
        return GpuInfo(name=name, vram_gb=round(vram, 1), vendor="nvidia", detail=line)
    except Exception:
        return None


def _gpu_windows_wmi() -> GpuInfo | None:
    if sys.platform != "win32":
        return None
    try:
        r = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "Get-CimInstance Win32_VideoController | Select-Object -First 1 Name, AdapterRAM | ConvertTo-Json",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if r.returncode != 0 or not r.stdout.strip():
            return None
        data = json.loads(r.stdout)
        if isinstance(data, list):
            data = data[0] if data else {}
        name = str(data.get("Name") or "GPU")
        ram = data.get("AdapterRAM") or 0
        vram = round(int(ram) / (1024**3), 1) if ram else 0.0
        # AdapterRAM is often wrong (32-bit); keep name, vram may be 0
        low = name.lower()
        vendor = "unknown"
        if "nvidia" in low or "geforce" in low or "rtx" in low or "gtx" in low:
            vendor = "nvidia"
        elif "amd" in low or "radeon" in low:
            vendor = "amd"
        elif "intel" in low or "arc" in low:
            vendor = "intel"
        return GpuInfo(name=name, vram_gb=vram, vendor=vendor, detail="wmi")
    except Exception:
        return None


def detect_gpu() -> GpuInfo:
    g = _gpu_nvidia()
    if g:
        g.backend = "cuda"
        g.backend_reason = "nvidia-smi present"
        return g
    g = _gpu_windows_wmi()
    if g:
        if g.vendor == "nvidia":
            g.backend = "cuda"
            g.backend_reason = "WMI NVIDIA adapter (nvidia-smi missing)"
        elif g.vendor == "amd":
            be, reason = pick_amd_windows_backend(g.name)
            g.backend = be
            g.backend_reason = reason
        elif g.vendor == "intel":
            g.backend = "cpu"
            g.backend_reason = "Intel → Comfy Intel portable / XPU; PF tools use CPU torch"
        return g
    return GpuInfo(backend="cpu", backend_reason="no GPU detected")


def _rocm_tools_present() -> bool:
    """Best-effort: ROCm user-mode tools on PATH (Windows or Linux)."""
    for name in ("rocm-smi", "rocm-smi.exe", "hipinfo", "hipInfo.exe"):
        if shutil.which(name):
            return True
    if sys.platform == "win32":
        for p in (
            Path(r"C:\Program Files\AMD\ROCm"),
            Path(r"C:\Program Files\AMD\ROCm\7.1"),
            Path(r"C:\Program Files\AMD\ROCm\6.4"),
        ):
            if p.is_dir():
                return True
    return False


def pick_amd_windows_backend(gpu_name: str) -> tuple[str, str]:
    """
    Choose Comfy backend for AMD on Windows: rocm (preferred) or directml.

    Official ComfyUI Windows portable AMD build is ROCm 7.x (2026+).
    Older / unsupported iGPUs fall back to DirectML guidance.
    """
    import re

    n = (gpu_name or "").lower()
    tools = _rocm_tools_present()

    # Explicit ROCm-class discrete / AI SKUs (RDNA2+ / RDNA3+ / RDNA4 / Ryzen AI)
    rocm_pats = [
        r"rx\s*9\d{3}",  # RDNA4
        r"rx\s*7\d{3}",  # RDNA3
        r"rx\s*8\d{3}",
        r"rx\s*6\d{3}",  # RDNA2 — try official ROCm portable
        r"radeon\s*ai",
        r"\bw7[89]\d{2}\b",
        r"\bw6[89]\d{2}\b",
        r"ryzen\s*ai",
        r"890m",
        r"880m",
        r"780m",
        r"760m",
        r"strix",
        r"halo",
        r"gfx1[12]",
    ]
    for pat in rocm_pats:
        if re.search(pat, n):
            msg = f"AMD '{gpu_name}' matches ROCm Windows portable profile"
            if tools:
                msg += " (ROCm tools detected)"
            else:
                msg += " (install AMD ROCm preview / Adrenalin if launch fails)"
            return "rocm", msg

    # Very old GCN / Vega / R5xx / R4xx → DirectML more realistic
    dml_pats = [
        r"rx\s*5\d{2}\b",  # RX 580 / 570 / 560…
        r"rx\s*4\d{2}\b",  # RX 480 / 470…
        r"rx\s*5\d{3}\b",  # RX 5500 / 5600 / 5700 (RDNA1 — no Windows ROCm portable)
        r"rx\s*4\d{3}\b",
        r"vega",
        r"polaris",
        r"r[579]\s*2\d{2}",
        r"hd\s*\d{4}",
    ]
    for pat in dml_pats:
        if re.search(pat, n):
            return (
                "directml",
                f"AMD '{gpu_name}' is pre-RDNA2-class — prefer DirectML, not ROCm portable",
            )

    # Unknown AMD name: prefer ROCm official portable (current Comfy-Org default)
    if "amd" in n or "radeon" in n:
        if tools:
            return "rocm", "AMD GPU + ROCm tools present → ROCm portable"
        return (
            "rocm",
            f"AMD '{gpu_name}' unknown SKU — default ROCm portable (fallback DirectML if unsupported)",
        )
    return "directml", "AMD vendor without Radeon name — DirectML fallback"


def pick_amd_linux_backend(gpu_name: str) -> tuple[str, str]:
    if _rocm_tools_present():
        return "rocm", "Linux + rocm-smi/hip → ROCm torch index"
    return "rocm", f"Linux AMD ({gpu_name}) → ROCm torch wheels (install ROCm drivers)"


def recommend_from_vram(vram_gb: float, tiers_doc: dict | None = None) -> tuple[str, str]:
    """Return (tier_id, message). Soft recommendation only."""
    guidance = (tiers_doc or {}).get("vram_guidance") or []
    if guidance:
        for row in guidance:
            if vram_gb <= float(row.get("max_vram_gb", 999)):
                return str(row.get("recommend") or "essential"), str(
                    row.get("message") or ""
                )
    if vram_gb <= 0:
        return "demo", "No GPU VRAM detected — Demo recommended; you may still choose Essential or Full LTX."
    if vram_gb < 8:
        return "demo", f"{vram_gb} GB VRAM: Demo or Essential; Full LTX optional (may OOM)."
    if vram_gb < 12:
        return "essential", f"{vram_gb} GB VRAM: Essential recommended; Full LTX allowed (lower res)."
    if vram_gb < 16:
        return "essential", f"{vram_gb} GB VRAM: Essential or Full LTX both OK."
    return "full_ltx", f"{vram_gb} GB VRAM: Full LTX recommended."


def torch_install_hint(gpu: GpuInfo) -> str:
    if gpu.vendor == "nvidia" or gpu.backend == "cuda":
        return (
            "pip install torch torchvision --index-url "
            "https://download.pytorch.org/whl/cu124"
        )
    if gpu.vendor == "amd":
        if sys.platform.startswith("linux") or gpu.backend == "rocm":
            if sys.platform.startswith("linux"):
                return (
                    "pip install torch torchvision --index-url "
                    "https://download.pytorch.org/whl/rocm6.2"
                )
            # Windows: Comfy ships its own ROCm torch; PF app tools stay CPU
            return (
                "AMD Windows ROCm: ComfyUI portable embeds ROCm torch — "
                "for PF host tools use CPU wheels: pip install torch"
            )
        if gpu.backend == "directml":
            return (
                "AMD Windows DirectML: pip install torch-directml  "
                "(Comfy: python main.py --directml). PF host tools: pip install torch"
            )
        return "pip install torch"
    if gpu.vendor == "intel":
        return (
            "Intel GPU: try Intel XPU wheels if available, else CPU: pip install torch. "
            "See https://pytorch.org/get-started/locally/"
        )
    return "pip install torch torchvision"


def comfy_backend_plan(gpu: GpuInfo) -> tuple[str, str]:
    """
    Builder-facing backend decision for ComfyUI install.
    Returns (backend, human message).
    """
    if gpu.vendor == "nvidia" or gpu.backend == "cuda":
        return "cuda", f"NVIDIA CUDA portable ({gpu.name})"
    if gpu.vendor == "intel":
        return "intel", f"Intel portable ({gpu.name})"
    if gpu.vendor == "amd":
        if sys.platform == "win32":
            be = gpu.backend if gpu.backend in ("rocm", "directml") else pick_amd_windows_backend(gpu.name)[0]
            if be == "rocm":
                return (
                    "rocm",
                    f"AMD Windows → official ROCm portable (run_amd_gpu.bat). {gpu.backend_reason}",
                )
            return (
                "directml",
                f"AMD Windows → DirectML path (torch-directml + --directml). {gpu.backend_reason}",
            )
        be, reason = pick_amd_linux_backend(gpu.name)
        return be, f"AMD Linux → ROCm. {reason}"
    return "cpu", "No discrete GPU vendor — CPU / unknown portable"


def scan_system(root: Path | None = None, tiers_doc: dict | None = None) -> SystemReport:
    root = root or Path.cwd()
    gpu = detect_gpu()
    # Linux AMD: fill backend if WMI skipped
    if gpu.vendor == "amd" and not sys.platform == "win32" and gpu.backend in ("", "unknown"):
        be, reason = pick_amd_linux_backend(gpu.name)
        gpu.backend = be
        gpu.backend_reason = reason
    rec, msg = recommend_from_vram(gpu.vram_gb, tiers_doc)
    notes: list[str] = []
    c_backend, c_msg = comfy_backend_plan(gpu)
    if gpu.vendor == "amd" and sys.platform == "win32":
        if c_backend == "rocm":
            notes.append(
                "AMD + Windows ROCm: use ComfyUI_windows_portable_amd.7z / run_amd_gpu.bat "
                "(ROCm 7.x). Full LTX works if VRAM allows — not CUDA."
            )
        else:
            notes.append(
                "AMD + Windows DirectML: slower than ROCm; Essential stills recommended first. "
                "LTX may be limited — prefer ROCm-capable GPU when possible."
            )
    if gpu.vram_gb and gpu.vram_gb < 12:
        notes.append(
            "Low/mid VRAM: you can still select Full LTX, but expect longer runs or lower resolution."
        )
    return SystemReport(
        os=f"{platform.system()} {platform.release()}",
        arch=platform.machine(),
        python=sys.version.split()[0],
        ram_gb=_ram_gb(),
        disk_free_gb=_disk_free_gb(root),
        gpu=gpu,
        has_ffmpeg=bool(shutil.which("ffmpeg")),
        has_py_launcher=bool(shutil.which("py")) if sys.platform == "win32" else True,
        recommend_tier=rec,
        vram_message=msg,
        torch_hint=torch_install_hint(gpu),
        notes=notes,
        comfy_backend=c_backend,
        comfy_backend_message=c_msg,
    )
