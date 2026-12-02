"""HuggingFace helpers for Downloads tab (outline §4)."""
from __future__ import annotations

from typing import Any
from urllib.parse import quote

import json
import urllib.error
import urllib.request

from prompt_factory.downloads.civitai import TYPE_TO_SUBDIR
from prompt_factory import net_ssl


def _headers(token: str | None) -> dict[str, str]:
    h = {"User-Agent": "PromptFactory/0.4", "Accept": "application/json"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def search_models(
    query: str,
    *,
    token: str | None = None,
    limit: int = 20,
    filter_str: str | None = None,
) -> dict[str, Any]:
    """Best-effort HF model search via hub API."""
    q = (query or "").strip()
    if not q:
        return {"items": [], "count": 0}
    params = f"search={quote(q)}&limit={max(1, min(50, limit))}&full=false&config=false"
    if filter_str:
        params += f"&filter={quote(filter_str)}"
    url = f"https://huggingface.co/api/models?{params}"
    req = urllib.request.Request(url, headers=_headers(token), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=30, context=net_ssl.context()) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as e:
        return {"error": f"HTTP {e.code}", "details": e.read()[:300].decode("utf-8", errors="replace")}
    except Exception as e:
        return {"error": str(e)}

    items = []
    for m in data if isinstance(data, list) else []:
        repo = m.get("id") or m.get("modelId") or ""
        pipeline = m.get("pipeline_tag") or ""
        tags = m.get("tags") or []
        subdir = guess_subdir(repo, pipeline, tags)
        items.append(
            {
                "repo_id": repo,
                "pipeline_tag": pipeline,
                "tags": tags[:12],
                "downloads": m.get("downloads"),
                "likes": m.get("likes"),
                "subdir": subdir,
                "page": f"https://huggingface.co/{repo}",
                "family": family_from_tags(repo, tags),
            }
        )
    return {"items": items, "count": len(items)}


def list_repo_files(
    repo_id: str,
    *,
    token: str | None = None,
) -> dict[str, Any]:
    url = f"https://huggingface.co/api/models/{quote(repo_id, safe='/')}/tree/main"
    req = urllib.request.Request(url, headers=_headers(token), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=45, context=net_ssl.context()) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as e:
        return {"error": f"HTTP {e.code}", "details": e.read()[:300].decode("utf-8", errors="replace")}
    except Exception as e:
        return {"error": str(e)}

    files = []
    for row in data if isinstance(data, list) else []:
        if row.get("type") != "file":
            continue
        path = row.get("path") or ""
        size = row.get("size") or 0
        if not path:
            continue
        files.append(
            {
                "path": path,
                "size": size,
                "size_mb": round(size / (1024 * 1024), 2) if size else 0,
                "url": f"https://huggingface.co/{repo_id}/resolve/main/{path}",
                "subdir": guess_subdir(repo_id, "", [path]),
            }
        )
    return {"repo_id": repo_id, "files": files, "count": len(files)}


def guess_subdir(repo_id: str, pipeline: str, tags: list[str]) -> str:
    from prompt_factory.downloads.krea2 import looks_krea2_name

    if looks_krea2_name(repo_id, *tags):
        return "diffusion_models"
    blob = " ".join([repo_id, pipeline] + list(tags)).lower()
    if any(x in blob for x in ("lora", "lycoris", "locon")):
        if "flux" in blob:
            return "loras/flux"
        if "anima" in blob:
            return "loras/anima"
        if "ltx" in blob:
            return "loras/LTX-2.3"
        return "loras/illustrious"
    if "vae" in blob:
        return "vae"
    if any(x in blob for x in ("gguf", "unet", "diffusion", "transformer")):
        if "ltx" in blob:
            return "diffusion_models/LTX-2.3"

        if "flux" in blob:
            return "diffusion_models/flux"
        return "diffusion_models"
    if any(x in blob for x in ("text-encoder", "clip", "t5", "gemma", "qwen")):
        return "text_encoders"
    if "embedding" in blob or "textual" in blob:
        return "embeddings"
    if "controlnet" in blob:
        return "controlnet"
    if "upscale" in blob:
        return "upscale_models"
    if any(x in blob for x in ("checkpoint", "safetensors", "sdxl", "illustrious")):
        if "flux" in blob:
            return "checkpoints/flux"
        if "anima" in blob:
            return "checkpoints/anima"
        return "checkpoints/illustrious"
    return TYPE_TO_SUBDIR.get("Other", "other")


def family_from_tags(repo_id: str, tags: list[str]) -> str:
    blob = " ".join([repo_id] + list(tags)).lower()
    if "anima" in blob:
        return "anima"
    if "flux" in blob or "krea" in blob:
        return "fluxkrea2"
    if "ltx" in blob:
        return "ltx"
    if any(x in blob for x in ("illustrious", "sdxl", "pony", "noobai")):
        return "illustrious"
    return "other"



