"""Character pack: editable → locked → unlock after round."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

EDITABLE = "editable"
LOCKED = "locked"

# Core blocks always present; optional body/species blocks if set in character.yaml
BLOCK_KEYS = (
    "enhancers",
    "quality",
    "character",
    "species_details",  # optional (anthro / fur / wings / etc.)
    "eyes",
    "hair",
    "face",
    "negative_base",
)
# Optional extras preserved on save when present
OPTIONAL_BLOCK_KEYS = (
    "species_details",
    "outfit",  # static wardrobe; mutable outfit still fills {outfit} if empty
    "pose",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_pack(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(p)
    with p.open(encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    data.setdefault("state", EDITABLE)
    data.setdefault("revision", 0)
    data.setdefault("locked_at", None)
    data.setdefault("deny_tags", [])
    for k in BLOCK_KEYS:
        data.setdefault(k, "")
    return data


def save_pack(path: str | Path, pack: dict[str, Any]) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    # stable key order for humans
    ordered = {
        "state": pack.get("state", EDITABLE),
        "revision": int(pack.get("revision", 0)),
        "locked_at": pack.get("locked_at"),
        "display_name": pack.get("display_name") or "Character",
        "enhancers": pack.get("enhancers", ""),
        "quality": pack.get("quality", ""),
        "character": pack.get("character", ""),
        "species_details": pack.get("species_details", ""),
        "eyes": pack.get("eyes", ""),
        "hair": pack.get("hair", ""),
        "face": pack.get("face", ""),
        "negative_base": pack.get("negative_base", ""),
        "deny_tags": pack.get("deny_tags") or [],
    }
    # Keep optional body blocks if author set them
    for k in OPTIONAL_BLOCK_KEYS:
        if pack.get(k) and k not in ordered:
            ordered[k] = pack.get(k)
        elif k in pack and k not in ("species_details",):
            ordered[k] = pack.get(k, "")
    # Drop empty optional species_details to keep yaml clean for human packs
    if not str(ordered.get("species_details") or "").strip():
        ordered.pop("species_details", None)
    with p.open("w", encoding="utf-8") as f:
        yaml.safe_dump(ordered, f, allow_unicode=True, sort_keys=False, width=100)


def is_locked(pack: dict[str, Any]) -> bool:
    return str(pack.get("state", EDITABLE)).lower() == LOCKED


def lock_pack(pack: dict[str, Any]) -> dict[str, Any]:
    """Freeze current blocks and bump revision."""
    out = deepcopy(pack)
    out["state"] = LOCKED
    out["revision"] = int(out.get("revision", 0)) + 1
    out["locked_at"] = _now()
    return out


def unlock_pack(pack: dict[str, Any]) -> dict[str, Any]:
    """Allow editing after a completed round (revision unchanged until next lock)."""
    out = deepcopy(pack)
    out["state"] = EDITABLE
    # keep revision / locked_at as last-locked snapshot identity
    return out


def require_locked(pack: dict[str, Any]) -> None:
    if not is_locked(pack):
        raise RuntimeError(
            "Character pack is EDITABLE. Lock it before starting a round "
            "(CLI: character lock)."
        )


def snapshot_blocks(pack: dict[str, Any]) -> dict[str, str]:
    keys = list(BLOCK_KEYS) + [k for k in OPTIONAL_BLOCK_KEYS if k not in BLOCK_KEYS]
    out = {k: _clean_block(pack.get(k, "")) for k in keys}
    return out


def _clean_block(text: str) -> str:
    if not text:
        return ""
    # collapse whitespace/newlines to single spaces for stitch
    return " ".join(str(text).replace("\n", " ").split())
