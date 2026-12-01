"""Family-tagging for LoRA/checkpoint compatibility (outline §1 + §4).

Anima is a hard gate — SDXL/Illustrious LoRAs must never be offered for Anima.
"""
from __future__ import annotations

from typing import Any


# CivitAI baseModel strings → PF family tags
_BASE_TO_FAMILY: list[tuple[str, str]] = [
    ("illustrious", "illustrious"),
    ("noobai", "illustrious"),
    ("pony", "illustrious"),  # often used with Illustrious hybrid stacks; UI can re-filter
    ("sdxl", "illustrious"),
    ("sd 1.", "sd15"),
    ("krea 2", "krea2"),      # the Krea 2 model: lives in diffusion_models/, not in the Flux folders
    ("krea2", "krea2"),
    ("flux", "fluxkrea2"),
    ("anima", "anima"),
    ("ltxv", "ltx"),
    ("ltx", "ltx"),
]


def family_for_base_model(base_model: str | None) -> str:
    bm = (base_model or "").strip().lower()
    if not bm:
        return "other"
    for needle, fam in _BASE_TO_FAMILY:
        if needle in bm:
            return fam
    return "other"


def filter_by_family(
    items: list[dict[str, Any]],
    family: str | None,
    *,
    hard_gate: bool = True,
) -> list[dict[str, Any]]:
    """Filter catalog rows by family tag.

    hard_gate=True: Anima only sees anima-tagged items (architectural boundary).
    """
    if not family:
        return items
    fam = family.lower()
    out = []
    for it in items:
        f = (it.get("family") or family_for_base_model(it.get("base_model"))).lower()
        it = dict(it)
        it["family"] = f
        if fam == "anima" and hard_gate:
            if f == "anima":
                out.append(it)
            continue
        if fam == "fluxkrea2":
            if f in ("fluxkrea2", "flux"):
                out.append(it)
            continue
        if fam == "illustrious":
            if f in ("illustrious", "sdxl", "pony"):
                out.append(it)
            continue
        if f == fam or fam == "all":
            out.append(it)
    return out


# Hard incompatible pairs (for UI greying)
INCOMPATIBLE = {
    ("anima", "illustrious"),
    ("anima", "sdxl"),
    ("anima", "pony"),
    ("anima", "fluxkrea2"),
    ("illustrious", "anima"),
    ("illustrious", "fluxkrea2"),
    ("fluxkrea2", "anima"),
    ("fluxkrea2", "illustrious"),
}


def is_compatible(model_family: str, lora_family: str) -> bool:
    a, b = model_family.lower(), lora_family.lower()
    if a == b:
        return True
    if (a, b) in INCOMPATIBLE:
        return False
    # illustrious accepts sdxl/pony loosely
    if a == "illustrious" and b in ("sdxl", "pony", "illustrious"):
        return True
    if a == "fluxkrea2" and b in ("flux", "fluxkrea2"):
        return True
    return False
