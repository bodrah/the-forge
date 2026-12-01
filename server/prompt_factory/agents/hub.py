"""The live end of the agent link: frames, in-flight requests, the registry.

ONE WebSocket per box carries everything, so the frame header has to say what
each frame is and which conversation it belongs to:

    | kind (1 byte) | request id (4 bytes, big endian) | payload |

Request ids are minted by this server, never by the box, so a buggy or hostile
agent cannot collide with a conversation it was not given.

Bodies are CHUNKED in both directions rather than sent as one lump. A finished
video pulled off a box is hundreds of megabytes; buffering that whole thing in
RAM twice (once here, once in the caller) is how a render box takes the Forge
down with it.
"""
from __future__ import annotations

import asyncio
import itertools
import json
import struct
import threading
import time
from typing import Any

# -- frame kinds -----------------------------------------------------
REQ_HEAD = 0x01     # server -> agent   {method, path, headers}
REQ_BODY = 0x02     # server -> agent   raw chunk
REQ_END = 0x03      # server -> agent   request fully sent
RES_HEAD = 0x04     # agent  -> server  {status, headers}
RES_BODY = 0x05     # agent  -> server  raw chunk
RES_END = 0x06      # agent  -> server  response complete
ERR = 0x07          # either            {error}
REQ_ABORT = 0x08    # server -> agent   caller went away, stop

WS_OPEN = 0x10      # server -> agent   {path} - open a socket to local Comfy
WS_TEXT = 0x11      # either            utf-8 text frame
WS_BIN = 0x12       # either            binary frame
WS_CLOSE = 0x13     # either            that socket is done

HELLO = 0x40        # agent  -> server  who I am
NOTE = 0x41         # agent  -> server  free-form status for the UI
PING = 0x50         # either            keepalive
PONG = 0x51

_HEADER = struct.Struct(">BI")

# How long to wait for a box to start answering before giving up. Queueing a
# prompt is instant; pulling a big file is not, so only the FIRST byte is on
# a short clock and the rest is governed by the idle timeout below.
HEAD_TIMEOUT = 120.0
IDLE_TIMEOUT = 600.0


def pack(kind: int, rid: int, payload: bytes = b"") -> bytes:
    return _HEADER.pack(kind, rid) + payload


def unpack(frame: bytes) -> tuple[int, int, bytes]:
    kind, rid = _HEADER.unpack_from(frame, 0)
    return kind, rid, frame[_HEADER.size:]


class AgentGone(RuntimeError):
    """The box hung up while we were talking to it."""


class _Exchange:
    """One HTTP request travelling out to a box and its answer coming back."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.head: asyncio.Future = loop.create_future()
        self.body: asyncio.Queue = asyncio.Queue()      # bytes, then None
        self.done = False

    def fail(self, message: str) -> None:
        if not self.head.done():
            self.head.set_exception(AgentGone(message))
        if not self.done:
            self.done = True
            self.body.put_nowait(None)


class _WsBridge:
    """One WebSocket the Forge opened *through* a box to its ComfyUI."""

    def __init__(self) -> None:
        self.inbox: asyncio.Queue = asyncio.Queue()     # (kind, payload), then None

    def fail(self) -> None:
        self.inbox.put_nowait(None)


class AgentLink:
    """A connected box. Everything the Forge sends it goes through here."""

    def __init__(self, agent_id: str, rec: dict[str, Any], ws: Any,
                 loop: asyncio.AbstractEventLoop) -> None:
        self.id = agent_id
        self.rec = rec
        self.ws = ws
        self.loop = loop
        self.info: dict[str, Any] = {}
        self.note: str = ""
        self.connected_at = time.time()
        self.last_frame = time.time()
        self.peer = ""
        self.alive = True
        self._ids = itertools.count(1)
        self._exchanges: dict[int, _Exchange] = {}
        self._sockets: dict[int, _WsBridge] = {}
        self._send_lock = asyncio.Lock()

    # -- sending -----------------------------------------------------
    async def send(self, kind: int, rid: int, payload: bytes = b"") -> None:
        if not self.alive:
            raise AgentGone(f"agent {self.id} is not connected")
        # One lock, because a WebSocket frame written by two tasks at once is
        # a corrupt frame, and the whole link dies with it.
        async with self._send_lock:
            await self.ws.send_bytes(pack(kind, rid, payload))

    async def send_json(self, kind: int, rid: int, obj: Any) -> None:
        await self.send(kind, rid, json.dumps(obj).encode("utf-8"))

    def new_id(self) -> int:
        return next(self._ids)

    # -- request bookkeeping -----------------------------------------
    def open_exchange(self, rid: int) -> _Exchange:
        ex = _Exchange(self.loop)
        self._exchanges[rid] = ex
        return ex

    def close_exchange(self, rid: int) -> None:
        self._exchanges.pop(rid, None)

    def open_socket(self, rid: int) -> _WsBridge:
        br = _WsBridge()
        self._sockets[rid] = br
        return br

    def close_socket(self, rid: int) -> None:
        self._sockets.pop(rid, None)

    # -- receiving ---------------------------------------------------
    def on_frame(self, kind: int, rid: int, payload: bytes) -> None:
        """Called from the link's own read loop. Never blocks."""
        self.last_frame = time.time()
        if kind == RES_HEAD:
            ex = self._exchanges.get(rid)
            if ex and not ex.head.done():
                try:
                    ex.head.set_result(json.loads(payload.decode("utf-8")))
                except Exception as e:      # noqa: BLE001
                    ex.head.set_exception(AgentGone(f"bad response head: {e}"))
        elif kind == RES_BODY:
            ex = self._exchanges.get(rid)
            if ex:
                ex.body.put_nowait(payload)
        elif kind == RES_END:
            ex = self._exchanges.get(rid)
            if ex and not ex.done:
                ex.done = True
                ex.body.put_nowait(None)
        elif kind == ERR:
            try:
                msg = json.loads(payload.decode("utf-8")).get("error", "agent error")
            except Exception:               # noqa: BLE001
                msg = "agent error"
            ex = self._exchanges.get(rid)
            if ex:
                ex.fail(str(msg))
            br = self._sockets.get(rid)
            if br:
                br.fail()
        elif kind in (WS_TEXT, WS_BIN):
            br = self._sockets.get(rid)
            if br:
                br.inbox.put_nowait((kind, payload))
        elif kind == WS_CLOSE:
            br = self._sockets.get(rid)
            if br:
                br.fail()
        elif kind == HELLO:
            try:
                self.info = json.loads(payload.decode("utf-8")) or {}
            except Exception:               # noqa: BLE001
                self.info = {}
        elif kind == NOTE:
            try:
                self.note = str((json.loads(payload.decode("utf-8")) or {}).get("note") or "")
            except Exception:               # noqa: BLE001
                pass

    def shutdown(self, reason: str = "agent disconnected") -> None:
        """Fail everything in flight so no caller waits for a dead box."""
        self.alive = False
        for ex in list(self._exchanges.values()):
            ex.fail(reason)
        for br in list(self._sockets.values()):
            br.fail()
        self._exchanges.clear()
        self._sockets.clear()

    # -- what the rest of the Forge sees -----------------------------
    def status(self, base_url: str) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.rec.get("name") or self.id,
            "os": self.info.get("os") or self.rec.get("os") or "",
            "agent_version": self.info.get("version") or "",
            "comfy_url_local": self.info.get("comfy_url") or "",
            "connected_at": self.connected_at,
            "connected_secs": max(0, int(time.time() - self.connected_at)),
            "peer": self.peer,
            "note": self.note,
            "url": base_url,
            "in_flight": len(self._exchanges),
            # Where models land on that box. Shown in the Vault so an unset
            # folder is noticed BEFORE someone queues a 20 GB download that
            # has nowhere to go.
            "models_root": self.info.get("models_root") or "",
            "models_root_exists": bool(self.info.get("models_root_exists")),
            "free_gb": self.info.get("free_gb") or 0,
            # What the box actually is. Only the live link knows: the stored
            # record is written at pairing time, before any GPU was seen.
            "gpu": self.info.get("gpu") or "",
            "vram_gb": self.info.get("vram_gb") or 0,
            "arch": self.info.get("arch") or "",
        }


class Hub:
    """Every box currently dialled in. Read from worker threads, so locked."""

    def __init__(self) -> None:
        self._links: dict[str, AgentLink] = {}
        self._lock = threading.RLock()
        # base_url -> "posix" | "nt". ComfyClient asks this to know whether a
        # model name needs forward slashes; the proxy URL is loopback either
        # way, so the URL alone cannot tell it.
        self._os_by_url: dict[str, str] = {}

    def add(self, link: AgentLink, base_url: str) -> AgentLink | None:
        """Register a box. Returns the older link when one is being replaced."""
        with self._lock:
            old = self._links.get(link.id)
            self._links[link.id] = link
            os_name = str(link.info.get("os") or "").lower()
            self._os_by_url[base_url.rstrip("/")] = "posix" if os_name == "posix" else "nt"
            return old

    def remove(self, link: AgentLink, base_url: str = "") -> None:
        with self._lock:
            if self._links.get(link.id) is link:
                self._links.pop(link.id, None)
                if base_url:
                    self._os_by_url.pop(base_url.rstrip("/"), None)

    def get(self, agent_id: str) -> AgentLink | None:
        with self._lock:
            return self._links.get(str(agent_id or ""))

    def all(self) -> list[AgentLink]:
        with self._lock:
            return list(self._links.values())

    def ids(self) -> list[str]:
        with self._lock:
            return list(self._links)

    def target_is_posix(self, base_url: str) -> bool:
        with self._lock:
            return self._os_by_url.get((base_url or "").rstrip("/")) == "posix"


HUB = Hub()


def proxy_base_url(port: int, secret: str, agent_id: str) -> str:
    """Where the Forge's own code reaches this box.

    It is a loopback URL on this server, so every existing caller - render
    dispatch, model parity, preview sockets, pulling the finished file - keeps
    working with no idea a tunnel is involved.
    """
    return f"http://127.0.0.1:{int(port)}/api/agentbox/{secret}/{agent_id}"


def target_is_posix(base_url: str) -> bool:
    return HUB.target_is_posix(base_url)
