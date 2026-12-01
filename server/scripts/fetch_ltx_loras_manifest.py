"""Fetch LTX 2.3 LoRAs from Civitai and write manifests/loras_ltx.json + links md.

Search: types=LORA query=ltx 2.3 (also targeted names for essential locked stack).
"""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFESTS = ROOT / "manifests"
OUT_JSON = MANIFESTS / "loras_ltx.json"
OUT_MD = MANIFESTS / "loras_ltx_links.md"
ESSENTIAL = MANIFESTS / "essential_ltx.json"

SEARCH_URL = "https://civitai.com/api/v1/models"
SOURCE_PAGE = (
    "https://civitai.red/search/models?modelType=LORA&sortBy=models_v9&query=ltx%202.3"
)

# Filenames expected by PF locked stack / 9in1 (match essential_ltx + config)
# Known-good pins (verified against Civitai/HF) — search is fallback only.
ESSENTIAL_MATCH = [
    {
        "id": "bodyphysics",
        "filename": "DaSiWa_LTX23_NSFW_Bodyphysics_Fluid_Motion_Enhancer_v01.safetensors",
        "name_hints": [
            "bodyphysics",
            "body physics",
            "fluid motion",
            "dasiwa",
            "nsfw_body",
        ],
        "essential": True,
        "required": True,
        "description": "Locked motion / body physics enhancer.",
        # NSFW Body Physics Fluid Motion Enhancer | Lora | LTX2.3
        "pin": {
            "model_id": 2668916,
            "version_id": 2996907,
            "file_id": 2878614,
            "size_kb": 786536.0625,
            "creator": "Darksidewalker",
            "model_name": "NSFW Body Physics Fluid Motion Enhancer | Lora | LTX2.3",
            "source": "civitai",
        },
    },
    {
        "id": "multi_step_reasoning",
        "filename": "LTX2.3_Multi_step_video_reasoning_V0.1.safetensors",
        "name_hints": [
            "multi_step",
            "multi-step",
            "video reasoning",
            "reasoning",
        ],
        "essential": True,
        "required": True,
        "description": "Locked multi-step video reasoning.",
        # LTX 2.3 - Multi Step Video Reasoning lora VBVR
        "pin": {
            "model_id": 2610321,
            "version_id": 2930993,
            "file_id": 2809930,
            "size_kb": 658446.875,
            "creator": "MisticRain69",
            "model_name": "LTX 2.3 - Multi Step Video Reasoning lora VBVR",
            "source": "civitai",
        },
    },
    {
        "id": "distilled_384",
        "filename": "ltx-2.3-22b-distilled-lora-384.safetensors",
        "name_hints": [
            "distilled-lora-384",
            "distilled lora 384",
            "22b-distilled",
            "distilled-lora",
        ],
        "essential": False,
        "required": False,
        "description": "Official Lightricks distilled few-step LoRA (9in1 ManualSigmas path, ~7 GB).",
        # Not reliably named on Civitai — pin HuggingFace official release
        "pin": {
            "model_id": None,
            "version_id": None,
            "file_id": None,
            "size_kb": 7.08 * 1024 * 1024,  # ~7.08 GB observed on disk
            "creator": "Lightricks",
            "model_name": "LTX-2.3 distilled-lora-384 (official)",
            "source": "huggingface",
            "hf_repo": "Lightricks/LTX-2.3",
            "hf_file": "ltx-2.3-22b-distilled-lora-384.safetensors",
            "url": "https://huggingface.co/Lightricks/LTX-2.3/resolve/main/ltx-2.3-22b-distilled-lora-384.safetensors",
            "page": "https://huggingface.co/Lightricks/LTX-2.3",
            "alt_civitai": {
                "model_id": 2781695,
                "version_id": 3132954,
                "file_id": 3013602,
                "filename": "ltx-2.3-22b-distilled-lora-1.1_fro90_ceil72_condsafe.safetensors",
                "notes": "Smaller community distill (~0.62 GB) — config.example distilled_lora; not the 384 file",
            },
        },
    },
]

EXTRA_QUERIES = [
    "ltx 2.3",
    "LTX2.3",
    "LTXV 2.3",
    "DaSiWa LTX Bodyphysics",
    "LTX Multi step video reasoning",
    "ltx distilled lora 384",
    "LTX2.3 bodyphysics",
]


def fetch_json(url: str, timeout: int = 60) -> dict:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "PromptFactory-LTX-LoraManifest/1.0",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def is_ltx23_base(bases: list | None, version_base: str | None = None) -> bool:
    blob = " ".join(bases or [])
    if version_base:
        blob = f"{blob} {version_base}"
    b = blob.lower().replace(" ", "")
    # Accept LTXV 2.3 / LTX 2.3 / LTXV2.3 — exclude pure LTXV2 / 2.0 only if no 2.3
    if "2.3" in blob.lower() or "2_3" in b:
        return True
    if "ltxv2" in b and "2.3" not in blob.lower():
        # LTXV2 alone often means 2.0 — still include if name says 2.3
        return False
    return "ltx" in b and "2.3" in blob.lower()


def version_primary_file(v: dict) -> dict | None:
    files = v.get("files") or []
    for f in files:
        if f.get("primary"):
            return f
    return files[0] if files else None


def item_from_model_version(
    model: dict,
    version: dict,
    *,
    essential: bool = False,
    required: bool = False,
    recommended: bool = True,
    forced_id: str | None = None,
    forced_filename: str | None = None,
    description: str | None = None,
) -> dict | None:
    f = version_primary_file(version)
    if not f:
        return None
    fname = forced_filename or f.get("name") or "unknown.safetensors"
    vid = version.get("id")
    fid = f.get("id")
    mid = model.get("id")
    size_kb = float(f.get("sizeKB") or 0)
    size_gb = round(size_kb / (1024 * 1024), 3) if size_kb else None
    size_mb = round(size_kb / 1024, 3) if size_kb else None
    slug_id = forced_id or f"ltx_{mid}_{vid}_{fid}"
    red = f"https://civitai.red/api/download/models/{vid}"
    if fid:
        red += f"?fileId={fid}"
    trained = version.get("trainedWords") or []
    return {
        "id": slug_id,
        "model_id": mid,
        "model_name": model.get("name"),
        "creator": (model.get("creator") or {}).get("username"),
        "type": model.get("type") or "LORA",
        "version_id": vid,
        "version_name": version.get("name"),
        "base_model": version.get("baseModel") or (model.get("baseModels") or [None])[0],
        "file_id": fid,
        "filename": fname,
        "size_kb": size_kb,
        "size_mb": size_mb,
        "size_gb": size_gb,
        "download_url": f"https://civitai.com/api/download/models/{vid}",
        "download_url_red": red,
        "url": red,
        "page": f"https://civitai.red/models/{mid}?modelVersionId={vid}",
        "subdir": "loras/LTX-2.3",
        "trained_words": trained,
        "download_count": (version.get("stats") or {}).get("downloadCount")
        or (model.get("stats") or {}).get("downloadCount"),
        "thumbs_up": (version.get("stats") or {}).get("thumbsUpCount")
        or (model.get("stats") or {}).get("thumbsUpCount"),
        "required": required,
        "essential": essential,
        "recommended": recommended,
        "description": description
        or (model.get("name") or "")[:200],
        "notes": f"version={version.get('name')} base={version.get('baseModel')}",
    }


def score_match(text: str, hints: list[str]) -> int:
    t = text.lower()
    score = 0
    for h in hints:
        if h.lower() in t:
            score += 2 if len(h) > 8 else 1
    return score


def search_models(query: str, *, limit: int = 100, nsfw: bool = True) -> list[dict]:
    params = {
        "types": "LORA",
        "query": query,
        "limit": str(limit),
        "sort": "Highest Rated",
        "nsfw": "true" if nsfw else "false",
    }
    url = SEARCH_URL + "?" + urllib.parse.urlencode(params)
    data = fetch_json(url)
    return data.get("items") or []


def fetch_model(model_id: int) -> dict:
    return fetch_json(f"{SEARCH_URL}/{model_id}")


def collect_all() -> list[dict]:
    by_mid: dict[int, dict] = {}
    for q in EXTRA_QUERIES:
        try:
            items = search_models(q, limit=100)
        except Exception as e:
            print(f"search failed q={q!r}: {e}")
            continue
        print(f"query={q!r} -> {len(items)} models")
        for m in items:
            mid = m.get("id")
            if mid is not None:
                by_mid[mid] = m
    return list(by_mid.values())


def pick_ltx23_versions(model: dict) -> list[dict]:
    out = []
    bases = model.get("baseModels") or []
    for v in model.get("modelVersions") or []:
        vb = v.get("baseModel") or ""
        name = f"{model.get('name','')} {v.get('name','')}"
        # Prefer versions tagged 2.3; also accept if model is LTX and name has 2.3
        if is_ltx23_base(bases, vb) or "2.3" in name.lower() or "2.3" in vb:
            out.append(v)
        elif "ltx" in vb.lower() and "2.0" not in vb and "2" in vb:
            # LTXV2 ambiguous — include latest if model name has 2.3
            if "2.3" in (model.get("name") or "").lower():
                out.append(v)
    # If nothing matched but model is LTX-related, take first version
    if not out:
        name = (model.get("name") or "").lower()
        if "ltx" in name and "2.3" in name:
            vers = model.get("modelVersions") or []
            if vers:
                out.append(vers[0])
    return out


def item_from_pin(ess: dict) -> dict:
    """Build essential item from hard-coded pin (Civitai or HuggingFace)."""
    pin = ess["pin"]
    fname = ess["filename"]
    size_kb = float(pin.get("size_kb") or 0)
    size_gb = round(size_kb / (1024 * 1024), 3) if size_kb else None
    size_mb = round(size_kb / 1024, 3) if size_kb else None
    source = pin.get("source") or "civitai"
    if source == "huggingface":
        url = pin.get("url") or (
            f"https://huggingface.co/{pin['hf_repo']}/resolve/main/{pin.get('hf_file') or fname}"
        )
        page = pin.get("page") or f"https://huggingface.co/{pin.get('hf_repo')}"
        item = {
            "id": ess["id"],
            "model_id": pin.get("model_id"),
            "model_name": pin.get("model_name"),
            "creator": pin.get("creator"),
            "type": "LORA",
            "version_id": pin.get("version_id"),
            "version_name": pin.get("hf_file") or fname,
            "base_model": "LTXV 2.3",
            "file_id": pin.get("file_id"),
            "filename": fname,
            "size_kb": size_kb,
            "size_mb": size_mb,
            "size_gb": size_gb,
            "download_url": url,
            "download_url_red": url,
            "url": url,
            "page": page,
            "subdir": "loras/LTX-2.3",
            "trained_words": [],
            "source": "huggingface",
            "hf_repo": pin.get("hf_repo"),
            "required": ess["required"],
            "essential": ess["essential"],
            "recommended": True,
            "description": ess["description"],
            "notes": "Official Lightricks HF release",
            "name": Path(fname).stem,
        }
        if pin.get("alt_civitai"):
            alt = pin["alt_civitai"]
            vid, fid = alt["version_id"], alt["file_id"]
            item["alt_download"] = {
                "filename": alt["filename"],
                "url": f"https://civitai.red/api/download/models/{vid}?fileId={fid}",
                "page": f"https://civitai.red/models/{alt['model_id']}?modelVersionId={vid}",
                "notes": alt.get("notes"),
            }
        return item

    mid, vid, fid = pin["model_id"], pin["version_id"], pin["file_id"]
    red = f"https://civitai.red/api/download/models/{vid}?fileId={fid}"
    return {
        "id": ess["id"],
        "model_id": mid,
        "model_name": pin.get("model_name"),
        "creator": pin.get("creator"),
        "type": "LORA",
        "version_id": vid,
        "version_name": pin.get("version_name"),
        "base_model": "LTXV 2.3",
        "file_id": fid,
        "filename": fname,
        "size_kb": size_kb,
        "size_mb": size_mb,
        "size_gb": size_gb,
        "download_url": f"https://civitai.com/api/download/models/{vid}",
        "download_url_red": red,
        "url": red,
        "page": f"https://civitai.red/models/{mid}?modelVersionId={vid}",
        "subdir": "loras/LTX-2.3",
        "trained_words": pin.get("trained_words") or [],
        "source": "civitai",
        "required": ess["required"],
        "essential": ess["essential"],
        "recommended": True,
        "description": ess["description"],
        "notes": f"pinned model {mid} v{vid}",
        "name": Path(fname).stem,
    }


def match_essential(models: list[dict]) -> dict[str, dict]:
    """Map essential id -> item dict. Prefer hard pins; fall back to search."""
    result: dict[str, dict] = {}
    for ess in ESSENTIAL_MATCH:
        if ess.get("pin"):
            item = item_from_pin(ess)
            result[ess["id"]] = item
            print(f"  pinned {ess['id']}: {item.get('url')}")
            continue

        # Fallback search path (no pin)
        best = None
        best_sc = 0
        for m in models:
            text = " ".join(
                [
                    m.get("name") or "",
                    (m.get("creator") or {}).get("username") or "",
                    " ".join(m.get("tags") or []),
                ]
            )
            for v in m.get("modelVersions") or []:
                f = version_primary_file(v)
                if not f:
                    continue
                vtext = f"{text} {v.get('name') or ''} {f.get('name') or ''}"
                sc = score_match(vtext, ess["name_hints"])
                fn = (f.get("name") or "").lower()
                if ess["filename"].lower() in fn:
                    sc += 20
                if sc > best_sc:
                    best_sc = sc
                    best = (m, v, f)
        if best and best_sc >= 3:
            m, v, f = best
            item = item_from_model_version(
                m,
                v,
                essential=ess["essential"],
                required=ess["required"],
                recommended=True,
                forced_id=ess["id"],
                forced_filename=ess["filename"],
                description=ess["description"],
            )
            if item:
                item["name"] = Path(ess["filename"]).stem
                result[ess["id"]] = item
                print(f"  search-hit {ess['id']} score={best_sc} {item.get('url')}")
                continue
        print(f"WARNING: essential not found: {ess['id']}")
        result[ess["id"]] = {
            "id": ess["id"],
            "name": Path(ess["filename"]).stem,
            "description": ess["description"],
            "filename": ess["filename"],
            "subdir": "loras/LTX-2.3",
            "url": None,
            "essential": ess["essential"],
            "required": ess["required"],
            "recommended": True,
            "notes": "URL not resolved",
        }
    return result


def build_catalog_items(models: list[dict], essential_ids: set[str]) -> list[dict]:
    items = []
    seen_files: set[tuple[int, int]] = set()  # model_id, version_id
    for m in models:
        versions = pick_ltx23_versions(m)
        if not versions:
            continue
        # One entry per model: latest LTX 2.3 version (first in list is usually newest)
        v = versions[0]
        mid, vid = m.get("id"), v.get("id")
        if (mid, vid) in seen_files:
            continue
        seen_files.add((mid, vid))
        item = item_from_model_version(m, v, essential=False, required=False, recommended=True)
        if not item:
            continue
        # Skip if this is the same file as an essential (by version id)
        if any(
            item.get("version_id") == e.get("version_id")
            for e in []  # filled later
        ):
            pass
        items.append(item)
    # Sort by thumbs / downloads
    items.sort(
        key=lambda x: (x.get("thumbs_up") or 0, x.get("download_count") or 0),
        reverse=True,
    )
    return items


def update_essential_ltx(ess_map: dict[str, dict]) -> None:
    if not ESSENTIAL.exists():
        return
    data = json.loads(ESSENTIAL.read_text(encoding="utf-8"))
    id_map = {
        "ltx_lora_bodyphysics": "bodyphysics",
        "ltx_lora_reasoning": "multi_step_reasoning",
        "ltx_lora_distilled": "distilled_384",
    }
    for item in data.get("items") or []:
        key = id_map.get(item.get("id"))
        if not key:
            continue
        src = ess_map.get(key)
        if not src:
            continue
        if src.get("url"):
            item["url"] = src["url"]
        if src.get("page"):
            item["page"] = src["page"]
        if src.get("filename"):
            item["filename"] = src["filename"]
        if src.get("source") == "huggingface":
            alt = src.get("alt_download") or {}
            item["notes"] = (
                f"Official HF {src.get('hf_repo') or 'Lightricks/LTX-2.3'} (~7 GB)."
                + (
                    f" Alt smaller Civitai condsafe: {alt.get('url')}"
                    if alt.get("url")
                    else ""
                )
            ).strip()
        elif src.get("model_id"):
            item["notes"] = (
                f"Civitai model {src.get('model_id')} v{src.get('version_id')}"
                + (f" ({src.get('creator')})" if src.get("creator") else "")
            )
    ESSENTIAL.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"updated {ESSENTIAL}")


def write_md(manifest: dict) -> None:
    lines = [
        "# LTX 2.3 LoRAs — download links",
        "",
        f"**Search:** [{SOURCE_PAGE}]({SOURCE_PAGE})",
        f"**Fetched:** {manifest.get('fetched_at')}",
        f"**Catalog items:** {manifest.get('item_count')} · **Essential resolved:** "
        f"{sum(1 for i in manifest.get('essential_items') or [] if i.get('url'))}/"
        f"{len(manifest.get('essential_items') or [])}",
        "",
        "Place files in: `models/loras/LTX-2.3/`",
        "",
        "## Essential (locked stack + optional distilled)",
        "",
        "| ID | Filename | Size | download | page |",
        "|----|----------|------|----------|------|",
    ]
    for e in manifest.get("essential_items") or []:
        lines.append(
            f"| `{e.get('id')}` | `{e.get('filename')}` | "
            f"{e.get('size_gb') or e.get('size_mb') or '?'} | "
            f"{e.get('url') or '**MISSING**'} | {e.get('page') or ''} |"
        )
    lines += [
        "",
        "## Catalog (dropdown / optional extras)",
        "",
        "| Filename | Creator | Model | Thumbs | Size MB | civitai.red |",
        "|----------|---------|-------|--------|---------|-------------|",
    ]
    for it in manifest.get("items") or []:
        lines.append(
            f"| `{it.get('filename')}` | {it.get('creator') or ''} | "
            f"{(it.get('model_name') or '')[:50]} | {it.get('thumbs_up') or 0} | "
            f"{it.get('size_mb') or '?'} | {it.get('url')} |"
        )
    lines.append("")
    OUT_MD.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {OUT_MD}")


def main() -> None:
    from pathlib import Path as P  # ensure Path in match_essential

    global Path
    Path = P

    print("Collecting LTX 2.3 LoRAs from Civitai…")
    models = collect_all()
    print(f"unique models: {len(models)}")

    print("Matching essentials…")
    ess_map = match_essential(models)
    essential_items = [ess_map[e["id"]] for e in ESSENTIAL_MATCH]

    # Exclude essential version_ids from catalog duplicates preference
    ess_vids = {e.get("version_id") for e in essential_items if e.get("version_id")}
    catalog = build_catalog_items(models, set())
    # Drop catalog entries that are the essential versions (still keep other popular ones)
    catalog_filtered = [c for c in catalog if c.get("version_id") not in ess_vids]
    # Cap catalog for dropdown size but keep a healthy list
    catalog_filtered = catalog_filtered[:80]

    manifest = {
        "base": "ltx",
        "description": (
            "LTX 2.3 LoRAs for WebUI dropdown + essential install. "
            "Locked enhancers first; extras optional after Full LTX install."
        ),
        "source_search": SOURCE_PAGE,
        "api_search": "https://civitai.com/api/v1/models?types=LORA&query=ltx%202.3",
        "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "subdir": "loras/LTX-2.3",
        "item_count": len(catalog_filtered),
        "essential_count": len(essential_items),
        "essential_items": essential_items,
        "items": catalog_filtered,
    }

    OUT_JSON.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUT_JSON} ({len(catalog_filtered)} catalog + {len(essential_items)} essential)")
    write_md(manifest)
    update_essential_ltx(ess_map)

    # Summary
    print("\n=== ESSENTIAL ===")
    for e in essential_items:
        print(f"  {e.get('id')}: url={e.get('url')} file={e.get('filename')} model={e.get('model_id')}")
    print(f"\n=== CATALOG top 15 ===")
    for it in catalog_filtered[:15]:
        print(f"  {it.get('thumbs_up')}\t{it.get('filename')}\t{it.get('model_name')[:40] if it.get('model_name') else ''}")


if __name__ == "__main__":
    main()
