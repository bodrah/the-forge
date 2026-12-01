"""Who is allowed to dial in - pairing codes, agent tokens, per-box settings.

Everything lives in data/agents.json. Three separate things share the file:

  codes    one-shot pairing codes the user makes in the Vault. A code is the
           ONLY thing a fresh agent is given, it expires, and it is consumed
           the moment it is redeemed - so a code leaking later is worthless.
  agents   the boxes that completed pairing: their token hash and the
           settings the user edits (name, VRAM, features, cooldown).
  secret   a random string that guards the loopback proxy path. The proxy has
           to be reachable WITHOUT a login cookie, because the Forge's own
           render code calls it, so the secret in the URL is what stops the
           outside world from reaching a box through it.

Tokens are stored hashed. A stolen agents.json therefore cannot be replayed
as an agent, the same way a stolen auth.json cannot be replayed as the user.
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

ROOT = Path(__file__).resolve().parents[2]
STORE_PATH = ROOT / "data" / "agents.json"

CODE_TTL_SECONDS = 24 * 3600      # a pairing code is good for a day
_LOCK = threading.RLock()

# Letters that cannot be misread on a phone screen: no O/0, no I/1.
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


# The render-box list is rebuilt on nearly every API call, and each rebuild
# asks this file who is paired. Caching on (mtime, size) turns that back into
# one read. Only this process writes the file, so the stamp cannot go stale.
_CACHE: dict[str, Any] = {}
_CACHE_STAMP: tuple[float, int] | None = None


def _load() -> dict[str, Any]:
    global _CACHE, _CACHE_STAMP
    try:
        st = STORE_PATH.stat()
    except OSError:
        _CACHE, _CACHE_STAMP = {}, None
        return _CACHE
    stamp = (st.st_mtime, st.st_size)
    if stamp == _CACHE_STAMP:
        return _CACHE
    try:
        _CACHE = json.loads(STORE_PATH.read_text(encoding="utf-8"))
    except Exception:
        # A corrupt file must not lock the user out of their own Forge; the
        # worst case is re-pairing the boxes.
        _CACHE = {}
    _CACHE_STAMP = stamp
    return _CACHE


def _save(data: dict[str, Any]) -> None:
    global _CACHE, _CACHE_STAMP
    STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp.replace(STORE_PATH)
    _CACHE = data
    try:
        st = STORE_PATH.stat()
        _CACHE_STAMP = (st.st_mtime, st.st_size)
    except OSError:
        _CACHE_STAMP = None


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(text or "").strip().lower()).strip("-")
    return s or "box"


# -- the loopback proxy secret ---------------------------------------
def proxy_secret() -> str:
    """Generated once, then stable - instance URLs embed it."""
    with _LOCK:
        d = _load()
        sec = d.get("proxy_secret")
        if not sec:
            sec = secrets.token_hex(24)
            d["proxy_secret"] = sec
            _save(d)
        return str(sec)


def check_proxy_secret(given: str) -> bool:
    return hmac.compare_digest(str(given or ""), proxy_secret())


# -- pairing codes ---------------------------------------------------
def _fresh_code() -> str:
    def grp() -> str:
        return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(4))

    return f"{grp()}-{grp()}-{grp()}"


def create_code(note: str = "", ttl: int = CODE_TTL_SECONDS) -> dict[str, Any]:
    """Mint a one-shot pairing code. `note` is just a reminder to the user."""
    with _LOCK:
        d = _load()
        codes = d.setdefault("codes", [])
        rec = {
            "code": _fresh_code(),
            "note": str(note or ""),
            "created": int(time.time()),
            "expires": int(time.time()) + int(ttl),
        }
        codes.append(rec)
        _prune_codes(codes)
        _save(d)
        return dict(rec)


def list_codes() -> list[dict[str, Any]]:
    with _LOCK:
        d = _load()
        codes = d.setdefault("codes", [])
        if _prune_codes(codes):
            _save(d)
        return [dict(c) for c in codes]


def revoke_code(code: str) -> bool:
    with _LOCK:
        d = _load()
        codes = d.get("codes") or []
        keep = [c for c in codes if c.get("code") != code]
        if len(keep) == len(codes):
            return False
        d["codes"] = keep
        _save(d)
        return True


def _prune_codes(codes: list[dict[str, Any]]) -> bool:
    now = time.time()
    alive = [c for c in codes if float(c.get("expires") or 0) > now]
    if len(alive) == len(codes):
        return False
    codes[:] = alive
    return True


def redeem_code(code: str) -> bool:
    """Consume a code. False when it is unknown, used or expired."""
    code = (code or "").strip().upper()
    if not code:
        return False
    with _LOCK:
        d = _load()
        codes = d.setdefault("codes", [])
        _prune_codes(codes)
        for i, c in enumerate(codes):
            if hmac.compare_digest(str(c.get("code") or ""), code):
                codes.pop(i)          # one shot, always
                _save(d)
                return True
        _save(d)
        return False


# -- paired agents ---------------------------------------------------
def register(name: str, *, os_name: str = "", note: str = "") -> tuple[str, str]:
    """Create an agent record and return (agent_id, token).

    The plaintext token is returned ONCE, here. Only its hash is stored.
    """
    with _LOCK:
        d = _load()
        agents = d.setdefault("agents", {})
        base = slug(name)
        aid, n = base, 2
        while aid in agents:
            aid = f"{base}-{n}"
            n += 1
        token = secrets.token_urlsafe(32)
        agents[aid] = {
            "id": aid,
            "name": str(name or aid),
            "token_hash": _hash(token),
            "os": str(os_name or ""),
            "note": str(note or ""),
            "paired": int(time.time()),
            "last_seen": 0,
            "enabled": True,
            # user-editable render settings, mirrored onto the live instance
            "vram_gb": 0.0,
            "features": [],           # empty = everything the box offers
            "cooldown_every": 0,
            "cooldown_secs": 0,
        }
        _save(d)
        return aid, token


def verify(agent_id: str, token: str) -> dict[str, Any] | None:
    """The agent record when the token matches and the box is not disabled."""
    with _LOCK:
        rec = (_load().get("agents") or {}).get(str(agent_id or ""))
    if not rec or not rec.get("enabled", True):
        return None
    if not hmac.compare_digest(_hash(token or ""), str(rec.get("token_hash") or "")):
        return None
    return dict(rec)


def get(agent_id: str) -> dict[str, Any] | None:
    rec = (_load().get("agents") or {}).get(str(agent_id or ""))
    return dict(rec) if rec else None


def list_agents() -> list[dict[str, Any]]:
    agents = (_load().get("agents") or {}).values()
    out = []
    for a in agents:
        a = dict(a)
        a.pop("token_hash", None)     # never leaves the server
        out.append(a)
    return sorted(out, key=lambda a: a.get("name", ""))


def update(agent_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
    """Edit the user-settable half of an agent record."""
    allowed = {"name", "note", "enabled", "vram_gb", "features",
               "cooldown_every", "cooldown_secs"}
    with _LOCK:
        d = _load()
        rec = (d.get("agents") or {}).get(str(agent_id or ""))
        if not rec:
            return None
        for k, v in (fields or {}).items():
            if k in allowed:
                rec[k] = v
        _save(d)
        out = dict(rec)
        out.pop("token_hash", None)
        return out


def touch(agent_id: str) -> None:
    """Record that the box was here. Cheap, called on connect/disconnect."""
    with _LOCK:
        d = _load()
        rec = (d.get("agents") or {}).get(str(agent_id or ""))
        if rec:
            rec["last_seen"] = int(time.time())
            _save(d)


def forget(agent_id: str) -> bool:
    """Un-pair a box. Its token stops working immediately."""
    with _LOCK:
        d = _load()
        agents = d.get("agents") or {}
        if str(agent_id) not in agents:
            return False
        agents.pop(str(agent_id))
        _save(d)
        return True
