"""Files a fresh install needs before the first picture.

data/character.yaml: Quick Conjure and The Mountain share one pipeline, and it
will not start without a locked character pack. A fresh install only has the
template (data/character.example.yaml), so make the real file from it: without
the template's LoRAs and embeddings (none of them are installed yet), and locked.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def _strip_assets(text: str) -> str:
    """Drop 'embedding:...' and '<lora:...>' entries from a comma list."""
    parts = [p.strip() for p in str(text or "").split(",")]
    keep = [p for p in parts if p and not p.lower().startswith("embedding:") and not re.match(r"^<lora:", p, re.I)]
    return ", ".join(keep)


def ensure_character_file(cfg: dict[str, Any]) -> str:
    from prompt_factory.character.pack import load_pack, lock_pack, save_pack

    raw = ((cfg.get("paths") or {}).get("character_file") or "data/character.yaml")
    path = Path(raw)
    if not path.is_absolute():
        path = ROOT / path
    if path.is_file():
        return "character.yaml is there"
    example = ROOT / "data" / "character.example.yaml"
    if not example.is_file():
        return "no character template found"
    pack = load_pack(example)
    pack["enhancers"] = _strip_assets(pack.get("enhancers", ""))
    pack = lock_pack(pack)
    path.parent.mkdir(parents=True, exist_ok=True)
    save_pack(path, pack)
    return "made data/character.yaml from the template (locked)"
