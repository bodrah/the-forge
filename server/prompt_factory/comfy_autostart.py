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
from urllib.parse import urlparse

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


def state(url: str) -> str:
    """How the ComfyUI that the installer made is doing, when `url` does not answer:
    "dead" = its program is gone, "there" = it holds the port, "" = leave it alone
    (it is starting, it is not ours, or autostart is off)."""
    if os.environ.get("FORGE_NO_COMFY_AUTOSTART"):
        return ""
    try:
        import psutil

        info = json.loads(LAUNCH.read_text(encoding="utf-8"))
        start = str(info.get("comfy_start") or "")
        port = urlparse(str(info.get("comfy_url") or "http://127.0.0.1:8188")).port or 8188
        if not start or not Path(start).is_file() or (urlparse(url).port or 80) != port:
            return ""
        try:
            if time.time() - float(MARK.read_text(encoding="utf-8").strip() or 0) < START_GRACE_S:
                return ""
        except (OSError, ValueError):
            pass
        if any(c.laddr and c.laddr.port == port and c.status == psutil.CONN_LISTEN
               for c in psutil.net_connections(kind="tcp")):
            return "there"
        folder = str(Path(start).parent.resolve()).lower()
        for p in psutil.process_iter(["exe", "cmdline"]):
            if (p.info["exe"] or "").lower().startswith(folder) or folder in " ".join(p.info["cmdline"] or []).lower():
                return ""                       # it is still starting
        return "dead"
    except Exception:  # noqa: BLE001 - when in doubt, leave it alone
        return ""


def restart(cfg: dict | None = None) -> str:
    """Stop the ComfyUI the installer made, then start it again (new nodes load
    only at start). A ComfyUI that does not live in that folder is left alone."""
    try:
        info = json.loads(LAUNCH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "Restart ComfyUI yourself so it loads the new nodes."
    start = str(info.get("comfy_start") or "")
    if not start or not Path(start).is_file():
        return "Restart ComfyUI yourself so it loads the new nodes."
    folder = str(Path(start).parent.resolve()).lower()
    url = str(info.get("comfy_url") or "http://127.0.0.1:8188")
    port = urlparse(url).port or 8188
    try:
        import psutil
    except ImportError:
        return "Restart ComfyUI yourself so it loads the new nodes."

    def mine(p) -> bool:
        try:
            exe = (p.exe() or "").lower()
            cmd = " ".join(p.cmdline() or []).lower()
        except Exception:  # noqa: BLE001
            return False
        return exe.startswith(folder) or folder in cmd

    top = None
    for c in psutil.net_connections(kind="tcp"):
        if c.laddr and c.laddr.port == port and c.status == psutil.CONN_LISTEN and c.pid:
            p = psutil.Process(c.pid)
            for _ in range(6):            # climb to the highest program of this install
                if mine(p):
                    top = p
                parent = p.parent()
                if parent is None:
                    break
                p = parent
            break
    if top is None and _up(url):
        return "ComfyUI is not the one The Forge installed: restart it yourself so it loads the new nodes."
    if top is not None:
        procs = [top] + top.children(recursive=True)
        for p in procs:
            try:
                p.kill()
            except Exception:  # noqa: BLE001
                pass
        psutil.wait_procs(procs, timeout=20)
    MARK.unlink(missing_ok=True)
    for _ in range(20):                    # wait until the port is free
        if not _up(url):
            break
        time.sleep(1)
    return ensure_running(cfg)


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
    try:
        if time.time() - float(MARK.read_text(encoding="utf-8").strip() or 0) < START_GRACE_S:
            return "ComfyUI is already starting"
    except (OSError, ValueError):
        pass
    MARK.parent.mkdir(parents=True, exist_ok=True)
    MARK.write_text(str(time.time()), encoding="utf-8")
    folder = str(Path(start).parent)
    log = open(SERVER_DIR / "data" / "comfyui.log", "ab")  # noqa: SIM115 - handed to the child
    # Its output goes to a log file: make it UTF-8, or a sign the old Windows
    # code page does not have (like "→") can stop ComfyUI.
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8:replace")
    if os.name == "nt":
        # Hidden: no window to close by mistake. CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP.
        subprocess.Popen(["cmd", "/c", start], cwd=folder, stdout=log, stderr=subprocess.STDOUT, env=env,
                         stdin=subprocess.DEVNULL, creationflags=0x08000000 | 0x00000200, close_fds=True)
    else:
        subprocess.Popen([start], cwd=folder, stdout=log, stderr=subprocess.STDOUT, env=env,
                         stdin=subprocess.DEVNULL, start_new_session=True)
    return "ComfyUI is starting in the background (log: server/data/comfyui.log)"
