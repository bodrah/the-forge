"""SFW/NSFW scene category taxonomy for LLM evolve guidance."""
from __future__ import annotations

import random
import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TAXONOMY = ROOT / "data" / "scene_taxonomy.yaml"
DEFAULT_STATE = ROOT / "data" / "scene_guidance.yaml"


def load_taxonomy(path: str | Path | None = None) -> dict[str, Any]:
    p = Path(path) if path else DEFAULT_TAXONOMY
    if not p.is_file():
        return {"version": 0, "categories": []}
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    data.setdefault("categories", [])
    return data


def load_guidance_state(path: str | Path | None = None) -> dict[str, Any]:
    p = Path(path) if path else DEFAULT_STATE
    if not p.is_file():
        return {
            "rating": "sfw",
            "selected_categories": [],
            "selected_subcategories": {},
            "force_nsfw_level": True,
            "default_outfit_pct": 25,
        }
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return {
        "rating": str(data.get("rating") or "sfw").lower(),
        "selected_categories": list(data.get("selected_categories") or []),
        "selected_subcategories": dict(data.get("selected_subcategories") or {}),
        "force_nsfw_level": bool(data.get("force_nsfw_level", True)),
        "default_outfit_pct": _clamp_pct(data.get("default_outfit_pct", 25)),
    }


def _clamp_pct(v: Any, default: int = 25) -> int:
    """Percent of jobs that keep the Master's own outfit (0-100)."""
    try:
        return max(0, min(100, int(round(float(v)))))
    except (TypeError, ValueError):
        return default


def save_guidance_state(state: dict[str, Any], path: str | Path | None = None) -> dict[str, Any]:
    p = Path(path) if path else DEFAULT_STATE
    p.parent.mkdir(parents=True, exist_ok=True)
    clean = {
        "rating": str(state.get("rating") or "sfw").lower(),
        "selected_categories": list(state.get("selected_categories") or []),
        "selected_subcategories": dict(state.get("selected_subcategories") or {}),
        "force_nsfw_level": bool(state.get("force_nsfw_level", True)),
        "default_outfit_pct": _clamp_pct(state.get("default_outfit_pct", 25)),
    }
    if clean["rating"] not in ("sfw", "nsfw", "both"):
        clean["rating"] = "sfw"
    p.write_text(
        yaml.safe_dump(clean, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    return clean


def _cat_allowed(cat_rating: str, mode: str) -> bool:
    cr = (cat_rating or "both").lower()
    mode = (mode or "sfw").lower()
    if mode == "both":
        return True
    if mode == "sfw":
        return cr in ("sfw", "both")
    if mode == "nsfw":
        return cr in ("nsfw", "both")
    return True


def filter_taxonomy(
    taxonomy: dict[str, Any] | None = None,
    *,
    rating: str = "sfw",
) -> list[dict[str, Any]]:
    tax = taxonomy or load_taxonomy()
    out = []
    for cat in tax.get("categories") or []:
        if not _cat_allowed(str(cat.get("rating") or "both"), rating):
            continue
        # YAML may parse bare numbers (e.g. 69) as int — always stringify for UI/LLM
        subs = [str(s) for s in (cat.get("subcategories") or [])]
        out.append(
            {
                "id": cat.get("id"),
                "label": cat.get("label") or cat.get("id"),
                "rating": cat.get("rating") or "both",
                "field_hint": cat.get("field_hint") or "",
                "subcategories": subs,
            }
        )
    return out


# category id → mutable field to fill (hard assignment for diversity)
CATEGORY_FIELD_MAP: dict[str, str] = {
    "locations": "setting",
    "actions_sfw": "action",
    "actions_nsfw": "action",
    "outfits_sfw": "outfit",
    "outfits_nsfw": "outfit",
    "poses": "pose",
    "lighting": "lighting",
    "camera": "camera",
    "power_dynamic": "extra_tags",
}


def build_llm_guidance(
    *,
    rating: str = "sfw",
    selected_categories: list[str] | None = None,
    selected_subcategories: dict[str, list[str]] | None = None,
    taxonomy: dict[str, Any] | None = None,
    picks_per_category: int = 12,
    seed: int | None = None,
    job_index: int = 0,
    force_all_selected: bool = True,
) -> dict[str, Any]:
    """
    Build structured guidance for the evolve LLM.
    When the user ticked subcategories, ALL of them are available (not a random 6).
    Also builds a per-job REQUIRED assignment so jobs diversify across the pool.
    """
    rng = random.Random(seed)
    cats = filter_taxonomy(taxonomy, rating=rating)
    sel = set(selected_categories or [])
    if sel:
        cats = [c for c in cats if c["id"] in sel]

    sub_map = selected_subcategories or {}
    guidance_blocks: list[dict[str, Any]] = []
    flat_hints: list[str] = []
    required_assignment: dict[str, str] = {}  # mutable_field → chosen subcategory label

    for cat in cats:
        cid = cat["id"]
        pool = [str(s) for s in (cat["subcategories"] or [])]
        chosen = [str(s) for s in (sub_map.get(cid) or [])]
        allowed = set(pool)
        if chosen:
            chosen = [s for s in chosen if s in allowed] or pool[:picks_per_category]
        else:
            # no user ticks → sample a broad slice (or all if small)
            if force_all_selected and len(pool) <= picks_per_category:
                chosen = list(pool)
            elif len(pool) <= picks_per_category:
                chosen = list(pool)
            else:
                chosen = rng.sample(pool, picks_per_category)

        field = CATEGORY_FIELD_MAP.get(cid) or cat.get("field_hint") or ""
        # Per-job pick: rotate through user's list so j01≠j02≠j03…
        if chosen and field:
            pick = chosen[int(job_index) % len(chosen)]
            # secondary shuffle offset by category so fields aren't locked in phase
            off = sum(ord(c) for c in cid) % max(len(chosen), 1)
            pick = chosen[(int(job_index) + off) % len(chosen)]
            # if field already taken (e.g. two action cats), append / prefer nsfw action
            if field in required_assignment and cid.endswith("_nsfw"):
                required_assignment[field] = pick
            elif field not in required_assignment:
                required_assignment[field] = pick
            elif field == "extra_tags":
                required_assignment[field] = (
                    required_assignment[field] + ", " + pick
                )

        guidance_blocks.append(
            {
                "category": cat["label"],
                "id": cid,
                "rating": cat["rating"],
                "prefer_field": field,
                "allowed_subcategories": chosen,
                "required_for_this_job": required_assignment.get(field) if field else None,
            }
        )
        for s in chosen:
            flat_hints.append(f"{cat['label']}: {s}")

    nsfw_rule = {
        "sfw": "Keep nsfw_level=sfw. No explicit sexual acts, genitals, or hardcore content.",
        "nsfw": "nsfw_level MUST be nsfw. Explicit acts allowed. Do NOT default every job to towel+bedroom.",
        "both": "Match nsfw_level to the subcategory (SFW actions stay sfw; NSFW actions set nsfw).",
    }.get((rating or "sfw").lower(), "")

    req_lines = [
        f"- {field}: {val}" for field, val in required_assignment.items()
    ]
    text = (
        f"SCENE RATING MODE: {rating}\n"
        f"{nsfw_rule}\n"
        "DIVERSITY RULE: Each job must use a DIFFERENT combination of setting/action/"
        "outfit/pose from the allowed lists. Do not collapse to one location or outfit.\n"
        "REQUIRED for THIS job (use these semantics; rewrite as danbooru tags):\n"
        + ("\n".join(req_lines) if req_lines else "- (none forced — still diversify)")
        + "\n\nFull allowed palette (pick only from these):\n"
        + "\n".join(f"- {h}" for h in flat_hints[:80])
    )

    return {
        "rating": rating,
        "blocks": guidance_blocks,
        "flat_hints": flat_hints,
        "prompt_text": text,
        "nsfw_rule": nsfw_rule,
        "required_assignment": required_assignment,
        "job_index": job_index,
    }


def apply_assignment_to_mutable(
    mutable: dict[str, Any],
    assignment: dict[str, str],
    *,
    as_tags: bool = True,
) -> dict[str, Any]:
    """
    Force mutable fields from per-job assignment so evolve cannot ignore the palette.
    Values are written as lowercase underscore tags for Illustrious.
    """
    m = dict(mutable)

    def _tagify(s: str) -> str:
        t = str(s).strip().lower()
        t = re.sub(r"[^\w\s/+]+", "", t)
        t = re.sub(r"\s+", "_", t)
        return t

    for field, val in (assignment or {}).items():
        if not val:
            continue
        if field == "extra_tags":
            # merge power-dynamic into extra_tags
            tag = _tagify(val) if as_tags else str(val)
            prev = (m.get("extra_tags") or "").strip()
            if tag and tag not in prev:
                m["extra_tags"] = f"{prev}, {tag}".strip(" ,") if prev else tag
        else:
            m[field] = _tagify(val) if as_tags else str(val)
    return m


def apply_rating_to_mutable(mutable: dict[str, Any], rating: str, *, force: bool = True) -> dict[str, Any]:
    """Optionally force nsfw_level from global rating."""
    m = dict(mutable)
    if not force:
        return m
    r = (rating or "sfw").lower()
    if r == "sfw":
        m["nsfw_level"] = "sfw"
    elif r == "nsfw":
        m["nsfw_level"] = "nsfw"
    return m
