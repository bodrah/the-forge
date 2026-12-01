"""Profile registry + VRAM-aware filtering (outline §1–3)."""
from __future__ import annotations

from typing import Any

from prompt_factory.profiles.anim import ltx as anim_ltx
from prompt_factory.profiles.image import anima, fluxkrea2, illustrious, krea2

IMAGE_PROFILES: dict[str, dict[str, Any]] = {
    illustrious.PROFILE["id"]: illustrious.PROFILE,
    anima.PROFILE["id"]: anima.PROFILE,
    fluxkrea2.PROFILE["id"]: fluxkrea2.PROFILE,
    krea2.PROFILE["id"]: krea2.PROFILE,
}

# Animation: LTX 2.3 only (MiniMax H3 not shipped in PF).
ANIM_BACKENDS: dict[str, dict[str, Any]] = {
    anim_ltx.BACKEND["id"]: anim_ltx.BACKEND,
}


def get_image_profile(pid: str) -> dict[str, Any] | None:
    return IMAGE_PROFILES.get((pid or "").lower())


def get_anim_backend(bid: str) -> dict[str, Any] | None:
    return ANIM_BACKENDS.get((bid or "").lower())


def list_image_for_vram(vram_gb: float) -> list[dict[str, Any]]:
    out = []
    for p in IMAGE_PROFILES.values():
        min_v = float(p.get("min_vram_gb") or 0)
        rec = float(p.get("recommended_vram_gb") or min_v)
        row = dict(p)
        row["available"] = vram_gb <= 0 or vram_gb >= min_v
        row["comfortable"] = vram_gb <= 0 or vram_gb >= rec
        out.append(row)
    return sorted(out, key=lambda x: x.get("min_vram_gb") or 0)


def list_anim_for_vram(vram_gb: float) -> list[dict[str, Any]]:
    out = []
    for b in ANIM_BACKENDS.values():
        min_v = float(b.get("min_vram_gb") or 0)
        row = dict(b)
        row["available"] = vram_gb <= 0 or vram_gb >= min_v
        # quant recommendation by VRAM
        quants = b.get("quants") or {}
        pick = None
        for thr in sorted((float(k) for k in quants.keys()), reverse=True):
            if vram_gb >= thr:
                pick = quants[str(int(thr)) if str(int(thr)) in quants else str(thr)]
                # keys may be int-like strings
                break
        if pick is None and quants:
            # lowest threshold
            k = min(quants.keys(), key=lambda x: float(x))
            pick = quants[k]
            if vram_gb > 0 and vram_gb < min_v:
                row["available"] = False
        row["recommended_quant"] = pick
        out.append(row)
    return sorted(out, key=lambda x: x.get("min_vram_gb") or 0)
