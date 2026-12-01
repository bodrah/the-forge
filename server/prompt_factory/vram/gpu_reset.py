"""Bounce the Windows GPU driver without rebooting the PC.

Why this exists: a driver timeout (TDR) leaves the GPU in a state where later
renders come out as rainbow garbage even though the prompt "succeeds". A full
reboot fixes it; so does resetting the display driver, which takes a second
instead of minutes.

The catch, and the reason this module also recycles ComfyUI: a driver reset
DESTROYS every live GPU context. ComfyUI keeps running but its context is
dead, so it must be restarted or the next render fails in a new and more
confusing way. Resetting without recycling is worse than doing nothing.

Off by default. Turn it on in The Vault.
"""
from __future__ import annotations

import ctypes
import os
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

Log = Callable[[str], None]

# Win + Ctrl + Shift + B — the same reset Windows performs on a TDR.
_VK_LWIN, _VK_CONTROL, _VK_SHIFT, _VK_B = 0x5B, 0x11, 0x10, 0x42
_KEYEVENTF_KEYUP = 0x0002


def settings(cfg: dict) -> dict[str, Any]:
    """The gpu_reset block, with defaults for anything unset."""
    s = ((cfg.get("vram") or {}).get("gpu_reset") or {})
    return {
        "enabled": bool(s.get("enabled", False)),
        "after_video": bool(s.get("after_video", True)),
        "after_vram_free": bool(s.get("after_vram_free", True)),
        "settle_secs": float(s.get("settle_secs", 6)),
        "recycle_comfy": bool(s.get("recycle_comfy", True)),
    }


def _send_reset_hotkey() -> bool:
    """Press Win+Ctrl+Shift+B for the current desktop session."""
    try:
        u = ctypes.windll.user32
        for vk in (_VK_LWIN, _VK_CONTROL, _VK_SHIFT, _VK_B):
            u.keybd_event(vk, 0, 0, 0)
        for vk in (_VK_B, _VK_SHIFT, _VK_CONTROL, _VK_LWIN):
            u.keybd_event(vk, 0, _KEYEVENTF_KEYUP, 0)
        return True
    except Exception:
        return False


def _ps(script: str, *, elevated: bool = False, timeout: float = 90) -> str:
    """Run PowerShell and return its output. Elevated when asked.

    UAC is off on this box, so -Verb RunAs elevates without a prompt. Elevated
    output does not come back on the pipe, so it goes through a temp file.
    """
    import sys as _sys

    if _sys.platform != "win32":
        return ""                     # no PowerShell to talk to
    if not elevated:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", script],
                           capture_output=True, text=True, timeout=timeout)
        return (r.stdout or "") + (r.stderr or "")

    # Elevation goes through a temp SCRIPT FILE, never a nested -Command
    # string: nesting ate the "$_" in every pipeline. The output redirect has
    # to live INSIDE that file too — Start-Process cannot combine -Verb RunAs
    # with -RedirectStandardOutput, and silently does nothing if you try.
    tmp = Path(tempfile.gettempdir())
    stamp = f"{os.getpid()}_{int(time.time() * 1000) % 1000000}"
    ps1 = tmp / f"pf_elev_{stamp}.ps1"
    out = tmp / f"pf_elev_{stamp}.out"
    try:
        body = "\n".join(["& {", script, f"}} *> '{out}'", ""])
        ps1.write_text(body, encoding="utf-8")
        subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Start-Process powershell -Verb RunAs -Wait -WindowStyle Hidden "
             "-ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File',"
             f"'{ps1}'"],
            capture_output=True, text=True, timeout=timeout,
        )
        try:
            # PowerShell redirects to UTF-16 by default, so read the bytes and
            # let the BOM decide. Reading it as utf-8 gave null-padded mojibake.
            raw = out.read_bytes()
            if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
                return raw.decode("utf-16", errors="replace")
            return raw.decode("utf-8", errors="replace")
        except OSError:
            return ""
    except Exception:  # noqa: BLE001
        return ""
    finally:
        for f in (ps1, out):
            try:
                f.unlink(missing_ok=True)
            except OSError:
                pass


def _port_alive(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _recycle_comfy(cfg: dict, log: Log) -> None:
    """Restart both ComfyUI servers whose GPU context the reset just killed.

    This MUST NOT fail quietly. A driver reset destroys every GPU context, so
    an engine left running after one produces rainbow garbage on every later
    render — the exact failure the reset exists to cure. If the engine cannot
    be brought back, say so loudly.

    The ladder, learned the hard way:
      1. plain kill as this user — works for :7999, which PF owns
      2. elevated kill — :7823 runs as LOCAL SYSTEM, so a user-level kill is
         silently refused
      3. for a serviced engine, verify it came back; a service can wedge in
         STOP_PENDING and never restart on its own
    """
    for port, what, service in ((7999, "video", None), (7823, "image", "ComfyDirect")):
        try:
            if not _port_alive(port):
                log(f"{what} engine (:{port}) was not running")
                continue

            find = ("Get-CimInstance Win32_Process | Where-Object { $_.CommandLine "
                    f"-match 'main\\.py.*--port {port}'" + " } | ForEach-Object { "
                    "Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }")
            _ps(find)
            time.sleep(4)

            if _port_alive(port) and service:
                # NEVER ask the service to stop — ComfyDirect ALWAYS hangs in
                # STOP_PENDING on a polite stop (user rule, 2026-08-19:
                # "it will always hang, you must /force it"). Go straight to
                # an elevated force-kill of the service pid tree AND the
                # engine python, then start fresh.
                log(f"{what} engine (:{port}) — force-killing {service} "
                    "(polite stops always wedge)")
                _ps(f"$p = (sc.exe queryex {service} | Select-String 'PID').ToString().Split(':')[-1].Trim();"
                    f" if ($p -and $p -ne '0') {{ taskkill /F /PID $p /T }};"
                    " Get-CimInstance Win32_Process | Where-Object { $_.CommandLine "
                    + f"-match 'main[.]py.*--port {port}'" + " } | ForEach-Object { "
                    + "taskkill /F /PID $_.ProcessId /T }", elevated=True)
                time.sleep(4)
                _ps(f"sc.exe start {service}", elevated=True)
            elif _port_alive(port):
                log(f"{what} engine (:{port}) survived a normal stop — elevating")
                _ps(find, elevated=True)
                time.sleep(4)

            if _port_alive(port):
                log(f"{what} engine (:{port}) WILL NOT DIE — renders may be corrupt")
                continue

            if not service:
                log(f"{what} engine (:{port}) stopped — PF restarts it on demand")
                continue

            # A serviced engine has to be confirmed back, not assumed.
            for _ in range(24):
                time.sleep(5)
                if _port_alive(port):
                    log(f"{what} engine (:{port}) is back")
                    break
            else:
                state = _ps(f"sc.exe query {service}")
                log(f"{what} engine (:{port}) did not come back — {service} "
                    f"state: {state.strip()[:120]}")
                # A wedged service never recovers on its own. Kill it by pid
                # and start it again.
                _ps(f"$p = (sc.exe queryex {service} | Select-String 'PID').ToString().Split(':')[-1].Trim();"
                    f" if ($p -and $p -ne '0') {{ taskkill /F /PID $p /T }};"
                    f" Start-Sleep 4; sc.exe start {service}", elevated=True)
                for _ in range(24):
                    time.sleep(5)
                    if _port_alive(port):
                        log(f"{what} engine (:{port}) recovered after a forced restart")
                        break
                else:
                    log(f"{what} engine (:{port}) IS DOWN — start {service} by hand")
        except Exception as e:  # noqa: BLE001
            log(f"{what} engine recycle FAILED: {e}")


def reset_gpu(cfg: dict, log: Log = lambda _m: None, *, reason: str = "") -> bool:
    """Reset the display driver, then recycle ComfyUI. Returns True if it ran.

    Silently does nothing unless enabled in config, so every call site can ask
    unconditionally.
    """
    s = settings(cfg)
    if not s["enabled"]:
        return False

    # The whole mechanism is the Windows display-driver reset hotkey
    # (Win+Ctrl+Shift+B) plus PowerShell. There is no equivalent on Linux, and
    # pretending otherwise would mean shelling out to a "powershell" that is
    # not there. Say so once and carry on — the caller treats False as
    # "nothing was reset", which is the truth.
    import sys as _sys

    if _sys.platform != "win32":
        log("GPU driver reset is Windows-only — skipping on this platform")
        return False

    log(f"GPU driver reset{f' ({reason})' if reason else ''}…")
    if not _send_reset_hotkey():
        log("GPU reset failed: could not send the hotkey (no desktop session?)")
        return False

    time.sleep(s["settle_secs"])
    if s["recycle_comfy"]:
        _recycle_comfy(cfg, log)
    log("GPU driver reset done")
    return True
