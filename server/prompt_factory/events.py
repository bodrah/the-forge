"""A plain-language record of what the machine did to itself.

Freeing VRAM, bouncing the GPU driver, recycling an engine — these happen
behind the user's back and used to leave no trace at all. When a render then
came out as rainbow garbage there was nothing to look at.

One line per event, newest last, capped so it can never grow without limit.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

_PATH = Path(__file__).resolve().parents[1] / "data" / "system_events.jsonl"
_LOCK = threading.Lock()
_MAX_LINES = 2000


def log(kind: str, message: str, **extra: Any) -> None:
    """Record one thing that happened. Never raises — this is a diary, not a
    dependency."""
    try:
        row = {"ts": time.time(), "kind": kind, "message": str(message)[:500]}
        if extra:
            row.update({k: v for k, v in extra.items() if v is not None})
        with _LOCK:
            _PATH.parent.mkdir(parents=True, exist_ok=True)
            with _PATH.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            _trim_locked()
    except Exception:  # noqa: BLE001
        pass


def _trim_locked() -> None:
    try:
        if not _PATH.is_file() or _PATH.stat().st_size < 512_000:
            return
        lines = _PATH.read_text(encoding="utf-8", errors="replace").splitlines()
        if len(lines) > _MAX_LINES:
            _PATH.write_text("\n".join(lines[-_MAX_LINES:]) + "\n", encoding="utf-8")
    except OSError:
        pass


def recent(limit: int = 200, kind: str = "") -> list[dict[str, Any]]:
    """Newest first, so the UI can show the last thing that happened on top."""
    try:
        lines = _PATH.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out: list[dict[str, Any]] = []
    for line in reversed(lines):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if kind and row.get("kind") != kind:
            continue
        out.append(row)
        if len(out) >= max(1, min(1000, limit)):
            break
    return out


def clear() -> int:
    with _LOCK:
        try:
            n = len(_PATH.read_text(encoding="utf-8", errors="replace").splitlines())
            _PATH.unlink(missing_ok=True)
            return n
        except OSError:
            return 0
