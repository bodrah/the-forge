"""The render queue on disk: one SQLite row per job.

The old way wrote the WHOLE queue as one JSON file after every change (a job
queued, cancelled, started, finished, moved ...). At 24,000 jobs that is a
27 MB file and 2-5 seconds per change, and a crash in the middle of a write
could leave a broken file and lose the queue.

Now each save writes only what changed - new, changed, removed and moved
jobs - in one SQLite transaction (a crash never leaves half a queue). The
in-memory list (web/app.py `_vidq`) stays the one truth while the server
runs; this module only mirrors it to disk.

Order: every job has a position number (`ord`). Moving or rushing one job
changes only its own number (it gets a value between its new neighbours), so
a reorder is one row too. The numbers are spread out again only when two
neighbours get too close (very rare).

The first start with this code moves the old data/video_queue.json in and
keeps it, renamed to video_queue.json.moved-to-db-<time>. A video_queue.json
that is NEWER than the database (an older Forge wrote it after a rollback) is
moved in the same way, so going back and forth never loses the queue.
"""
from __future__ import annotations

import bisect
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id  TEXT PRIMARY KEY,
    ord REAL NOT NULL,
    row TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS jobs_ord ON jobs(ord);
CREATE TABLE IF NOT EXISTS kv (
    k TEXT PRIMARY KEY,
    v TEXT NOT NULL
);
"""
_PLAIN = (str, int, float, bool)
GAP = 1024.0          # space between neighbours when numbers are handed out fresh
MIN_GAP = 1e-6        # closer than this: spread every number out again


def db_path_for(json_path: str | Path) -> Path:
    return Path(json_path).with_suffix(".db")


# ── jobs that say when they change ───────────────────────────────────────
_dirty: set = set()
_dirty_lock = threading.Lock()


def take_dirty() -> set:
    """The ids of jobs changed since the last call (and forget them)."""
    global _dirty
    with _dirty_lock:
        out, _dirty = _dirty, set()
    return out


def mark_dirty(ids) -> None:
    with _dirty_lock:
        _dirty.update(ids)


class JobDict(dict):
    """A queue job (a normal dict) that notes its id each time one of its
    fields is set, so a save writes only the jobs that changed instead of
    comparing every job in the queue. (A change made INSIDE a nested value,
    such as the settings, is not noted; those happen together with a field
    change - a box claims a job and sets its status - so the job is written.)"""

    __slots__ = ()

    def _note(self) -> None:
        jid = dict.get(self, "id")
        if jid is not None:
            with _dirty_lock:
                _dirty.add(jid)

    def __setitem__(self, k, v):
        dict.__setitem__(self, k, v)
        self._note()

    def __delitem__(self, k):
        dict.__delitem__(self, k)
        self._note()

    def update(self, *a, **kw):
        dict.update(self, *a, **kw)
        self._note()

    def pop(self, *a):
        r = dict.pop(self, *a)
        self._note()
        return r

    def popitem(self):
        r = dict.popitem(self)
        self._note()
        return r

    def setdefault(self, k, d=None):
        if k not in self:
            dict.__setitem__(self, k, d)
            self._note()
        return dict.__getitem__(self, k)

    def clear(self):
        dict.clear(self)
        self._note()

    def __ior__(self, other):
        dict.update(self, other)
        self._note()
        return self

    # A copy is built in one go: making it must not mark the original as changed.
    def __copy__(self):
        return JobDict(self)

    def __deepcopy__(self, memo):
        import copy as _copy

        return JobDict({_copy.deepcopy(k, memo): _copy.deepcopy(v, memo) for k, v in dict.items(self)})

    def __reduce_ex__(self, protocol):
        return (JobDict, (dict(self),))


def _freeze(v: Any) -> Any:
    """A comparable, hashable copy of one job field."""
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    try:
        return json.dumps(v, sort_keys=True, default=str)
    except Exception:  # noqa: BLE001
        return repr(v)


def _lis_positions(values: list[float]) -> set[int]:
    """Positions of a longest strictly increasing run of `values` (patience sort)."""
    tails: list[float] = []
    tail_pos: list[int] = []
    prev = [-1] * len(values)
    for i, v in enumerate(values):
        k = bisect.bisect_left(tails, v)
        if k == len(tails):
            tails.append(v)
            tail_pos.append(i)
        else:
            tails[k] = v
            tail_pos[k] = i
        prev[i] = tail_pos[k - 1] if k > 0 else -1
    keep: set[int] = set()
    i = tail_pos[-1] if tail_pos else -1
    while i != -1:
        keep.add(i)
        i = prev[i]
    return keep


class QueueStore:
    def __init__(self, json_path: str | Path):
        self.json_path = Path(json_path)
        self.db_path = db_path_for(self.json_path)
        self._con: sqlite3.Connection | None = None
        self._fp: dict[str, tuple] = {}      # id -> fingerprint of what is on disk
        self._ord: dict[str, float] = {}     # id -> position number on disk
        self._ids: list[str] = []            # ids in order, as on disk
        self._meta = ""                      # meta as on disk (JSON text)
        self._n: int | None = None
        self.last_save = {"rows": 0, "moved": 0, "deleted": 0, "seconds": 0.0}

    # ── the database ─────────────────────────────────────────────────────
    def _db(self) -> sqlite3.Connection:
        if self._con is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None, timeout=30)
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA synchronous=NORMAL")
            con.executescript(SCHEMA)
            self._con = con
        return self._con

    def _kv(self, k: str) -> str | None:
        r = self._db().execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return r[0] if r else None

    def close(self) -> None:
        if self._con is not None:
            self._con.close()
            self._con = None

    # ── loading ──────────────────────────────────────────────────────────
    def load(self) -> dict | None:
        """{"jobs": [rows in order], "meta": {...}, "n": int}, or None when there is no queue yet."""
        con = self._db()
        legacy = self.json_path if self.json_path.is_file() else None
        saved_at = self._kv("saved_at")
        if legacy is not None and (saved_at is None or legacy.stat().st_mtime > float(saved_at)):
            try:
                data = json.loads(legacy.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001 - a broken old file: keep it, use what the database has
                data = None
            if isinstance(data, dict):
                self._import(data)
                stamp = time.strftime("%Y%m%d-%H%M%S")
                try:
                    legacy.rename(legacy.with_name(legacy.name + f".moved-to-db-{stamp}"))
                except OSError:
                    pass          # saved_at is newer now, so it is not moved in twice
        rows: list[dict] = []
        self._ord = {}
        for jid, o, raw in con.execute("SELECT id, ord, row FROM jobs ORDER BY ord"):
            try:
                rows.append(JobDict(json.loads(raw)))
            except Exception:  # noqa: BLE001 - one broken row must not lose the rest
                continue
            self._ord[jid] = o
        n = self._kv("n")
        if not rows and n is None:
            return None
        meta = json.loads(self._kv("meta") or "{}")
        return {"jobs": rows, "meta": meta, "n": int(n or 0)}

    def _import(self, data: dict) -> None:
        con = self._db()
        jobs = [r for r in (data.get("jobs") or []) if isinstance(r, dict) and r.get("id")]
        con.execute("BEGIN")
        try:
            con.execute("DELETE FROM jobs")
            con.executemany("INSERT OR REPLACE INTO jobs(id, ord, row) VALUES(?,?,?)",
                            [(r["id"], (i + 1) * GAP, json.dumps(r, default=str)) for i, r in enumerate(jobs)])
            self._put_kv(con, "meta", json.dumps(data.get("meta") or {}, sort_keys=True, default=str))
            self._put_kv(con, "n", str(int(data.get("n") or 0)))
            self._put_kv(con, "saved_at", repr(time.time()))
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise

    @staticmethod
    def _put_kv(con: sqlite3.Connection, k: str, v: str) -> None:
        con.execute("INSERT INTO kv(k, v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))

    def baseline(self, jobs: list[dict], meta: dict, n: int) -> None:
        """Call once after load, with the in-memory list: what is on disk now."""
        take_dirty()                          # loading set fields; that is not a change
        self._ids = [j["id"] for j in jobs]
        self._fp = {j["id"]: self._fingerprint(j) for j in jobs if type(j) is not JobDict}
        self._meta = json.dumps(meta, sort_keys=True, default=str)
        self._n = n

    # ── saving ───────────────────────────────────────────────────────────
    @staticmethod
    def _fingerprint(j: dict) -> tuple:
        """Only for a job that is a plain dict (made somewhere that does not use
        JobDict): a snapshot of its own fields, compared at each save."""
        return tuple(j.items())

    def save(self, jobs: list[dict], meta: dict, n: int, row_of: Callable[[dict], dict]) -> dict:
        """Write what changed since the last save. row_of(job) = the job as plain JSON data.

        A JobDict job says itself that it changed; only plain-dict jobs (if
        any) are compared. New, removed and moved jobs come from the id list."""
        t0 = time.perf_counter()
        con = self._db()
        dirty = take_dirty()
        ids = [j["id"] for j in jobs]
        same_order = ids == self._ids
        changed: list[dict] = []
        new_fp: dict[str, tuple] = {}
        known = self._ord
        for j in jobs:
            if type(j) is JobDict:
                jid = j["id"]
                if jid in dirty or jid not in known:
                    changed.append(j)
            else:                              # the slow path, for plain dicts only
                jid = j["id"]
                f = self._fingerprint(j)
                new_fp[jid] = f
                if self._fp.get(jid) != f or jid not in known:
                    changed.append(j)
        if same_order:
            gone: list[str] = []
            new_ord: dict[str, float] = {}
        else:
            now = set(ids)
            gone = [jid for jid in self._ids if jid not in now]
            new_ord = self._assign_ords(ids)
        meta_txt = json.dumps(meta, sort_keys=True, default=str)
        if not changed and not gone and not new_ord and meta_txt == self._meta and n == self._n:
            self._fp = new_fp
            self.last_save = {"rows": 0, "moved": 0, "deleted": 0, "seconds": time.perf_counter() - t0}
            return self.last_save
        changed_ids = {j["id"] for j in changed}
        con.execute("BEGIN")
        try:
            if gone:
                con.executemany("DELETE FROM jobs WHERE id=?", [(g,) for g in gone])
            if changed:
                con.executemany(
                    "INSERT INTO jobs(id, ord, row) VALUES(?,?,?) "
                    "ON CONFLICT(id) DO UPDATE SET ord=excluded.ord, row=excluded.row",
                    [(j["id"], new_ord.get(j["id"], self._ord.get(j["id"], 0.0)),
                      json.dumps(row_of(j), default=str)) for j in changed])
            moved = [(o, jid) for jid, o in new_ord.items() if jid not in changed_ids]
            if moved:
                con.executemany("UPDATE jobs SET ord=? WHERE id=?", moved)
            if meta_txt != self._meta:
                self._put_kv(con, "meta", meta_txt)
            if n != self._n:
                self._put_kv(con, "n", str(int(n)))
            self._put_kv(con, "saved_at", repr(time.time()))
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            mark_dirty(changed_ids)            # not written: try them again next save
            raise
        # Only after the write worked: this is what is on disk now.
        self._fp = new_fp
        for g in gone:
            self._ord.pop(g, None)
        self._ord.update(new_ord)
        self._ids = ids
        self._meta = meta_txt
        self._n = n
        self.last_save = {"rows": len(changed), "moved": len(moved), "deleted": len(gone),
                          "seconds": time.perf_counter() - t0}
        return self.last_save

    def _assign_ords(self, ids: list[str]) -> dict[str, float]:
        """New position numbers for the jobs that need one (new or moved). The
        longest run of jobs still in order keeps its numbers."""
        old = self._ord
        prev, k = self._ids, len(ids) - len(self._ids)
        # Quick cases (most saves): jobs added at the end, jobs rushed to the
        # front, or jobs only taken out (the rest keep their numbers).
        if k > 0 and prev and ids[:len(prev)] == prev:
            last = old[prev[-1]]
            return {jid: last + (x + 1) * GAP for x, jid in enumerate(ids[len(prev):])}
        if k > 0 and prev and ids[k:] == prev:
            first = old[prev[0]]
            return {jid: first - (k - x) * GAP for x, jid in enumerate(ids[:k])}
        if k < 0:
            now = set(ids)
            if [jid for jid in prev if jid in now] == ids:
                return {}
        pos = [i for i, jid in enumerate(ids) if jid in old]
        keep_rel = _lis_positions([old[ids[i]] for i in pos])
        keep = {pos[k] for k in keep_rel}
        out: dict[str, float] = {}
        i, total = 0, len(ids)
        while i < total:
            if i in keep:
                i += 1
                continue
            j = i
            while j < total and j not in keep:
                j += 1
            lo = old[ids[i - 1]] if i > 0 else None       # i-1 is kept (or the start)
            hi = old[ids[j]] if j < total else None        # j is kept (or the end)
            k = j - i
            if lo is None and hi is None:
                vals = [(x + 1) * GAP for x in range(k)]
            elif lo is None:
                vals = [hi - (k - x) * GAP for x in range(k)]
            elif hi is None:
                vals = [lo + (x + 1) * GAP for x in range(k)]
            else:
                step = (hi - lo) / (k + 1)
                if step < MIN_GAP:
                    return {jid: (x + 1) * GAP for x, jid in enumerate(ids)}   # spread them all out again
                vals = [lo + step * (x + 1) for x in range(k)]
            for x in range(k):
                out[ids[i + x]] = vals[x]
            i = j
        return out


def read_rows(json_path: str | Path) -> list[dict]:
    """The saved jobs, in order, for tools and tests (the database, else an old JSON file)."""
    db = db_path_for(json_path)
    if db.is_file():
        con = sqlite3.connect(str(db))
        try:
            return [json.loads(r) for (r,) in con.execute("SELECT row FROM jobs ORDER BY ord")]
        finally:
            con.close()
    p = Path(json_path)
    return (json.loads(p.read_text(encoding="utf-8")).get("jobs") or []) if p.is_file() else []
