"""Sharing pictures between people (the Shared tab).

A share is a permission slip, not a copy. The picture stays in its owner's
folder; the slip says who may look at it. Delete the slip and the picture is
gone for them at once. Stored in data/shares.json.

  to = "everyone"   every signed-in account
  to = "users"      every user and the owner (same people; kept for older shares)
  to = [uid, ...]   just those people
"""
from __future__ import annotations

import json
import secrets
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SHARES_PATH = ROOT / "data" / "shares.json"
_lock = threading.RLock()
MEDIA_SUFFIXES = {".webp", ".png", ".jpg", ".jpeg", ".gif", ".mp4"}


def _read() -> list[dict[str, Any]]:
    try:
        d = json.loads(SHARES_PATH.read_text(encoding="utf-8"))
        return d if isinstance(d, list) else []
    except Exception:
        return []


def _write(rows: list[dict[str, Any]]) -> None:
    SHARES_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = SHARES_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(rows, indent=1) + "\n", encoding="utf-8")
    tmp.replace(SHARES_PATH)


def _clean_to(to: Any) -> str | list[str]:
    if to in ("everyone", "users"):
        return to
    if isinstance(to, list):
        ids = sorted({str(x) for x in to if x})
        if ids:
            return ids
    raise ValueError("choose who to share with")


def create(owner_uid: str, rels: list[str], to: Any, note: str = "",
           show_prompt: bool = True, can_copy: bool = True) -> list[dict[str, Any]]:
    to = _clean_to(to)
    out = []
    with _lock:
        rows = _read()
        for rel in rels:
            rel = str(rel).replace("\\", "/").lstrip("/")
            if not rel or ".." in rel.split("/"):
                continue
            if Path(rel).suffix.lower() not in MEDIA_SUFFIXES:
                continue
            # Same picture, same audience → update the slip instead of piling up.
            dup = next((r for r in rows if r["owner"] == owner_uid and r["rel"] == rel
                        and r["to"] == to), None)
            if dup:
                dup.update(note=note[:300], show_prompt=bool(show_prompt),
                           can_copy=bool(can_copy))
                out.append(dup)
                continue
            row = {"id": "s" + secrets.token_hex(6), "owner": owner_uid, "rel": rel,
                   "to": to, "note": note[:300], "show_prompt": bool(show_prompt),
                   "can_copy": bool(can_copy), "created": time.time()}
            rows.append(row)
            out.append(row)
        _write(rows)
    return out


def get(share_id: str) -> dict[str, Any] | None:
    return next((r for r in _read() if r["id"] == share_id), None)


def can_view(row: dict[str, Any], user: dict[str, Any]) -> bool:
    uid, role = user.get("id"), user.get("role")
    if row["owner"] == uid:
        return True
    to = row["to"]
    if to == "everyone":
        return True
    if to == "users":
        return role in ("user", "owner")
    return isinstance(to, list) and uid in to


def inbox(user: dict[str, Any]) -> list[dict[str, Any]]:
    """Slips addressed to this person, newest first (not their own)."""
    rows = [r for r in _read() if r["owner"] != user.get("id") and can_view(r, user)]
    return sorted(rows, key=lambda r: -r["created"])


def sent(owner_uid: str) -> list[dict[str, Any]]:
    return sorted((r for r in _read() if r["owner"] == owner_uid), key=lambda r: -r["created"])


def revoke(share_id: str, uid: str, is_owner: bool) -> bool:
    with _lock:
        rows = _read()
        keep = [r for r in rows if not (r["id"] == share_id and (is_owner or r["owner"] == uid))]
        if len(keep) == len(rows):
            return False
        _write(keep)
        return True


def drop_for_user(uid: str) -> int:
    """Account deleted: remove its slips and take it off other people's lists."""
    with _lock:
        rows = _read()
        out = []
        for r in rows:
            if r["owner"] == uid:
                continue
            if isinstance(r["to"], list):
                r["to"] = [x for x in r["to"] if x != uid]
                if not r["to"]:
                    continue
            out.append(r)
        _write(out)
        return len(rows) - len(out)
