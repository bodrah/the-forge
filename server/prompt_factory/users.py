"""People who can sign in to the Forge: owner and users.

Builds on auth.py (same PBKDF2 hashing, same signing secret, same cookie name).
Accounts live in data/users.json. The first time this module loads, the single
login in data/auth.json becomes the OWNER account, with the same password, so
nothing changes for you. auth.json is left in place.

Roles
  owner  everything, including making accounts and looking at anyone's gallery
  user   own gallery / own queue rows / sharing, plus any extra services the
         owner ticked for them (see OPTIONAL_FEATURES)

Everyone signs in with a username and password. There is no way in without one.

Session cookie: base64("uid|expiry|token_version").hmac. The server reads the
account on EVERY request, so a disabled account or a changed role takes effect
at once. Old single-user cookies ("username|expiry") are still accepted for the
owner, so an open session survives the upgrade.
"""
from __future__ import annotations

import base64
import hmac
import hashlib
import json
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any

from prompt_factory import auth as _auth

ROOT = Path(__file__).resolve().parents[1]
USERS_PATH = ROOT / "data" / "users.json"

ROLES = ("owner", "user")
OWNER_ID = "owner"

# Services the owner can tick per user. Quick Conjure, Gallery, Shared and the
# user's own Queue rows are always on. key -> (label, warning shown next to it)
OPTIONAL_FEATURES: dict[str, tuple[str, str]] = {
    "snake": ("The Mountain (prompt cards, batches)",
              "Shares the owner's cards and character. Two people will overwrite each other."),
    "character": ("Character", "One shared character file."),
    "storyboard": ("Storyboard", "Videos land in the owner's folders."),
    "ltx": ("LTX Anim + Text to Video", "Videos land in the owner's folders."),
    "vision": ("Vision (image to prompt)", ""),
    "detail": ("Repair Bay (face repair, upscale)", "Works on the owner's folders."),
    "grow": ("Monster Lab (video upscale)", "Works on the owner's folders."),
    "edit": ("Edit / Merge", "Works on the owner's folders."),
}

# The username is also the person's folder name under galleries/, so it must be
# safe as one: starts with a letter or digit (no "..", no hidden dot-folders),
# no trailing dot (Windows drops it), and not a Windows device name.
_USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{1,31}$")
_RESERVED = {"guest", "owner", "admin", "users", "shared", "galleries", "outputs",
             "con", "prn", "aux", "nul", *{"com%d" % i for i in range(1, 10)},
             *{"lpt%d" % i for i in range(1, 10)}}
MIN_PASSWORD = 8
_lock = threading.RLock()

# ── login rate limit (in memory) ───────────────────────────────────────
_FAILS: dict[str, list[float]] = {}
_FAIL_WINDOW = 60.0
_FAIL_MAX = 5


def rate_limited(key: str) -> bool:
    now = time.time()
    hits = [t for t in _FAILS.get(key, []) if now - t < _FAIL_WINDOW]
    _FAILS[key] = hits
    return len(hits) >= _FAIL_MAX


def note_failure(key: str) -> None:
    _FAILS.setdefault(key, []).append(time.time())


def clear_failures(key: str) -> None:
    _FAILS.pop(key, None)


# ── storage ────────────────────────────────────────────────────────────
def _blank() -> dict[str, Any]:
    return {"version": 1, "users": [],
            "settings": {"max_queued_per_user": 20}}


def _read() -> dict[str, Any]:
    if USERS_PATH.is_file():
        try:
            d = json.loads(USERS_PATH.read_text(encoding="utf-8"))
            if isinstance(d, dict) and isinstance(d.get("users"), list):
                d.setdefault("settings", {})
                for k, v in _blank()["settings"].items():
                    d["settings"].setdefault(k, v)
                return d
        except Exception:
            pass
    return _blank()


def _write(d: dict[str, Any]) -> None:
    USERS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = USERS_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8")
    tmp.replace(USERS_PATH)


def _folder_safe(name: str) -> str:
    """The owner's old username, made safe to use as a folder name."""
    n = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", str(name or "")).strip(" .")
    if not n or n.split(".")[0].lower() in _RESERVED - {"owner"}:
        n = "owner"
    return n


def _load() -> dict[str, Any]:
    """Read users.json, creating the owner from auth.json the first time."""
    with _lock:
        d = _read()
        if not any(u.get("role") == "owner" for u in d["users"]):
            legacy = _auth._load()
            if legacy.get("username") and legacy.get("pw_hash"):
                d["users"].insert(0, {
                    "id": OWNER_ID, "username": legacy["username"], "role": "owner",
                    "pw_hash": legacy["pw_hash"], "salt": legacy.get("salt", ""),
                    "disabled": False, "features": [], "created": time.time(),
                    "token_version": 1, "folder": _folder_safe(legacy["username"]),
                })
                _write(d)
        return d


def _save(d: dict[str, Any]) -> None:
    with _lock:
        _write(d)


def _public(u: dict[str, Any]) -> dict[str, Any]:
    """The account without any password material."""
    return {k: v for k, v in u.items() if k not in ("pw_hash", "salt")}


# ── queries ────────────────────────────────────────────────────────────
def has_owner() -> bool:
    return any(u.get("role") == "owner" and u.get("pw_hash") for u in _load()["users"])


def get_settings() -> dict[str, Any]:
    return dict(_load()["settings"])


def update_settings(patch: dict[str, Any]) -> dict[str, Any]:
    with _lock:
        d = _load()
        s = d["settings"]
        if "max_queued_per_user" in patch:
            s["max_queued_per_user"] = max(1, min(500, int(patch["max_queued_per_user"])))
        _save(d)
        return dict(s)


def get_by_id(uid: str | None) -> dict[str, Any] | None:
    for u in _load()["users"]:
        if u["id"] == uid:
            return u
    return None


def get_by_name(name: str | None) -> dict[str, Any] | None:
    n = (name or "").strip().lower()
    for u in _load()["users"]:
        if u["username"].lower() == n:
            return u
    return None


def list_users() -> list[dict[str, Any]]:
    return [_public(u) for u in _load()["users"]]


# ── account management (owner only; the web layer enforces that) ───────
def _check_name(name: str) -> str:
    name = (name or "").strip()
    if not _USERNAME_RE.match(name):
        raise ValueError("username: 2-32 letters, numbers, dot, dash or underscore; "
                         "it must start with a letter or number")
    if name.endswith(".") or name.split(".")[0].lower() in _RESERVED:
        raise ValueError("that username is reserved")
    return name


def _check_pw(pw: str) -> None:
    if len(pw or "") < MIN_PASSWORD:
        raise ValueError("password needs at least %d characters" % MIN_PASSWORD)


def _clean_features(features: Any) -> list[str]:
    return sorted({f for f in (features or []) if f in OPTIONAL_FEATURES})


def create_user(username: str, password: str, role: str = "user",
                features: Any = None) -> dict[str, Any]:
    if role not in ("user",):
        raise ValueError("only the 'user' role can be created here")
    name = _check_name(username)
    _check_pw(password)
    with _lock:
        d = _load()
        if any(u["username"].lower() == name.lower() for u in d["users"]):
            raise ValueError("that username is taken")
        pw_hash, salt = _auth.hash_password(password)
        u = {"id": "u" + secrets.token_hex(4), "username": name, "role": role,
             "pw_hash": pw_hash, "salt": salt, "disabled": False,
             "features": _clean_features(features), "created": time.time(),
             "token_version": 1, "folder": name}
        d["users"].append(u)
        _save(d)
        return _public(u)


def update_user(uid: str, patch: dict[str, Any]) -> dict[str, Any]:
    with _lock:
        d = _load()
        u = next((x for x in d["users"] if x["id"] == uid), None)
        if not u:
            raise KeyError("no such user")
        if "features" in patch:
            u["features"] = _clean_features(patch["features"])
        if "disabled" in patch:
            if u["role"] == "owner":
                raise ValueError("the owner cannot be disabled")
            u["disabled"] = bool(patch["disabled"])
            u["token_version"] = int(u.get("token_version", 1)) + 1
        if patch.get("password"):
            _check_pw(patch["password"])
            u["pw_hash"], u["salt"] = _auth.hash_password(patch["password"])
            u["token_version"] = int(u.get("token_version", 1)) + 1
        _save(d)
        return _public(u)


def delete_user(uid: str) -> None:
    with _lock:
        d = _load()
        u = next((x for x in d["users"] if x["id"] == uid), None)
        if not u:
            raise KeyError("no such user")
        if u["role"] == "owner":
            raise ValueError("the owner cannot be deleted")
        d["users"] = [x for x in d["users"] if x["id"] != uid]
        _save(d)


def set_owner_credentials(username: str, password: str) -> dict[str, Any]:
    """First-run setup: make the owner (also keeps auth.json in step)."""
    name = (username or "").strip()
    if not name:
        raise ValueError("username and password required")
    _check_pw(password)
    with _lock:
        if has_owner():
            raise ValueError("an owner already exists")
        _auth.set_credentials(name, password)
        return _public(next(u for u in _load()["users"] if u["role"] == "owner"))


def change_own_password(uid: str, old: str, new: str) -> None:
    with _lock:
        u = get_by_id(uid)
        if not u:
            raise ValueError("no such account")
        calc, _ = _auth.hash_password(old or "", u.get("salt"))
        if not hmac.compare_digest(calc, u["pw_hash"]):
            raise ValueError("current password is wrong")
        update_user(uid, {"password": new})
        if u["role"] == "owner":   # keep the legacy file usable as a fallback
            _auth.set_credentials(u["username"], new)


# ── sign-in ────────────────────────────────────────────────────────────
def verify_login(username: str, password: str) -> dict[str, Any] | None:
    u = get_by_name(username)
    # Always hash, so a wrong name costs the same time as a wrong password.
    calc, _ = _auth.hash_password(password or "", (u or {}).get("salt") or "00" * 16)
    if not u or u.get("disabled") or not u.get("pw_hash"):
        return None
    return u if hmac.compare_digest(calc, u["pw_hash"]) else None


def _sign(b: str) -> str:
    return hmac.new(_auth._secret(), b.encode(), hashlib.sha256).hexdigest()[:32]


def make_token(u: dict[str, Any], remember: bool) -> tuple[str, int]:
    exp = int(time.time()) + (_auth.REMEMBER_SECONDS if remember else _auth.SESSION_SECONDS)
    payload = "%s|%d|%d" % (u["id"], exp, int(u.get("token_version", 1)))
    b = base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")
    return f"{b}.{_sign(b)}", exp


def user_from_token(token: str | None) -> dict[str, Any] | None:
    """The live account behind a cookie, or None. Never trusts the cookie's role."""
    if not token or "." not in token:
        return None
    b, sig = token.rsplit(".", 1)
    if not hmac.compare_digest(sig, _sign(b)):
        return None
    try:
        raw = base64.urlsafe_b64decode(b + "=" * (-len(b) % 4)).decode()
    except Exception:
        return None
    parts = raw.split("|")
    try:
        if len(parts) == 3:
            uid, exp, tv = parts[0], int(parts[1]), int(parts[2])
        elif len(parts) == 2:        # old single-user cookie → owner only
            name, exp = parts[0], int(parts[1])
            o = next((x for x in _load()["users"] if x["role"] == "owner"), None)
            if not o or o["username"] != name:
                return None
            uid, tv = o["id"], int(o.get("token_version", 1))
        else:
            return None
    except ValueError:
        return None
    if exp < time.time():
        return None
    u = get_by_id(uid)
    if not u or u.get("disabled"):
        return None
    if int(u.get("token_version", 1)) != tv:
        return None
    return u
