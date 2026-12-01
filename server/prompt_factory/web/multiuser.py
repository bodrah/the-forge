"""Routes for people, sign-in extras, and the Shared tab.

Registered from web/app.py. Access to these routes is decided by the login
gate (prompt_factory.access): /api/people* and /api/auth/view-as are owner-only,
/api/shared/* is open to every signed-in account and each handler re-checks
the grant itself.
"""
from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Any, Callable

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from prompt_factory import access, scope, shares, users
from prompt_factory import layout as _layout

VIEWAS_COOKIE = "forge_viewas"
VIEWAS_EDIT_COOKIE = "forge_viewas_edit"

_MEDIA = {".webp": "image/webp", ".png": "image/png", ".jpg": "image/jpeg",
          ".jpeg": "image/jpeg", ".gif": "image/gif", ".mp4": "video/mp4"}


def _me() -> dict[str, Any]:
    u = scope.CURRENT_USER.get()
    if u is None:       # login switched off → everyone is the owner
        return {"id": users.OWNER_ID, "username": "owner", "role": "owner", "features": []}
    return u


def register(app, *, base_cfg: Callable[[], dict], cookie_name: str,
             set_cookie: Callable[..., None]) -> None:
    """`base_cfg()` returns the UNSCOPED config (owner view)."""

    def _root_of(uid: str) -> Path:
        """Where this person's pictures are (the owner's is the real outputs/)."""
        return scope.user_dir(base_cfg(), uid)

    def _file_for(row: dict[str, Any]) -> Path:
        root = _root_of(row["owner"]).resolve()
        p = (root / row["rel"]).resolve()
        try:
            p.relative_to(root)
        except ValueError:
            raise HTTPException(404, "not found")
        if not p.is_file():
            raise HTTPException(404, "no longer available")
        return p

    def _visible(share_id: str) -> dict[str, Any]:
        row = shares.get(share_id)
        if not row or not shares.can_view(row, _me()):
            raise HTTPException(404, "not found")     # 404, never "forbidden": don't confirm it exists
        return row

    def _name(uid: str) -> str:
        u = users.get_by_id(uid)
        return (u or {}).get("username") or "someone"

    def _card(row: dict[str, Any], *, mine: bool) -> dict[str, Any]:
        try:
            exists = _file_for(row).is_file()
        except HTTPException:
            exists = False
        to = row["to"]
        if isinstance(to, list):
            to_names = [_name(x) for x in to]
        else:
            to_names = ["everyone" if to == "everyone" else "all users"]
        return {"id": row["id"], "from": _name(row["owner"]), "to": to, "to_names": to_names,
                "rel": row["rel"], "name": Path(row["rel"]).name, "note": row["note"],
                "show_prompt": row["show_prompt"], "can_copy": row["can_copy"],
                "created": row["created"], "exists": exists,
                "url": "/api/shared/file/" + row["id"], "mine": mine}

    # ── who am I ──────────────────────────────────────────────────────
    @app.get("/api/auth/me")
    def auth_me(request: Request):
        u = _me()
        out = {"id": u["id"], "username": u["username"], "role": u["role"],
               "features": u.get("features") or [], "tabs": access.tabs_for(scope.CURRENT_USER.get()),
               "view_as": None, "view_as_edit": False}
        if u["role"] == "owner":
            va = request.cookies.get(VIEWAS_COOKIE)
            tgt = users.get_by_id(va) if va else None
            if tgt and tgt["role"] == "user":
                out["view_as"] = {"id": tgt["id"], "username": tgt["username"]}
                out["view_as_edit"] = request.cookies.get(VIEWAS_EDIT_COOKIE) == "1"
            out["people"] = [{"id": x["id"], "username": x["username"]}
                             for x in users.list_users() if x["role"] == "user" and not x.get("disabled")]
        return out

    @app.post("/api/auth/password")
    def auth_password(body: dict):
        u = _me()
        try:
            users.change_own_password(u["id"], str(body.get("old") or ""), str(body.get("new") or ""))
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        resp = JSONResponse({"ok": True})
        # the password change bumped the token version → sign this browser in again
        fresh = users.get_by_id(u["id"])
        token, exp = users.make_token(fresh, True)
        set_cookie(resp, token, exp, True)
        return resp

    @app.post("/api/auth/view-as")
    def auth_view_as(body: dict):
        """Owner only (default-deny). uid=null goes back to your own gallery."""
        uid = body.get("uid")
        resp = JSONResponse({"ok": True, "view_as": uid or None})
        if not uid:
            resp.delete_cookie(VIEWAS_COOKIE)
            resp.delete_cookie(VIEWAS_EDIT_COOKIE)
            return resp
        tgt = users.get_by_id(str(uid))
        if not tgt or tgt["role"] != "user":
            raise HTTPException(404, "no such user")
        resp.set_cookie(VIEWAS_COOKIE, tgt["id"], httponly=True, samesite="lax")
        if body.get("edit"):
            resp.set_cookie(VIEWAS_EDIT_COOKIE, "1", httponly=True, samesite="lax")
        else:
            resp.delete_cookie(VIEWAS_EDIT_COOKIE)
        return resp

    # ── People (owner only) ───────────────────────────────────────────
    @app.get("/api/people")
    def people_list():
        return {"users": users.list_users(),
                "features": {k: {"label": v[0], "warning": v[1]}
                             for k, v in users.OPTIONAL_FEATURES.items()},
                "settings": users.get_settings()}

    @app.post("/api/people")
    def people_create(body: dict):
        try:
            u = users.create_user(str(body.get("username") or ""), str(body.get("password") or ""),
                                  "user", body.get("features"))
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"ok": True, "user": u}

    @app.put("/api/people/settings")
    def people_settings(body: dict):
        return {"ok": True, "settings": users.update_settings(body)}

    @app.put("/api/people/{uid}")
    def people_update(uid: str, body: dict):
        try:
            return {"ok": True, "user": users.update_user(uid, body)}
        except KeyError:
            raise HTTPException(404, "no such user")
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.delete("/api/people/{uid}")
    def people_delete(uid: str):
        victim = users.get_by_id(uid)
        try:
            users.delete_user(uid)
        except KeyError:
            raise HTTPException(404, "no such user")
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        dropped = shares.drop_for_user(uid)
        # Their pictures are KEPT. The folder is renamed so that a new person who
        # later picks the same username starts with an empty gallery.
        kept = ""
        try:
            folder = (victim or {}).get("folder") or (victim or {}).get("username") or ""
            src = scope.galleries_root(base_cfg()) / folder
            if folder and src.is_dir() and not scope._is_link(src):
                dst = src.with_name("_deleted-%s-%d" % (folder, int(time.time())))
                src.rename(dst)
                kept = dst.name
        except OSError:
            pass
        return {"ok": True, "shares_removed": dropped, "kept_as": kept,
                "note": ("their pictures were kept in galleries/%s" % kept) if kept
                else "they had no pictures"}

    # ── Shared tab ────────────────────────────────────────────────────
    @app.get("/api/shared/people")
    def shared_people():
        me = _me()
        rows = [{"id": x["id"], "username": x["username"], "role": x["role"]}
                for x in users.list_users() if not x.get("disabled") and x["id"] != me["id"]]
        return {"people": rows}

    @app.post("/api/shared/create")
    def shared_create(body: dict):
        me = _me()
        from prompt_factory.gallery import service as gal

        c = scope.scoped_config(base_cfg(), scope.SCOPE_UID.get())
        root = gal.outputs_root(c).resolve()
        rels = []
        for raw in body.get("paths") or []:
            try:
                p = gal.resolve_gallery_path(c, str(raw)).resolve()
                rels.append(p.relative_to(root).as_posix())
            except Exception:
                continue            # not one of your pictures → silently skipped
        if not rels:
            raise HTTPException(400, "no valid pictures selected")
        to = body.get("to")
        if isinstance(to, list):    # only real, active accounts
            ok = {x["id"] for x in users.list_users() if not x.get("disabled")}
            to = [x for x in to if x in ok and x != me["id"]]
        try:
            rows = shares.create(scope.SCOPE_UID.get() or me["id"], rels, to,
                                 str(body.get("note") or ""), bool(body.get("show_prompt", True)),
                                 bool(body.get("can_copy", True)))
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"ok": True, "shared": len(rows), "ids": [r["id"] for r in rows]}

    @app.get("/api/shared/inbox")
    def shared_inbox():
        return {"items": [c for c in (_card(r, mine=False) for r in shares.inbox(_me())) if c["exists"]]}

    @app.get("/api/shared/mine")
    def shared_mine():
        me = _me()
        uid = scope.SCOPE_UID.get() or me["id"]
        return {"items": [_card(r, mine=True) for r in shares.sent(uid)]}

    @app.post("/api/shared/revoke")
    def shared_revoke(body: dict):
        me = _me()
        ok = shares.revoke(str(body.get("id") or ""), me["id"], me["role"] == "owner")
        if not ok:
            raise HTTPException(404, "not found")
        return {"ok": True}

    @app.get("/api/shared/file/{share_id}")
    def shared_file(share_id: str, download: bool = False):
        row = _visible(share_id)
        p = _file_for(row)
        return FileResponse(p, media_type=_MEDIA.get(p.suffix.lower()),
                            filename=p.name if download else None,
                            content_disposition_type="attachment" if download else "inline")

    @app.get("/api/shared/meta/{share_id}")
    def shared_meta(share_id: str):
        row = _visible(share_id)
        if not row["show_prompt"] and row["owner"] != _me()["id"]:
            return {"hidden": True}
        from prompt_factory.gallery import service as gal

        c = scope.scoped_config(base_cfg(), row["owner"])
        try:
            return {"hidden": False, **gal.prompt_fields_for(c, row["rel"])}
        except Exception:
            return {"hidden": False}

    @app.post("/api/shared/copy")
    def shared_copy(body: dict):
        me = _me()
        row = _visible(str(body.get("id") or ""))
        if not row["can_copy"] and row["owner"] != me["id"]:
            raise HTTPException(403, "the sender turned off copying")
        src = _file_for(row)
        dest_root = _root_of(me["id"]) / "shared-with-me" / _layout.safe_name(_name(row["owner"]))
        dest_root.mkdir(parents=True, exist_ok=True)
        dest = _layout.unique_path(dest_root / src.name)
        shutil.copy2(src, dest)
        if row["show_prompt"]:
            side = _layout.sidecar_for(src)
            if side and side.is_file():
                jd = dest_root / _layout.JSON_DIRNAME
                jd.mkdir(exist_ok=True)
                shutil.copy2(side, jd / (dest.stem + ".json"))
        try:
            from prompt_factory.gallery import service as gal
            gal.forget_listing()
        except Exception:
            pass
        return {"ok": True, "saved_as": dest.name}
