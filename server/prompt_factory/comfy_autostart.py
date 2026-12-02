"""Start the ComfyUI that the installer made, when The Forge starts and it is not running.

The installer writes server/data/launch.json with ``comfy_url`` and
``comfy_start`` (ComfyUI's start script). Only that ComfyUI is started: one the
user brought along has no start script here and stays theirs to start.

It runs hidden in the background (no window); its output goes to
server/data/comfyui.log.
Set FORGE_NO_COMFY_AUTOSTART=1 to turn this off.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.request
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
LAUNCH = SERVER_DIR / "data" / "launch.json"
MARK = SERVER_DIR / "data" / "comfy_starting.txt"   # stops a second start while the first loads
START_GRACE_S = 180


def _up(url: str) -> bool:
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/system_stats", timeout=2) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001 - any failure means "not answering"
        return False


def _process_in(folder: Path) -> bool:
    """Is a program from this ComfyUI folder already running (maybe still loading)?"""
    try:
        import psutil  # in requirements.txt
    except ImportError:
        return False
    root = str(folder.resolve()).lower()
    for p in psutil.process_iter(["exe", "cmdline"]):
        try:
            exe = (p.info.get("exe") or "").lower()
            cmd = " ".join(p.info.get("cmdline") or []).lower()
        except Exception:  # noqa: BLE001 - a process may vanish while we look
            continue
        if exe.startswith(root) or (root in cmd and ("main.py" in cmd or "start-comfyui" in cmd)):
            return True
    return False


def ensure_running(cfg: dict | None = None) -> str:
    """Start ComfyUI if this install made it and it does not answer. Returns what happened."""
    if os.environ.get("FORGE_NO_COMFY_AUTOSTART"):
        return "autostart is off"
    try:
        info = json.loads(LAUNCH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "no launch.json (ComfyUI was not installed by the installer)"
    start = str(info.get("comfy_start") or "")
    url = str(info.get("comfy_url") or ((cfg or {}).get("paths") or {}).get("comfy_url") or "http://127.0.0.1:8188")
    if not start or not Path(start).is_file():
        return "no ComfyUI start script"
    if _up(url):
        return "ComfyUI is already running"
    if _process_in(Path(start).parent):
        return "ComfyUI is already starting (its program is running)"
    try:
        if time.time() - float(MARK.read_text(encoding="utf-8").strip() or 0) < START_GRACE_S:
            return "ComfyUI is already starting"
    except (OSError, ValueError):
        pass
    MARK.parent.mkdir(parents=True, exist_ok=True)
    MARK.write_text(str(time.time()), encoding="utf-8")
    folder = str(Path(start).parent)
    log = open(SERVER_DIR / "data" / "comfyui.log", "ab")  # noqa: SIM115 - handed to the child
    if os.name == "nt":
        # Hidden: no window to close by mistake. CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP.
        subprocess.Popen(["cmd", "/c", start], cwd=folder, stdout=log, stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL, creationflags=0x08000000 | 0x00000200, close_fds=True)
    else:
        subprocess.Popen([start], cwd=folder, stdout=log, stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL, start_new_session=True)
    return "ComfyUI is starting in the background (log: server/data/comfyui.log)"
