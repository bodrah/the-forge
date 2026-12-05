"""Something a job needs is missing: offer to get it, then put it in place.

ComfyUI checks every job before it runs it. Two kinds of refusal mean "this PC
lacks something":

  - value_not_in_list on a model input: a model file is not in its folder
    (a checkpoint, VAE, text encoder, LoRA, upscaler, face finder, ...)
  - missing_node_type: a ComfyUI node pack is not installed

`ComfyClient.queue_prompt` hands every refusal to `report()`. This module works
out where each missing thing can come from, in this order:

  1. this PC: the same file (or a known other name of it) in another folder,
     so it is linked or copied into place under the name the job asks for
  2. a file The Forge itself uses (official download places)
  3. CivitAI: a model whose file has exactly this name
  4. Hugging Face: a repository that has a file with exactly this name.
     Only .safetensors and .gguf from unknown uploaders, because those two
     formats cannot run code; other formats only from known publishers.
  5. node packs: the list ComfyUI-Manager publishes (node name -> GitHub repo)

Each missing thing is shown in ONE window ("offer") in the web page and the
apps (/api/requirements/offers). Nothing downloads before the owner says yes.
Yes = files are downloaded or copied to <ComfyUI models>/<folder>/<name the job
asks for>, node packs are cloned into custom_nodes, ComfyUI is restarted when
nodes were added, and then the jobs that failed for it go back in the queue.

Offers live in data/missing_offers.json.
"""
from __future__ import annotations

import contextvars
import json
import os
import re
import shutil
import subprocess
import threading
import time
import traceback
import uuid
from pathlib import Path, PurePosixPath
from typing import Any, Callable

SERVER_DIR = Path(__file__).resolve().parents[1]
OFFERS = SERVER_DIR / "data" / "missing_offers.json"
NODE_CACHE = SERVER_DIR / "data" / "node_map_cache.json"
NODE_MAP_URL = "https://raw.githubusercontent.com/ltdrdata/ComfyUI-Manager/main/extension-node-map.json"
NODE_STATS_URL = "https://raw.githubusercontent.com/ltdrdata/ComfyUI-Manager/main/github-stats.json"

MODEL_EXT = (".safetensors", ".sft", ".gguf", ".ckpt", ".pt", ".pth", ".bin", ".onnx", ".pkl")
SAFE_EXT = (".safetensors", ".sft", ".gguf")       # file formats that cannot run code
# Publishers whose files are trusted in any format.
TRUSTED_HF = {
    "comfy-org", "comfyanonymous", "city96", "kijai", "lightricks", "black-forest-labs",
    "stabilityai", "bingsu", "kim2091", "unsloth", "lllyasviel", "circlestone-labs",
    "quantstack", "lightx2v", "qwen", "google", "openai", "facebook", "runwayml",
    "madebyollin", "xinsir", "h94", "ultralytics",
}

_lock = threading.RLock()
_resolving: set[str] = set()      # offers whose look-up thread is running
_retry_hook: Callable[[list[str]], int] | None = None

# The queue job running in this thread, and what it found missing. Set by the queue loop.
current_job: contextvars.ContextVar[str | None] = contextvars.ContextVar("forge_current_job", default=None)
job_hits: contextvars.ContextVar[list | None] = contextvars.ContextVar("forge_job_hits", default=None)


def set_retry_hook(fn: Callable[[list[str]], int]) -> None:
    """The queue gives a function that puts failed jobs back in the line (returns how many)."""
    global _retry_hook
    _retry_hook = fn


# ── reading ComfyUI's refusal ───────────────────────────────────────────────
# Which models folder a loader input reads from. A few loaders share the input
# name "model_name", so the node type decides for those.
_BY_CLASS = {
    ("UpscaleModelLoader", "model_name"): "upscale_models",
    ("UltralyticsDetectorProvider", "model_name"): "ultralytics",
    ("SAMLoader", "model_name"): "sams",
    ("CLIPVisionLoader", "clip_name"): "clip_vision",
    ("LatentUpscaleModelLoader", "model_name"): "latent_upscale_models",
    ("UnetLoaderGGUF", "unet_name"): "diffusion_models",
    ("UnetLoaderGGUFAdvanced", "unet_name"): "diffusion_models",
    ("CLIPLoaderGGUF", "clip_name"): "text_encoders",
    ("DualCLIPLoaderGGUF", "clip_name1"): "text_encoders",
    ("DualCLIPLoaderGGUF", "clip_name2"): "text_encoders",
    ("TripleCLIPLoaderGGUF", "clip_name1"): "text_encoders",
    ("TripleCLIPLoaderGGUF", "clip_name2"): "text_encoders",
    ("TripleCLIPLoaderGGUF", "clip_name3"): "text_encoders",
    ("PhotoMakerLoader", "photomaker_model_name"): "photomaker",
    ("UpscaleModelLoaderAdvanced", "model_name"): "upscale_models",
}
_BY_INPUT = {
    "ckpt_name": "checkpoints",
    "vae_name": "vae",
    "lora_name": "loras",
    "unet_name": "diffusion_models",
    "clip_name": "text_encoders",
    "clip_name1": "text_encoders",
    "clip_name2": "text_encoders",
    "clip_name3": "text_encoders",
    "clip_name4": "text_encoders",
    "text_encoder": "text_encoders",
    "control_net_name": "controlnet",
    "style_model_name": "style_models",
    "gligen_name": "gligen",
    "upscale_model": "upscale_models",
    "hypernetwork_name": "hypernetworks",
}
# Which CivitAI model types live in a folder.
_CIVITAI_TYPES = {
    "checkpoints": ["Checkpoint"],
    "diffusion_models": ["Checkpoint"],
    "loras": ["LORA", "LoCon", "DoRA"],
    "vae": ["VAE"],
    "upscale_models": ["Upscaler"],
    "embeddings": ["TextualInversion"],
    "controlnet": ["Controlnet"],
}


def folder_for(class_type: str, input_name: str) -> str | None:
    return _BY_CLASS.get((class_type, input_name)) or _BY_INPUT.get(input_name)


def _options(input_config: Any) -> list[str]:
    """The list of names ComfyUI offered for an input (old and new formats)."""
    if not isinstance(input_config, list) or not input_config:
        return []
    first = input_config[0]
    if isinstance(first, list):
        return [str(x) for x in first]
    if first == "COMBO" and len(input_config) > 1 and isinstance(input_config[1], dict):
        return [str(x) for x in (input_config[1].get("options") or [])]
    return []


def _looks_like_file(v: str) -> bool:
    return v.strip().lower().endswith(MODEL_EXT)


def parse_refusal(data: Any) -> list[dict[str, Any]]:
    """ComfyUI's /prompt refusal (the JSON of a 400 answer) -> the missing things."""
    out: list[dict[str, Any]] = []
    if not isinstance(data, dict):
        return out
    err = data.get("error")
    if isinstance(err, dict) and err.get("type") == "missing_node_type":
        ct = (err.get("extra_info") or {}).get("class_type")
        if ct:
            out.append({"kind": "node", "class_type": str(ct)})
    for ne in (data.get("node_errors") or {}).values():
        if not isinstance(ne, dict):
            continue
        ct = str(ne.get("class_type") or "")
        for e in ne.get("errors") or []:
            if not isinstance(e, dict) or e.get("type") != "value_not_in_list":
                continue
            ex = e.get("extra_info") or {}
            inp = str(ex.get("input_name") or "")
            val = ex.get("received_value")
            for v in (val if isinstance(val, list) else [val]):
                if not isinstance(v, str) or not _looks_like_file(v):
                    continue      # a sampler or size choice is not a missing file
                out.append({"kind": "model", "class_type": ct, "input": inp, "name": v.strip(),
                            "folder": folder_for(ct, inp) or _folder_from_options(_options(ex.get("input_config")))})
    return out


def _folder_from_options(options: list[str]) -> str | None:
    """A loader The Forge does not know: ComfyUI's list of choices for the input
    is the content of one models folder, so find the folder with the same files."""
    if not options:
        return None
    try:
        import urllib.request

        from prompt_factory import features

        url = features._comfy_url(_cfg())
        with urllib.request.urlopen(url + "/models", timeout=4) as r:
            folders = json.loads(r.read().decode("utf-8"))
        want = set(options)
        best, score = None, 0
        for f in folders:
            with urllib.request.urlopen(url + "/models/" + f, timeout=4) as r:
                have = set(json.loads(r.read().decode("utf-8")))
            s = len(want & have)
            if s > score:
                best, score = f, s
        return best if score >= max(1, len(want) // 2) else None
    except Exception:  # noqa: BLE001
        return None


def _key(item: dict[str, Any]) -> str:
    if item.get("kind") == "node":
        return "node:" + str(item.get("class_type"))
    return "model:%s:%s" % (item.get("folder") or "?", str(item.get("name") or "").replace("\\", "/").lower())


def is_local_engine(base_url: str) -> bool:
    """Only a ComfyUI on this PC can be fixed from here (a remote box has its own disk)."""
    u = (base_url or "").lower()
    host = u.split("//")[-1].split("/")[0].rsplit(":", 1)[0].strip("[]")
    return host in ("127.0.0.1", "localhost", "::1") and "/api/agentbox/" not in u


# ── the offers file ─────────────────────────────────────────────────────────
def _load() -> dict[str, Any]:
    try:
        d = json.loads(OFFERS.read_text(encoding="utf-8"))
        if isinstance(d, dict) and isinstance(d.get("offers"), list):
            return d
    except (OSError, ValueError):
        pass
    return {"offers": []}


def _save(d: dict[str, Any]) -> None:
    OFFERS.parent.mkdir(parents=True, exist_ok=True)
    d["offers"] = d["offers"][-30:]
    tmp = OFFERS.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, OFFERS)


def _find(d: dict[str, Any], oid: str) -> dict[str, Any] | None:
    return next((o for o in d["offers"] if o.get("id") == oid), None)


def report(items: list[dict[str, Any]], *, base_url: str = "", job_id: str | None = None) -> None:
    """ComfyUI refused a job for these missing things. Never raises."""
    try:
        if not items or not is_local_engine(base_url):
            return
        job_id = job_id or current_job.get()
        hits = job_hits.get()
        if hits is not None:
            hits.extend(items)
        new_offer = None
        with _lock:
            d = _load()
            now = time.time()
            for it in items:
                it["key"] = _key(it)
            # Already being fixed, or the owner said "not now" a short while ago:
            # remember the job (it goes back in the queue when the fix is done).
            rest = []
            for it in items:
                o = next((o for o in d["offers"] if o.get("status") in ("open", "working")
                          and any(x.get("key") == it["key"] for x in o.get("items", []))), None)
                if o is None:
                    o = next((o for o in d["offers"] if o.get("status") == "dismissed"
                              and now - float(o.get("dismissed_at") or 0) < 1800
                              and any(x.get("key") == it["key"] for x in o.get("items", []))), None)
                if o is not None:
                    if job_id and job_id not in o["jobs"]:
                        o["jobs"].append(job_id)
                    o["hits"] = int(o.get("hits") or 0) + 1
                    o["updated"] = now
                else:
                    rest.append(it)
            if rest:
                o = next((o for o in d["offers"] if o.get("status") == "open"), None)
                if o is None:
                    o = {"id": uuid.uuid4().hex[:10], "kind": "missing", "status": "open", "created": now,
                         "updated": now, "items": [], "jobs": [], "hits": 0, "result": ""}
                    d["offers"].append(o)
                for it in rest:
                    if any(x.get("key") == it["key"] for x in o["items"]):
                        continue
                    o["items"].append({**it, "action": "lookup", "state": "waiting"})
                if job_id and job_id not in o["jobs"]:
                    o["jobs"].append(job_id)
                o["hits"] = int(o.get("hits") or 0) + 1
                o["updated"] = now
                if o["id"] not in _resolving:
                    _resolving.add(o["id"])
                    new_offer = o["id"]
            _save(d)
        if new_offer:
            threading.Thread(target=_resolve_offer, args=(new_offer,), daemon=True,
                             name="missing-lookup").start()
    except Exception:  # noqa: BLE001 - reporting must never break a job
        traceback.print_exc()


def summary_for(items: list[dict[str, Any]]) -> str:
    """One short line for a job's error text."""
    names = []
    for it in items:
        if it.get("kind") == "node":
            names.append(f"ComfyUI node {it.get('class_type')}")
        else:
            names.append(f"{it.get('folder') or 'models'}/{str(it.get('name') or '').replace(chr(92), '/')}")
    names = list(dict.fromkeys(names))
    more = f" and {len(names) - 3} more" if len(names) > 3 else ""
    return "Missing: " + ", ".join(names[:3]) + more + ". The Forge offers to get it (see the window)."


# ── where can it come from ──────────────────────────────────────────────────
def _cfg() -> dict[str, Any]:
    from prompt_factory.config import load_config

    return load_config()


def _models_root(cfg: dict[str, Any]) -> Path:
    from prompt_factory.preflight import _models_root as mr

    return mr(cfg)


def _split(name: str) -> tuple[str, str]:
    """'QwenImage\\qwen_image_vae.safetensors' -> ('QwenImage', 'qwen_image_vae.safetensors')."""
    p = PurePosixPath(str(name).replace("\\", "/").strip("/"))
    sub = str(p.parent) if str(p.parent) not in (".", "") else ""
    return sub, p.name


def _dest(cfg: dict[str, Any], folder: str, name: str) -> Path:
    sub, base = _split(name)
    d = _models_root(cfg) / folder
    return (d / sub / base) if sub else (d / base)


def _catalog(cfg: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], list[set[str]]]:
    """Files The Forge itself uses: {file name (lower): recipe}, plus groups of
    names that are the same file (a job may ask for either)."""
    cat: dict[str, dict[str, Any]] = {}
    groups: list[set[str]] = []
    try:
        from prompt_factory import preflight

        for r in preflight._DOWNLOAD_RECIPES.values():
            cat[_split(r["filename"])[1].lower()] = {
                "url": r["url"], "size_mb": r.get("size_mb"), "where": r.get("where") or "",
                "source": "civitai" if r.get("needs_civitai") else "url",
                "needs_civitai": bool(r.get("needs_civitai")), "needs_hf": bool(r.get("needs_hf"))}
        for req in preflight.anima_requirements(cfg):
            groups.append({_split(w)[1].lower() for w in req["wanted_names"]})
        # the name ComfyUI is asked for can differ from the name of the file online
        if "qwen_3_600m.safetensors" in cat:
            cat.setdefault("qwen_3_06b_base.safetensors", cat["qwen_3_600m.safetensors"])
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    try:
        from prompt_factory import features

        for fid in ("upscale", "faces", "edit"):
            for f in features.needs(fid, cfg).get("files", []):
                if not f.get("url"):
                    continue
                rec = {"url": f["url"], "size_mb": round(float(f.get("size_gb") or 0) * 1024),
                       "where": "Hugging Face (" + f["url"].split("huggingface.co/")[-1].split("/resolve/")[0] + ")",
                       "source": "url", "needs_civitai": False, "needs_hf": False}
                for n in {_split(f.get("filename") or "")[1].lower(), _split(f.get("name") or "")[1].lower()}:
                    if n:
                        cat.setdefault(n, rec)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    return cat, groups


def _on_this_pc(cfg: dict[str, Any], folder: str, names: set[str], dest: Path) -> Path | None:
    """The same file somewhere on this PC: the ComfyUI models folder first
    (another subfolder, or the wrong folder), then other model folders."""
    root = _models_root(cfg)
    look = [root / folder, root]
    try:
        from prompt_factory.model_roots import model_roots

        look += [p for p in model_roots(cfg) if p.resolve() != root.resolve()]
    except Exception:  # noqa: BLE001
        pass
    seen: set[str] = set()
    for base in look:
        try:
            key = str(base.resolve()).lower()
        except OSError:
            continue
        if key in seen or not base.is_dir():
            continue
        seen.add(key)
        for n in names:
            try:
                for p in base.rglob(n):
                    if p.is_file() and p.stat().st_size > 1000 and p.resolve() != dest.resolve():
                        return p
            except OSError:
                continue
    return None


def _http():
    import requests

    s = requests.Session()
    s.headers["User-Agent"] = "the-forge"
    return s


def _civitai(cfg: dict[str, Any], folder: str, base: str) -> dict[str, Any] | None:
    """A CivitAI model with a file of exactly this name. CivitAI cannot search by
    file name, so search by the words in it and compare the file names."""
    from prompt_factory.downloads import get_civitai_key

    key, _ = get_civitai_key(cfg)
    s = _http()
    if key:
        s.headers["Authorization"] = f"Bearer {key}"
    stem = base.rsplit(".", 1)[0]
    spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", stem)
    spaced = " ".join(re.sub(r"[_\-.]+", " ", spaced).split())
    def match(m: dict[str, Any]) -> dict[str, Any] | None:
        for v in m.get("modelVersions") or []:
            for f in v.get("files") or []:
                if str(f.get("name") or "").lower() == base.lower():
                    url = str(f.get("downloadUrl") or "") or f"https://civitai.com/api/download/models/{v.get('id')}"
                    return {"url": url, "size_mb": round(float(f.get("sizeKB") or 0) / 1024) or None,
                            "where": f"CivitAI ({m.get('name')})", "source": "civitai",
                            "needs_civitai": True, "needs_hf": False}
        return None

    opened: set[Any] = set()
    for q in dict.fromkeys([stem.split("_")[0], spaced, spaced.split(" ")[0]]):
        if len(q) < 3:
            continue
        params: dict[str, Any] = {"query": q, "limit": 20, "nsfw": "true"}
        if _CIVITAI_TYPES.get(folder):
            params["types"] = _CIVITAI_TYPES[folder]
        r = s.get("https://civitai.com/api/v1/models", params=params, timeout=30)
        if r.status_code != 200:
            continue
        items = r.json().get("items") or []
        for m in items:
            hit = match(m)
            if hit:
                return hit
        # The search answer often hides the real file names: read the top models in full.
        for m in items[:4]:
            if m.get("id") in opened:
                continue
            opened.add(m.get("id"))
            full = s.get(f"https://civitai.com/api/v1/models/{m.get('id')}", timeout=30)
            if full.status_code == 200:
                hit = match(full.json())
                if hit:
                    return hit
    return None


# Hugging Face search matches repository names only, so files from the big
# ComfyUI publishers are found through a list of everything they publish.
HF_INDEX = SERVER_DIR / "data" / "hf_trusted_index.json"
HF_INDEX_AUTHORS = ("Comfy-Org", "comfyanonymous", "city96", "Kijai", "QuantStack", "lightx2v",
                    "Lightricks", "black-forest-labs")


def _hf_index(s) -> dict[str, list]:
    """{file name (lower): [[repo, path in repo, gated, downloads], ...]}. Kept a day."""
    try:
        d = json.loads(HF_INDEX.read_text(encoding="utf-8"))
        if time.time() - float(d.get("t") or 0) < 86400 and d.get("files"):
            return d["files"]
    except (OSError, ValueError):
        pass
    files: dict[str, list] = {}
    for a in HF_INDEX_AUTHORS:
        try:
            r = s.get("https://huggingface.co/api/models", timeout=60,
                      params={"author": a, "full": "true", "limit": 1000})
            if r.status_code != 200:
                continue
            for m in r.json():
                if m.get("private"):
                    continue
                for sib in m.get("siblings") or []:
                    rf = str(sib.get("rfilename") or "")
                    if rf.lower().endswith(MODEL_EXT):
                        files.setdefault(rf.rsplit("/", 1)[-1].lower(), []).append(
                            [m.get("id"), rf, bool(m.get("gated")), int(m.get("downloads") or 0)])
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    if files:
        HF_INDEX.parent.mkdir(parents=True, exist_ok=True)
        HF_INDEX.write_text(json.dumps({"t": time.time(), "files": files}), encoding="utf-8")
    return files


def _huggingface(cfg: dict[str, Any], base: str) -> dict[str, Any] | None:
    from prompt_factory.downloads import get_hf_token

    tok, _ = get_hf_token(cfg)
    s = _http()
    if tok:
        s.headers["Authorization"] = f"Bearer {tok}"
    hits = []
    for repo, rf, gated, downloads in _hf_index(s).get(base.lower(), []):
        if gated and not tok:
            continue
        hits.append((True, int(downloads), repo, rf))
    if hits:
        return _hf_pick(s, hits)
    stem = base.rsplit(".", 1)[0]
    r = s.get("https://huggingface.co/api/models", timeout=30,
              params={"search": stem, "full": "true", "sort": "downloads", "direction": "-1", "limit": 40})
    if r.status_code != 200:
        return None
    safe = base.lower().endswith(SAFE_EXT)
    for m in r.json():
        repo = str(m.get("id") or "")
        owner = repo.split("/")[0].lower()
        if m.get("private") or (m.get("gated") and not tok):
            continue
        if not safe and owner not in TRUSTED_HF:
            continue          # a format that can run code: only from a known publisher
        for sib in m.get("siblings") or []:
            rf = str(sib.get("rfilename") or "")
            if rf.rsplit("/", 1)[-1].lower() == base.lower():
                hits.append((owner in TRUSTED_HF, int(m.get("downloads") or 0), repo, rf))
    return _hf_pick(s, hits) if hits else None


def _hf_pick(s, hits: list) -> dict[str, Any]:
    hits.sort(key=lambda h: (h[0], h[1]), reverse=True)
    _, _, repo, rf = hits[0]
    url = f"https://huggingface.co/{repo}/resolve/main/{rf}"
    size_mb = None
    try:
        h = s.head(url, allow_redirects=False, timeout=20)
        n = h.headers.get("x-linked-size") or h.headers.get("content-length")
        size_mb = round(int(n) / 1048576) if n else None
    except Exception:  # noqa: BLE001
        pass
    return {"url": url, "size_mb": size_mb, "where": f"Hugging Face ({repo})", "source": "url",
            "needs_civitai": False, "needs_hf": False}


def _resolve_model(cfg: dict[str, Any], it: dict[str, Any]) -> dict[str, Any]:
    name = str(it.get("name") or "")
    sub, base = _split(name)
    folder = it.get("folder")
    if not folder:
        return {"action": "manual", "display_name": base,
                "note": "The Forge cannot tell which models folder this file belongs in."}
    dest = _dest(cfg, folder, name)
    out = {"display_name": base, "folder": folder, "dest": str(dest)}
    if dest.is_file() and dest.stat().st_size > 1000:
        return {**out, "action": "manual",
                "note": "The file is in its place, but ComfyUI does not list it. Restart ComfyUI."}
    cat, groups = _catalog(cfg)
    names = {base.lower()}
    for g in groups:
        if base.lower() in g:
            names |= g
    # 1. this PC: the same file under another folder or another known name
    found = _on_this_pc(cfg, folder, names, dest)
    if found is not None:
        return _gpu_check(cfg, {**out, "action": "copy", "copy_from": str(found),
                                "size_mb": round(found.stat().st_size / 1048576),
                                "where": "this PC (" + str(found) + ")"})
    # 2. a file The Forge itself uses
    rec = next((cat[n] for n in [base.lower(), *sorted(names)] if n in cat), None)
    # 3. CivitAI, 4. Hugging Face
    if rec is None:
        try:
            from prompt_factory.downloads import get_civitai_key

            have_key = bool(get_civitai_key(cfg)[0])
            civ = _civitai(cfg, folder, base) if folder in _CIVITAI_TYPES else None
            if civ and have_key:
                rec = civ
            else:
                rec = _huggingface(cfg, base) or civ
        except Exception:  # noqa: BLE001 - offline: the owner can still place it by hand
            traceback.print_exc()
    if rec is None:
        return {**out, "action": "manual", "note": "Not found online. Put the file here: " + str(dest)}
    return _gpu_check(cfg, {**out, "action": "download", **rec})


# ── can this PC run it ──────────────────────────────────────────────────────
_gpu_cache: dict[str, Any] = {"t": 0.0, "v": None}
_BLACKWELL = re.compile(r"RTX\s*50\d0|Blackwell|\bB[23]00\b|\bGB[23]00\b", re.I)


def _gpu(cfg: dict[str, Any]) -> dict[str, Any] | None:
    """What ComfyUI sees on this PC: {name, type, vram, ram} (bytes). None = unknown."""
    if _gpu_cache["v"] is not None and time.time() - _gpu_cache["t"] < 600:
        return _gpu_cache["v"]
    try:
        import urllib.request

        from prompt_factory import features

        with urllib.request.urlopen(features._comfy_url(cfg) + "/system_stats", timeout=5) as r:
            d = json.loads(r.read().decode("utf-8"))
        dev = (d.get("devices") or [{}])[0]
        info = {"name": str(dev.get("name") or ""), "type": str(dev.get("type") or "").lower(),
                "vram": int(dev.get("vram_total") or 0), "ram": int((d.get("system") or {}).get("ram_total") or 0)}
    except Exception:  # noqa: BLE001 - ComfyUI is not answering: no check, no block
        return None
    _gpu_cache.update(t=time.time(), v=info)
    return info


def _gb(b: float) -> str:
    g = b / 1073741824
    return f"{g:.1f} GB" if g < 10 else f"{g:.0f} GB"


def _fit(gpu: dict[str, Any] | None, size_mb: Any, name: str) -> tuple[str, str]:
    """("ok" | "slow" | "no", why) for one model file on this PC."""
    if not gpu:
        return "ok", ""
    cpu = gpu["type"] == "cpu" or not gpu["vram"]
    if "nvfp4" in name.lower() and not (gpu["type"] == "cuda" and _BLACKWELL.search(gpu["name"])):
        # ComfyUI names a GPU like "cuda:0 NVIDIA GeForce RTX 3080 Ti : cudaMallocAsync"
        plain = re.sub(r"^\w+:\d+\s*", "", gpu["name"]).split(" : ")[0].strip()
        return "no", ("This file needs an NVIDIA RTX 50-series GPU (NVFP4 format). This PC has "
                      + ("no GPU" if cpu else (plain or "another GPU"))
                      + ". Look for an fp8 or GGUF version of this model instead.")
    try:
        size = float(size_mb) * 1048576
    except (TypeError, ValueError):
        size = 0.0
    if size <= 0:
        return ("slow", "ComfyUI found no GPU on this PC. Pictures will be very slow.") if cpu else ("ok", "")
    if size > gpu["vram"] + gpu["ram"] * 0.75:
        return "no", (f"This PC cannot run this file: it is {_gb(size)}, and the GPU memory"
                      f" ({_gb(gpu['vram'])}) plus the system memory ({_gb(gpu['ram'])}) is too small."
                      " Look for a smaller version (fp8 or GGUF) of this model.")
    if cpu:
        return "slow", "ComfyUI found no GPU on this PC. Pictures will be very slow."
    if size > gpu["vram"] * 0.9:
        return "slow", (f"{_gb(size)} is more than your GPU memory ({_gb(gpu['vram'])}). It works, but slowly:"
                        " parts of it wait in system memory.")
    return "ok", ""


def _gpu_check(cfg: dict[str, Any], res: dict[str, Any]) -> dict[str, Any]:
    """Never offer a file this PC cannot run; warn when it runs slowly."""
    verdict, why = _fit(_gpu(cfg), res.get("size_mb"), str(res.get("display_name") or ""))
    if verdict == "no":
        return {**res, "action": "manual", "blocked": True, "note": "⛔ " + why}
    if verdict == "slow":
        return {**res, "warn": why}
    return res


# ── node packs ──────────────────────────────────────────────────────────────
NODE_PACKS = {   # nodes The Forge's own work uses -> the pack that has them
    "UnetLoaderGGUF": "https://github.com/city96/ComfyUI-GGUF",
    "CLIPLoaderGGUF": "https://github.com/city96/ComfyUI-GGUF",
    "DualCLIPLoaderGGUF": "https://github.com/city96/ComfyUI-GGUF",
    "VHS_VideoCombine": "https://github.com/Kosinkadink/ComfyUI-VideoHelperSuite",
    "VHS_LoadVideoPath": "https://github.com/Kosinkadink/ComfyUI-VideoHelperSuite",
    "UltralyticsDetectorProvider": "https://github.com/ltdrdata/ComfyUI-Impact-Subpack",
    "FaceDetailer": "https://github.com/ltdrdata/ComfyUI-Impact-Pack",
    "SAMLoader": "https://github.com/ltdrdata/ComfyUI-Impact-Pack",
    "DaSiWa_LTX2LoraLoader": "https://github.com/darksidewalker/ComfyUI-DaSiWa-Nodes",
}


def _node_map() -> dict[str, Any]:
    """ComfyUI-Manager's list: node name -> repos, with GitHub stars. Kept a week."""
    try:
        d = json.loads(NODE_CACHE.read_text(encoding="utf-8"))
        if time.time() - float(d.get("t") or 0) < 7 * 86400 and d.get("nodes"):
            return d
    except (OSError, ValueError):
        pass
    s = _http()
    raw = s.get(NODE_MAP_URL, timeout=60).json()
    try:
        stars = {k: int((v or {}).get("stars") or 0) for k, v in s.get(NODE_STATS_URL, timeout=60).json().items()}
    except Exception:  # noqa: BLE001
        stars = {}
    nodes: dict[str, list[str]] = {}
    for repo, v in raw.items():
        if not (isinstance(v, list) and v and isinstance(v[0], list)) or "github.com/" not in repo:
            continue
        for cls in v[0]:
            nodes.setdefault(str(cls), []).append(repo)
    d = {"t": time.time(), "nodes": nodes, "stars": stars}
    NODE_CACHE.parent.mkdir(parents=True, exist_ok=True)
    NODE_CACHE.write_text(json.dumps(d), encoding="utf-8")
    return d


def _resolve_node(cfg: dict[str, Any], it: dict[str, Any]) -> dict[str, Any]:
    from prompt_factory import features

    cls = str(it.get("class_type") or "")
    repo = NODE_PACKS.get(cls)
    if not repo:
        try:
            m = _node_map()
            cands = m["nodes"].get(cls) or []
            if cands:
                repo = max(cands, key=lambda r: m["stars"].get(r, 0))
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    pack = repo.rstrip("/").rsplit("/", 1)[-1] if repo else ""
    out = {"display_name": f"ComfyUI node “{cls}”" + (f" (node pack {pack})" if pack else "")}
    if not repo:
        return {**out, "action": "manual", "note": "No known node pack has this node."}
    cd = features.comfy_dir()
    if cd is None:
        return {**out, "action": "manual", "repo": repo, "pack": pack,
                "note": f"This ComfyUI was not installed by The Forge. Add {pack} with ComfyUI-Manager."}
    if (cd / "custom_nodes" / pack).is_dir():
        return {**out, "action": "node_repair", "repo": repo, "pack": pack,
                "where": "the node pack is there but did not load: install what it needs"}
    return {**out, "action": "node", "repo": repo, "pack": pack,
            "where": "GitHub (" + repo.split("github.com/")[-1] + ")"}


def _resolve_offer(oid: str) -> None:
    """Look up every new item of one offer. Items added meanwhile are looked up too."""
    try:
        cfg = _cfg()
        while True:
            with _lock:
                o = _find(_load(), oid)
                todo = [dict(x) for x in (o or {}).get("items", []) if x.get("action") == "lookup"]
                if not todo:
                    _resolving.discard(oid)
                    return
            for it in todo:
                try:
                    res = _resolve_node(cfg, it) if it.get("kind") == "node" else _resolve_model(cfg, it)
                except Exception as e:  # noqa: BLE001
                    traceback.print_exc()
                    res = {"action": "manual", "display_name": it.get("name") or it.get("class_type"),
                           "note": f"Could not look it up: {e}"}
                with _lock:
                    d = _load()
                    o = _find(d, oid)
                    if not o:
                        _resolving.discard(oid)
                        return
                    for x in o["items"]:
                        if x.get("key") == it["key"]:
                            x.update(res)
                    _save(d)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        with _lock:
            _resolving.discard(oid)


# ── what the apps see ───────────────────────────────────────────────────────
def _public(o: dict[str, Any]) -> dict[str, Any]:
    items = []
    for x in o.get("items", []):
        items.append({k: x.get(k) for k in ("key", "kind", "action", "display_name", "folder", "size_mb", "where",
                                             "note", "needs_civitai", "state", "error", "progress", "dest",
                                             "warn", "blocked")})
    can = [x for x in items if x["action"] in ("download", "copy", "node", "node_repair")]
    jobs = len(o.get("jobs") or [])
    n = len(items)
    blocked = sum(1 for x in items if x["blocked"])
    slow = sum(1 for x in items if x["warn"] and x["action"] in ("download", "copy"))
    return {
        "id": o["id"], "kind": "missing", "status": o.get("status"),
        "title": f"{n} thing{'s' if n != 1 else ''} The Forge needs {'are' if n != 1 else 'is'} missing",
        "intro": (f"{jobs} job{'s' if jobs != 1 else ''} could not run" if jobs else "A job could not run")
                 + (" because of this. " if n == 1 else " because of these. ")
                 + ("The Forge can get them and put them in place." if can else "")
                 + (f" ⛔ {blocked} cannot run on this PC's GPU." if blocked else "")
                 + (f" ⚠ {slow} {'is' if slow == 1 else 'are'} bigger than your GPU memory and will be slow."
                    if slow else ""),
        "can_get": bool(can),
        "jobs": jobs,
        "result": o.get("result") or "",
        # the same shape the older Anima window reads
        "missing": [{"display_name": x["display_name"], "size_mb": x["size_mb"], "where": x["where"] or x["note"],
                     "needs_civitai": bool(x["needs_civitai"])} for x in items],
        "items": items,
    }


def current() -> list[dict[str, Any]]:
    """Open offers whose look-up is finished (a half-looked-up list is not shown)."""
    with _lock:
        d = _load()
    return [_public(o) for o in d["offers"]
            if o.get("status") == "open" and o.get("items")
            and not any(x.get("action") == "lookup" for x in o["items"])]


def get(oid: str) -> dict[str, Any] | None:
    with _lock:
        o = _find(_load(), oid)
    return _public(o) if o else None


def dismiss(oid: str) -> dict[str, Any]:
    with _lock:
        d = _load()
        o = _find(d, oid)
        if o and o.get("status") == "open":
            o.update(status="dismissed", dismissed_at=time.time())
            _save(d)
    return {"ok": True}


# ── getting it ──────────────────────────────────────────────────────────────
def accept(oid: str) -> dict[str, Any]:
    with _lock:
        d = _load()
        o = _find(d, oid)
        if not o:
            return {"ok": False, "error": "This offer is gone. Reload the page."}
        if o.get("status") == "working":
            return {"ok": True, "offer": _public(o)}
        if o.get("status") not in ("open", "dismissed", "failed"):
            return {"ok": False, "error": "This offer is already done."}
        if any(x.get("action") == "lookup" for x in o["items"]):
            return {"ok": False, "error": "Still looking. Try again in a moment."}
        o.update(status="working", result="", started=time.time())
        for x in o["items"]:
            if x.get("action") in ("download", "copy", "node", "node_repair"):
                x.update(state="waiting", error="", progress="")
        _save(d)
    threading.Thread(target=_work, args=(oid,), daemon=True, name="missing-get").start()
    return {"ok": True, "offer": get(oid)}


def _set_item(oid: str, key: str, **kw: Any) -> None:
    with _lock:
        d = _load()
        o = _find(d, oid)
        if o:
            for x in o["items"]:
                if x.get("key") == key:
                    x.update(kw)
            _save(d)


def _place_copy(src: Path, dest: Path) -> None:
    """Put a file found on this PC where ComfyUI looks for it. A link (no extra
    disk space) when both are on one drive, else a copy. The original stays."""
    if dest.is_file() and dest.stat().st_size > 1000:
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dest)
    except OSError:
        tmp = dest.with_name(dest.name + ".part")
        shutil.copy2(src, tmp)
        os.replace(tmp, dest)


_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _run(cmd: list[str], timeout: int) -> None:
    env = dict(os.environ, PYTHONUTF8="1", GIT_TERMINAL_PROMPT="0")
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env, creationflags=_NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[-300:] or f"exit {r.returncode}")


def _node_pack(x: dict[str, Any]) -> None:
    from prompt_factory import features

    cd = features.comfy_dir()
    if cd is None:
        raise RuntimeError("This ComfyUI was not installed by The Forge.")
    dest = cd / "custom_nodes" / x["pack"]
    if x["action"] == "node" and not dest.is_dir():
        git = shutil.which("git")
        if not git:
            raise RuntimeError("git is missing. Run the install command again; it installs git.")
        _run([git, "clone", "--depth", "1", x["repo"] + ".git", str(dest)], 600)
    req = dest / "requirements.txt"
    pip = features._pip_for(cd)
    if req.is_file() and pip:
        _run(pip + ["install", "--quiet", "--disable-pip-version-check", "-r", str(req)], 1800)


def _work(oid: str) -> None:
    from prompt_factory.downloads import download_manager, get_civitai_key, get_hf_token

    cfg = _cfg()
    civ, _ = get_civitai_key(cfg)
    hf, _ = get_hf_token(cfg)
    root = _models_root(cfg)
    with _lock:
        o = _find(_load(), oid)
        items = [dict(x) for x in (o or {}).get("items", [])]
    downloads: dict[str, str] = {}
    nodes_added = False
    for x in items:
        act, key = x.get("action"), x["key"]
        try:
            if act == "copy":
                _set_item(oid, key, state="working", progress="copying")
                _place_copy(Path(x["copy_from"]), Path(x["dest"]))
                _set_item(oid, key, state="done", progress="")
            elif act == "download":
                if x.get("needs_civitai") and not civ:
                    _set_item(oid, key, state="error", error="needs your free CivitAI key: Settings > "
                              "The Vault > The Keyring. Then click Get them again.")
                    continue
                if x.get("needs_hf") and not hf:
                    _set_item(oid, key, state="error", error="needs your free Hugging Face token: Settings > "
                              "The Vault > The Keyring. Then click Get them again.")
                    continue
                dest = Path(x["dest"])
                sub = str(dest.parent.relative_to(root)).replace("\\", "/")
                job = download_manager.enqueue(url=x["url"], filename=dest.name, subdir=sub, models_root=root,
                                               source=x.get("source") or "url", api_key=civ, hf_token=hf,
                                               meta={"missing_offer": oid})
                downloads[key] = job.id
                _set_item(oid, key, state="working", progress="waiting to download")
            elif act in ("node", "node_repair"):
                _set_item(oid, key, state="working", progress="adding the node pack")
                _node_pack(x)
                nodes_added = True
                _set_item(oid, key, state="done", progress="")
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            _set_item(oid, key, state="error", error=str(e)[:300], progress="")
    # wait for the downloads
    while downloads:
        for key, jid in list(downloads.items()):
            j = download_manager.get_job(jid) or {}
            st = j.get("status")
            if st == "done":
                _set_item(oid, key, state="done", progress="")
                downloads.pop(key)
            elif st in ("error", "cancelled"):
                _set_item(oid, key, state="error", error=str(j.get("error") or st)[:300], progress="")
                downloads.pop(key)
            elif st == "paused":
                _set_item(oid, key, progress="paused (Settings > The Vault > The Summoning Circle)")
            else:
                tot, done = float(j.get("bytes_total") or 0), float(j.get("bytes_done") or 0)
                _set_item(oid, key, progress=(f"downloading {done / 1073741824:.1f} of {tot / 1073741824:.1f} GB"
                                              if tot else "downloading"))
        if downloads:
            time.sleep(2)
    note = ""
    if nodes_added:
        try:
            from prompt_factory import comfy_autostart

            note = comfy_autostart.restart(cfg)
            _wait_comfy(cfg)
        except Exception as e:  # noqa: BLE001
            note = f"Restart ComfyUI yourself so it loads the new nodes ({e})."
    with _lock:
        d = _load()
        o = _find(d, oid)
        if not o:
            return
        bad = [x for x in o["items"] if x.get("state") == "error"]
        got = [x for x in o["items"] if x.get("state") == "done"]
        jobs = list(o.get("jobs") or [])
        # Not fetched by The Forge (cannot run here, not found online, no known node
        # pack): still missing, unless the owner put the file in place by hand.
        left = [x for x in o["items"] if x.get("action") == "manual"
                and (x.get("blocked") or not (x.get("dest") and Path(x["dest"]).is_file()))]
    retried = 0
    if not bad and not left and jobs and _retry_hook is not None:
        try:
            retried = int(_retry_hook(jobs) or 0)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    parts = []
    if got:
        parts.append(f"Done: {len(got)} in place.")
    if bad:
        parts.append("Not done: " + "; ".join(f"{x.get('display_name')}: {x.get('error')}" for x in bad))
    if left:
        parts.append("Still missing: " + ", ".join(str(x.get("display_name")) for x in left)
                     + ". The jobs stay in the queue as failed.")
    if retried:
        parts.append(f"{retried} job{'s' if retried != 1 else ''} went back in the queue.")
    if nodes_added and note and "start" not in note.lower():
        parts.append(note)
    with _lock:
        d = _load()
        o = _find(d, oid)
        if o:
            o.update(status="failed" if bad else "done", result=" ".join(parts), finished=time.time())
            _save(d)


def _wait_comfy(cfg: dict[str, Any], limit: float = 240) -> None:
    import urllib.request

    from prompt_factory import features

    url = features._comfy_url(cfg)
    end = time.time() + limit
    while time.time() < end:
        try:
            with urllib.request.urlopen(url + "/system_stats", timeout=3) as r:
                if r.status == 200:
                    return
        except Exception:  # noqa: BLE001
            pass
        time.sleep(3)
