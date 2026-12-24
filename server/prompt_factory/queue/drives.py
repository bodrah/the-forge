"""Is the drive that holds the pictures and models still there?

The regression (2026-12-20): D: is a disk in a USB box. The box dropped off USB,
and every waiting job failed in about 7 seconds with "cannot find the path 'D:\\'".
A missing drive is not the job's fault, so the line now waits for it.

Only Windows drive letters are checked. GetLogicalDrives reads a list Windows
keeps in memory: it never touches the disk, so it cannot hang on a sick one the
way os.path.exists() does.
"""
from __future__ import annotations

import errno
import ntpath
import sys
import threading
import time
from typing import Any, Callable, Iterable

# The settings under `paths:` that a render needs.
PATH_KEYS = ("outputs", "galleries", "models_root", "comfy_models")

# After a drive comes back, wait this long before the next job. A loose USB box
# often goes away again within seconds.
SETTLE_SECS = 10.0

# What Windows says when a disk left while a file on it was open:
# not ready, no such device, hardware error, volume changed under the open file,
# cannot open the device, I/O device error, device not connected.
_WINERRORS = {21, 433, 483, 1006, 1110, 1117, 1167}
_ERRNOS = {errno.EIO, errno.ENXIO, errno.ENODEV}


def letter_there(letter: str) -> bool:
    """True when Windows lists this drive letter. When in doubt: True, so a
    failed check can never stop the line."""
    if sys.platform != "win32":
        return True
    try:
        import ctypes

        mask = ctypes.windll.kernel32.GetLogicalDrives()
    except Exception:  # noqa: BLE001
        return True
    return not mask or bool(mask & (1 << (ord(letter.upper()) - ord("A"))))


def letters(cfg: dict[str, Any]) -> list[str]:
    """The drive letters the render paths in this config are on."""
    out: list[str] = []
    paths = cfg.get("paths") or {}
    for key in PATH_KEYS:
        drive = ntpath.splitdrive(str(paths.get(key) or ""))[0]
        if len(drive) == 2 and drive[0].isalpha() and drive[1] == ":" and drive[0].upper() not in out:
            out.append(drive[0].upper())
    return out


def is_drive_fault(exc: BaseException | None) -> bool:
    """Did this error, or the one behind it, come from a disk that left?"""
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        if isinstance(exc, OSError) and (
                getattr(exc, "winerror", None) in _WINERRORS or exc.errno in _ERRNOS):
            return True
        exc = exc.__cause__ or exc.__context__
    return False


class DriveWatch:
    """Remembers a missing drive until it has been back for SETTLE_SECS.

    `note(message)` is told once when a drive goes and once when it is back."""

    def __init__(self, note: Callable[[str], None] = lambda _m: None) -> None:
        self._lock = threading.Lock()
        self._note = note
        self._gone = ""
        self._seen = 0.0        # the last time it was found missing

    def missing(self, wanted: Iterable[str]) -> str:
        """'D:' while that drive is gone, else ''."""
        gone = next((f"{x}:" for x in wanted if not letter_there(x)), "")
        say = ""
        with self._lock:
            now = time.monotonic()
            if gone:
                if gone != self._gone:
                    say = f"drive {gone} is gone — the line waits for it"
                self._gone, self._seen = gone, now
            elif self._gone and now - self._seen >= SETTLE_SECS:
                say = f"drive {self._gone} is back — the line goes on"
                self._gone = ""
            out = self._gone
        if say:
            self._note(say)
        return out
