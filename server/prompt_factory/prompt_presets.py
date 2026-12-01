"""Named, switchable system prompts.

There used to be exactly one prompt of each kind, living in a text file at the
project root with no way to see or change it from the app:

    muse_system_prompt.txt    -> the vision model that writes LTX motion prompts
    evolve_system_prompt.txt  -> the model that writes still-image scenes

One file means one style. Anyone whose art does not look like the author's got
the author's prompt anyway, and switching between two looks meant editing a
file by hand and restarting.

Now each kind holds a LIST of named presets with one marked active. The store
is a single JSON file so it is easy to back up, diff, and hand-edit if it ever
comes to that.

    data/prompt_presets.json
    {
      "vision": {"active": "<preset id>", "presets": [ {...}, {...} ]},
      "still":  {"active": "<preset id>", "presets": [ {...} ]}
    }

A preset is: id, name, body, builtin, created_at, updated_at.

Seeding on first run brings in whatever was in the old text files, so nothing
anyone had is lost. Only those ship — every other preset belongs to whoever
made it and lives in this store, which is gitignored. `builtin` only records
where a preset came from; it locks nothing.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
KINDS = ("vision", "still")
_LOCK = threading.Lock()


def store_path(cfg: dict | None = None) -> Path:
    root = Path((cfg or {}).get("_root") or ROOT)
    return root / "data" / "prompt_presets.json"


def slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(name or "").strip().lower()).strip("-")
    return s or "preset"


def _now() -> float:
    return time.time()


def _blank() -> dict[str, Any]:
    return {k: {"active": "", "presets": []} for k in KINDS}


def _read(cfg: dict | None) -> dict[str, Any]:
    p = store_path(cfg)
    if not p.is_file():
        return _blank()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        # A corrupt store must not wipe the prompts. Fall back to empty and let
        # the seed put the built-ins back.
        return _blank()
    out = _blank()
    for k in KINDS:
        sec = data.get(k) or {}
        out[k] = {
            "active": str(sec.get("active") or ""),
            "presets": [x for x in (sec.get("presets") or []) if isinstance(x, dict)],
        }
    return out


def _write(cfg: dict | None, data: dict[str, Any]) -> None:
    p = store_path(cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)          # atomic: a crash mid-write cannot truncate the store


# ── built-ins ────────────────────────────────────────────────────────
#
# ONLY the two prompts that shipped before this existed. Anything else is the
# user's own and lives in their store, never in this file — a personal style
# prompt is not something to ship to strangers, and data/prompt_presets.json
# is gitignored for the same reason.


# A neutral starting point for a fresh install that has no legacy files. Kept
# deliberately plain: a shipped default should not impose anyone's style.
_FALLBACK_VISION = (
    "You write motion prompts for image-to-video from a still frame. Describe "
    "only physical movement that the frame implies — body, hands, hair, "
    "clothing, camera. Animate only people who actually appear. Faces and "
    "identity never change. Chain three to five continuous actions. One "
    "paragraph, two to four sentences. Output nothing else."
)
_FALLBACK_STILL = (
    "You write image-generation scene descriptions. Describe only the scene: "
    "where the subject is, what they are doing, their pose, their outfit, the "
    "mood and lighting. Identity and style are supplied elsewhere. One "
    "location. Concrete detail beats vague adjectives. Output JSON only."
)


def _legacy_text(filename: str, cfg: dict | None) -> str:
    """Whatever was in the old root-level prompt file, if it is still there."""
    p = Path((cfg or {}).get("_root") or ROOT) / filename
    try:
        if p.is_file():
            return p.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    return ""


def _seed(cfg: dict | None) -> dict[str, Any]:
    """Build the starting store from the old prompt files, and nothing else."""
    data = _blank()

    motion_legacy = _legacy_text("muse_system_prompt.txt", cfg)
    still_legacy = _legacy_text("evolve_system_prompt.txt", cfg)

    def mk(name: str, body: str) -> dict[str, Any]:
        return {
            "id": slugify(name), "name": name, "body": body.strip(),
            "builtin": True, "created_at": _now(), "updated_at": _now(),
        }

    # Named, not discarded — this is what every render used until now.
    vision = [mk("Realistic Motion (original)", motion_legacy)] if motion_legacy else []
    if not vision:
        vision = [mk("Realistic Motion (original)", _FALLBACK_VISION)]
    data["vision"]["presets"] = vision
    data["vision"]["active"] = vision[0]["id"]

    still = [mk("Scene Only (original)", still_legacy)] if still_legacy else []
    if not still:
        still = [mk("Scene Only (original)", _FALLBACK_STILL)]
    data["still"]["presets"] = still
    data["still"]["active"] = still[0]["id"]
    return data


def ensure_seeded(cfg: dict | None = None) -> dict[str, Any]:
    """Create the store on first run. Never overwrites an existing one."""
    with _LOCK:
        p = store_path(cfg)
        if p.is_file():
            return _read(cfg)
        data = _seed(cfg)
        _write(cfg, data)
        return data


# ── reading ──────────────────────────────────────────────────────────

def list_presets(cfg: dict | None = None, kind: str | None = None) -> dict[str, Any]:
    data = ensure_seeded(cfg)
    if kind:
        if kind not in KINDS:
            raise ValueError(f"unknown kind: {kind}")
        return {kind: data[kind]}
    return data


def active_prefix(cfg: dict | None, kind: str) -> str:
    """The opener of the active preset ("" when it has none)."""
    if kind not in KINDS:
        return ""
    sec = ensure_seeded(cfg)[kind]
    for p in sec["presets"]:
        if p.get("id") == sec.get("active"):
            return str(p.get("prefix") or "").strip()
    return ""


def active_body(cfg: dict | None, kind: str, fallback: str = "") -> str:
    """The text of the active preset — what the model is actually sent.

    Falls back to the first preset, then to `fallback`, so a store that has
    been emptied or hand-edited badly still produces a usable prompt rather
    than sending the model nothing.
    """
    if kind not in KINDS:
        return fallback
    data = ensure_seeded(cfg)
    sec = data[kind]
    for p in sec["presets"]:
        if p.get("id") == sec.get("active"):
            body = str(p.get("body") or "").strip()
            if body:
                return body
    for p in sec["presets"]:
        body = str(p.get("body") or "").strip()
        if body:
            return body
    return fallback


# ── writing ──────────────────────────────────────────────────────────

def _unique_id(sec: dict[str, Any], want: str, *, skip: str = "") -> str:
    taken = {p.get("id") for p in sec["presets"] if p.get("id") != skip}
    base, n = want, 2
    while want in taken:
        want = f"{base}-{n}"
        n += 1
    return want


def save_preset(cfg: dict | None, kind: str, *, name: str, body: str,
                preset_id: str = "", prefix: str | None = None) -> dict[str, Any]:
    """Create a preset, or update one when preset_id is given.

    `prefix` is words the Forge puts at the very FRONT of every prompt this style writes, whatever the model does
    (a model told to open with a phrase often drops it, or puts it in the middle). None = leave it as it is,
    "" = remove it."""
    if kind not in KINDS:
        raise ValueError(f"unknown kind: {kind}")
    name = str(name or "").strip()
    if not name:
        raise ValueError("a preset needs a name")
    body = str(body or "").strip()
    if not body:
        raise ValueError("a preset needs some text")

    with _LOCK:
        data = _read(cfg) if store_path(cfg).is_file() else _seed(cfg)
        sec = data[kind]
        if preset_id:
            for p in sec["presets"]:
                if p.get("id") == preset_id:
                    p["name"] = name
                    p["body"] = body
                    if prefix is not None:
                        if str(prefix).strip():
                            p["prefix"] = str(prefix).strip()
                        else:
                            p.pop("prefix", None)
                    p["updated_at"] = _now()
                    _write(cfg, data)
                    return p
            raise KeyError(f"no such preset: {preset_id}")
        row = {
            "id": _unique_id(sec, slugify(name)), "name": name, "body": body,
            "builtin": False, "created_at": _now(), "updated_at": _now(),
        }
        if prefix is not None and str(prefix).strip():
            row["prefix"] = str(prefix).strip()
        sec["presets"].append(row)
        if not sec.get("active"):
            sec["active"] = row["id"]
        _write(cfg, data)
        return row


def delete_preset(cfg: dict | None, kind: str, preset_id: str) -> dict[str, Any]:
    """Remove a preset. Refuses to leave a kind with nothing in it."""
    if kind not in KINDS:
        raise ValueError(f"unknown kind: {kind}")
    with _LOCK:
        data = _read(cfg)
        sec = data[kind]
        if len(sec["presets"]) <= 1:
            raise ValueError("that is the last prompt — add another before deleting this one")
        keep = [p for p in sec["presets"] if p.get("id") != preset_id]
        if len(keep) == len(sec["presets"]):
            raise KeyError(f"no such preset: {preset_id}")
        sec["presets"] = keep
        # Deleting the active one must not leave nothing selected.
        if sec.get("active") == preset_id:
            sec["active"] = keep[0]["id"]
        _write(cfg, data)
        return {"deleted": preset_id, "active": sec["active"]}


def set_active(cfg: dict | None, kind: str, preset_id: str) -> dict[str, Any]:
    if kind not in KINDS:
        raise ValueError(f"unknown kind: {kind}")
    with _LOCK:
        data = _read(cfg)
        sec = data[kind]
        if not any(p.get("id") == preset_id for p in sec["presets"]):
            raise KeyError(f"no such preset: {preset_id}")
        sec["active"] = preset_id
        _write(cfg, data)
        return {"kind": kind, "active": preset_id}


def duplicate_preset(cfg: dict | None, kind: str, preset_id: str) -> dict[str, Any]:
    """Copy a preset so a built-in can be used as a starting point."""
    data = list_presets(cfg, kind)[kind]
    src = next((p for p in data["presets"] if p.get("id") == preset_id), None)
    if not src:
        raise KeyError(f"no such preset: {preset_id}")
    return save_preset(cfg, kind, name=f"{src['name']} copy", body=src["body"], prefix=src.get("prefix") or "")
