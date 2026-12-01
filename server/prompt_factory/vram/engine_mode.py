"""Per-profile ComfyUI launch flags, and the restart that applies them.

Some checkpoints need the image engine started differently. There is no
per-prompt way to ask for this — ComfyUI fixes its memory strategy at launch
from argv — so changing it means rewriting the launcher and recycling :7823.

Measured on this box (Ryzen AI Max 385, 8050S, 31.6GB shared CPU+GPU):

  anima / illustrious / fluxkrea2  --disable-mmap --highvram
      Small enough to stay resident. 1024px renders land in ~34s. LTX wants
      --disable-mmap too: mmap over large files is pathologically slow on
      current ROCm, which is why the flag is there in the first place.

  krea2                            --lowvram  (mmap LEFT ON)
      A 12.5GB fp8 K2 checkpoint plus a 5GB Qwen3-VL encoder is 17.5GB of
      weights. Under --highvram ComfyUI holds every byte resident and the OS
      OOM-killed the engine twice, silently — no traceback, the log just
      stops mid-load. --lowvram alone was not enough either: with
      --disable-mmap it merely moved the thrash into the pagefile (commit hit
      66GB of an 83GB limit, 229MB/s of sustained disk read, no sampling
      progress at all). Dropping --disable-mmap lets the OS page weights
      straight out of the safetensors file, and the same render then
      completed: 362s total, of which only 71s was sampling. The rest is
      load time, so back-to-back renders are much cheaper than the first.

Switching modes costs a forced service restart plus a cold model load, so
``ensure_for_profile`` does nothing at all when the engine is already right.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Callable

from prompt_factory.vram.gpu_reset import _port_alive, _ps

Log = Callable[[str], None]

IMAGE_PORT = 7823
IMAGE_SERVICE = "ComfyDirect"
COMFY_LOG = Path.home() / "ComfyUI" / "user" / "comfyui_7823.log"

# THE source of truth. ComfyDirect is an NSSM service, and NSSM launches
# python straight from its own registry values — it never runs the .cmd files
# below. Editing those and restarting looks like it works and changes
# nothing, which cost an afternoon to notice.
SVC_PARAMS_KEY = r"HKLM:\SYSTEM\CurrentControlSet\Services\ComfyDirect\Parameters"

# Kept in sync anyway: these are the by-hand start scripts, used when the
# service is down. They are a convenience, not the mechanism.
LAUNCHERS = (
    Path.home() / "comfy-direct-loop.cmd",
    Path.home() / "start-comfy-direct.cmd",
)

# mode -> the flags that must appear between main.py and --port
MODES: dict[str, str] = {
    "resident": "--disable-mmap --highvram",
    "streaming": "--lowvram",
}

# Anything not listed stays on "resident" — the mode every existing profile
# was tuned against. New profiles opt in deliberately, never by accident.
PROFILE_MODE: dict[str, str] = {
    "krea2": "streaming",
    "k2": "streaming",
    "kroma": "streaming",
    "chimera": "streaming",
}

_FLAG_RE = re.compile(r"(?:--disable-mmap\s+|--highvram\s+|--lowvram\s+|--normalvram\s+|--novram\s+)+")


def mode_for_profile(profile_id: str | None) -> str:
    return PROFILE_MODE.get((profile_id or "").lower().strip(), "resident")


def service_params() -> str:
    """The argv string NSSM will hand python on the next service start."""
    out = _ps(
        f"(Get-ItemProperty '{SVC_PARAMS_KEY}' -ErrorAction SilentlyContinue)"
        ".AppParameters"
    )
    return " ".join((out or "").split())


def service_mode() -> str | None:
    """Which mode the SERVICE is configured for — what matters on restart."""
    p = service_params()
    if not p:
        return None
    for name, flags in MODES.items():
        if all(f in p for f in flags.split()):
            if name == "streaming" and "--disable-mmap" in p:
                continue
            return name
    return None


def set_service_mode(mode: str, log: Log = lambda _m: None) -> bool:
    """Swap the vram flags in NSSM's AppParameters. Needs elevation."""
    cur = service_params()
    if not cur:
        log("could not read ComfyDirect AppParameters")
        return False
    new = _FLAG_RE.sub(MODES[mode] + " ", cur, count=1)
    if new == cur:
        return False
    # Single quotes inside a PowerShell single-quoted string double up.
    esc = new.replace("'", "''")
    _ps(f"Set-ItemProperty -Path '{SVC_PARAMS_KEY}' -Name AppParameters "
        f"-Value '{esc}'", elevated=True)
    time.sleep(1)
    if service_mode() != mode:
        log(f"AppParameters write did not stick (still {service_mode()!r})")
        return False
    log(f"service AppParameters -> {MODES[mode]}")
    return True


def launcher_mode() -> str | None:
    """Which mode the launchers are currently set to, or None if unclear."""
    for path in LAUNCHERS:
        try:
            txt = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for name, flags in MODES.items():
            if all(f in txt for f in flags.split()):
                # "--lowvram" alone must not match a line that also disables
                # mmap, or streaming and resident become indistinguishable.
                if name == "streaming" and "--disable-mmap" in txt:
                    continue
                return name
    return None


_VRAM_STATE = {"LOW_VRAM": "streaming", "HIGH_VRAM": "resident",
               "NORMAL_VRAM": "resident"}


def _log_size() -> int:
    try:
        return COMFY_LOG.stat().st_size
    except OSError:
        return 0


def running_mode(since: int = 0) -> str | None:
    """What the live engine chose, read back from its own log.

    ``since`` is a byte offset. Pass the log size taken *before* a restart,
    or this reads the dying instance's line and cheerfully reports the mode we
    were trying to get away from — which is exactly the race that made the
    first version of this claim success while the engine came back unchanged.
    """
    try:
        # ComfyUI rotates this file to comfyui_7823.prev.log every time it
        # starts, so after a restart it is a brand-new, much smaller file. A
        # mark taken from the old one would then seek past EOF and read
        # nothing forever — which looked exactly like "never came back".
        size = COMFY_LOG.stat().st_size
        with COMFY_LOG.open("rb") as f:
            f.seek(0 if size < since else max(0, since))
            txt = f.read().decode("utf-8", errors="ignore")
    except OSError:
        return None
    hits = re.findall(r"Set vram state to:\s*(\w+)", txt)
    if not hits:
        return None
    return _VRAM_STATE.get(hits[-1].upper())


def set_launcher_mode(mode: str, log: Log = lambda _m: None) -> bool:
    """Rewrite the launchers in place. Keeps one .bak per mode change."""
    flags = MODES[mode]
    changed = False
    for path in LAUNCHERS:
        try:
            txt = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            log(f"launcher missing: {path}")
            continue
        new = _FLAG_RE.sub(flags + " ", txt, count=1)
        if new == txt:
            continue
        try:
            bak = path.with_suffix(path.suffix + f".bak-{int(time.time())}")
            bak.write_text(txt, encoding="utf-8")
            path.write_text(new, encoding="utf-8")
            changed = True
            log(f"launcher {path.name} -> {flags}")
        except OSError as e:
            log(f"could not rewrite {path.name}: {e}")
    return changed


def _restart_image_engine(want: str, log: Log) -> bool:
    """Force-recycle :7823 and wait until it reports ``want``.

    Mirrors vram/gpu_reset._recycle_comfy deliberately: ComfyDirect ALWAYS
    wedges in STOP_PENDING on a polite stop, so go straight to an elevated
    force-kill of the service pid tree plus the engine python, then start it.

    Two things here are not optional, both learned by getting them wrong:
    wait for the port to go DEAD before starting (otherwise the next check
    sees the instance we just killed and declares victory), and confirm the
    new mode from log bytes written AFTER the kill, never from the whole log.
    """
    mark = _log_size()
    log("recycling image engine to change memory mode")
    _ps("$p = (sc.exe queryex ComfyDirect | Select-String 'PID').ToString().Split(':')[-1].Trim();"
        " if ($p -and $p -ne '0') { taskkill /F /PID $p /T };"
        " Get-CimInstance Win32_Process | Where-Object { $_.CommandLine"
        f" -match 'main[.]py.*--port {IMAGE_PORT}'" + " } | ForEach-Object {"
        " taskkill /F /PID $_.ProcessId /T }", elevated=True)

    for _ in range(20):                       # up to 40s for the port to clear
        if not _port_alive(IMAGE_PORT):
            break
        time.sleep(2)
    else:
        log(f"image engine (:{IMAGE_PORT}) WILL NOT DIE — leaving it alone")
        return False

    _ps(f"sc.exe start {IMAGE_SERVICE}", elevated=True)
    for _ in range(36):                       # up to 180s to come up and log
        time.sleep(5)
        if not _port_alive(IMAGE_PORT):
            continue
        live = running_mode(since=mark)
        if live == want:
            log(f"image engine is back in {want!r} mode")
            return True
        if live is not None:
            log(f"image engine came back as {live!r}, wanted {want!r}")
            return False
        # Port open but the vram line is not written yet — keep waiting.
    log(f"image engine did NOT come back — start {IMAGE_SERVICE} by hand")
    return False


def engine_busy() -> bool:
    """Is the image engine mid-render, or holding queued work?

    Asked before any recycle. Restarting a busy engine destroys exactly the
    jobs we are being asked to help, and a mixed queue (one krea2 job next to
    an anima job) will ask for a switch on every single build.
    """
    import urllib.request

    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{IMAGE_PORT}/queue", timeout=4
        ) as r:
            q = json.loads(r.read())
        return bool(q.get("queue_running") or q.get("queue_pending"))
    except Exception:  # noqa: BLE001
        # Cannot tell -> assume busy. Refusing to restart is always the safe
        # side of this guess: the worst case is one render in the wrong mode,
        # against losing work that is already in flight.
        return True


def ensure_for_profile(profile_id: str | None, log: Log = lambda _m: None) -> bool:
    """Put the image engine in the mode this profile needs.

    Returns True when the engine is (now) in the right mode. A no-op — the
    common case — costs one file read and nothing else.
    """
    want = mode_for_profile(profile_id)
    live = running_mode()
    if live is None:
        # The engine's own report is unreadable — it rotates its log on every
        # start, so there is a window right after boot with no vram line yet.
        # Fall back to the flags it was LAUNCHED with, which is what it obeyed.
        # Without this we bounced a perfectly good engine on a failed read.
        live = service_mode()
        if live is not None:
            log(f"engine mode unreadable; trusting launch flags ({live!r})")
    if live is None:
        log("cannot determine engine mode — NOT restarting; a needless bounce "
            "costs more than one render in the wrong mode")
        return True
    if live == want:
        # Already serving the right mode. Still straighten the service config
        # so a later restart does not silently drop back to the old flags, but
        # do not pay a recycle for a config-only mismatch.
        if service_mode() != want:
            log(f"engine already {want!r}; aligning service config to match")
            set_service_mode(want, log)
            set_launcher_mode(want, log)
        return True
    # A switch is genuinely needed. It is still not worth killing live work:
    # with a mixed queue every build asks for a switch, and bouncing mid-render
    # fails the running job AND everything queued behind it. Set the flags so
    # the next cold start is right, then leave the engine alone.
    if engine_busy():
        log(f"profile {profile_id!r} wants {want!r} but the engine is busy — "
            f"NOT restarting. Staying on {live!r}; the flags are updated so "
            "the next idle start picks it up.")
        set_service_mode(want, log)
        set_launcher_mode(want, log)
        return False

    log(f"profile {profile_id!r} needs engine mode {want!r} (live={live!r})")
    if not set_service_mode(want, log) and service_mode() != want:
        log("cannot change the engine's launch flags — leaving it as is")
        return False
    set_launcher_mode(want, log)          # by-hand starts, kept consistent
    if not _port_alive(IMAGE_PORT):
        log("image engine not running — new mode applies on next start")
        return True
    return _restart_image_engine(want, log)
