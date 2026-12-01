"""CivitAI-readable generation data (the A1111 "parameters" block).

CivitAI (and A1111 / Forge-webui / most image hosts) read one text block:

    <positive prompt>
    Negative prompt: <negative>
    Steps: 30, Sampler: Euler a, Schedule type: Karras, CFG scale: 4, Seed: 1,
    Size: 832x1216, Model hash: 1a2b3c4d5e, Model: name, Lora hashes: "a: 0f1e2d3c4b", Version: PromptFactory

In a PNG it is the tEXt chunk "parameters". In a WebP / JPEG it is the EXIF
UserComment (Exif IFD 0x9286), stored as b"UNICODE\\0" + UTF-16-BE text. The
Forge saves WebP, so it writes the UserComment, on top of the JSON it already
puts in ImageDescription.

Model / LoRA hashes are CivitAI "AutoV2" (first 10 hex of the file's SHA-256).
Hashing a 6 GB checkpoint takes a while, so it never happens on the save path:
a known hash is used at once; an unknown one is worked out on a background
thread and cached, and the next picture carries it.
"""
from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Any

# ComfyUI sampler / scheduler names → the names A1111 writes (CivitAI shows these).
SAMPLERS = {
    "euler": "Euler", "euler_ancestral": "Euler a", "euler_cfg_pp": "Euler CFG++",
    "euler_ancestral_cfg_pp": "Euler a CFG++", "heun": "Heun", "heunpp2": "Heun++ 2",
    "dpm_2": "DPM2", "dpm_2_ancestral": "DPM2 a", "lms": "LMS", "dpm_fast": "DPM fast",
    "dpm_adaptive": "DPM adaptive", "dpmpp_2s_ancestral": "DPM++ 2S a", "dpmpp_sde": "DPM++ SDE",
    "dpmpp_sde_gpu": "DPM++ SDE", "dpmpp_2m": "DPM++ 2M", "dpmpp_2m_sde": "DPM++ 2M SDE",
    "dpmpp_2m_sde_gpu": "DPM++ 2M SDE", "dpmpp_3m_sde": "DPM++ 3M SDE",
    "dpmpp_3m_sde_gpu": "DPM++ 3M SDE", "ddpm": "DDPM", "lcm": "LCM", "ddim": "DDIM",
    "uni_pc": "UniPC", "uni_pc_bh2": "UniPC", "ipndm": "IPNDM", "deis": "DEIS",
    "res_multistep": "Res Multistep", "er_sde": "ER SDE", "gradient_estimation": "Gradient Estimation",
}
SCHEDULERS = {
    "normal": "Normal", "karras": "Karras", "exponential": "Exponential",
    "sgm_uniform": "SGM Uniform", "simple": "Simple", "ddim_uniform": "DDIM",
    "beta": "Beta", "linear_quadratic": "Linear Quadratic", "kl_optimal": "KL Optimal",
}

_LOCK = threading.Lock()
_CACHE: dict[str, str] | None = None
_PATHS: dict[str, str] = {}          # model file name -> full path (found once)
_BUSY: set[str] = set()              # files being hashed right now


def _cache_file(cfg: dict | None) -> Path:
    root = Path(str((cfg or {}).get("_root") or Path(__file__).resolve().parents[2]))
    return root / "data" / "civitai_hashes.json"


def _load(cfg: dict | None) -> dict[str, str]:
    global _CACHE
    if _CACHE is None:
        try:
            _CACHE = json.loads(_cache_file(cfg).read_text(encoding="utf-8"))
            if not isinstance(_CACHE, dict):
                _CACHE = {}
        except (OSError, ValueError):
            _CACHE = {}
    return _CACHE


def _save(cfg: dict | None) -> None:
    p = _cache_file(cfg)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(_CACHE or {}, indent=0), encoding="utf-8")
        tmp.replace(p)
    except OSError:
        pass


def _key(p: Path) -> str:
    st = p.stat()
    return f"{p}|{st.st_size}|{st.st_mtime_ns}"


def _find(name: str, cfg: dict | None) -> Path | None:
    base = Path(str(name).replace("\\", "/")).name
    if not base:
        return None
    if base in _PATHS:
        p = Path(_PATHS[base])
        return p if p.is_file() else None
    try:
        from prompt_factory.model_roots import find_model_file

        p = find_model_file(base, cfg)
    except Exception:  # noqa: BLE001
        p = None
    if p is not None:
        _PATHS[base] = str(p)
    return p


def _hash_file(p: Path, cfg: dict | None) -> None:
    try:
        h = hashlib.sha256()
        with p.open("rb") as f:
            for chunk in iter(lambda: f.read(8 * 1024 * 1024), b""):
                h.update(chunk)
        with _LOCK:
            _load(cfg)[_key(p)] = h.hexdigest()
            _save(cfg)
    except OSError:
        pass
    finally:
        with _LOCK:
            _BUSY.discard(str(p))


def autov2(name: str, cfg: dict | None, *, wait: bool = False) -> str | None:
    """CivitAI AutoV2 hash of a model file, or None when not known YET.

    Never blocks the caller (unless wait=True, for tests): an unknown file is
    hashed on a background thread and cached for the next picture."""
    if not name:
        return None
    p = _find(name, cfg)
    if p is None:
        return None
    try:
        key = _key(p)
    except OSError:
        return None
    with _LOCK:
        full = _load(cfg).get(key)
        if full:
            return full[:10]
        if str(p) in _BUSY:
            return None
        _BUSY.add(str(p))
    if wait:
        _hash_file(p, cfg)
        with _LOCK:
            full = _load(cfg).get(key)
        return full[:10] if full else None
    threading.Thread(target=_hash_file, args=(p, cfg), daemon=True,
                     name="civitai-hash").start()
    return None


def _quote(v: Any) -> str:
    """A1111's rule: a value with , : or a newline is written as a JSON string."""
    s = str(v)
    if any(c in s for c in ",:\n"):
        return json.dumps(s, ensure_ascii=False)
    return s


def _num(v: Any) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    return str(int(f)) if f == int(f) else f"{f:g}"


def parameters_text(meta: dict, cfg: dict | None = None, *, size: tuple[int, int] | None = None,
                    hashes: bool = True) -> str:
    """The A1111 "parameters" block for one picture, from the Forge's own meta."""
    positive = str(meta.get("positive") or "").strip()
    negative = str(meta.get("negative") or "").strip()
    loras = [x for x in (meta.get("loras") or []) if isinstance(x, dict) and x.get("name")]

    # LoRAs as <lora:name:weight> tags (how CivitAI and A1111 see them).
    tags = []
    for lo in loras:
        stem = Path(str(lo["name"]).replace("\\", "/")).stem
        if f"<lora:{stem}:" not in positive:
            tags.append(f"<lora:{stem}:{_num(lo.get('weight', 1.0))}>")
    if tags:
        positive = (positive + ", " if positive else "") + ", ".join(tags)

    parts: list[tuple[str, Any]] = []
    if meta.get("steps") is not None:
        parts.append(("Steps", _num(meta["steps"])))
    sampler = str(meta.get("sampler") or "")
    if sampler:
        parts.append(("Sampler", SAMPLERS.get(sampler, sampler)))
    scheduler = str(meta.get("scheduler") or "")
    if scheduler:
        parts.append(("Schedule type", SCHEDULERS.get(scheduler, scheduler)))
    if meta.get("cfg") is not None:
        parts.append(("CFG scale", _num(meta["cfg"])))
    if meta.get("seed") is not None:
        parts.append(("Seed", _num(meta["seed"])))
    w, h = size if size else (meta.get("width"), meta.get("height"))
    if w and h:
        parts.append(("Size", f"{_num(w)}x{_num(h)}"))
    ck = str(meta.get("checkpoint") or "")
    if ck:
        mh = autov2(ck, cfg) if hashes else None
        if mh:
            parts.append(("Model hash", mh))
        parts.append(("Model", Path(ck.replace("\\", "/")).stem))
    if loras and hashes:
        lh = []
        for lo in loras:
            hv = autov2(str(lo["name"]), cfg)
            if hv:
                lh.append(f"{Path(str(lo['name']).replace(chr(92), '/')).stem}: {hv}")
        if lh:
            parts.append(("Lora hashes", ", ".join(lh)))
    if meta.get("denoise") is not None:
        parts.append(("Denoising strength", _num(meta["denoise"])))
    parts.append(("Version", "PromptFactory"))

    out = positive
    if negative:
        out += "\nNegative prompt: " + negative
    out += "\n" + ", ".join(f"{k}: {_quote(v)}" for k, v in parts)
    return out


def user_comment(text: str) -> bytes:
    """EXIF UserComment payload: 8-byte charset id + UTF-16-BE (what A1111 writes)."""
    return b"UNICODE\x00" + text.encode("utf-16-be")


def read_user_comment(raw: Any) -> str:
    """Decode an EXIF UserComment back to text (for checks)."""
    if isinstance(raw, str):
        return raw
    b = bytes(raw or b"")
    head, body = b[:8], b[8:]
    if head.startswith(b"UNICODE"):
        try:
            return body.decode("utf-16-be")
        except UnicodeDecodeError:
            return body.decode("utf-16-le", errors="replace")
    return body.decode("utf-8", errors="replace")
