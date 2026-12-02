"""After a model download, check what that model family still needs - and offer it.

Today this covers Anima: its VAE, its text encoder, and the Turbo LoRA that
every Anima job uses. When the first Anima model arrives (downloaded in The
Summoning Circle, or copied in by hand), the web page shows a window that lists
the missing files with a "Download them" button.

Offers live in data/requirement_offers.json. Owner only (routes are on no access list).
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OFFERS = ROOT / "data" / "requirement_offers.json"
_lock = threading.Lock()


def looks_anima(text: str) -> bool:
    t = (text or "").lower().replace("\\", "/")
    return "anima" in t and "illustrious" not in t and "illust" not in t and "turbo_for_anima" not in t \
        and "turbo-anima" not in t


def _load() -> dict[str, Any]:
    try:
        d = json.loads(OFFERS.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            d.setdefault("offers", [])
            d.setdefault("dismissed", {})
            return d
    except (OSError, ValueError):
        pass
    return {"offers": [], "dismissed": {}}


def _save(d: dict[str, Any]) -> None:
    OFFERS.parent.mkdir(parents=True, exist_ok=True)
    OFFERS.write_text(json.dumps(d, indent=1) + "\n", encoding="utf-8")


def _public(m: dict[str, Any]) -> dict[str, Any]:
    r = m.get("download") or {}
    return {"role": m.get("role"), "display_name": m.get("display_name"), "recipe_key": m.get("recipe_key"),
            "file": r.get("filename"), "size_mb": r.get("size_mb"), "where": r.get("where"),
            "needs_civitai": bool(r.get("needs_civitai")), "can_download": bool(r)}


def _missing(cfg: dict[str, Any], family: str) -> list[dict[str, Any]]:
    from prompt_factory.preflight import missing_on_disk

    return missing_on_disk(cfg, family)


def _upsert(d: dict[str, Any], family: str, model: str, missing: list[dict[str, Any]]) -> dict[str, Any]:
    for o in d["offers"]:
        if o.get("family") == family and o.get("status") == "open":
            o["missing"] = [_public(m) for m in missing]
            o["model"] = model or o.get("model")
            return o
    o = {"id": uuid.uuid4().hex[:10], "family": family, "model": model, "status": "open",
         "created": time.time(), "missing": [_public(m) for m in missing]}
    d["offers"].append(o)
    d["offers"] = d["offers"][-20:]
    return o


def _is_model_download(job: Any) -> bool:
    sub = (getattr(job, "subdir", "") or "").lower().replace("\\", "/")
    mtype = (getattr(job, "model_type", "") or "").lower()
    return (sub.startswith(("checkpoints", "diffusion_models", "unet"))
            or mtype in ("checkpoint", "checkpoints", "diffusion_model", "unet", "model"))


def note_download(cfg: dict[str, Any], job: Any) -> None:
    """Called by the downloader when a job is done."""
    meta = getattr(job, "meta", None) or {}
    if meta.get("preflight"):
        return  # one of the requirement files itself
    name = f"{getattr(job, 'subdir', '')}/{getattr(job, 'filename', '')}"
    if not (getattr(job, "family", "") == "anima" or looks_anima(name)) or not _is_model_download(job):
        return
    missing = _missing(cfg, "anima")
    with _lock:
        d = _load()
        d["dismissed"].pop("anima", None)          # a new Anima model: ask again
        if missing:
            _upsert(d, "anima", getattr(job, "filename", ""), missing)
        _save(d)


def _anima_model_on_disk(cfg: dict[str, Any]) -> str:
    from prompt_factory.preflight import _models_root

    root = _models_root(cfg)
    for folder in ("checkpoints", "diffusion_models", "unet"):
        base = root / folder
        if not base.is_dir():
            continue
        for p in base.rglob("*.safetensors"):
            if looks_anima(str(p.relative_to(base))):
                return str(p.relative_to(base))
    return ""


def current(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Open offers, re-checked against the disk. Also catches an Anima model
    that was copied in by hand (unless the owner said "not now" to it)."""
    with _lock:
        d = _load()
        changed = False
        for o in d["offers"]:
            if o.get("status") != "open":
                continue
            still = _missing(cfg, o.get("family", "anima"))
            if not still:
                o["status"] = "done"
                changed = True
            elif len(still) != len(o.get("missing") or []):
                o["missing"] = [_public(m) for m in still]
                changed = True
        if not any(o.get("status") == "open" and o.get("family") == "anima" for o in d["offers"]) \
                and "anima" not in d["dismissed"]:
            model = _anima_model_on_disk(cfg)
            if model:
                still = _missing(cfg, "anima")
                if still:
                    _upsert(d, "anima", model, still)
                    changed = True
        if changed:
            _save(d)
        return [o for o in d["offers"] if o.get("status") == "open"]


def check_checkpoint(cfg: dict[str, Any], checkpoint: str) -> dict[str, Any]:
    """Before a job: does this checkpoint's family miss files? Opens an offer if so."""
    if not looks_anima(checkpoint or ""):
        return {"ok": True, "family": None, "missing": []}
    missing = _missing(cfg, "anima")
    if not missing:
        return {"ok": True, "family": "anima", "missing": []}
    with _lock:
        d = _load()
        o = _upsert(d, "anima", checkpoint, missing)
        _save(d)
    return {"ok": False, "family": "anima", "offer": o, "missing": o["missing"]}


def accept(cfg: dict[str, Any], offer_id: str) -> dict[str, Any]:
    """Queue every missing file that can be downloaded now."""
    from prompt_factory.preflight import enqueue_download

    with _lock:
        d = _load()
        o = next((x for x in d["offers"] if x.get("id") == offer_id), None)
    if not o:
        return {"ok": False, "error": "This offer is gone. Reload the page."}
    started, waiting, failed = [], [], []
    for m in _missing(cfg, o.get("family", "anima")):
        if not m.get("download"):
            failed.append(m.get("display_name"))
            continue
        r = enqueue_download(cfg, {"role": m.get("role"), "download": m["download"]})
        if r.get("ok"):
            started.append(m.get("display_name"))
        elif r.get("error") == "civitai_key_required":
            waiting.append(m.get("display_name"))
        else:
            failed.append(f"{m.get('display_name')}: {r.get('message') or r.get('error')}")
    with _lock:
        d = _load()
        for x in d["offers"]:
            if x.get("id") == offer_id and not waiting and not failed:
                x["status"] = "accepted"
        _save(d)
    return {"ok": not failed, "started": started, "needs_civitai_key": waiting, "failed": failed}


def dismiss(offer_id: str) -> dict[str, Any]:
    with _lock:
        d = _load()
        for x in d["offers"]:
            if x.get("id") == offer_id:
                x["status"] = "dismissed"
                d["dismissed"][x.get("family", "anima")] = time.time()
        _save(d)
    return {"ok": True}
