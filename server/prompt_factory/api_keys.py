"""Secret API keys for sending work to the Forge from a program.

A key is made in the Vault (The Keyring > Forge API keys). The full key is
shown ONCE; only its SHA-256 hash is stored, in data/api_keys.json, so a
copy of that file does not give anyone a working key.

A program sends the key in a header:
    Authorization: Bearer fk_...        (or)    X-Forge-Key: fk_...

A key acts as the account that made it, and only on the routes in
KEY_ROUTES (sending and checking Quick Conjure work). It can never manage
keys, accounts or settings.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parent.parent
_FILE = _ROOT / "data" / "api_keys.json"
_LOCK = threading.Lock()
PREFIX = "fk_"

# (method, path regex) a key may call. Everything else needs a signed-in browser.
KEY_ROUTES: list[tuple[str, re.Pattern]] = [
    ("POST", re.compile(r"^/api/quickgen$")),
    ("POST", re.compile(r"^/api/quickgen/import$")),
    ("GET", re.compile(r"^/api/quickgen/batch/[^/]+$")),
    ("GET", re.compile(r"^/api/video/queue$")),
    ("POST", re.compile(r"^/api/video/queue/[^/]+/remove$")),
]

_last_used_dirty: dict[str, float] = {}
_last_flush = 0.0


def _load() -> dict[str, Any]:
    try:
        d = json.loads(_FILE.read_text(encoding="utf-8"))
        if isinstance(d, dict) and isinstance(d.get("keys"), list):
            return d
    except Exception:
        pass
    return {"keys": []}


def _save(d: dict[str, Any]) -> None:
    _FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = _FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=2), encoding="utf-8")
    tmp.replace(_FILE)


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _public(k: dict[str, Any]) -> dict[str, Any]:
    return {x: k.get(x) for x in ("id", "name", "hint", "uid", "created", "last_used", "revoked")}


def create(name: str, uid: str) -> dict[str, Any]:
    """Make a new key. The returned 'key' is the only time it is ever shown."""
    name = (name or "").strip()[:60] or "API key"
    key = PREFIX + secrets.token_urlsafe(32)
    rec = {
        "id": secrets.token_hex(6),
        "name": name,
        "hint": key[:7] + "…" + key[-4:],
        "hash": _hash(key),
        "uid": uid,
        "created": time.time(),
        "last_used": None,
        "revoked": None,
    }
    with _LOCK:
        d = _load()
        d["keys"].append(rec)
        _save(d)
    out = _public(rec)
    out["key"] = key
    return out


def list_for(uid: str) -> list[dict[str, Any]]:
    with _LOCK:
        keys = _load()["keys"]
    for k in keys:
        if k["id"] in _last_used_dirty:
            k["last_used"] = _last_used_dirty[k["id"]]
    return [_public(k) for k in keys if k.get("uid") == uid]


def revoke(key_id: str, uid: str) -> bool:
    with _LOCK:
        d = _load()
        for k in d["keys"]:
            if k["id"] == key_id and k.get("uid") == uid and not k.get("revoked"):
                k["revoked"] = time.time()
                _save(d)
                return True
    return False


def _flush_last_used() -> None:
    global _last_flush
    if not _last_used_dirty or time.time() - _last_flush < 60:
        return
    with _LOCK:
        d = _load()
        for k in d["keys"]:
            if k["id"] in _last_used_dirty:
                k["last_used"] = _last_used_dirty[k["id"]]
        _save(d)
        _last_used_dirty.clear()
        _last_flush = time.time()


def from_headers(headers: Any) -> str | None:
    """The key a request carries, or None."""
    auth = str(headers.get("authorization") or "")
    if auth.lower().startswith("bearer "):
        k = auth[7:].strip()
        if k.startswith(PREFIX):
            return k
    k = str(headers.get("x-forge-key") or "").strip()
    return k if k.startswith(PREFIX) else None


def verify(key: str | None) -> dict[str, Any] | None:
    """The live key record behind a key, or None (unknown or revoked)."""
    if not key or not key.startswith(PREFIX):
        return None
    h = _hash(key)
    with _LOCK:
        keys = _load()["keys"]
    hit = None
    for k in keys:
        if hmac.compare_digest(str(k.get("hash") or ""), h):
            hit = k
    if not hit or hit.get("revoked"):
        return None
    _last_used_dirty[hit["id"]] = time.time()
    try:
        _flush_last_used()
    except Exception:
        pass
    return hit


def route_allowed(method: str, path: str) -> bool:
    m = method.upper()
    return any(m == rm and rx.match(path) for rm, rx in KEY_ROUTES)
