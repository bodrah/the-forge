"""Push: tell open pages and the desktop app the moment something changes.

The pages used to ask the server every few seconds ("pull"). This announces
each change on one Server-Sent Events stream, GET /api/push/stream:

    event: queue     something in the render queue changed (added, started,
                     finished, removed, moved, jailed, released) on ANY box
    event: picture   a picture was saved, on any box
    event: hello     sent once when a client connects

Every event's data is only {"seq": N, "kind": "..."}: no prompts, no paths,
so it is safe for every signed-in account. A client that gets one reads what
it needs once, with the routes it already uses.

A burst (an import of 300 prompts) is merged: a client gets at most one event
of each kind per FLUSH_S seconds, and always the last one.

publish() is called from the queue's save and from the progress board's
"image ok". It never blocks and never raises.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import Awaitable, Callable

FLUSH_S = 0.5
HEARTBEAT_S = 15.0

_lock = threading.Lock()
_seq = 0
_last: dict[str, int] = {}          # kind -> seq of its latest event


def publish(kind: str) -> None:
    """Note that `kind` changed. Cheap: a counter under a lock."""
    global _seq
    try:
        with _lock:
            _seq += 1
            _last[str(kind)] = _seq
    except Exception:  # noqa: BLE001 - a notice must never break the caller
        pass


def state() -> tuple[int, dict[str, int]]:
    with _lock:
        return _seq, dict(_last)


def _event(kind: str, seq: int) -> str:
    return f"id: {seq}\nevent: {kind}\ndata: {json.dumps({'seq': seq, 'kind': kind})}\n\n"


async def stream(
    is_disconnected: Callable[[], Awaitable[bool]],
    since: int = -1,
    poll_s: float = 0.25,
    heartbeat_s: float = HEARTBEAT_S,
    flush_s: float = FLUSH_S,
):
    """SSE text for one client.

    since = the last seq the client saw (its Last-Event-ID). Kinds that changed
    after it are sent at once, so a reconnect misses nothing. since = -1 means
    "from now on".
    """
    seq, last = state()
    if since >= 0:
        seen = {k: min(v, since) for k, v in last.items()}
    else:
        seen = dict(last)
    yield "retry: 3000\n\n"
    yield _event("hello", seq)
    sent_at: dict[str, float] = {}
    quiet_since = time.monotonic()
    while True:
        if await is_disconnected():
            return
        _seq_now, last = state()
        now = time.monotonic()
        for kind, k_seq in last.items():
            if k_seq > seen.get(kind, -1) and now - sent_at.get(kind, 0.0) >= flush_s:
                seen[kind] = k_seq
                sent_at[kind] = now
                quiet_since = now
                yield _event(kind, k_seq)
        if now - quiet_since >= heartbeat_s:
            quiet_since = now
            yield ": ping\n\n"           # keeps proxies from closing a quiet stream
        await asyncio.sleep(poll_s)
