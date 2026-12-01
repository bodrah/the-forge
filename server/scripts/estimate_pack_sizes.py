"""Estimate essential vs full_ltx download sizes from manifests (bytes known)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFESTS = ROOT / "manifests"
sys.path.insert(0, str(ROOT))

from scripts.pf_build import collect_pack_items, _load_json  # type: ignore


def item_bytes(it: dict) -> int | None:
    if it.get("size_kb"):
        return int(float(it["size_kb"]) * 1024)
    if it.get("size_mb"):
        return int(float(it["size_mb"]) * 1024 * 1024)
    if it.get("size_gb"):
        return int(float(it["size_gb"]) * 1024 * 1024 * 1024)
    if it.get("size_bytes"):
        return int(it["size_bytes"])
    return None


# Known sizes for items without size fields (from prior installs / Civitai)
KNOWN_BYTES = {
    # Illustrious ckpts ~6-7GB each (typical) — leave unknown and note
    "DasiwaLTX23_dragonleapV4.gguf": int(13.3 * 1e9),  # ~12.4 GiB disk
    "ltx-2.3_text_projection_bf16.safetensors": int(2205 * 1024 * 1024),
    "gemma_3_12B_it_fp4_mixed.safetensors": int(9010 * 1024 * 1024),
    "LTX23_video_vae_bf16.safetensors": int(1385 * 1024 * 1024),
    "DaSiWa_LTX23_NSFW_Bodyphysics_Fluid_Motion_Enhancer_v01.safetensors": int(
        0.75 * 1024 * 1024 * 1024
    ),
    "LTX2.3_Multi_step_video_reasoning_V0.1.safetensors": int(0.63 * 1024 * 1024 * 1024),
    "ltx-2.3-22b-distilled-lora-384.safetensors": int(7.08 * 1024 * 1024 * 1024),
    "Anime_Detailer.safetensors": 405031516,
    "Hyperrealistic_illustrious.safetensors": 456525188,
    "eye_focus_illus.safetensors": 228459964,
    "lazypos.safetensors": int(176.15 * 1024),
    "lazyneg.safetensors": int(336.15 * 1024),
    "WaiIL25PosC.safetensors": 196760,
}


def pack_stats(tier: str, tiers_doc: dict) -> dict:
    items = collect_pack_items(tier, tiers_doc)
    total = 0
    known = 0
    unknown = []
    by_cat: dict[str, int] = {}
    seen = set()
    unique = []
    for it in items:
        key = (it.get("subdir"), it.get("filename") or it.get("id") or it.get("url"))
        if key in seen:
            continue
        seen.add(key)
        unique.append(it)
        fn = it.get("filename") or ""
        b = item_bytes(it)
        if b is None and fn in KNOWN_BYTES:
            b = KNOWN_BYTES[fn]
        if b is None:
            # try id
            b = KNOWN_BYTES.get(it.get("id") or "")
        cat = it.get("category") or (it.get("subdir") or "other").split("/")[0]
        if b is not None:
            total += b
            known += 1
            by_cat[cat] = by_cat.get(cat, 0) + b
        else:
            unknown.append(it.get("name") or it.get("filename") or it.get("id"))
    return {
        "tier": tier,
        "items": len(unique),
        "known_size_items": known,
        "unknown_items": unknown,
        "total_bytes": total,
        "total_gb": round(total / (1024**3), 2),
        "total_gb_decimal": round(total / 1e9, 2),
        "by_category_gb": {k: round(v / (1024**3), 2) for k, v in sorted(by_cat.items())},
    }


def main() -> None:
    tiers = _load_json(MANIFESTS / "tiers.json")
    for t in ("demo", "essential", "full_ltx"):
        s = pack_stats(t, tiers)
        print(f"\n=== {t} ===")
        print(f"  items: {s['items']} (sized: {s['known_size_items']})")
        print(f"  total: {s['total_gb']} GiB  (~{s['total_gb_decimal']} GB decimal)")
        print(f"  by cat: {s['by_category_gb']}")
        if s["unknown_items"]:
            print(f"  UNKNOWN size ({len(s['unknown_items'])}):")
            for u in s["unknown_items"][:20]:
                print(f"    - {u}")
    # Write JSON for build
    out = {
        t: pack_stats(t, tiers)
        for t in ("demo", "essential", "full_ltx")
    }
    path = MANIFESTS / "pack_size_estimates.json"
    path.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    print(f"\nwrote {path}")


if __name__ == "__main__":
    main()
