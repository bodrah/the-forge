"""Routes for moving Forge's storage (pictures, models, ...).

Default-deny already makes /api/storage/* owner-only; the one exception is
GET /api/storage/status (see access.COMMON), because every page, for every
signed-in person, must be able to show the "moving files" window. The handlers
re-check the owner role anyway.
"""
from __future__ import annotations

from typing import Any, Callable

from fastapi import HTTPException

from prompt_factory import scope, storage


def _owner_only() -> None:
    if not scope.is_owner():
        raise HTTPException(403, "only the owner can do that")


def register(app, *, base_cfg: Callable[[], dict], mover: "storage.Mover") -> None:
    """`base_cfg()` is the UNSCOPED config (the owner's view)."""

    @app.get("/api/storage/status")
    def storage_status():
        # tiny on purpose: every page asks for this
        return mover.status(owner=scope.is_owner())

    @app.get("/api/storage/targets")
    def storage_targets():
        _owner_only()
        c = base_cfg()
        rows = []
        for key, t in storage.TARGETS.items():
            p = storage.current_path(c, key)
            m = storage.measure_async(key, p)
            info = storage.drive_info(p)
            rows.append({
                "key": key, "label": t.label, "blurb": t.blurb, "path": str(p),
                "exists": p.exists(), "is_link": storage._is_link(p),
                "bytes": (m or {}).get("bytes"), "files": (m or {}).get("files"),
                "measuring": m is None, "free": info["free"], "total": info["total"],
                "drive": info["drive"], "kind": info["kind"],
                "needs_engine": t.needs_engine, "default_link": t.default_link,
            })
        return {"targets": rows, "state": mover.status(True)}

    @app.post("/api/storage/preflight")
    def storage_preflight(body: dict):
        _owner_only()
        try:
            return storage.preflight(base_cfg(), str(body.get("target") or ""),
                                     str(body.get("dest") or ""), hooks=mover.hooks)
        except storage.MoveError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/storage/start")
    def storage_start(body: dict):
        _owner_only()
        try:
            return mover.start(base_cfg(), str(body.get("target") or ""), str(body.get("dest") or ""),
                               delete_old=bool(body.get("delete_old")),
                               leave_link=bool(body.get("leave_link")))
        except storage.MoveError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/storage/cancel")
    def storage_cancel():
        _owner_only()
        return {"ok": mover.cancel()}

    @app.post("/api/storage/dismiss")
    def storage_dismiss():
        _owner_only()
        mover.dismiss()
        return {"ok": True}

    @app.get("/api/storage/browse")
    def storage_browse(path: str = ""):
        _owner_only()
        try:
            return storage.browse(path)
        except storage.MoveError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/storage/mkdir")
    def storage_mkdir(body: dict) -> dict[str, Any]:
        _owner_only()
        try:
            return {"ok": True, "path": storage.make_folder(str(body.get("parent") or ""),
                                                            str(body.get("name") or ""))}
        except storage.MoveError as e:
            raise HTTPException(400, str(e)) from e
