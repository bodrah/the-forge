"""CivitAI client for Prompt Factory Downloads tab.

Patterns from Civicomfy + DonutNodes:
  - Bearer Authorization header
  - GET /api/v1/models search with nsfw=true for full catalog
  - GET /api/v1/model-versions/by-hash/{hash}
  - type field → models/ subfolder routing
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlencode

import urllib.request
import urllib.error
import json

from prompt_factory.downloads.family import family_for_base_model
from prompt_factory import net_ssl

BASE = "https://civitai.com/api/v1"

# Civicomfy-style type → relative subdir under models root
TYPE_TO_SUBDIR: dict[str, str] = {
    "Checkpoint": "checkpoints",
    "LORA": "loras",
    "LoCon": "loras",
    "LyCORIS": "loras",
    "VAE": "vae",
    "TextualInversion": "embeddings",
    "Hypernetwork": "hypernetworks",
    "Controlnet": "controlnet",
    "Upscaler": "upscale_models",
    "MotionModule": "motion_models",
    "UNET": "diffusion_models",
    "Wildcards": "wildcards",
    "Poses": "poses",
    "Other": "other",
}

# Family-aware subdir overrides (outline: auto-route + family folders)
FAMILY_SUBDIR: dict[str, dict[str, str]] = {
    "illustrious": {
        "Checkpoint": "checkpoints/illustrious",
        "LORA": "loras/illustrious",
        "TextualInversion": "embeddings",
    },
    "anima": {
        "Checkpoint": "checkpoints/anima",
        "LORA": "loras/anima",
        "UNET": "diffusion_models/anima",
    },
    "krea2": {
        "Checkpoint": "diffusion_models",
        "UNET": "diffusion_models",
        "LORA": "loras",
        "TextualInversion": "embeddings",
    },
    "fluxkrea2": {
        "Checkpoint": "checkpoints/flux",
        "LORA": "loras/flux",
        "UNET": "diffusion_models/flux",
    },
    "ltx": {
        "LORA": "loras/LTX-2.3",
        "Checkpoint": "diffusion_models/LTX-2.3",
        "UNET": "diffusion_models/LTX-2.3",
    },
}


class CivitaiClient:
    def __init__(self, api_key: str | None = None, *, timeout: int = 45):
        self.api_key = (api_key or "").strip() or None
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json", "User-Agent": "PromptFactory/0.4"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        qs = urlencode({k: v for k, v in (params or {}).items() if v is not None}, doseq=True)
        url = f"{BASE}/{path.lstrip('/')}"
        if qs:
            url = f"{url}?{qs}"
        req = urllib.request.Request(url, headers=self._headers(), method="GET")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=net_ssl.context()) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")[:500]
            return {"error": f"HTTP {e.code}", "details": body, "status_code": e.code}
        except Exception as e:
            return {"error": net_ssl.explain(e), "details": None, "status_code": None}

    def search(
        self,
        query: str = "",
        *,
        types: list[str] | None = None,
        base_models: list[str] | None = None,
        sort: str = "Most Downloaded",
        period: str = "AllTime",
        limit: int = 20,
        page: int = 1,
        nsfw: bool = True,
        family: str | None = None,
    ) -> dict[str, Any]:
        """Search models. nsfw=True by default (Donut/PF NSFW pipeline).

        Note: CivitAI rejects ``page`` when ``query`` is set — use cursor pagination.
        We omit page for query searches (first page only unless cursor provided).
        """
        params: dict[str, Any] = {
            "limit": max(1, min(100, limit)),
            "sort": sort,
            "period": period,
            "nsfw": "true" if nsfw else "false",
        }
        if query:
            params["query"] = query
            # page param invalid with query search (API 400 → use cursor)
        else:
            params["page"] = max(1, page)
        if types:
            # API expects repeated types= or single; use first if one, else list doseq
            params["types"] = types if len(types) > 1 else types[0]
        # Single baseModels string works more reliably than multi-list on REST
        if base_models:
            params["baseModels"] = base_models[0] if len(base_models) == 1 else base_models
        # Family → primary base model filter (post-filter softens multi-base)
        if family and not base_models:
            fam_map = {
                "illustrious": "Illustrious",
                "fluxkrea2": "Flux.1 D",
                "ltx": "LTXV",
                # Anima often baseModel=Other — filter client-side by name
            }
            if family.lower() in fam_map:
                params["baseModels"] = fam_map[family.lower()]

        raw = self._get("models", params)
        if "error" in raw:
            # Retry without baseModels if filter rejected
            if params.get("baseModels") and "400" in str(raw.get("error")):
                params.pop("baseModels", None)
                raw = self._get("models", params)
            # Transient overload
            if raw.get("status_code") == 503:
                import time

                time.sleep(1.2)
                raw = self._get("models", params)
            if "error" in raw:
                return raw

        items = []
        for m in raw.get("items") or []:
            if not isinstance(m, dict):
                continue
            model_type = m.get("type") or "Other"
            versions = m.get("modelVersions") or []
            ver = versions[0] if versions else {}
            base = ver.get("baseModel") or ""
            fam = family_for_base_model(base)
            # Anima name heuristic (base often "Other")
            name = m.get("name") or ""
            if "anima" in name.lower() or "anima" in (ver.get("name") or "").lower():
                fam = "anima"
            from prompt_factory.downloads.krea2 import looks_krea2_name

            if fam != "anima" and looks_krea2_name(name, ver.get("name")):
                fam = "krea2"
            files = ver.get("files") or []
            primary = None
            for f in files:
                if f.get("primary"):
                    primary = f
                    break
            if primary is None and files:
                primary = files[0]
            dl = (primary or {}).get("downloadUrl") or ""
            size_kb = (primary or {}).get("sizeKB") or 0
            images = ver.get("images") or m.get("images") or []
            thumb = ""
            if images and isinstance(images[0], dict):
                thumb = images[0].get("url") or ""
            subdir = self.subdir_for(model_type, fam)
            items.append(
                {
                    "id": m.get("id"),
                    "name": name,
                    "type": model_type,
                    "base_model": base,
                    "family": fam,
                    "version_id": ver.get("id"),
                    "version_name": ver.get("name"),
                    "creator": (m.get("creator") or {}).get("username"),
                    "download_url": dl,
                    "page": f"https://civitai.com/models/{m.get('id')}"
                    + (f"?modelVersionId={ver.get('id')}" if ver.get("id") else ""),
                    "filename": (primary or {}).get("name"),
                    "size_kb": size_kb,
                    "subdir": subdir,
                    "thumbnail": thumb,
                    "nsfw": m.get("nsfw"),
                    "stats": m.get("stats") or {},
                    "trained_words": ver.get("trainedWords") or [],
                }
            )

        # Post-filter Anima hard gate if family requested
        if family and family.lower() == "anima":
            items = [
                i
                for i in items
                if i.get("family") == "anima"
                or "anima" in (i.get("name") or "").lower()
            ]

        return {
            "items": items,
            "metadata": raw.get("metadata") or {},
            "count": len(items),
        }

    def by_hash(self, file_hash: str) -> dict[str, Any]:
        """Donut-style hash lookup → version info."""
        h = (file_hash or "").strip()
        if not h:
            return {"error": "empty hash"}
        raw = self._get(f"model-versions/by-hash/{h}")
        if "error" in raw:
            return raw
        model = raw.get("model") or {}
        base = raw.get("baseModel") or ""
        fam = family_for_base_model(base)
        mtype = model.get("type") or "Other"
        from prompt_factory.downloads.krea2 import looks_krea2_name

        if looks_krea2_name(model.get("name"), raw.get("name")):
            fam = "krea2"
        return {
            "model_id": model.get("id") or raw.get("modelId"),
            "model_name": model.get("name"),
            "version_id": raw.get("id"),
            "version_name": raw.get("name"),
            "base_model": base,
            "family": fam,
            "type": mtype,
            "trained_words": raw.get("trainedWords") or [],
            "download_url": next(
                (f.get("downloadUrl") for f in (raw.get("files") or []) if f.get("downloadUrl")),
                None,
            ),
            "page": f"https://civitai.com/models/{model.get('id') or raw.get('modelId')}",
            "subdir": self.subdir_for(mtype, fam),
            "raw": raw,
        }

    def model_info(self, model_id: int) -> dict[str, Any]:
        return self._get(f"models/{model_id}")

    def version_info(self, version_id: int) -> dict[str, Any]:
        return self._get(f"model-versions/{version_id}")

    @staticmethod
    def subdir_for(model_type: str, family: str | None = None) -> str:
        mt = model_type or "Other"
        if family and family in FAMILY_SUBDIR and mt in FAMILY_SUBDIR[family]:
            return FAMILY_SUBDIR[family][mt]
        return TYPE_TO_SUBDIR.get(mt, TYPE_TO_SUBDIR.get(mt.upper(), "other"))

    @staticmethod
    def parse_civitai_url(text: str) -> tuple[int | None, int | None]:
        """Parse model id / version id from URL or bare id (Civicomfy helper)."""
        s = (text or "").strip()
        if not s:
            return None, None
        m = re.search(r"models/(\d+)", s)
        mid = int(m.group(1)) if m else (int(s) if s.isdigit() else None)
        v = re.search(r"modelVersionId=(\d+)", s)
        vid = int(v.group(1)) if v else None
        return mid, vid
