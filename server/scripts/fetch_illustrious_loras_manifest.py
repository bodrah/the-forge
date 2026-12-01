"""Build Illustrious LoRA catalog from local disk + Civitai essentials.

- Scans local illustrious LoRA roots
- Resolves essential locked-stack download URLs (Civitai search / pins)
- Optionally hash-looks up local files on Civitai for download/page links
- Writes manifests/loras_illustrious.json + loras_illustrious_links.md
- Updates essential_stills.json LoRA urls
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFESTS = ROOT / "manifests"
OUT_JSON = MANIFESTS / "loras_illustrious.json"
OUT_MD = MANIFESTS / "loras_illustrious_links.md"
ESSENTIAL_STILLS = MANIFESTS / "essential_stills.json"
DB = ROOT / "data" / "factory.db"

SOURCE_SEARCH = (
    "https://civitai.red/search/models?modelType=LORA&baseModels=Illustrious"
    "&sortBy=models_v9&query="
)

# Local scan roots (same layout as Comfy extra_model_paths)
LOCAL_ROOTS = [
    Path(r"F:\models\loras\illustrious"),
    Path(r"C:\ComfyUI\models\loras\illustrious"),
    Path(r"D:\models\loras\illustrious"),
]

ESSENTIALS = [
    {
        "id": "anime_detailer",
        "filename": "Anime_Detailer.safetensors",
        "name": "Anime_Detailer",
        "description": "Locked-stack detail enhancer (essential). Local file renamed from Civitai hash name.",
        "required": True,
        "essential": True,
        # Verified via SHA256 of F:\\models\\loras\\illustrious\\Anime_Detailer.safetensors
        # = Detailed anime style - Illustrious V2.0
        "pin": {
            "model_id": 1547435,
            "version_id": 1750914,
            "file_id": 1651647,
            "model_name": "Detailed anime style - Illustrious V2.0",
            "creator": None,
            "download_filename": "8be1e5d2cc7cd938037337603fb51565.safetensors",
        },
        "queries": ["Detailed anime style Illustrious", "Anime_Detailer"],
        "name_hints": ["detailed anime style", "anime_detailer", "anime detailer"],
    },
    {
        "id": "hyperrealistic",
        "filename": "Hyperrealistic_illustrious.safetensors",
        "name": "Hyperrealistic_illustrious",
        "description": "Locked-stack realism booster (essential).",
        "required": True,
        "essential": True,
        "pin": {
            "model_id": 626603,
            "version_id": 1914557,
            "file_id": 1813028,
            "model_name": "Hyperrealistic_illustrious",
            "creator": None,
            "download_filename": "Hyperrealistic_illustrious.safetensors",
        },
        "queries": [
            "Hyperrealistic illustrious",
            "Hyperrealistic_illustrious",
        ],
        "name_hints": ["hyperrealistic", "hyper realistic"],
    },
    {
        "id": "eye_focus",
        "filename": "eye_focus_illus.safetensors",
        "name": "eye_focus_illus",
        "description": "Locked-stack eye detail (essential).",
        "required": True,
        "essential": True,
        "pin": {
            "model_id": 1300857,
            "version_id": 1468284,
            "file_id": 1369587,
            "model_name": "eye_focus_illus",
            "creator": None,
            "download_filename": "eye_focus_illus.safetensors",
        },
        "queries": ["eye_focus_illus", "eye focus illus"],
        "name_hints": ["eye_focus_illus", "eye focus"],
    },
]


def fetch_json(url: str, timeout: int = 45) -> dict | list:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "PromptFactory-IllustriousLoraManifest/1.0",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def primary_file(version: dict) -> dict | None:
    files = version.get("files") or []
    for f in files:
        if f.get("primary"):
            return f
    return files[0] if files else None


def score_match(text: str, hints: list[str], want_filename: str) -> int:
    t = text.lower()
    sc = 0
    for h in hints:
        if h.lower() in t:
            sc += 3 if len(h) > 10 else 2
    fn = want_filename.lower()
    if fn in t:
        sc += 25
    stem = Path(want_filename).stem.lower()
    if stem in t:
        sc += 15
    # Prefer Illustrious base
    if "illustrious" in t:
        sc += 5
    return sc


def search_models(query: str, *, limit: int = 20) -> list[dict]:
    params = {
        "types": "LORA",
        "query": query,
        "limit": str(limit),
        "sort": "Highest Rated",
        "nsfw": "true",
        "baseModels": "Illustrious",
    }
    # Civitai may ignore baseModels as multi; also try without
    url = "https://civitai.com/api/v1/models?" + urllib.parse.urlencode(params)
    try:
        data = fetch_json(url)
        return data.get("items") or []
    except Exception as e:
        print(f"  search fail {query!r}: {e}")
        # retry without baseModels
        params.pop("baseModels", None)
        url = "https://civitai.com/api/v1/models?" + urllib.parse.urlencode(params)
        try:
            data = fetch_json(url)
            return data.get("items") or []
        except Exception as e2:
            print(f"  search fail2: {e2}")
            return []


def item_from_pin(ess: dict) -> dict:
    pin = ess["pin"]
    mid, vid, fid = pin["model_id"], pin["version_id"], pin["file_id"]
    red = f"https://civitai.red/api/download/models/{vid}?fileId={fid}"
    return {
        "id": ess["id"],
        "name": ess["name"],
        "model_id": mid,
        "model_name": pin.get("model_name"),
        "creator": pin.get("creator"),
        "type": "LORA",
        "version_id": vid,
        "version_name": pin.get("version_name"),
        "base_model": "Illustrious",
        "file_id": fid,
        "filename": ess["filename"],
        "download_filename": pin.get("download_filename") or ess["filename"],
        "download_url": f"https://civitai.com/api/download/models/{vid}",
        "download_url_red": red,
        "url": red,
        "page": f"https://civitai.red/models/{mid}?modelVersionId={vid}",
        "subdir": "loras/illustrious",
        "trained_words": pin.get("trained_words") or [],
        "essential": True,
        "required": ess["required"],
        "recommended": True,
        "description": ess["description"],
        "notes": f"pinned model {mid} v{vid}; install as {ess['filename']}",
        "source": "pin",
    }


def resolve_essential(ess: dict) -> dict:
    """Find best Civitai match for an essential LoRA (prefer hard pin)."""
    if ess.get("pin"):
        item = item_from_pin(ess)
        print(f"  PIN {ess['id']}: {item['url']}")
        return item

    best = None
    best_sc = 0
    for q in ess.get("queries") or []:
        items = search_models(q, limit=25)
        print(f"  query {q!r} -> {len(items)}")
        for m in items:
            bases = " ".join(m.get("baseModels") or [])
            for v in m.get("modelVersions") or []:
                f = primary_file(v)
                if not f:
                    continue
                vb = v.get("baseModel") or ""
                blob = f"{m.get('name')} {v.get('name')} {f.get('name')} {bases} {vb}"
                sc = score_match(blob, ess.get("name_hints") or [], ess["filename"])
                if (f.get("name") or "").lower() == ess["filename"].lower():
                    sc += 40
                if "illustrious" not in blob.lower() and "illustrious" not in vb.lower():
                    if sc < 40:
                        continue
                if sc > best_sc:
                    best_sc = sc
                    best = (m, v, f, sc)
    if not best:
        print(f"  WARNING: no match for {ess['id']}")
        return {
            "id": ess["id"],
            "name": ess["name"],
            "description": ess["description"],
            "filename": ess["filename"],
            "subdir": "loras/illustrious",
            "url": None,
            "download_url": None,
            "download_url_red": None,
            "page": None,
            "essential": True,
            "required": ess["required"],
            "recommended": True,
            "installed": False,
            "notes": "Civitai URL not resolved — set manually",
        }
    m, v, f, sc = best
    mid, vid, fid = m.get("id"), v.get("id"), f.get("id")
    red = f"https://civitai.red/api/download/models/{vid}"
    if fid:
        red += f"?fileId={fid}"
    size_kb = float(f.get("sizeKB") or 0)
    print(f"  HIT {ess['id']} score={sc} model={mid} file={f.get('name')} vid={vid}")
    return {
        "id": ess["id"],
        "name": ess["name"],
        "model_id": mid,
        "model_name": m.get("name"),
        "creator": (m.get("creator") or {}).get("username"),
        "type": "LORA",
        "version_id": vid,
        "version_name": v.get("name"),
        "base_model": v.get("baseModel") or "Illustrious",
        "file_id": fid,
        "filename": ess["filename"],
        "download_filename": f.get("name"),
        "size_kb": size_kb,
        "size_mb": round(size_kb / 1024, 3) if size_kb else None,
        "size_gb": round(size_kb / (1024 * 1024), 3) if size_kb else None,
        "download_url": f"https://civitai.com/api/download/models/{vid}",
        "download_url_red": red,
        "url": red,
        "page": f"https://civitai.red/models/{mid}?modelVersionId={vid}",
        "subdir": "loras/illustrious",
        "trained_words": v.get("trainedWords") or [],
        "download_count": (v.get("stats") or {}).get("downloadCount")
        or (m.get("stats") or {}).get("downloadCount"),
        "thumbs_up": (v.get("stats") or {}).get("thumbsUpCount")
        or (m.get("stats") or {}).get("thumbsUpCount"),
        "essential": True,
        "required": ess["required"],
        "recommended": True,
        "description": ess["description"],
        "notes": f"score={sc} civitai_file={f.get('name')} model={mid} v{vid}",
        "match_score": sc,
    }


def scan_local() -> list[dict]:
    """Unique LoRA files under illustrious roots."""
    seen: set[str] = set()
    out: list[dict] = []
    for root in LOCAL_ROOTS:
        if not root.is_dir():
            continue
        for p in root.rglob("*"):
            if p.suffix.lower() not in {".safetensors", ".pt", ".ckpt"}:
                continue
            key = p.name.lower()
            if key in seen:
                continue
            seen.add(key)
            try:
                rel = p.relative_to(root).as_posix()
            except ValueError:
                rel = p.name
            size = p.stat().st_size
            comfy_ref = f"illustrious/{rel}" if rel != p.name else f"illustrious/{p.name}"
            # Prefer path without duplicated illustrious if already nested
            if "illustrious/" in comfy_ref.lower() and not comfy_ref.lower().startswith("illustrious/"):
                pass
            out.append(
                {
                    "name": p.stem,
                    "filename": p.name,
                    "abs_path": str(p),
                    "rel_path": rel,
                    "comfy_ref": f"illustrious/{rel}".replace("\\", "/"),
                    "size_bytes": size,
                    "size_mb": round(size / (1024 * 1024), 3),
                    "subdir": "loras/illustrious",
                    "installed": True,
                    "source": "local",
                    "selectable": True,
                    "essential": p.name
                    in {
                        "Anime_Detailer.safetensors",
                        "Hyperrealistic_illustrious.safetensors",
                        "eye_focus_illus.safetensors",
                    },
                    "url": None,
                    "page": None,
                }
            )
    out.sort(key=lambda x: x["name"].lower())
    print(f"local unique LoRAs: {len(out)}")
    return out


def sha256_autov2(path: Path, *, max_bytes: int | None = None) -> str | None:
    """Civitai AutoV2 is first 10 hex of SHA256 of file (full file)."""
    try:
        h = hashlib.sha256()
        with path.open("rb") as f:
            while True:
                chunk = f.read(1024 * 1024)
                if not chunk:
                    break
                h.update(chunk)
                if max_bytes and f.tell() > max_bytes:
                    return None
        return h.hexdigest()[:10].upper()
    except Exception as e:
        print(f"  hash fail {path}: {e}")
        return None


def lookup_by_hash(sha_full_or_autov2: str) -> dict | None:
    """https://civitai.com/api/v1/model-versions/by-hash/{hash}"""
    url = f"https://civitai.com/api/v1/model-versions/by-hash/{sha_full_or_autov2}"
    try:
        return fetch_json(url)  # type: ignore[return-value]
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        print(f"  hash lookup HTTP {e.code} for {sha_full_or_autov2}")
        return None
    except Exception as e:
        print(f"  hash lookup err {e}")
        return None


def enrich_local_with_hash(
    items: list[dict],
    *,
    limit: int | None = None,
    only_essentials: bool = False,
) -> int:
    """Attach Civitai page/url via AutoV2 hash when possible."""
    n = 0
    todo = items
    if only_essentials:
        todo = [i for i in items if i.get("essential")]
    if limit:
        todo = todo[:limit]
    for i, it in enumerate(todo):
        path = Path(it["abs_path"])
        if not path.is_file():
            continue
        print(f"  hash [{i+1}/{len(todo)}] {path.name} …", end=" ", flush=True)
        # Full SHA256; AutoV2 = first 10 hex chars uppercase
        h = hashlib.sha256()
        with path.open("rb") as fh:
            while True:
                chunk = fh.read(8 * 1024 * 1024)
                if not chunk:
                    break
                h.update(chunk)
        full = h.hexdigest()
        autov2 = full[:10].upper()
        ver = lookup_by_hash(autov2)
        if not ver:
            # try full sha256
            ver = lookup_by_hash(full)
        if not ver:
            print("miss")
            continue
        mid = ver.get("modelId") or (ver.get("model") or {}).get("id")
        vid = ver.get("id")
        files = ver.get("files") or []
        fid = None
        for f in files:
            hashes = f.get("hashes") or {}
            if (hashes.get("AutoV2") or "").upper() == autov2 or (
                hashes.get("SHA256") or ""
            ).lower() == full.lower():
                fid = f.get("id")
                break
        if not fid and files:
            fid = files[0].get("id")
        red = f"https://civitai.red/api/download/models/{vid}"
        if fid:
            red += f"?fileId={fid}"
        it["url"] = red
        it["download_url"] = f"https://civitai.com/api/download/models/{vid}"
        it["download_url_red"] = red
        it["page"] = f"https://civitai.red/models/{mid}?modelVersionId={vid}" if mid else None
        it["model_id"] = mid
        it["version_id"] = vid
        it["file_id"] = fid
        it["model_name"] = (ver.get("model") or {}).get("name")
        it["base_model"] = ver.get("baseModel")
        it["trained_words"] = ver.get("trainedWords") or []
        it["hash_autov2"] = autov2
        it["source"] = "local+civitai"
        print(f"ok model={mid} v={vid}")
        n += 1
    return n


def load_db_loras() -> list[dict]:
    if not DB.is_file():
        return []
    conn = sqlite3.connect(str(DB))
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """
        SELECT id, name, rel_path, abs_path, comfy_ref, default_weight,
               triggers, base_model, is_base_stack
        FROM assets
        WHERE kind='lora' AND active=1
          AND (
            base_model LIKE '%illustrious%'
            OR base_model = 'illustrious'
            OR rel_path LIKE '%illustrious%'
            OR abs_path LIKE '%illustrious%'
            OR comfy_ref LIKE '%illustrious%'
          )
        ORDER BY name
        """
    ).fetchall()
    conn.close()
    out = []
    for r in rows:
        out.append(dict(r))
    print(f"db illustrious loras: {len(out)}")
    return out


def update_essential_stills(ess_map: dict[str, dict]) -> None:
    if not ESSENTIAL_STILLS.is_file():
        return
    data = json.loads(ESSENTIAL_STILLS.read_text(encoding="utf-8"))
    id_map = {
        "lora_anime_detailer": "anime_detailer",
        "lora_hyperrealistic": "hyperrealistic",
        "lora_eye_focus": "eye_focus",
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
        notes = []
        if src.get("model_id"):
            notes.append(f"Civitai model {src['model_id']} v{src.get('version_id')}")
        if src.get("creator"):
            notes.append(src["creator"])
        if src.get("download_filename") and src.get("download_filename") != src.get(
            "filename"
        ):
            notes.append(f"civitai_file={src['download_filename']}")
        if notes:
            item["notes"] = "; ".join(notes)
    ESSENTIAL_STILLS.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"updated {ESSENTIAL_STILLS}")


def write_md(manifest: dict) -> None:
    lines = [
        "# Illustrious LoRAs — local inventory + download links",
        "",
        f"**Fetched:** {manifest.get('fetched_at')}",
        f"**Local installed:** {manifest.get('local_count')} · "
        f"**With Civitai link:** {manifest.get('linked_count')} · "
        f"**Essentials resolved:** "
        f"{sum(1 for e in (manifest.get('essential_items') or []) if e.get('url'))}/"
        f"{len(manifest.get('essential_items') or [])}",
        "",
        "Place files in: `models/loras/illustrious/`",
        "",
        "## Essential (locked stack)",
        "",
        "| ID | Filename | download | page |",
        "|----|----------|----------|------|",
    ]
    for e in manifest.get("essential_items") or []:
        lines.append(
            f"| `{e.get('id')}` | `{e.get('filename')}` | "
            f"{e.get('url') or '**MISSING**'} | {e.get('page') or ''} |"
        )
    lines += [
        "",
        "## Installed (dropdown — all local)",
        "",
        "| Filename | Size MB | Civitai |",
        "|----------|---------|---------|",
    ]
    for it in manifest.get("items") or []:
        if not it.get("installed"):
            continue
        link = it.get("url") or it.get("page") or ""
        lines.append(
            f"| `{it.get('filename')}` | {it.get('size_mb') or '?'} | {link} |"
        )
    lines.append("")
    OUT_MD.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {OUT_MD}")


def main() -> None:
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--hash-all",
        action="store_true",
        help="Hash-lookup all local LoRAs on Civitai (slow, many API calls)",
    )
    ap.add_argument(
        "--hash-limit",
        type=int,
        default=0,
        help="Limit hash lookups (0=essentials only unless --hash-all)",
    )
    args = ap.parse_args()

    print("=== Resolve essentials on Civitai ===")
    ess_map: dict[str, dict] = {}
    for ess in ESSENTIALS:
        print(f"essential {ess['id']}…")
        ess_map[ess["id"]] = resolve_essential(ess)
    essential_items = [ess_map[e["id"]] for e in ESSENTIALS]

    print("=== Scan local ===")
    local = scan_local()
    # Mark essentials installed if present
    local_by_fn = {x["filename"].lower(): x for x in local}
    for e in essential_items:
        fn = (e.get("filename") or "").lower()
        hit = local_by_fn.get(fn)
        e["installed"] = bool(hit)
        if hit:
            e["abs_path"] = hit.get("abs_path")
            e["comfy_ref"] = hit.get("comfy_ref")
            # copy url onto local entry
            if e.get("url"):
                hit["url"] = e["url"]
                hit["page"] = e["page"]
                hit["model_id"] = e.get("model_id")
                hit["version_id"] = e.get("version_id")
                hit["source"] = "local+essential_pin"

    print("=== Hash enrich ===")
    if args.hash_all:
        n = enrich_local_with_hash(local, only_essentials=False)
    elif args.hash_limit > 0:
        n = enrich_local_with_hash(local, limit=args.hash_limit)
    else:
        # Hash essentials only if Civitai search did not attach a URL
        need = [x for x in local if x.get("essential") and not x.get("url")]
        n = enrich_local_with_hash(need) if need else 0
    print(f"hash-linked {n} files")

    # Merge essential urls into local items by filename
    for e in essential_items:
        fn = (e.get("filename") or "").lower()
        if fn in local_by_fn and e.get("url"):
            local_by_fn[fn]["url"] = e["url"]
            local_by_fn[fn]["page"] = e.get("page")
            local_by_fn[fn]["essential"] = True

    linked = sum(1 for x in local if x.get("url"))
    db_loras = load_db_loras()

    manifest = {
        "base": "illustrious",
        "description": (
            "Illustrious LoRAs: all local files for WebUI dropdown + essential "
            "download links for install. Locked stack: Anime_Detailer, "
            "Hyperrealistic_illustrious, eye_focus_illus."
        ),
        "source_search": SOURCE_SEARCH,
        "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "subdir": "loras/illustrious",
        "local_count": len(local),
        "linked_count": linked,
        "db_count": len(db_loras),
        "essential_count": len(essential_items),
        "essential_items": essential_items,
        "items": local,  # full dropdown inventory
        "db_items": [
            {
                "id": r["id"],
                "name": r["name"],
                "comfy_ref": r["comfy_ref"],
                "rel_path": r["rel_path"],
                "abs_path": r["abs_path"],
                "is_base_stack": r["is_base_stack"],
                "base_model": r["base_model"],
                "triggers": r["triggers"],
            }
            for r in db_loras
        ],
    }
    OUT_JSON.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUT_JSON}")
    write_md(manifest)
    update_essential_stills(ess_map)

    print("\n=== ESSENTIAL ===")
    for e in essential_items:
        print(
            f"  {e['id']}: installed={e.get('installed')} url={e.get('url')} "
            f"file={e.get('filename')}"
        )
    print(f"\nlocal={len(local)} linked={linked} db={len(db_loras)}")


if __name__ == "__main__":
    main()
