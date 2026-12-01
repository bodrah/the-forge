"""Scan F:\\models\\ultralytics, de-dupe by SHA256, Civitai hash-lookup, write essentials pack.

  python scripts/fetch_ultralytics_manifest.py
  python scripts/fetch_ultralytics_manifest.py --no-civitai   # inventory only
  python scripts/fetch_ultralytics_manifest.py --limit 10
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFESTS = ROOT / "manifests"
OUT_JSON = MANIFESTS / "ultralytics_detailers.json"
OUT_MD = MANIFESTS / "ultralytics_detailers_links.md"
ESSENTIAL_STILLS = MANIFESTS / "essential_stills.json"

DEFAULT_ROOTS = [
    Path(r"F:\models\ultralytics"),
    Path(r"C:\ComfyUI\models\ultralytics"),
    Path(r"D:\models\ultralytics"),
]

SKIP_PARTS = {".ehvault_quarantine", "__pycache__", ".git"}

# Core Detail-tab defaults (always essential + known HF mirrors)
CORE_ESSENTIAL = {
    "face_yolov8m.pt": {
        "subdir": "ultralytics/bbox",
        "url": "https://huggingface.co/Tenofas/ComfyUI/resolve/main/ultralytics/bbox/face_yolov8m.pt",
    },
    "Eyes.pt": {
        "subdir": "ultralytics/bbox",
        "url": "https://huggingface.co/Tenofas/ComfyUI/resolve/main/ultralytics/bbox/Eyes.pt",
    },
    "hand_yolov8s.pt": {
        "subdir": "ultralytics/bbox",
        "url": "https://huggingface.co/Tenofas/ComfyUI/resolve/main/ultralytics/bbox/hand_yolov8s.pt",
    },
    "face_yolov8n.pt": {
        "subdir": "ultralytics",
        "url": "https://huggingface.co/Tenofas/ComfyUI/resolve/main/ultralytics/bbox/face_yolov8n.pt",
    },
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(8 * 1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def fetch_json(url: str, timeout: int = 45) -> dict | None:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "PromptFactory-UltralyticsManifest/1.0", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        return None
    except Exception:
        return None


def lookup_civitai(sha_full: str) -> dict | None:
    autov2 = sha_full[:10].upper()
    for key in (autov2, sha_full, sha_full.upper()):
        data = fetch_json(f"https://civitai.com/api/v1/model-versions/by-hash/{key}")
        if data:
            return data
    return None


def civitai_urls(ver: dict, sha_full: str) -> dict:
    mid = ver.get("modelId") or (ver.get("model") or {}).get("id")
    vid = ver.get("id")
    files = ver.get("files") or []
    fid = None
    for f in files:
        hashes = f.get("hashes") or {}
        if (hashes.get("SHA256") or "").lower() == sha_full.lower():
            fid = f.get("id")
            break
        if (hashes.get("AutoV2") or "").upper() == sha_full[:10].upper():
            fid = f.get("id")
            break
    if not fid and files:
        fid = (next((f for f in files if f.get("primary")), files[0])).get("id")
    red = f"https://civitai.red/api/download/models/{vid}"
    if fid:
        red += f"?fileId={fid}"
    return {
        "url": red,
        "download_url": f"https://civitai.com/api/download/models/{vid}" if vid else None,
        "page": f"https://civitai.red/models/{mid}?modelVersionId={vid}" if mid and vid else None,
        "model_id": mid,
        "version_id": vid,
        "file_id": fid,
        "model_name": (ver.get("model") or {}).get("name"),
        "source": "civitai_hash",
    }


def hf_probe(filename: str, kind: str) -> str | None:
    """Try common HF mirrors for Comfy ultralytics weights."""
    candidates = [
        f"https://huggingface.co/Tenofas/ComfyUI/resolve/main/ultralytics/{kind}/{filename}",
        f"https://huggingface.co/Tenofas/ComfyUI/resolve/main/ultralytics/bbox/{filename}",
        f"https://huggingface.co/Tenofas/ComfyUI/resolve/main/ultralytics/segm/{filename}",
        f"https://huggingface.co/Bingsu/adetailer/resolve/main/{filename}",
    ]
    for url in candidates:
        try:
            req = urllib.request.Request(
                url, method="HEAD", headers={"User-Agent": "PromptFactory-UltralyticsManifest/1.0"}
            )
            with urllib.request.urlopen(req, timeout=20) as r:
                if 200 <= r.status < 400:
                    return url
        except Exception:
            try:
                req = urllib.request.Request(
                    url,
                    headers={
                        "User-Agent": "PromptFactory-UltralyticsManifest/1.0",
                        "Range": "bytes=0-0",
                    },
                )
                with urllib.request.urlopen(req, timeout=20) as r:
                    if 200 <= r.status < 400:
                        return url
            except Exception:
                continue
    return None


def classify_kind(rel: Path) -> str:
    parts = [p.lower() for p in rel.parts]
    if "bbox" in parts:
        return "bbox"
    if "segm" in parts or "seg" in parts:
        return "segm"
    # filename heuristics
    name = rel.name.lower()
    if "seg" in name or "segmentation" in name:
        return "segm"
    return "bbox" if any(x in name for x in ("face", "eye", "hand", "person")) else "segm"


def prefer_path(a: Path, b: Path, root: Path) -> Path:
    """Prefer shorter path, standard bbox/segm layout, non-nested pack folders."""
    def score(p: Path) -> tuple:
        try:
            rel = p.relative_to(root)
        except ValueError:
            rel = Path(p.name)
        depth = len(rel.parts)
        name = p.name
        # prefer top-level bbox/segm/name.pt over nested packs
        flat = 0 if depth <= 2 else 1
        return (flat, depth, len(str(p)), name.lower())

    return a if score(a) <= score(b) else b


def scan_roots(roots: list[Path]) -> list[Path]:
    files: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        for p in root.rglob("*.pt"):
            if any(part in SKIP_PARTS for part in p.parts):
                continue
            if p.is_file():
                files.append(p)
    return files


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", action="append", default=None, help="Ultralytics root (repeatable)")
    ap.add_argument("--no-civitai", action="store_true")
    ap.add_argument("--no-hf", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    roots = [Path(r) for r in (args.root or [])] or DEFAULT_ROOTS
    primary = next((r for r in roots if r.is_dir()), roots[0])
    print(f"Scanning {roots} …")
    files = scan_roots(roots)
    print(f"  found {len(files)} .pt files")

    # Hash + de-dupe by SHA256
    by_hash: dict[str, dict] = {}
    for i, p in enumerate(sorted(files, key=lambda x: str(x).lower())):
        if args.limit and i >= args.limit * 3:  # overscan then lim after dedupe
            pass
        print(f"  hash [{i+1}/{len(files)}] {p.name} …", end=" ", flush=True)
        try:
            sha = sha256_file(p)
        except Exception as e:
            print(f"ERR {e}")
            continue
        print(sha[:12])
        size = p.stat().st_size
        try:
            rel = p.relative_to(primary) if primary in p.parents or p == primary or str(p).startswith(str(primary)) else Path(p.name)
        except ValueError:
            # try any root
            rel = Path(p.name)
            for r in roots:
                try:
                    rel = p.relative_to(r)
                    break
                except ValueError:
                    continue
        kind = classify_kind(rel)
        entry = {
            "sha256": sha,
            "hash_autov2": sha[:10].upper(),
            "filename": p.name,
            "abs_path": str(p),
            "rel_path": rel.as_posix(),
            "kind": kind,
            "subdir": f"ultralytics/{kind}" if kind in ("bbox", "segm") else "ultralytics",
            "size_bytes": size,
            "size_mb": round(size / (1024 * 1024), 3),
            "duplicates": [],
        }
        if sha in by_hash:
            prev = by_hash[sha]
            # keep preferred path
            keep = prefer_path(Path(prev["abs_path"]), p, primary)
            if keep == p:
                prev["duplicates"].append(
                    {"abs_path": prev["abs_path"], "filename": prev["filename"], "rel_path": prev["rel_path"]}
                )
                entry["duplicates"] = prev["duplicates"]
                by_hash[sha] = entry
            else:
                prev["duplicates"].append(
                    {"abs_path": str(p), "filename": p.name, "rel_path": rel.as_posix()}
                )
        else:
            by_hash[sha] = entry

    unique = list(by_hash.values())
    unique.sort(key=lambda x: (x["kind"], x["filename"].lower()))
    if args.limit:
        unique = unique[: args.limit]
    print(f"Unique by hash: {len(unique)} (from {len(files)} files)")

    # Resolve URLs
    linked = 0
    for i, it in enumerate(unique):
        fn = it["filename"]
        # Core HF pins
        if fn in CORE_ESSENTIAL:
            core = CORE_ESSENTIAL[fn]
            it["url"] = core["url"]
            it["subdir"] = core["subdir"]
            it["source"] = "hf_core"
            it["essential"] = True
            linked += 1
            print(f"  core {fn}")
            continue
        it["essential"] = False
        if not args.no_civitai:
            print(f"  civitai [{i+1}/{len(unique)}] {fn} …", end=" ", flush=True)
            ver = lookup_civitai(it["sha256"])
            if ver:
                info = civitai_urls(ver, it["sha256"])
                it.update(info)
                linked += 1
                print(f"HIT model={info.get('model_id')}")
            else:
                print("miss", end="")
                if not args.no_hf:
                    url = hf_probe(fn, it["kind"])
                    if url:
                        it["url"] = url
                        it["source"] = "huggingface"
                        it["page"] = url.split("/resolve/")[0]
                        linked += 1
                        print(" HF")
                    else:
                        print("")
                else:
                    print("")
            time.sleep(0.12)
        elif not args.no_hf:
            url = hf_probe(fn, it["kind"])
            if url:
                it["url"] = url
                it["source"] = "huggingface"
                linked += 1

    # Ensure core essential flag even if not on disk
    for fn, core in CORE_ESSENTIAL.items():
        if not any(u["filename"].lower() == fn.lower() for u in unique):
            unique.append(
                {
                    "sha256": None,
                    "hash_autov2": None,
                    "filename": fn,
                    "abs_path": None,
                    "rel_path": f"{core['subdir'].replace('ultralytics/', '')}/{fn}",
                    "kind": "bbox" if "bbox" in core["subdir"] else "segm",
                    "subdir": core["subdir"],
                    "size_bytes": None,
                    "size_mb": None,
                    "url": core["url"],
                    "source": "hf_core",
                    "essential": True,
                    "duplicates": [],
                    "installed": False,
                }
            )
            linked += 1

    for it in unique:
        it["installed"] = bool(it.get("abs_path") and Path(it["abs_path"]).is_file())
        it["id"] = f"ultra_{it['kind']}_{Path(it['filename']).stem}"[:80]
        it["name"] = Path(it["filename"]).stem
        it["category"] = "ultralytics"
        it["required"] = bool(it.get("essential"))
        it["type"] = "UltralyticsDetector"
        # strip abs for portable manifest (keep for local report)
        it["local_abs_path"] = it.get("abs_path")
        # keep abs_path out of released zip secrets? keep for doctor on your machine
        if it.get("url"):
            it["download_url"] = it["url"]
            it["download_url_red"] = it["url"]

    essential_items = [u for u in unique if u.get("essential") or u["filename"] in CORE_ESSENTIAL]
    # Also mark any with URL as recommended for full pack download in essentials
    # User asked full library as essentials — use all unique as pack items
    items = unique

    total_bytes = sum(int(u["size_bytes"] or 0) for u in items)
    with_url = sum(1 for u in items if u.get("url"))

    manifest = {
        "id": "ultralytics_detailers",
        "label": "Ultralytics detailers (bbox + segm)",
        "source_scan": str(primary),
        "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "subdir": "ultralytics",
        "notes": (
            "De-duped by SHA256 from local library. "
            "Install under models/ultralytics/bbox or …/segm. "
            "Core face/eyes pinned to HF; others Civitai hash or HF probe."
        ),
        "file_count_scanned": len(files),
        "unique_count": len(items),
        "linked_count": with_url,
        "total_size_mb": round(total_bytes / (1024 * 1024), 1),
        "total_size_gb": round(total_bytes / (1024**3), 3),
        "essential_items": essential_items,
        "items": items,
    }
    OUT_JSON.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUT_JSON}")

    # Markdown
    lines = [
        "# Ultralytics detailers — de-duped library",
        "",
        f"**Scanned:** `{primary}` · **Fetched:** {manifest['fetched_at']}",
        f"**Files scanned:** {len(files)} · **Unique (SHA256):** {len(items)} · "
        f"**With download URL:** {with_url} · **Size unique:** {manifest['total_size_gb']} GiB",
        "",
        "Place under: `models/ultralytics/bbox/` or `models/ultralytics/segm/`",
        "",
        "## Core essential",
        "",
        "| Filename | Kind | URL |",
        "|----------|------|-----|",
    ]
    for e in essential_items:
        lines.append(
            f"| `{e['filename']}` | {e.get('kind')} | {e.get('url') or 'local only'} |"
        )
    lines += [
        "",
        "## Full unique set",
        "",
        "| Filename | Kind | MB | Dups | URL | AutoV2 |",
        "|----------|------|----|------|-----|--------|",
    ]
    for it in items:
        nd = len(it.get("duplicates") or [])
        lines.append(
            f"| `{it['filename']}` | {it.get('kind')} | {it.get('size_mb') or '?'} | "
            f"{nd} | {it.get('url') or ''} | {it.get('hash_autov2') or ''} |"
        )
    lines.append("")
    OUT_MD.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {OUT_MD}")

    # Wire into essential_stills
    if ESSENTIAL_STILLS.is_file():
        data = json.loads(ESSENTIAL_STILLS.read_text(encoding="utf-8"))
        items_e = data.get("items") or []
        # Remove old single detailer_* entries if present (replaced by pack)
        # Keep them if pack fails? Replace with pack entry + keep core as optional redundancy
        # User wants full library as essentials pack
        new_items = []
        for it in items_e:
            if it.get("id") in ("detailer_face_yolo", "detailer_eyes"):
                continue  # pack covers core
            if it.get("manifest") == "ultralytics_detailers.json":
                continue
            new_items.append(it)
        # Insert pack after loras (before embeddings)
        pack_entry = {
            "id": "detailer_ultralytics_pack",
            "name": "Ultralytics detailers (full de-duped library)",
            "category": "ultralytics",
            "subdir": "ultralytics",
            "filename": None,
            "url": None,
            "required": True,
            "expand_all": True,
            "manifest": "ultralytics_detailers.json",
            "notes": (
                f"Full unique set from F:/models/ultralytics: {len(items)} files "
                f"({with_url} with URLs). Expand all items on essential install."
            ),
        }
        # place after eye_focus lora if possible
        insert_at = len(new_items)
        for i, it in enumerate(new_items):
            if it.get("id") == "lora_eye_focus":
                insert_at = i + 1
                break
        new_items.insert(insert_at, pack_entry)
        data["items"] = new_items
        ESSENTIAL_STILLS.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print(f"updated {ESSENTIAL_STILLS} with nested pack")

    print(
        f"\nDone: unique={len(items)} linked={with_url} "
        f"size={manifest['total_size_gb']} GiB dups_removed={len(files)-len(items)}"
    )


if __name__ == "__main__":
    main()
