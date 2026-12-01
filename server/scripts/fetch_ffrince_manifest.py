#!/usr/bin/env python3
"""Refresh manifests/embeddings_ffrince.json from Civitai API (username=FFrince, nsfw=true)."""
from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "manifests" / "embeddings_ffrince.json"
MD = ROOT / "manifests" / "embeddings_ffrince_links.md"
API = "https://civitai.com/api/v1/models?username=FFrince&nsfw=true&limit=100&sort=Highest%20Rated"
UA = {"User-Agent": "PromptFactory-Build/0.3", "Accept": "application/json"}


def get(url: str) -> dict:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())


def main() -> int:
    url = API
    all_by_id: dict = {}
    page = 0
    while url:
        page += 1
        print(f"page {page}…", flush=True)
        j = None
        for attempt in range(5):
            try:
                j = get(url)
                break
            except Exception as e:
                print(" retry", attempt, e)
                time.sleep(4 * (attempt + 1))
        if not j:
            break
        items = j.get("items") or []
        meta = j.get("metadata") or {}
        new = 0
        for m in items:
            mid = m.get("id")
            if mid not in all_by_id:
                all_by_id[mid] = m
                new += 1
        print(f"  got {len(items)} new={new} unique={len(all_by_id)}")
        url = meta.get("nextPage")
        if new == 0 and page > 1:
            break
        time.sleep(1.0)

    by_model: dict = {}
    for mid, m in all_by_id.items():
        versions = m.get("modelVersions") or []
        for v in versions:
            files = v.get("files") or []
            for f in files:
                fname = f.get("name") or ""
                fn = fname.lower()
                score = (10 if f.get("primary") else 0) + (
                    5 if fn.endswith(".safetensors") else 2 if fn.endswith(".pt") else 0
                )
                prev = by_model.get(mid)
                if prev and score <= prev["_score"]:
                    continue
                vid = v.get("id")
                file_id = f.get("id")
                size_kb = f.get("sizeKB") or 0
                by_model[mid] = {
                    "_score": score,
                    "id": f"ffrince_{mid}_{vid}_{file_id}",
                    "model_id": mid,
                    "model_name": m.get("name") or "",
                    "type": m.get("type") or "",
                    "version_id": vid,
                    "version_name": v.get("name") or "",
                    "file_id": file_id,
                    "filename": fname,
                    "size_kb": size_kb,
                    "size_mb": round(float(size_kb) / 1024, 2) if size_kb else None,
                    "download_url": f.get("downloadUrl")
                    or (f"https://civitai.com/api/download/models/{vid}" if vid else None),
                    "download_url_red": (
                        f"https://civitai.red/api/download/models/{vid}?fileId={file_id}"
                        if vid and file_id
                        else None
                    ),
                    "page": f"https://civitai.red/models/{mid}?modelVersionId={vid}",
                    "subdir": "embeddings/FFrince",
                    "recommended": True,
                }
                break
            if mid in by_model:
                break

    items = []
    for r in by_model.values():
        r.pop("_score", None)
        items.append(r)
    items.sort(key=lambda x: (x.get("filename") or "").lower())
    total_mb = sum((x.get("size_kb") or 0) / 1024 for x in items)
    out = {
        "source_user_page": "https://civitai.red/user/FFrince/models?sort=Highest%20Rated",
        "api": API,
        "creator": "FFrince",
        "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "model_count": len(all_by_id),
        "item_count": len(items),
        "estimated_total_mb": round(total_mb, 1),
        "estimated_total_gb": round(total_mb / 1024, 2),
        "subdir": "embeddings/FFrince",
        "notes": "Requires nsfw=true on API. Prefer download_url_red.",
        "items": items,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, indent=2), encoding="utf-8")
    lines = [
        "# FFrince embeddings — download links",
        "",
        f"Models: **{len(items)}** · ~**{out['estimated_total_gb']} GB**",
        "",
        f"Source: {out['source_user_page']}",
        "",
        "Place files in: `models/embeddings/FFrince/`",
        "",
        "| Filename | Size MB | civitai.red download | page |",
        "|----------|---------|----------------------|------|",
    ]
    for r in items:
        lines.append(
            f"| `{r['filename']}` | {r.get('size_mb') or '?'} | "
            f"{r.get('download_url_red') or r.get('download_url')} | [model]({r['page']}) |"
        )
    MD.write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote {OUT} ({len(items)} files, ~{out['estimated_total_gb']} GB)")
    print(f"Wrote {MD}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
