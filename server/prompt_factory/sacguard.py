"""Smart App Control guard — detect Windows blocking the GPU stack.

Windows 11's Smart App Control (SAC) cloud-blocks unsigned DLLs, and the
ROCm/torch wheels are unsigned by nature. When SAC decides to block them the
engine dies with a cryptic `WinError 4551` and the app looks broken for no
visible reason — it happened on the author's own box on 2026-08-19 (working
at 08:54, blocked at 09:05, no local change at all).

POLICY (owner's decision, 2026-08-19): the app NEVER advises users how to
change their Windows security posture — not "turn SAC off", not "enable
Developer Mode", nothing. It reports the FACT that Windows blocked the app's
files and that generation cannot run, and points at Windows' own event log
for details. Whatever a user does about their security settings is between
them and Microsoft; shipping remediation advice would make the distributor
responsible for weakening other people's machines.

This module only ever READS system state; it changes nothing.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from typing import Any

_CACHE: dict[str, Any] = {"at": 0.0, "result": None}
_CACHE_SECS = 300


def _ps(cmd: str, timeout: float = 25) -> str:
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
            capture_output=True, text=True, timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
        return (r.stdout or "").strip()
    except Exception:
        return ""


def sac_state() -> str:
    """"On" | "Off" | "Eval" | "unknown". Non-Windows returns "Off"."""
    if sys.platform != "win32":
        return "Off"
    out = _ps("(Get-CimInstance -Namespace root\\Microsoft\\Windows\\Defender "
              "-ClassName MSFT_MpComputerStatus).SmartAppControlState")
    return out if out in ("On", "Off", "Eval") else "unknown"


def developer_mode_on() -> bool:
    if sys.platform != "win32":
        return True
    out = _ps(
        "(Get-ItemProperty 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion"
        "\\AppModelUnlock' -Name AllowDevelopmentWithoutDevLicense "
        "-ErrorAction SilentlyContinue).AllowDevelopmentWithoutDevLicense"
    )
    return out.strip() == "1"


def recent_blocks(hours: int = 24) -> list[str]:
    """Code Integrity block events (id 3033/3077) that mention python venv
    binaries — the fingerprint of SAC eating the GPU stack.

    Only events from the CURRENT boot count: policy state is re-evaluated at
    boot, so pre-reboot blocks say nothing about the machine's state now — a
    box that was blocked, rebooted, and now works must read healthy."""
    if sys.platform != "win32":
        return []
    since = f"(Get-Date).AddHours(-{int(hours)})"
    try:
        import psutil

        boot = time.strftime("%Y-%m-%dT%H:%M:%S",
                             time.localtime(psutil.boot_time()))
        since = f"[datetime]::Max((Get-Date '{boot}'), {since})"
    except Exception:
        pass
    out = _ps(
        "Get-WinEvent -FilterHashtable @{"
        "LogName='Microsoft-Windows-CodeIntegrity/Operational';"
        f"Id=3033,3077; StartTime={since}}} "
        "-MaxEvents 40 -ErrorAction SilentlyContinue | "
        "ForEach-Object { $_.Message -split \"`n\" | Select-Object -First 1 } | "
        "Select-Object -Unique | ConvertTo-Json -Compress", timeout=30,
    )
    if not out:
        return []
    try:
        rows = json.loads(out)
        if isinstance(rows, str):
            rows = [rows]
    except ValueError:
        return []
    hits = []
    for m in rows:
        low = str(m).lower()
        if ".pyd" in low or "site-packages" in low or "venv" in low or "python" in low:
            hits.append(str(m)[:220])
    return hits[:10]


def check(force: bool = False) -> dict[str, Any]:
    """The verdict the UI shows. Cached — the checks shell out to PowerShell.

    status:
      ok            — nothing to worry about (SAC off, or on with dev mode
                      and no blocks)
      at_risk       — SAC on, developer mode OFF, no blocks yet: one cloud
                      verdict away from a dead engine; fix proactively
      blocking      — SAC block events seen: the engine IS being broken now
    """
    now = time.time()
    if not force and _CACHE["result"] and now - _CACHE["at"] < _CACHE_SECS:
        return _CACHE["result"]

    state = sac_state()
    dev = developer_mode_on()
    blocks = recent_blocks() if state != "Off" else []

    # Only two user-visible states: fine, or actively blocked. "SAC on but
    # no blocks" is normal healthy Windows — banners there would be noise.
    status = "blocking" if blocks else "ok"

    # Facts only — no remediation advice of any kind (see POLICY above).
    message = (
        "Windows has blocked files this app needs (an App Control policy "
        "on this PC). Image and video generation cannot run here until "
        "Windows allows these files. Details: Windows Event Viewer > "
        "Applications and Services Logs > Microsoft > Windows > "
        "CodeIntegrity > Operational."
    )
    result = {
        "status": status,
        "sac": state,
        "developer_mode": dev,
        "blocks": blocks,
        "message": message if status == "blocking" else "",
        "checked_at": now,
    }
    _CACHE.update(at=now, result=result)
    return result
