"""Login/session auth for The Forge.

Single-user (or a couple), local app — stdlib only (PBKDF2 hashing + HMAC
signed session tokens). Credentials + the signing secret live in
data/auth.json (gitignored, chmod-nothing since it's a personal box).

Flow:
  - No creds yet        → /login shows a "forge your login" setup form.
  - Creds set           → /login shows sign-in.
  - Valid session cookie → the whole app is reachable.
  - "Remember me"       → 30-day token; else a session-length token (~12h).

Kill switch: set `auth.enabled: false` in config.yaml + restart to disable the
gate entirely (escape hatch if you ever lock yourself out).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
AUTH_PATH = ROOT / "data" / "auth.json"
COOKIE_NAME = "forge_session"
_PBKDF2_ROUNDS = 200_000
REMEMBER_SECONDS = 30 * 24 * 3600   # 30 days
SESSION_SECONDS = 12 * 3600         # ~a working day


def _load() -> dict[str, Any]:
    if not AUTH_PATH.is_file():
        return {}
    try:
        return json.loads(AUTH_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save(data: dict[str, Any]) -> None:
    AUTH_PATH.parent.mkdir(parents=True, exist_ok=True)
    AUTH_PATH.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _secret() -> bytes:
    """HMAC signing secret — generated once, persisted in auth.json."""
    data = _load()
    sec = data.get("secret")
    if not sec:
        sec = secrets.token_hex(32)
        data["secret"] = sec
        _save(data)
    return sec.encode()


def has_credentials() -> bool:
    d = _load()
    return bool(d.get("username") and d.get("pw_hash"))


def get_username() -> str | None:
    return _load().get("username")


def hash_password(pw: str, salt: str | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), _PBKDF2_ROUNDS)
    return dk.hex(), salt


def set_credentials(username: str, pw: str) -> None:
    username = (username or "").strip()
    if not username or not pw:
        raise ValueError("username and password required")
    pw_hash, salt = hash_password(pw)
    data = _load()
    data.update(username=username, pw_hash=pw_hash, salt=salt)
    if "secret" not in data:
        data["secret"] = secrets.token_hex(32)
    _save(data)


def verify_password(username: str, pw: str) -> bool:
    d = _load()
    if not d.get("pw_hash") or (d.get("username") or "").lower() != (username or "").strip().lower():
        return False
    calc, _ = hash_password(pw, d.get("salt"))
    return hmac.compare_digest(calc, d["pw_hash"])


# ── signed session tokens: base64(username|expiry).hmac ──────────────
def make_token(username: str, remember: bool) -> tuple[str, int]:
    exp = int(time.time()) + (REMEMBER_SECONDS if remember else SESSION_SECONDS)
    payload = f"{username}|{exp}".encode()
    b = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    sig = hmac.new(_secret(), b.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{b}.{sig}", exp


def verify_token(token: str | None) -> str | None:
    if not token or "." not in token:
        return None
    b, sig = token.rsplit(".", 1)
    expect = hmac.new(_secret(), b.encode(), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(sig, expect):
        return None
    try:
        pad = "=" * (-len(b) % 4)
        username, exp = base64.urlsafe_b64decode(b + pad).decode().rsplit("|", 1)
    except Exception:
        return None
    if int(exp) < time.time():
        return None
    cur = get_username()
    if cur and cur != username:
        return None  # creds changed under the token → invalidate
    return username
