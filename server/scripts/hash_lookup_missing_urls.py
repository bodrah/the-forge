"""Hash local files for missing essential/pack URLs and resolve via Civitai by-hash.

Updates:
  - manifests/essential_ltx.json
  - manifests/essential_stills.json (any remaining null urls if file found)
  - manifests/loras_illustrious.json (local items without url)
  - manifests/hash_lookup_report.md

Usage:
  python scripts/hash_lookup_missing_urls.py
  python scripts/hash_lookup_missing_urls.py --loras-only
  python scripts/hash_lookup_missing_urls.py --essentials-only
  python scripts/hash_lookup_missing_urls.py --limit 20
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

SEARCH_ROOTS = [
    Path(r"D:\models"),
    Path(r"F:\models"),
    Path(r"C:\ComfyUI\models"),
]

# Prefer non-quarantine paths
SKIP_PARTS = {".ehvault_quarantine", "__pycache__", ".git"}


def fetch_json(url: str, timeout: int = 60) -> dict | list | None:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "PromptFactory-HashLookup/1.0",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        print(f"  HTTP {e.code} {url}")
        return None
    except Exception as e:
        print(f"  err {e} {url}")
        return None


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(8 * 1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def find_file(filename: str) -> Path | None:
    """Find first matching file by exact name under search roots (skip quarantine)."""
    want = filename.lower()
    candidates: list[Path] = []
    for root in SEARCH_ROOTS:
        if not root.is_dir():
            continue
        for p in root.rglob(filename):
            if not p.is_file():
                continue
            if any(part in SKIP_PARTS for part in p.parts):
                continue
            if p.name.lower() == want:
                candidates.append(p)
    if not candidates:
        # fallback include quarantine
        for root in SEARCH_ROOTS:
            if not root.is_dir():
                continue
            for p in root.rglob(filename):
                if p.is_file() and p.name.lower() == want:
                    candidates.append(p)
    if not candidates:
        return None
    # prefer non-quarantine, then largest (real weights)
    candidates.sort(
        key=lambda p: (
            any(part in SKIP_PARTS for part in p.parts),
            -p.stat().st_size,
        )
    )
    return candidates[0]


def lookup_civitai(sha_full: str) -> dict | None:
    autov2 = sha_full[:10].upper()
    for key in (autov2, sha_full, sha_full.upper()):
        data = fetch_json(f"https://civitai.com/api/v1/model-versions/by-hash/{key}")
        if data:
            return data  # type: ignore[return-value]
    return None


def civitai_urls_from_version(ver: dict, sha_full: str) -> dict:
    mid = ver.get("modelId") or (ver.get("model") or {}).get("id")
    vid = ver.get("id")
    files = ver.get("files") or []
    fid = None
    fname = None
    size_kb = None
    for f in files:
        hashes = f.get("hashes") or {}
        if (hashes.get("SHA256") or "").lower() == sha_full.lower():
            fid = f.get("id")
            fname = f.get("name")
            size_kb = f.get("sizeKB")
            break
        if (hashes.get("AutoV2") or "").upper() == sha_full[:10].upper():
            fid = f.get("id")
            fname = f.get("name")
            size_kb = f.get("sizeKB")
            break
    if not fid and files:
        # pick primary or first
        prim = next((f for f in files if f.get("primary")), files[0])
        fid = prim.get("id")
        fname = prim.get("name")
        size_kb = prim.get("sizeKB")
    red = f"https://civitai.red/api/download/models/{vid}"
    if fid:
        red += f"?fileId={fid}"
    page = f"https://civitai.red/models/{mid}?modelVersionId={vid}" if mid and vid else None
    return {
        "model_id": mid,
        "version_id": vid,
        "file_id": fid,
        "download_filename": fname,
        "size_kb": size_kb,
        "url": red,
        "download_url": f"https://civitai.com/api/download/models/{vid}" if vid else None,
        "download_url_red": red,
        "page": page,
        "model_name": (ver.get("model") or {}).get("name"),
        "base_model": ver.get("baseModel"),
        "trained_words": ver.get("trainedWords") or [],
        "hash_sha256": sha_full,
        "hash_autov2": sha_full[:10].upper(),
        "source": "civitai_hash",
    }


# Known HF mirrors for LTX stack (official / community) — used if hash miss
HF_FALLBACKS = {
    "ltx-2.3_text_projection_bf16.safetensors": [
        "https://huggingface.co/Lightricks/LTX-2.3/resolve/main/ltx-2.3_text_projection_bf16.safetensors",
        "https://huggingface.co/Lightricks/LTX-2.3/resolve/main/text_projection/ltx-2.3_text_projection_bf16.safetensors",
    ],
    "LTX23_video_vae_bf16.safetensors": [
        "https://huggingface.co/Lightricks/LTX-2.3/resolve/main/LTX23_video_vae_bf16.safetensors",
        "https://huggingface.co/Lightricks/LTX-2.3/resolve/main/vae/LTX23_video_vae_bf16.safetensors",
        "https://huggingface.co/Lightricks/LTX-2/resolve/main/ltx-video-2.0-vae-BF16.safetensors",
    ],
    "gemma_3_12B_it_fp4_mixed.safetensors": [
        "https://huggingface.co/Comfy-Org/ltx-2/resolve/main/split_files/text_encoders/gemma_3_12B_it_fp4_mixed.safetensors",
        "https://huggingface.co/Kijai/LTXV2_comfy/resolve/main/text_encoders/gemma_3_12B_it_fp4_mixed.safetensors",
    ],
}


def hf_head_ok(url: str) -> bool:
    req = urllib.request.Request(
        url,
        method="HEAD",
        headers={"User-Agent": "PromptFactory-HashLookup/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return 200 <= r.status < 400
    except Exception:
        # some HF need GET range
        try:
            req2 = urllib.request.Request(
                url,
                headers={
                    "User-Agent": "PromptFactory-HashLookup/1.0",
                    "Range": "bytes=0-0",
                },
            )
            with urllib.request.urlopen(req2, timeout=30) as r:
                return 200 <= r.status < 400
        except Exception:
            return False


def resolve_hf_fallback(filename: str) -> dict | None:
    for url in HF_FALLBACKS.get(filename, []):
        print(f"  HF probe {url} …", end=" ", flush=True)
        if hf_head_ok(url):
            print("ok")
            # page = repo root
            page = url.split("/resolve/")[0]
            return {
                "url": url,
                "download_url": url,
                "download_url_red": url,
                "page": page,
                "source": "huggingface_fallback",
                "download_filename": filename,
            }
        print("miss")
    return None


def hash_and_resolve(path: Path) -> dict | None:
    size_mb = path.stat().st_size / (1024 * 1024)
    print(f"  hashing {path.name} ({size_mb:.1f} MB) …", end=" ", flush=True)
    t0 = time.time()
    sha = sha256_file(path)
    print(f"done {time.time()-t0:.1f}s sha={sha[:16]}…")
    print(f"  civitai lookup …", end=" ", flush=True)
    ver = lookup_civitai(sha)
    if ver:
        info = civitai_urls_from_version(ver, sha)
        print(f"HIT model={info.get('model_id')} v={info.get('version_id')}")
        info["abs_path"] = str(path)
        return info
    print("miss")
    return {
        "hash_sha256": sha,
        "hash_autov2": sha[:10].upper(),
        "abs_path": str(path),
        "source": "hash_only",
    }


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def process_essential_ltx() -> list[dict]:
    path = MANIFESTS / "essential_ltx.json"
    data = load_json(path)
    report = []
    for it in data.get("items") or []:
        if it.get("url"):
            continue
        fn = it.get("filename")
        if not fn:
            report.append({"id": it.get("id"), "status": "no_filename"})
            continue
        print(f"\n[essential_ltx] {fn}")
        local = find_file(fn)
        if not local:
            print("  local file NOT FOUND")
            # still try HF
            hf = resolve_hf_fallback(fn)
            if hf:
                it["url"] = hf["url"]
                it["page"] = hf.get("page")
                it["notes"] = (
                    (it.get("notes") or "")
                    + f" HF fallback {hf['source']}"
                ).strip()
                report.append({"id": it.get("id"), "filename": fn, "status": "hf", **hf})
            else:
                report.append({"id": it.get("id"), "filename": fn, "status": "not_found"})
            continue
        print(f"  found {local}")
        info = hash_and_resolve(local)
        if info and info.get("url"):
            it["url"] = info["url"]
            it["page"] = info.get("page")
            it["notes"] = (
                f"hash AutoV2={info.get('hash_autov2')} "
                f"model {info.get('model_id')} v{info.get('version_id')} "
                f"fileId={info.get('file_id')}"
            )
            report.append({"id": it.get("id"), "filename": fn, "status": "civitai", **info})
        else:
            hf = resolve_hf_fallback(fn)
            if hf:
                it["url"] = hf["url"]
                it["page"] = hf.get("page")
                notes = f"HF fallback (Civitai hash miss)"
                if info and info.get("hash_autov2"):
                    notes += f" AutoV2={info['hash_autov2']}"
                it["notes"] = notes
                report.append(
                    {
                        "id": it.get("id"),
                        "filename": fn,
                        "status": "hf_after_hash_miss",
                        "hash_sha256": (info or {}).get("hash_sha256"),
                        **hf,
                    }
                )
            else:
                report.append(
                    {
                        "id": it.get("id"),
                        "filename": fn,
                        "status": "hash_miss",
                        "hash_sha256": (info or {}).get("hash_sha256"),
                        "abs_path": str(local),
                    }
                )
    save_json(path, data)
    print(f"updated {path}")
    return report


def process_essential_stills() -> list[dict]:
    path = MANIFESTS / "essential_stills.json"
    data = load_json(path)
    report = []
    for it in data.get("items") or []:
        if it.get("url") or it.get("manifest"):
            continue
        fn = it.get("filename")
        if not fn:
            report.append({"id": it.get("id"), "status": "no_filename_or_url"})
            continue
        print(f"\n[essential_stills] {fn}")
        local = find_file(fn)
        if not local:
            print("  local file NOT FOUND")
            report.append({"id": it.get("id"), "filename": fn, "status": "not_found"})
            continue
        info = hash_and_resolve(local)
        if info and info.get("url"):
            it["url"] = info["url"]
            it["page"] = info.get("page")
            it["notes"] = (
                (it.get("notes") or "")
                + f" hash AutoV2={info.get('hash_autov2')} model {info.get('model_id')} v{info.get('version_id')}"
            ).strip()
            report.append({"id": it.get("id"), "filename": fn, "status": "civitai", **info})
        else:
            report.append(
                {
                    "id": it.get("id"),
                    "filename": fn,
                    "status": "hash_miss",
                    "hash_sha256": (info or {}).get("hash_sha256"),
                }
            )
    save_json(path, data)
    print(f"updated {path}")
    return report


def process_illustrious_loras(*, limit: int = 0) -> list[dict]:
    path = MANIFESTS / "loras_illustrious.json"
    if not path.is_file():
        return []
    data = load_json(path)
    report = []
    items = data.get("items") or []
    todo = [it for it in items if not it.get("url") and it.get("abs_path")]
    if limit > 0:
        todo = todo[:limit]
    print(f"\n[loras_illustrious] hashing {len(todo)} / {len(items)} without url")
    for i, it in enumerate(todo):
        p = Path(it["abs_path"])
        if not p.is_file():
            # try rediscover by filename
            alt = find_file(it.get("filename") or p.name)
            if not alt:
                report.append(
                    {"filename": it.get("filename"), "status": "missing_file"}
                )
                continue
            p = alt
            it["abs_path"] = str(p)
        print(f"\n[{i+1}/{len(todo)}] {p.name}")
        info = hash_and_resolve(p)
        if info and info.get("url"):
            it["url"] = info["url"]
            it["page"] = info.get("page")
            it["model_id"] = info.get("model_id")
            it["version_id"] = info.get("version_id")
            it["file_id"] = info.get("file_id")
            it["model_name"] = info.get("model_name")
            it["base_model"] = info.get("base_model")
            it["trained_words"] = info.get("trained_words") or []
            it["hash_autov2"] = info.get("hash_autov2")
            it["hash_sha256"] = info.get("hash_sha256")
            it["source"] = "local+civitai_hash"
            report.append({"filename": p.name, "status": "civitai", **info})
        else:
            it["hash_sha256"] = (info or {}).get("hash_sha256")
            it["hash_autov2"] = (info or {}).get("hash_autov2")
            report.append(
                {
                    "filename": p.name,
                    "status": "hash_miss",
                    "hash_sha256": (info or {}).get("hash_sha256"),
                }
            )
        # gentle rate limit
        time.sleep(0.15)
    # recount linked
    data["linked_count"] = sum(1 for x in items if x.get("url"))
    data["fetched_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    save_json(path, data)
    print(f"updated {path} linked={data['linked_count']}/{len(items)}")
    return report


def write_report(sections: dict[str, list]) -> None:
    lines = [
        "# Hash lookup report",
        "",
        f"**When:** {datetime.now(timezone.utc).isoformat()}",
        "",
    ]
    for title, rows in sections.items():
        lines.append(f"## {title}")
        lines.append("")
        hit = sum(1 for r in rows if r.get("status") in ("civitai", "hf", "hf_after_hash_miss"))
        miss = sum(1 for r in rows if r.get("status") in ("hash_miss", "not_found", "missing_file"))
        lines.append(f"Resolved: **{hit}** · Miss/not found: **{miss}** · Total: **{len(rows)}**")
        lines.append("")
        lines.append("| Item | Status | URL |")
        lines.append("|------|--------|-----|")
        for r in rows:
            name = r.get("filename") or r.get("id") or "?"
            st = r.get("status")
            url = r.get("url") or ""
            lines.append(f"| `{name}` | {st} | {url} |")
        lines.append("")
    out = MANIFESTS / "hash_lookup_report.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {out}")


def refresh_illustrious_links_md() -> None:
    path = MANIFESTS / "loras_illustrious.json"
    if not path.is_file():
        return
    data = load_json(path)
    lines = [
        "# Illustrious LoRAs — local inventory + download links",
        "",
        f"**Fetched:** {data.get('fetched_at')}",
        f"**Local installed:** {data.get('local_count')} · "
        f"**With Civitai link:** {data.get('linked_count')} · "
        f"**Essentials resolved:** "
        f"{sum(1 for e in (data.get('essential_items') or []) if e.get('url'))}/"
        f"{len(data.get('essential_items') or [])}",
        "",
        "Place files in: `models/loras/illustrious/`",
        "",
        "## Essential (locked stack)",
        "",
        "| ID | Filename | download | page |",
        "|----|----------|----------|------|",
    ]
    for e in data.get("essential_items") or []:
        lines.append(
            f"| `{e.get('id')}` | `{e.get('filename')}` | "
            f"{e.get('url') or '**MISSING**'} | {e.get('page') or ''} |"
        )
    lines += [
        "",
        "## Installed (with Civitai link)",
        "",
        "| Filename | Size MB | Civitai |",
        "|----------|---------|---------|",
    ]
    linked = [it for it in (data.get("items") or []) if it.get("url")]
    unlinked = [it for it in (data.get("items") or []) if not it.get("url")]
    for it in linked:
        lines.append(
            f"| `{it.get('filename')}` | {it.get('size_mb') or '?'} | {it.get('url')} |"
        )
    lines += [
        "",
        f"## Installed without Civitai link ({len(unlinked)})",
        "",
        "| Filename | Size MB | AutoV2 |",
        "|----------|---------|--------|",
    ]
    for it in unlinked:
        lines.append(
            f"| `{it.get('filename')}` | {it.get('size_mb') or '?'} | "
            f"{it.get('hash_autov2') or ''} |"
        )
    lines.append("")
    (MANIFESTS / "loras_illustrious_links.md").write_text(
        "\n".join(lines), encoding="utf-8"
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--loras-only", action="store_true")
    ap.add_argument("--essentials-only", action="store_true")
    ap.add_argument("--limit", type=int, default=0, help="Limit LoRA hash count")
    args = ap.parse_args()

    sections: dict[str, list] = {}
    if not args.loras_only:
        sections["essential_ltx"] = process_essential_ltx()
        sections["essential_stills"] = process_essential_stills()
    if not args.essentials_only:
        sections["loras_illustrious"] = process_illustrious_loras(limit=args.limit)
        refresh_illustrious_links_md()
    write_report(sections)

    print("\n======== DONE ========")
    for k, rows in sections.items():
        hit = sum(
            1
            for r in rows
            if r.get("status") in ("civitai", "hf", "hf_after_hash_miss")
        )
        print(f"  {k}: resolved {hit}/{len(rows)}")


if __name__ == "__main__":
    main()
