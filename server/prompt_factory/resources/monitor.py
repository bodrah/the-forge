"""CPU / RAM / GPU / VRAM sampling for the PF WebUI resource bar.

Vendor adapters (priority):
  - NVIDIA: nvidia-smi
  - Live ComfyUI /system_stats (best for Windows ROCm / AMD UMA)
  - AMD: rocm-smi / amd-smi (when on PATH)
  - Windows WMI: name only (AdapterRAM is often wrong)
  - config pin: ltx.vram_gb when totals still missing
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from typing import Any
from urllib.error import URLError
from urllib.request import urlopen


@dataclass
class ResourcesSnapshot:
    ok: bool = True
    cpu_percent: float | None = None
    ram_used_gb: float | None = None
    ram_total_gb: float | None = None
    ram_percent: float | None = None
    gpu_name: str | None = None
    gpu_vendor: str = "unknown"
    vram_used_gb: float | None = None
    vram_total_gb: float | None = None
    vram_percent: float | None = None
    gpu_util_percent: float | None = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _cpu_percent() -> float | None:
    try:
        import psutil  # type: ignore

        return float(psutil.cpu_percent(interval=0.05))
    except Exception:
        pass
    return None


def _ram() -> tuple[float | None, float | None, float | None]:
    try:
        import psutil  # type: ignore

        v = psutil.virtual_memory()
        total = v.total / (1024**3)
        used = (v.total - v.available) / (1024**3)
        return round(used, 2), round(total, 2), float(v.percent)
    except Exception:
        pass
    if sys.platform == "win32":
        try:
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
                total = stat.ullTotalPhys / (1024**3)
                avail = stat.ullAvailPhys / (1024**3)
                used = total - avail
                pct = float(stat.dwMemoryLoad)
                return round(used, 2), round(total, 2), pct
        except Exception:
            pass
    return None, None, None


def _gpu_nvidia() -> dict[str, Any] | None:
    try:
        r = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.used,memory.total,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if r.returncode != 0 or not r.stdout.strip():
            return None
        line = r.stdout.strip().splitlines()[0]
        parts = [p.strip() for p in line.split(",")]
        name = parts[0] if parts else "NVIDIA"
        used = float(parts[1]) / 1024.0 if len(parts) > 1 else 0.0
        total = float(parts[2]) / 1024.0 if len(parts) > 2 else 0.0
        util = float(parts[3]) if len(parts) > 3 else None
        pct = round(100.0 * used / total, 1) if total > 0 else None
        return {
            "gpu_name": name,
            "gpu_vendor": "nvidia",
            "vram_used_gb": round(used, 2),
            "vram_total_gb": round(total, 2),
            "vram_percent": pct,
            "gpu_util_percent": util,
            "_source": "nvidia-smi",
        }
    except Exception:
        return None


def _comfy_urls_to_try() -> list[str]:
    try:
        from prompt_factory.comfy.discover import candidate_urls, ensure_comfy_url
        from prompt_factory.config import load_config

        cfg = load_config()
        # Heal config when sampling resources (keeps VRAM bar + gens in sync)
        try:
            ensure_comfy_url(cfg, persist=True)
        except Exception:
            pass
        configured = ((cfg.get("paths") or {}).get("comfy_url") or "").rstrip("/")
        return candidate_urls(configured)
    except Exception:
        return [
            f"http://127.0.0.1:{p}"
            for p in (7823, 7821, 7822, 8188, 8000)
        ]


def _gpu_comfy() -> dict[str, Any] | None:
    """Read live VRAM from a running ComfyUI (works for ROCm/AMD on Windows)."""
    for base in _comfy_urls_to_try():
        try:
            with urlopen(base.rstrip("/") + "/system_stats", timeout=1.5) as r:
                data = json.loads(r.read().decode("utf-8", errors="ignore") or "{}")
        except (URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError):
            continue
        devices = data.get("devices") or []
        if not devices:
            continue
        d0 = devices[0] or {}
        name = str(d0.get("name") or "Comfy GPU")
        total_b = float(d0.get("vram_total") or 0)
        free_b = float(d0.get("vram_free") or 0)
        torch_total = float(d0.get("torch_vram_total") or 0)
        torch_free = float(d0.get("torch_vram_free") or 0)
        if total_b <= 0 and torch_total > 0:
            total_b = torch_total
            free_b = torch_free
        if total_b <= 0:
            continue
        used_b = max(0.0, total_b - free_b)
        total_gb = total_b / (1024**3)
        used_gb = used_b / (1024**3)
        pct = round(100.0 * used_gb / total_gb, 1) if total_gb > 0 else None
        vendor = "unknown"
        low = name.lower()
        if "amd" in low or "radeon" in low or "rocm" in low:
            vendor = "amd"
        elif "nvidia" in low or "geforce" in low or "rtx" in low:
            vendor = "nvidia"
        elif "intel" in low or "arc" in low:
            vendor = "intel"
        pretty = re.sub(r"^cuda:\d+\s*", "", name)
        pretty = re.sub(r"\s*:\s*native\s*$", "", pretty).strip() or name
        return {
            "gpu_name": pretty,
            "gpu_vendor": vendor,
            "vram_used_gb": round(used_gb, 2),
            "vram_total_gb": round(total_gb, 2),
            "vram_percent": pct,
            "gpu_util_percent": None,
            "_source": f"comfy:{base}",
        }
    return None


def _gpu_amd() -> dict[str, Any] | None:
    """Best-effort rocm-smi / amd-smi (often absent on Windows ROCm portable)."""
    try:
        r = subprocess.run(
            ["amd-smi", "static", "--json"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if r.returncode == 0 and r.stdout.strip():
            data = json.loads(r.stdout)
            blob = data if isinstance(data, dict) else {}
            gu = None
            if "gpu_data" in blob and blob["gpu_data"]:
                gu = blob["gpu_data"][0]
            elif "card0" in blob:
                gu = blob["card0"]
            if gu:
                name = str(
                    gu.get("market_name")
                    or gu.get("product_name")
                    or gu.get("device_name")
                    or "AMD GPU"
                )
                return {"gpu_name": name, "gpu_vendor": "amd", "_source": "amd-smi"}
    except Exception:
        pass

    try:
        r = subprocess.run(
            ["rocm-smi", "--showmeminfo", "vram", "--showproductname", "--json"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if r.returncode != 0 or not r.stdout.strip():
            return None
        data = json.loads(r.stdout)
        card = None
        if isinstance(data, dict):
            for k, v in data.items():
                if str(k).lower().startswith("card") and isinstance(v, dict):
                    card = v
                    break
        if not card:
            return {"gpu_name": "AMD GPU", "gpu_vendor": "amd", "_source": "rocm-smi"}
        name = "AMD GPU"
        for key in ("Card series", "Card model", "Device Name", "GPU"):
            if key in card:
                name = str(card[key])
                break
        total_b = None
        used_b = None
        for k, v in card.items():
            kl = str(k).lower()
            try:
                num = float(str(v).replace(",", "").split()[0])
            except Exception:
                continue
            if "total" in kl and "vram" in kl:
                total_b = num
            if ("used" in kl or "busy" in kl) and "vram" in kl:
                used_b = num
        out: dict[str, Any] = {
            "gpu_name": name,
            "gpu_vendor": "amd",
            "_source": "rocm-smi",
        }
        if total_b and total_b > 0:
            if total_b > 1024**3:
                total_gb = total_b / (1024**3)
                used_gb = (used_b or 0) / (1024**3)
            else:
                total_gb = total_b / 1024.0
                used_gb = (used_b or 0) / 1024.0
            out["vram_total_gb"] = round(total_gb, 2)
            out["vram_used_gb"] = round(used_gb, 2)
            out["vram_percent"] = (
                round(100.0 * used_gb / total_gb, 1) if total_gb > 0 else None
            )
        return out
    except Exception:
        pass
    return None


def _gpu_wmi_windows() -> dict[str, Any] | None:
    """Name only for most AMD UMA; AdapterRAM is a known-wrong 32-bit field."""
    if sys.platform != "win32":
        return None
    try:
        r = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "Get-CimInstance Win32_VideoController | "
                "Select-Object -First 1 Name, AdapterRAM | ConvertTo-Json -Compress",
            ],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        if r.returncode != 0 or not (r.stdout or "").strip():
            return None
        data = json.loads(r.stdout)
        name = str(data.get("Name") or "GPU")
        vendor = "unknown"
        low = name.lower()
        if "amd" in low or "radeon" in low:
            vendor = "amd"
        elif "nvidia" in low:
            vendor = "nvidia"
        elif "intel" in low:
            vendor = "intel"
        return {
            "gpu_name": name,
            "gpu_vendor": vendor,
            "_source": "wmi",
            "_note": "WMI name only — VRAM needs Comfy online or ltx.vram_gb",
        }
    except Exception:
        return None


def _vram_pin_from_config() -> float | None:
    try:
        from prompt_factory.config import load_config

        cfg = load_config()
        v = (cfg.get("ltx") or {}).get("vram_gb")
        if v is not None and float(v) > 0:
            return float(v)
    except Exception:
        pass
    return None


def sample_resources() -> ResourcesSnapshot:
    snap = ResourcesSnapshot()
    snap.cpu_percent = _cpu_percent()
    used, total, pct = _ram()
    snap.ram_used_gb = used
    snap.ram_total_gb = total
    snap.ram_percent = pct

    # nvidia-smi → live Comfy (ROCm) → rocm/amd-smi → WMI name
    gpu = _gpu_nvidia() or _gpu_comfy() or _gpu_amd() or _gpu_wmi_windows()
    if gpu:
        source = gpu.pop("_source", None)
        note = gpu.pop("_note", None)
        for k, v in gpu.items():
            if not str(k).startswith("_"):
                setattr(snap, k, v)
        if note:
            snap.notes.append(str(note))
        if source:
            snap.notes.append(f"GPU source: {source}")

    if snap.vram_total_gb is None:
        pin = _vram_pin_from_config()
        if pin:
            snap.vram_total_gb = pin
            snap.notes.append(f"VRAM total from config ltx.vram_gb={pin}")

    if snap.gpu_name is None and snap.vram_total_gb is None:
        snap.notes.append(
            "No GPU telemetry — start Comfy (PF uses /system_stats), "
            "or install nvidia-smi / rocm-smi; set ltx.vram_gb as fallback"
        )

    if snap.cpu_percent is None and snap.ram_total_gb is None:
        snap.ok = False
        snap.notes.append("Limited host metrics (optional: pip install psutil)")
    return snap
