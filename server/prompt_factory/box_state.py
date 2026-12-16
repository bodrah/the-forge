"""Which render boxes work right now, and how the CivitAI box pays.

config.yaml says which boxes EXIST. This small file says which of them may take
jobs at this moment, so a box can be switched off and on from the Queue page
(or switch itself off) without touching its settings.

    data/box_state.json
        {"<box id>": {"on": true, "why": "", "at": 0, "mode": "sfw", "slots": 4}}

A normal box that is not in the file is ON. A box that costs money ("paid") is
OFF until it is switched on by hand.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

_LOCK = threading.RLock()
_cache: dict[str, Any] = {"path": None, "mtime": None, "data": {}}
MODES = ("sfw", "nsfw")


def path() -> Path:
    env = os.environ.get("FORGE_BOX_STATE")
    return Path(env) if env else Path(__file__).resolve().parents[1] / "data" / "box_state.json"


def load() -> dict[str, dict[str, Any]]:
    with _LOCK:
        p = path()
        try:
            mtime = p.stat().st_mtime_ns
        except OSError:
            return {}
        if _cache["path"] != str(p) or _cache["mtime"] != mtime:
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                # Broken file: keep the last good answer, if there is one.
                return _cache["data"] if _cache["path"] == str(p) else {}
            _cache.update(path=str(p), mtime=mtime, data=data if isinstance(data, dict) else {})
        return _cache["data"]


def update(box_id: str, **values: Any) -> dict[str, Any]:
    with _LOCK:
        data = json.loads(json.dumps(load()))
        row = data.setdefault(str(box_id), {})
        row.update(values)
        p = path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
        _cache.update(path=None, mtime=None)
        return row


def base_id(lane: str | None) -> str:
    """ "civitai#3" (the third job at once of that box) -> "civitai". """
    return str(lane or "").split("#", 1)[0]


def is_on(inst: dict[str, Any] | None) -> bool:
    if not inst or not inst.get("enabled", True):
        return False
    row = load().get(str(inst.get("id"))) or {}
    return bool(row.get("on", not inst.get("paid")))


def why(box_id: str) -> str:
    return str((load().get(str(box_id)) or {}).get("why") or "")


def switch(box_id: str, on: bool, reason: str = "") -> dict[str, Any]:
    """reason: why the box switched ITSELF off. Empty when the owner did it."""
    return update(box_id, on=bool(on), why="" if on else str(reason or "")[:300], at=time.time())


def clean_mode(value: Any) -> str | None:
    """What an import file says -> "sfw" (blue and green Buzz), "nsfw" (yellow Buzz)
    or None: then the switch on the Queue page decides."""
    v = str(value or "").strip().lower()
    if v in ("nsfw", "yellow", "mature"):
        return "nsfw"
    return "sfw" if v in ("sfw", "blue", "green") else None


def mode(box_id: str) -> str:
    got = str((load().get(str(box_id)) or {}).get("mode") or "sfw").lower()
    return got if got in MODES else "sfw"


def slots(inst: dict[str, Any] | None) -> int:
    """How many pictures this box makes at the same time."""
    if not inst or not inst.get("paid"):
        return 1                    # a real graphics card makes one at a time
    row = load().get(str(inst.get("id"))) or {}
    try:
        return max(1, min(int(row.get("slots") or 4), 20))
    except (TypeError, ValueError):
        return 4
