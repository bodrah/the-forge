"""Discover a live ComfyUI HTTP port and self-heal paths.comfy_url in config."""
from __future__ import annotations

import re
import socket
import time
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.request import urlopen

# Cache so health polls don't hammer the network when Comfy is down
_LAST_OK_URL: str | None = None
_LAST_OK_AT: float = 0.0
_LAST_SCAN_AT: float = 0.0
_LAST_SCAN_MISS_AT: float = 0.0

# Swarm / PF common ports first, then stock Comfy
_COMMON_PORTS = (
    7823,
    7821,
    7822,
    7824,
    7825,
    8188,
    8189,
    8190,
    8000,
    8080,
    8187,
)


def _normalize_url(url: str) -> str:
    u = (url or "").strip().rstrip("/")
    if not u:
        return "http://127.0.0.1:8188"
    if not u.startswith("http://") and not u.startswith("https://"):
        u = "http://" + u
    return u.rstrip("/")


def probe_comfy(url: str, timeout: float = 0.8) -> bool:
    """True if /system_stats responds like ComfyUI (JSON, not an HTML app on same port)."""
    import json

    base = _normalize_url(url)
    try:
        with urlopen(base + "/system_stats", timeout=timeout) as r:
            if getattr(r, "status", 200) not in (200, None):
                # http.client may not set status the same on all Pythons
                pass
            ctype = ""
            try:
                ctype = (r.headers.get("Content-Type") or "").lower()
            except Exception:
                pass
            body = r.read(8000) or b""
            if b"<html" in body[:200].lower() or b"<!doctype" in body[:200].lower():
                return False
            if "json" not in ctype and not body.lstrip().startswith(b"{"):
                return False
            try:
                data = json.loads(body.decode("utf-8", errors="ignore"))
            except Exception:
                return False
            if not isinstance(data, dict):
                return False
            # Real Comfy system_stats has system and/or devices
            if "devices" in data or "system" in data:
                return True
            # Older builds: any dict with vram-ish keys
            if any(k in data for k in ("cpu_usage", "ram_total", "comfyui_version")):
                return True
            return False
    except (URLError, TimeoutError, OSError, ValueError):
        return False


def _port_open(host: str, port: int, timeout: float = 0.15) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _listening_localhost_ports() -> list[int]:
    """Best-effort: ports in LISTEN on 127.0.0.1 / ::1 (Windows + Unix)."""
    ports: set[int] = set()
    # --- Windows netstat ---
    try:
        import subprocess

        out = subprocess.check_output(
            ["netstat", "-ano", "-p", "tcp"],
            text=True,
            errors="ignore",
            timeout=3,
        )
        for line in out.splitlines():
            # TCP    127.0.0.1:7823    0.0.0.0:0    LISTENING    1234
            if "LISTENING" not in line.upper() and "LISTEN" not in line.upper():
                continue
            m = re.search(r"(?:127\.0\.0\.1|0\.0\.0\.0|\[::1\]|\[::\]):(\d+)", line)
            if m:
                p = int(m.group(1))
                if 1024 <= p <= 65535:
                    ports.add(p)
    except Exception:
        pass
    # --- /proc/net/tcp (Linux) ---
    try:
        for proc_path in ("/proc/net/tcp", "/proc/net/tcp6"):
            p = Path(proc_path)
            if not p.is_file():
                continue
            for line in p.read_text(encoding="utf-8", errors="ignore").splitlines()[1:]:
                parts = line.split()
                if len(parts) < 4:
                    continue
                # local_address hex:port, state 0A = LISTEN
                if parts[3] != "0A":
                    continue
                loc = parts[1]
                if ":" not in loc:
                    continue
                port_hex = loc.rsplit(":", 1)[-1]
                try:
                    ports.add(int(port_hex, 16))
                except ValueError:
                    pass
    except Exception:
        pass
    return sorted(ports)


def candidate_urls(configured: str | None = None) -> list[str]:
    """Ordered unique URLs to probe (configured first, then common, then listeners)."""
    urls: list[str] = []
    seen: set[str] = set()

    def add(u: str) -> None:
        u = _normalize_url(u)
        if u not in seen:
            seen.add(u)
            urls.append(u)

    cfg_u = _normalize_url(configured or "")
    if cfg_u:
        add(cfg_u)
        # Neighbors of configured port (Swarm sometimes bumps +1)
        m = re.search(r":(\d+)$", cfg_u)
        if m:
            base_port = int(m.group(1))
            host = cfg_u.rsplit(":", 1)[0]
            for delta in (0, 1, -1, 2, -2, 10, -10):
                p = base_port + delta
                if 1024 <= p <= 65535:
                    add(f"{host}:{p}")

    for p in _COMMON_PORTS:
        add(f"http://127.0.0.1:{p}")

    for p in _listening_localhost_ports():
        # Comfy/Swarm-ish range only (avoid scanning every random LISTEN port)
        if p in _COMMON_PORTS or 7800 <= p <= 7900 or 8180 <= p <= 8200:
            add(f"http://127.0.0.1:{p}")

    return urls


def find_live_comfy(
    *,
    configured: str | None = None,
    timeout: float = 0.45,
    max_probes: int = 24,
) -> str | None:
    """Return first live Comfy base URL, or None."""
    global _LAST_OK_URL, _LAST_OK_AT
    # Fast path: recent known-good
    if _LAST_OK_URL and (time.time() - _LAST_OK_AT) < 15.0:
        if probe_comfy(_LAST_OK_URL, timeout=timeout):
            _LAST_OK_AT = time.time()
            return _LAST_OK_URL

    n = 0
    for u in candidate_urls(configured):
        if n >= max_probes:
            break
        n += 1
        # Skip full HTTP if TCP closed (faster)
        m = re.search(r"://([^/:]+):(\d+)", u)
        if m:
            host, port_s = m.group(1), m.group(2)
            if host in ("127.0.0.1", "localhost", "::1"):
                if not _port_open("127.0.0.1", int(port_s), timeout=0.12):
                    continue
        if probe_comfy(u, timeout=timeout):
            _LAST_OK_URL = u
            _LAST_OK_AT = time.time()
            return u
    return None


def _persist_comfy_url(cfg: dict[str, Any], url: str) -> bool:
    """Write paths.comfy_url into config.yaml. Returns True if file updated."""
    path = cfg.get("_config_path")
    if not path:
        return False
    p = Path(path)
    if not p.is_file():
        return False
    try:
        import yaml

        text = p.read_text(encoding="utf-8")
        data = yaml.safe_load(text) or {}
        data.setdefault("paths", {})
        old = (data["paths"].get("comfy_url") or "").rstrip("/")
        new = url.rstrip("/")
        if old == new:
            return False
        data["paths"]["comfy_url"] = new
        p.write_text(
            yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )
        return True
    except Exception:
        return False


def ensure_comfy_url(
    cfg: dict[str, Any],
    *,
    persist: bool = True,
    force_scan: bool = False,
) -> dict[str, Any]:
    """
    If configured Comfy is offline, scan local ports and update cfg (+ config.yaml).

    Returns a small status dict for API/UI:
      {
        "url": "...",
        "alive": bool,
        "healed": bool,      # switched to a different live port
        "persisted": bool,   # wrote config.yaml
        "previous": str|None,
        "scanned": bool,
      }
    """
    global _LAST_SCAN_AT, _LAST_SCAN_MISS_AT

    paths = cfg.setdefault("paths", {})
    previous = _normalize_url(paths.get("comfy_url") or "http://127.0.0.1:8188")
    out: dict[str, Any] = {
        "url": previous,
        "alive": False,
        "healed": False,
        "persisted": False,
        "previous": None,
        "scanned": False,
    }

    # Configured still good
    if not force_scan and probe_comfy(previous, timeout=0.7):
        out["alive"] = True
        out["url"] = previous
        _LAST_OK_URL = previous
        _LAST_OK_AT = time.time()
        paths["comfy_url"] = previous
        return out

    # Throttle failed full scans (health polls every few seconds)
    now = time.time()
    if (
        not force_scan
        and _LAST_SCAN_MISS_AT
        and (now - _LAST_SCAN_MISS_AT) < 8.0
        and (now - _LAST_SCAN_AT) < 8.0
    ):
        out["url"] = previous
        paths["comfy_url"] = previous
        return out

    _LAST_SCAN_AT = now
    out["scanned"] = True
    found = find_live_comfy(configured=previous, timeout=0.55)

    if not found:
        _LAST_SCAN_MISS_AT = now
        out["url"] = previous
        paths["comfy_url"] = previous
        return out

    _LAST_SCAN_MISS_AT = 0.0
    out["alive"] = True
    out["url"] = found
    paths["comfy_url"] = found

    if found.rstrip("/") != previous.rstrip("/"):
        out["healed"] = True
        out["previous"] = previous
        if persist:
            out["persisted"] = _persist_comfy_url(cfg, found)

    return out
