"""Per-request "who is asking" and "whose folder is this".

Two context variables, set by the login gate for each request and by the queue
worker for each job:

  CURRENT_USER  the account making the call (None = login switched off)
  SCOPE_UID     whose folder the call works in; None = the normal outputs/ folder

Folders
  outputs/                the owner's original pictures. NOT moved, ever.
  galleries/              one folder per person:
    <owner name>/         a LINK (symlink, or junction) to outputs/
    <user name>/          a real folder with that person's pictures

`app.cfg()` reads SCOPE_UID and hands back a config whose paths.outputs (and
paths.recycle) point at that person's folder. Every gallery, recycle and file
route already builds its paths from cfg(), so they all stay inside that folder
without each one being edited. A path outside it simply does not resolve (404).
"""
from __future__ import annotations

import contextvars
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any

CURRENT_USER: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "forge_current_user", default=None)
SCOPE_UID: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "forge_scope_uid", default=None)
# True while the owner is looking at somebody else's gallery read-only.
VIEW_ONLY: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "forge_view_only", default=False)

OWNER_ID = "owner"


def current_uid() -> str:
    u = CURRENT_USER.get()
    return (u or {}).get("id") or OWNER_ID


def is_owner() -> bool:
    u = CURRENT_USER.get()
    return u is None or u.get("role") == "owner"


# ── where the folders are ──────────────────────────────────────────────
def _project_root(cfg: dict[str, Any]) -> Path:
    return Path(cfg.get("_root") or Path(__file__).resolve().parents[1])


def galleries_root(cfg: dict[str, Any]) -> Path:
    """The folder that lists one folder per person."""
    p = (cfg.get("paths") or {}).get("galleries")
    root = _project_root(cfg)
    out = Path(p) if p else root / "galleries"
    if not out.is_absolute():
        out = root / out
    return out


def user_dir(cfg: dict[str, Any], uid: str) -> Path:
    """Where this person's pictures live. The owner's is the real outputs/."""
    from prompt_factory import users as _users
    from prompt_factory.gallery import service as _gal

    if not uid or uid == OWNER_ID:
        return _gal.outputs_root(cfg)
    u = _users.get_by_id(uid)
    folder = (u or {}).get("folder") or (u or {}).get("username")
    if not folder:                      # account gone: park jobs somewhere harmless
        folder = "_orphan-" + str(uid)
    return galleries_root(cfg) / folder


def scoped_config(cfg: dict[str, Any], uid: str | None) -> dict[str, Any]:
    """`cfg` pointed at one person's folder. Owner / None = unchanged."""
    if not uid or uid == OWNER_ID:
        return cfg
    from prompt_factory import recycle as _rec

    out = user_dir(cfg, uid)
    out.mkdir(parents=True, exist_ok=True)
    c = dict(cfg)
    paths = dict(c.get("paths") or {})
    paths["outputs"] = str(out)
    paths["recycle"] = str(_rec.recycle_root(cfg) / "users" / uid)
    c["paths"] = paths
    c["_scoped"] = uid
    return c


# ── the owner's link into galleries/ ───────────────────────────────────
def _is_link(p: Path) -> bool:
    try:
        if p.is_symlink():
            return True
        # Windows junctions are not "symlinks" to older Pythons
        return bool(getattr(p, "is_junction", lambda: False)())
    except OSError:
        return False


def _temp_root() -> Path:
    return Path(tempfile.gettempdir()).resolve()


def ensure_owner_link(cfg: dict[str, Any]) -> str:
    """Make galleries/<owner name> point at the real outputs/ folder.

    Returns "exists", "fixed", "symlink", "junction", "no-owner",
    "outside-project" or "failed". Never moves, copies or deletes pictures: the
    link is only a second way in. A link that points somewhere else is replaced
    (the LINK only; a real folder with that name is never touched).

    Without an explicit paths.galleries, a target inside the system temp folder is
    refused: that is what a throwaway test config looks like, and it must never
    leave a link on the real disk. A real folder anywhere else (for example
    pictures moved to another drive from the Storage pane) is fine.
    """
    from prompt_factory import users as _users
    from prompt_factory.gallery import service as _gal

    owner = next((u for u in _users._load()["users"] if u.get("role") == "owner"), None)
    if not owner:
        return "no-owner"
    target = _gal.outputs_root(cfg)
    explicit = bool((cfg.get("paths") or {}).get("galleries"))
    try:
        if not explicit and _temp_root() in (target.resolve(), *target.resolve().parents):
            return "outside-project"
    except OSError:
        return "failed"
    gal = galleries_root(cfg)
    gal.mkdir(parents=True, exist_ok=True)
    link = gal / (owner.get("folder") or owner["username"])
    fixed = False
    if _is_link(link):
        try:
            if link.resolve() == target.resolve():
                return "exists"
        except OSError:
            pass
        try:
            os.rmdir(link)            # removes the link itself, never its contents
            fixed = True
        except OSError:
            return "failed"
    elif link.exists():
        return "exists"               # a real folder: leave it alone
    try:
        os.symlink(target, link, target_is_directory=True)
        return "fixed" if fixed else "symlink"
    except (OSError, NotImplementedError):
        pass
    if os.name == "nt":      # a junction needs no special rights
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                           capture_output=True, text=True)
        if r.returncode == 0:
            return "fixed" if fixed else "junction"
    return "failed"
