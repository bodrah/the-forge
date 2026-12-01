"""One page of the render queue.

GET /api/video/queue sends every row. At 18,000 rows that is ~5 MB of JSON and
many seconds of server time on each call, and the desktop app polled it every
2 s. A client that draws 100 rows at a time asks for a page instead: the rows it
will draw, plus the counts it needs for its badges.

Pure functions with no app state, so they can be tested without starting a
second app (which would start a second queue runner).
"""
from __future__ import annotations

from typing import Callable, Iterable

STATUSES = ("running", "queued", "error", "jailed", "done", "cancelled")
DEFAULT_STATUSES = ("running", "queued", "error")
DEFAULT_LIMIT = 100
MAX_LIMIT = 500


def parse_statuses(raw: str | None) -> tuple[str, ...]:
    """'queued,jailed' -> ('queued', 'jailed'). Unknown names are dropped."""
    want = {s.strip().lower() for s in str(raw or "").split(",") if s.strip()}
    picked = tuple(s for s in STATUSES if s in want)
    return picked or DEFAULT_STATUSES


def page(
    jobs: Iterable[dict],
    *,
    statuses: Iterable[str] = DEFAULT_STATUSES,
    offset: int = 0,
    limit: int = DEFAULT_LIMIT,
    mine: Callable[[dict], bool] = lambda _j: True,
    images_of: Callable[[dict], int] = lambda _j: 1,
) -> dict:
    """Rows `offset`..`offset+limit` of the asked statuses.

    Order: running rows first, then the rest in line order (the order of
    `jobs`). A waiting row gets `place` = its place in the waiting line this
    caller sees (1 = next up), so the number is right on page 7 too.
    `counts` covers every status this caller can see, not only the asked ones.
    """
    try:
        offset = max(0, int(offset or 0))
    except (TypeError, ValueError):
        offset = 0
    try:
        limit = max(1, min(MAX_LIMIT, int(limit or DEFAULT_LIMIT)))
    except (TypeError, ValueError):
        limit = DEFAULT_LIMIT
    want = set(statuses)
    counts = {s: 0 for s in STATUSES}
    images = {"queued": 0, "running": 0}
    running: list[dict] = []
    rest: list[dict] = []
    for j in jobs:
        if not mine(j):
            continue
        st = str(j.get("status") or "")
        counts[st] = counts.get(st, 0) + 1
        if st in images:
            images[st] += images_of(j)
        if st in want:
            (running if st == "running" else rest).append(j)
    ordered = running + rest
    rows: list[dict] = []
    place = 0
    for i, j in enumerate(ordered[: offset + limit]):
        waiting = j.get("status") == "queued"
        if waiting:
            place += 1
        if i < offset:
            continue
        row = {k: v for k, v in j.items() if k != "params"}
        row["images"] = images_of(j)
        if waiting:
            row["place"] = place
        rows.append(row)
    return {
        "jobs": rows,
        "total": len(ordered),
        "offset": offset,
        "limit": limit,
        "statuses": list(statuses),
        "counts": counts,
        "images_waiting": images["queued"],
        "images_running": images["running"],
    }
