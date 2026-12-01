"""A recycle bin for deleted renders.

Deleting used to mean `unlink()` — instant and final. One mis-aimed "Select
all" destroyed a day's work with no way back. Now a delete is a MOVE into
`recycle/`, where it sits for a week and can be put back exactly where it came
from.

Layout:

    recycle/
      index.json              every entry, newest last
      <entry id>/
        <the file>
        <the sidecar>.json    when it had one

Each entry remembers the absolute path it came from, so restoring puts it back
where it was rather than guessing. The store lives OUTSIDE outputs/ so the
gallery never lists a deleted picture as if it were still there.

Nothing here deletes anything outside the recycle folder — that is checked on
every purge, not assumed.
"""
from __future__ import annotations

import json
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any

INDEX_NAME = "index.json"
DEFAULT_KEEP_DAYS = 7

_LOCK = threading.Lock()


def recycle_root(cfg: dict) -> Path:
    """Where the bin lives: <project>/recycle, beside outputs, never inside it."""
    root = Path(cfg.get("_root") or Path(__file__).resolve().parents[1])
    p = (cfg.get("paths") or {}).get("recycle")
    out = Path(p) if p else root / "recycle"
    if not out.is_absolute():
        out = root / out
    return out.resolve()


def _index_path(cfg: dict) -> Path:
    return recycle_root(cfg) / INDEX_NAME


def _load(cfg: dict) -> list[dict[str, Any]]:
    p = _index_path(cfg)
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        # A corrupt index must not hide the files. Rebuilding by hand is
        # possible because every entry is a folder holding its own payload.
        return []


def _save(cfg: dict, rows: list[dict[str, Any]]) -> None:
    p = _index_path(cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    tmp.replace(p)          # atomic: a crash mid-write cannot truncate the index


def keep_days(cfg: dict) -> int:
    try:
        n = int((cfg.get("recycle") or {}).get("keep_days", DEFAULT_KEEP_DAYS))
    except (TypeError, ValueError):
        return DEFAULT_KEEP_DAYS
    return max(1, n)


def send_to_bin(cfg: dict, path: Path, sidecar: Path | None = None) -> dict[str, Any]:
    """Move one file (and its sidecar) into the bin. Returns the entry."""
    path = Path(path)
    entry_id = f"{int(time.time())}_{uuid.uuid4().hex[:8]}"
    home = recycle_root(cfg) / entry_id
    home.mkdir(parents=True, exist_ok=True)

    shutil.move(str(path), str(home / path.name))
    row: dict[str, Any] = {
        "id": entry_id,
        "deleted_at": time.time(),
        "filename": path.name,
        "original_path": str(path),
        "sidecar_original": None,
        "sidecar_name": None,
    }
    if sidecar and Path(sidecar).is_file():
        sc = Path(sidecar)
        shutil.move(str(sc), str(home / sc.name))
        row["sidecar_original"] = str(sc)
        row["sidecar_name"] = sc.name

    with _LOCK:
        rows = _load(cfg)
        rows.append(row)
        _save(cfg, rows)
    return row


def list_items(cfg: dict) -> list[dict[str, Any]]:
    """Everything in the bin, newest first, with days left before it goes."""
    days = keep_days(cfg)
    now = time.time()
    out = []
    for r in _load(cfg):
        age_days = (now - float(r.get("deleted_at") or 0)) / 86400.0
        r = dict(r)
        r["age_days"] = round(age_days, 2)
        r["days_left"] = max(0, round(days - age_days, 2))
        r["expired"] = age_days >= days
        home = recycle_root(cfg) / str(r.get("id"))
        f = home / str(r.get("filename"))
        r["exists"] = f.is_file()
        try:
            r["size"] = f.stat().st_size if f.is_file() else 0
        except OSError:
            r["size"] = 0
        out.append(r)
    out.sort(key=lambda x: x.get("deleted_at") or 0, reverse=True)
    return out


def _unique(target: Path) -> Path:
    """A free name at `target`, adding -2, -3 … only when needed."""
    if not target.exists():
        return target
    stem, suf, parent = target.stem, target.suffix, target.parent
    n = 2
    while (parent / f"{stem}-{n}{suf}").exists():
        n += 1
    return parent / f"{stem}-{n}{suf}"


def _restore_target(cfg: dict, original: str) -> Path:
    """Where a restored file should actually go.

    Straight back to where it came from, except when its character folder has
    been renamed since. Recreating the old name would quietly split a
    character in two — half in "Michelle", half in the folder she used to
    live in — which is exactly the mess the case-insensitive matching exists
    to prevent.
    """
    from prompt_factory import layout as _layout

    import os

    p = Path(original)
    try:
        root = Path((cfg.get("paths") or {}).get("outputs") or "")
        if not root.is_absolute():
            root = Path(cfg.get("_root") or ".") / root
        root = root.resolve()
        # Compare textually, NOT via resolve(). On a case-insensitive
        # filesystem resolve() silently rewrites the stored name to whatever
        # is on disk, which hides the very rename this function exists to
        # catch. The recorded path is what we must reason about.
        rel_s = os.path.relpath(os.path.normpath(str(p)), str(root))
    except (ValueError, OSError):
        return p                       # not under outputs — leave it alone
    if rel_s.startswith(".."):
        return p
    parts = [x for x in Path(rel_s).parts if x not in (".", "")]
    if len(parts) < 2 or _layout._DAY_RE.match(parts[0]):
        return p                       # unnamed work, or nothing to remap
    who = _layout.resolve_character_name(root, parts[0])
    if not who or who == parts[0]:
        return p
    return root.joinpath(who, *parts[1:])


def restore(cfg: dict, ids: list[str]) -> dict[str, Any]:
    """Put items back where they came from.

    An existing file at the destination is never overwritten — the restored
    copy takes a -2 name instead. Losing a file to a restore would be a poor
    joke in a feature that exists to stop losing files.
    """
    wanted = set(ids or [])
    restored, errors = [], []
    with _LOCK:
        rows = _load(cfg)
        keep = []
        for r in rows:
            if r.get("id") not in wanted:
                keep.append(r)
                continue
            home = recycle_root(cfg) / str(r["id"])
            src = home / str(r["filename"])
            if not src.is_file():
                errors.append(f"{r['filename']}: already gone from the bin")
                continue
            try:
                dest = _unique(_restore_target(cfg, str(r["original_path"])))
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(dest))
                if r.get("sidecar_original") and r.get("sidecar_name"):
                    ssrc = home / str(r["sidecar_name"])
                    if ssrc.is_file():
                        sdest = _restore_target(cfg, str(r["sidecar_original"]))
                        # Follow a renamed picture, or the sidecar orphans.
                        if dest.name != r["filename"]:
                            sdest = sdest.with_name(f"{dest.stem}.json")
                        sdest.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(ssrc), str(_unique(sdest)))
                restored.append(str(dest))
                shutil.rmtree(home, ignore_errors=True)
            except Exception as exc:
                errors.append(f"{r['filename']}: {exc}")
                keep.append(r)
        _save(cfg, keep)
    return {"restored": restored, "count": len(restored), "errors": errors}


def purge(cfg: dict, ids: list[str]) -> dict[str, Any]:
    """Delete for real. Only ever inside the recycle folder."""
    wanted = set(ids or [])
    gone, errors = [], []
    root = recycle_root(cfg)
    with _LOCK:
        rows = _load(cfg)
        keep = []
        for r in rows:
            if r.get("id") not in wanted:
                keep.append(r)
                continue
            home = (root / str(r["id"])).resolve()
            try:
                # Belt and braces: never rmtree something outside the bin,
                # whatever the index claims.
                home.relative_to(root)
            except ValueError:
                errors.append(f"{r.get('filename')}: refused, outside the bin")
                keep.append(r)
                continue
            shutil.rmtree(home, ignore_errors=True)
            gone.append(str(r.get("filename")))
        _save(cfg, keep)
    return {"purged": gone, "count": len(gone), "errors": errors}


def purge_expired(cfg: dict) -> dict[str, Any]:
    """Drop anything past its keep window. Safe to call as often as you like."""
    old = [r["id"] for r in list_items(cfg) if r.get("expired")]
    if not old:
        return {"purged": [], "count": 0, "errors": []}
    return purge(cfg, old)


def empty(cfg: dict) -> dict[str, Any]:
    """Delete everything in the bin, right now."""
    return purge(cfg, [r["id"] for r in list_items(cfg)])


def stats(cfg: dict) -> dict[str, Any]:
    rows = list_items(cfg)
    return {
        "count": len(rows),
        "bytes": sum(int(r.get("size") or 0) for r in rows),
        "keep_days": keep_days(cfg),
        "expiring_soon": sum(1 for r in rows if r.get("days_left", 99) <= 1),
    }


# ── Background sweep ────────────────────────────────────────────────
#
# Expiry used to run only when someone opened the Spawning Pool. Never visit
# it and nothing ever aged out, which is a poor design for a feature whose
# whole promise is "this clears itself after a week". A quiet hourly sweep
# fixes that without being aggressive about it.
_SWEEP_EVERY = 3600
_sweeper: threading.Thread | None = None


def start_sweeper(cfg_getter, log=None) -> None:
    """Start the hourly expiry sweep. Safe to call more than once."""
    global _sweeper
    if _sweeper is not None and _sweeper.is_alive():
        return

    def _loop() -> None:
        while True:
            time.sleep(_SWEEP_EVERY)
            try:
                res = purge_expired(cfg_getter())
                if res.get("count") and log:
                    log(f"recycle: {res['count']} item(s) aged out of the pool")
            except Exception:
                pass          # a failed sweep must never take the server down

    _sweeper = threading.Thread(target=_loop, name="recycle-sweeper", daemon=True)
    _sweeper.start()
