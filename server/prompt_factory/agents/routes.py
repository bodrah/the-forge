"""HTTP and WebSocket endpoints for dial-in boxes.

Three separate surfaces, with three different ideas of who may call them:

  /api/agent/pair      open to the world, guarded by a one-shot pairing code.
                       This is the ONLY way a new box gets a token.
  /api/agent/link      the WebSocket a paired box holds open. Guarded by its
                       token. No login cookie is involved - a render box has
                       no browser and no user sitting at it.
  /api/agentbox/...    the loopback proxy the Forge's OWN code calls. Guarded
                       by the secret in the path, because the login gate has
                       to let it through for the render threads to work.
  /api/agents...       the Vault screens. Ordinary logged-in endpoints.
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from prompt_factory.agents import store
from prompt_factory.agents.hub import (
    HEAD_TIMEOUT,
    HUB,
    IDLE_TIMEOUT,
    PING,
    PONG,
    REQ_ABORT,
    REQ_BODY,
    REQ_END,
    REQ_HEAD,
    WS_BIN,
    WS_CLOSE,
    WS_OPEN,
    WS_TEXT,
    AgentGone,
    AgentLink,
    proxy_base_url,
    unpack,
)

router = APIRouter()

# Headers that describe THIS hop and must not be forwarded to the next one.
_HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade", "host",
}

_CHUNK = 256 * 1024      # 256 KiB - big enough to be cheap, small enough to stream


def _serve_port() -> int:
    """The port this Forge answers on, for building loopback proxy URLs."""
    try:
        from prompt_factory.config import load_config

        return int((load_config(None).get("serve") or {}).get("port") or 7860)
    except Exception:       # noqa: BLE001
        return 7860


# -- pairing ---------------------------------------------------------
class PairBody(BaseModel):
    code: str
    name: str
    os: str = ""
    note: str = ""


@router.post("/api/agent/pair")
async def agent_pair(body: PairBody) -> dict[str, Any]:
    """Trade a one-shot code for a permanent agent token."""
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(400, "a box name is required")
    if not store.redeem_code(body.code):
        # Slow a guessing attempt down without inventing a lockout that could
        # keep the user's own box out after a typo.
        await asyncio.sleep(1.0)
        raise HTTPException(403, "that pairing code is not valid (used, expired or wrong)")
    agent_id, token = store.register(name, os_name=body.os, note=body.note)
    return {"agent_id": agent_id, "token": token, "server_time": int(time.time())}


# -- the link a box holds open ---------------------------------------
@router.websocket("/api/agent/link")
async def agent_link(websocket: WebSocket) -> None:
    agent_id = websocket.query_params.get("id") or ""
    token = websocket.query_params.get("token") or ""
    if not token:
        auth = websocket.headers.get("authorization") or ""
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()

    rec = store.verify(agent_id, token)
    if not rec:
        # 4401 is ours: "your token is no good", so the agent stops retrying
        # in a tight loop instead of hammering a server that will never say yes.
        await websocket.close(code=4401)
        return

    await websocket.accept()
    loop = asyncio.get_running_loop()
    link = AgentLink(agent_id, rec, websocket, loop)
    client = websocket.client
    link.peer = f"{client.host}:{client.port}" if client else ""

    base_url = proxy_base_url(_serve_port(), store.proxy_secret(), agent_id)
    replaced = HUB.add(link, base_url)
    if replaced is not None and replaced is not link:
        # A dropped connection can leave a zombie that the box knows nothing
        # about. The newest link always wins.
        replaced.shutdown("replaced by a new connection")
        try:
            await replaced.ws.close(code=4409)
        except Exception:       # noqa: BLE001
            pass
    store.touch(agent_id)

    try:
        while True:
            msg = await websocket.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            raw = msg.get("bytes")
            if raw is None:
                text = msg.get("text")
                if text is None:
                    continue
                raw = text.encode("utf-8")
            if len(raw) < 5:
                continue
            kind, rid, payload = unpack(raw)
            if kind == PING:
                await link.send(PONG, rid)
                continue
            if kind == PONG:
                link.last_frame = time.time()
                continue
            link.on_frame(kind, rid, payload)
    except WebSocketDisconnect:
        pass
    except Exception:           # noqa: BLE001
        pass
    finally:
        link.shutdown()
        HUB.remove(link, base_url)
        store.touch(agent_id)


# -- the loopback proxy ----------------------------------------------
def _require_link(secret: str, agent_id: str) -> AgentLink:
    if not store.check_proxy_secret(secret):
        # Wrong secret looks exactly like "no such page" from outside.
        raise HTTPException(404, "not found")
    link = HUB.get(agent_id)
    if link is None or not link.alive:
        raise HTTPException(503, f"render box '{agent_id}' is not connected")
    return link


@router.api_route(
    "/api/agentbox/{secret}/{agent_id}/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
)
async def agentbox_proxy(secret: str, agent_id: str, path: str, request: Request):
    link = _require_link(secret, agent_id)

    query = request.url.query
    target = "/" + path + (f"?{query}" if query else "")
    headers = {k: v for k, v in request.headers.items() if k.lower() not in _HOP_BY_HOP}

    rid = link.new_id()
    ex = link.open_exchange(rid)
    try:
        await link.send_json(
            REQ_HEAD, rid,
            {"method": request.method, "path": target, "headers": headers},
        )
        async for chunk in request.stream():
            if chunk:
                await link.send(REQ_BODY, rid, chunk)
        await link.send(REQ_END, rid)
        head = await asyncio.wait_for(ex.head, HEAD_TIMEOUT)
    except AgentGone as e:
        link.close_exchange(rid)
        raise HTTPException(502, str(e)) from e
    except asyncio.TimeoutError as e:
        link.close_exchange(rid)
        try:
            await link.send(REQ_ABORT, rid)
        except Exception:       # noqa: BLE001
            pass
        raise HTTPException(504, f"render box '{agent_id}' did not answer in time") from e
    except Exception as e:      # noqa: BLE001
        link.close_exchange(rid)
        raise HTTPException(502, f"agent link error: {e}") from e

    status = int(head.get("status") or 502)
    out_headers = {
        k: v for k, v in (head.get("headers") or {}).items()
        if k.lower() not in _HOP_BY_HOP and k.lower() != "content-length"
    }

    async def body_stream():
        try:
            while True:
                chunk = await asyncio.wait_for(ex.body.get(), IDLE_TIMEOUT)
                if chunk is None:
                    break
                yield chunk
        except (asyncio.TimeoutError, AgentGone, asyncio.CancelledError):
            # A half-written file is better refused than silently truncated;
            # the caller sees a short read and its own retry decides.
            return
        finally:
            link.close_exchange(rid)

    return StreamingResponse(body_stream(), status_code=status, headers=out_headers)


@router.websocket("/api/agentbox/{secret}/{agent_id}/ws")
async def agentbox_ws(websocket: WebSocket, secret: str, agent_id: str) -> None:
    """Carry a ComfyUI progress/preview socket through the box's link."""
    if not store.check_proxy_secret(secret):
        await websocket.close(code=4404)
        return
    link = HUB.get(agent_id)
    if link is None or not link.alive:
        await websocket.close(code=4503)
        return

    await websocket.accept()
    query = websocket.url.query
    rid = link.new_id()
    bridge = link.open_socket(rid)

    async def to_agent() -> None:
        while True:
            msg = await websocket.receive()
            if msg.get("type") == "websocket.disconnect":
                return
            if msg.get("bytes") is not None:
                await link.send(WS_BIN, rid, msg["bytes"])
            elif msg.get("text") is not None:
                await link.send(WS_TEXT, rid, msg["text"].encode("utf-8"))

    async def to_caller() -> None:
        while True:
            item = await bridge.inbox.get()
            if item is None:
                return
            kind, payload = item
            if kind == WS_TEXT:
                await websocket.send_text(payload.decode("utf-8", "replace"))
            else:
                await websocket.send_bytes(payload)

    try:
        await link.send_json(WS_OPEN, rid, {"path": "/ws" + (f"?{query}" if query else "")})
        done, pending = await asyncio.wait(
            [asyncio.create_task(to_agent()), asyncio.create_task(to_caller())],
            return_when=asyncio.FIRST_COMPLETED,
        )
        for t in pending:
            t.cancel()
    except Exception:           # noqa: BLE001
        pass
    finally:
        link.close_socket(rid)
        try:
            await link.send(WS_CLOSE, rid)
        except Exception:       # noqa: BLE001
            pass
        try:
            await websocket.close()
        except Exception:       # noqa: BLE001
            pass


# -- the Vault screens -----------------------------------------------
class CodeBody(BaseModel):
    note: str = ""
    hours: int = 24


class AgentPatch(BaseModel):
    name: str | None = None
    note: str | None = None
    enabled: bool | None = None
    vram_gb: float | None = None
    features: list[str] | None = None
    cooldown_every: int | None = None
    cooldown_secs: int | None = None


@router.get("/api/agents")
def agents_list() -> dict[str, Any]:
    """Every paired box, with live status folded in."""
    secret = store.proxy_secret()
    port = _serve_port()
    live = {a.id: a for a in HUB.all()}
    out = []
    for rec in store.list_agents():
        aid = rec["id"]
        link = live.get(aid)
        row = dict(rec)
        row["connected"] = link is not None
        if link is not None:
            row.update(link.status(proxy_base_url(port, secret, aid)))
        out.append(row)
    return {"agents": out, "connected": len(live)}


@router.get("/api/agent/app")
def agent_app_download() -> FileResponse:
    """Hand out the agent file itself, so the box always gets THIS Forge's copy.

    Served from the repo rather than a static snapshot: an agent that is one
    version behind the hub it talks to is a protocol mismatch waiting to
    happen. Behind the login gate, like every other Vault screen.
    """
    path = Path(__file__).resolve().parents[2] / "agent" / "forge_agent.py"
    if not path.is_file():
        raise HTTPException(404, "the agent app is missing from this install")
    return FileResponse(path, media_type="text/x-python", filename="forge_agent.py")


@router.post("/api/agents/codes")
def agents_make_code(body: CodeBody) -> dict[str, Any]:
    hours = max(1, min(int(body.hours or 24), 24 * 30))
    return store.create_code(body.note, ttl=hours * 3600)


@router.get("/api/agents/codes")
def agents_codes() -> dict[str, Any]:
    return {"codes": store.list_codes()}


@router.delete("/api/agents/codes/{code}")
def agents_drop_code(code: str) -> dict[str, Any]:
    return {"ok": store.revoke_code(code)}


@router.patch("/api/agents/{agent_id}")
def agents_update(agent_id: str, body: AgentPatch) -> dict[str, Any]:
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    rec = store.update(agent_id, fields)
    if rec is None:
        raise HTTPException(404, "no such box")
    return rec


@router.delete("/api/agents/{agent_id}")
async def agents_forget(agent_id: str) -> dict[str, Any]:
    """Un-pair a box: its token dies and its link is cut immediately."""
    link = HUB.get(agent_id)
    ok = store.forget(agent_id)
    if link is not None:
        link.shutdown("un-paired")
        try:
            await link.ws.close(code=4401)
        except Exception:       # noqa: BLE001
            pass
    return {"ok": ok}
