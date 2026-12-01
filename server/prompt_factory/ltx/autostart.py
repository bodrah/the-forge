"""Auto-start the standalone LTX ComfyUI (:7999) when a video gen needs it.

The launch command mirrors the WORKING RECIPE in Documents/ltx-work/README.md —
mmap ON (no --disable-mmap), --disable-pinned-memory, isolated db/user dir so
it never fights SwarmUI's ComfyUI over state.

Override pieces via config.yaml → ltx.autostart:
  enabled: true|false          (default true)
  extra_model_paths: <path>    (default SwarmUI comfy-auto-model.yaml)
  timeout_sec: 180
"""
from __future__ import annotations

import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

import requests

# No default: point ltx.extra_model_paths at your own file in config.yaml.
# It used to default to one developer's SwarmUI data folder.
_DEFAULT_EXTRA_PATHS = ""

# Only try to spawn once per PF process while a launch is pending — repeated
# clicks must not stack ComfyUI processes.
_launching: dict[str, float] = {}



def _pid_on_port(port: int) -> int | None:
    """Which process is holding this port, if any.

    psutil first because it is already a dependency and works the same on
    Windows and Linux. The shell fallbacks exist because net_connections()
    needs privileges on some systems and raises rather than returning nothing.
    """
    try:
        import psutil

        for c in psutil.net_connections(kind="inet"):
            if c.laddr and c.laddr.port == port and c.status == psutil.CONN_LISTEN:
                if c.pid:
                    return int(c.pid)
    except Exception:
        pass
    try:
        if sys.platform == "win32":
            out = subprocess.run(
                ["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True,
                timeout=15).stdout
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 5 and parts[3].upper() == "LISTENING"                         and parts[1].endswith(f":{port}"):
                    return int(parts[4])
        else:
            for cmd in (["ss", "-lptn", f"sport = :{port}"], ["lsof", "-ti", f"tcp:{port}"]):
                try:
                    out = subprocess.run(cmd, capture_output=True, text=True,
                                         timeout=15).stdout.strip()
                except FileNotFoundError:
                    continue
                if not out:
                    continue
                m = re.search(r"pid=(\d+)", out)
                if m:
                    return int(m.group(1))
                first = out.splitlines()[0].strip()
                if first.isdigit():
                    return int(first)
    except Exception:
        pass
    return None


def _is_ltx_comfy(pid: int, port: int, say) -> bool:
    """Is this process the LTX ComfyUI we started, and nothing else?

    A port-to-PID lookup is not proof of identity — on this machine Windows
    named tailscaled as the owner of a port it does not serve. And "it is a
    python process" is far too loose: Forge itself is python, so that test
    would happily kill the app doing the killing. It did, once.

    So the bar is the command line we actually launch with: ComfyUI's
    ``main.py`` AND this specific port. Nothing else can match by accident.
    """
    try:
        import psutil

        proc = psutil.Process(pid)
        argv = list(proc.cmdline() or [])
        name = proc.name() or ""
    except Exception:
        say(f"could not identify pid {pid} on :{port} — leaving it alone")
        return False

    blob = " ".join(argv).replace("\\", "/").lower()
    runs_comfy = "main.py" in blob or "comfyui" in blob
    # The port must appear as an argument, not merely somewhere in a path.
    on_this_port = any(
        a.strip() == str(port) for a in argv
    ) or f"--port={port}" in blob
    if runs_comfy and on_this_port:
        return True

    say(f"refusing to kill pid {pid} ({name}) on :{port} — its command line is "
        f"not a ComfyUI serving that port")
    return False


def _kill_hung(port: int, log=None) -> bool:
    """Stop a ComfyUI that is holding the port but not answering.

    Polite first: SIGTERM (Windows: terminate) and a few seconds to exit on
    its own, because a clean shutdown releases the GPU properly. Only then
    force it. A process that owns the port and never answers will otherwise
    block every future render with "auto-start failed", and no amount of
    retrying helps.
    """
    say = log or (lambda _m: None)
    pid = _pid_on_port(port)
    if not pid:
        return False

    if not _is_ltx_comfy(pid, port, say):
        return False

    say(f"video engine on :{port} is not answering — stopping pid {pid}")
    try:
        import psutil

        proc = psutil.Process(pid)
        proc.terminate()                      # graceful
        try:
            proc.wait(timeout=8)
            say(f"pid {pid} exited on request")
            return True
        except psutil.TimeoutExpired:
            pass
        proc.kill()                           # force
        try:
            proc.wait(timeout=8)
        except psutil.TimeoutExpired:
            pass
        say(f"pid {pid} force-killed")
        return True
    except Exception:
        pass
    # psutil could not do it — fall back to the platform's own tool.
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(pid), "/F", "/T"],
                           capture_output=True, timeout=20)
        else:
            subprocess.run(["kill", "-9", str(pid)], capture_output=True, timeout=20)
        say(f"pid {pid} force-killed")
        return True
    except Exception as exc:
        say(f"could not stop pid {pid}: {exc}")
        return False


def _alive(url: str, timeout: float = 3.0) -> bool:
    try:
        r = requests.get(url.rstrip("/") + "/system_stats", timeout=timeout)
        return r.status_code == 200
    except Exception:
        return False


def ensure_ltx_comfy(
    cfg: dict[str, Any],
    on_status: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Make sure the LTX ComfyUI is reachable; launch it if it's down.

    Returns {"alive": bool, "started": bool, "waited_s": int, "error": str|None}.
    Blocks (with status callbacks) until the server answers or the timeout hits.
    """
    ltx = cfg.get("ltx") or {}
    url = str(ltx.get("comfy_url") or "http://127.0.0.1:7999")
    auto = ltx.get("autostart") or {}
    if _alive(url):
        return {"alive": True, "started": False, "waited_s": 0, "error": None}
    if auto.get("enabled") is False:
        return {
            "alive": False,
            "started": False,
            "waited_s": 0,
            "error": "video ComfyUI is down and autostart is disabled in config.yaml",
        }

    comfy_dir = Path(str(ltx.get("comfy_dir") or (Path.home() / "ComfyUI")))
    # A venv puts its interpreter in Scripts/python.exe on Windows and
    # bin/python everywhere else; checking only the first found nothing on
    # Linux and reported ComfyUI as missing.
    py = next(
        (c for c in (comfy_dir / "venv" / "Scripts" / "python.exe",
                     comfy_dir / "venv" / "bin" / "python",
                     comfy_dir / ".venv" / "Scripts" / "python.exe",
                     comfy_dir / ".venv" / "bin" / "python") if c.is_file()),
        comfy_dir / "venv" / "Scripts" / "python.exe",
    )
    if not py.is_file():
        return {
            "alive": False,
            "started": False,
            "waited_s": 0,
            "error": f"ComfyUI python not found: {py}",
        }

    # The port may be held by a ComfyUI that has wedged. Launching a second
    # one on a taken port just fails, so clear it first — politely, then not.
    port_n = 0
    try:
        port_n = int(url.rsplit(":", 1)[-1].strip("/"))
    except (ValueError, TypeError):
        port_n = 0
    if port_n and _pid_on_port(port_n):
        if _kill_hung(port_n, on_status):
            _launching.pop(url, None)     # a fresh launch is now allowed
            time.sleep(2)                 # let the socket close

    started = False
    now = time.time()
    # A previous call may already have spawned it — just wait in that case.
    if now - _launching.get(url, 0) > 300:
        _launching[url] = now
        port = url.rsplit(":", 1)[-1].strip("/") or "7999"
        cmd = [
            str(py),
            "main.py",
            "--port", port,
            "--disable-pinned-memory",
            "--reserve-vram", "6",
            "--database-url", f"sqlite:///{(comfy_dir / 'ltx_isolated.db').as_posix()}",
            "--user-directory", (comfy_dir / "ltx_user").as_posix(),
        ]
        # Only pass the flag when there is a real file behind it. Handing
        # ComfyUI --extra-model-paths-config "" makes it refuse to start, and
        # the failure surfaces only as "auto-start failed" — which is what
        # happened when the old hard-coded default was emptied out.
        extra = str(auto.get("extra_model_paths") or _DEFAULT_EXTRA_PATHS).strip()
        if extra and Path(extra).is_file():
            cmd += ["--extra-model-paths-config", extra]
        elif extra:
            (on_status or (lambda _m: None))(
                f"ignoring extra_model_paths — not a file: {extra}")
        log = open(comfy_dir / "ltx_comfy_console.log", "ab")
        DETACHED = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        subprocess.Popen(
            cmd,
            cwd=str(comfy_dir),
            stdout=log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            creationflags=DETACHED,
        )
        started = True

    timeout = int(auto.get("timeout_sec") or 180)
    t0 = time.time()
    last_report = -999.0
    while time.time() - t0 < timeout:
        waited = int(time.time() - t0)
        # progress ping every ~15s (every tick would spam pipeline logs)
        if on_status and waited - last_report >= 15:
            on_status(f"starting video engine… {waited}s")
            last_report = waited
        if _alive(url):
            _launching.pop(url, None)
            return {"alive": True, "started": started, "waited_s": waited, "error": None}
        time.sleep(3)
    return {
        "alive": False,
        "started": started,
        "waited_s": timeout,
        "error": f"video ComfyUI did not answer on {url} within {timeout}s "
        f"(see {comfy_dir / 'ltx_comfy_console.log'})",
    }
