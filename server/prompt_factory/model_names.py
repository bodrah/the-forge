"""Friendly-name registry for checkpoints (The Registry, Vault tab).

Maps the REAL model filename (as listed by Comfy) to a human-friendly display
name. The file on disk is never renamed — only what the UI shows changes.

data/checkpoint_names.json:
  { "<real name as shown in dropdown>": {"friendly": "...", "source": "civitai|manual|auto", ...} }

Sources of names, in order of trust:
  manual   — user typed it in the Registry (never overwritten automatically)
  civitai  — model page name captured at download time or via hash lookup
  auto     — prettified filename fallback
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
NAMES_PATH = ROOT / "data" / "checkpoint_names.json"

_lock = threading.Lock()

# Model families the user can pin by hand when the sniffer or the filename
# guesses wrong. Stored as "family" on the model's entry.
FAMILIES = ("krea2", "anima", "illustrious", "flux")
_ov_cache: tuple[float, dict[str, str]] = (-1.0, {})

# Where checkpoint files may physically live (comfy names can carry
# subfolders). Discovered per machine rather than hard-coded to one
# developer's drive letters — see prompt_factory/model_roots.py.
def _ckpt_roots() -> list[Path]:
    from prompt_factory.model_roots import model_roots

    return model_roots(subdirs=("checkpoints", "diffusion_models",
                                "Stable-Diffusion"))


def load_names() -> dict[str, dict[str, Any]]:
    if not NAMES_PATH.is_file():
        return {}
    try:
        return json.loads(NAMES_PATH.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


def _save(data: dict[str, dict[str, Any]]) -> None:
    global _ov_cache
    _ov_cache = (-1.0, {})
    NAMES_PATH.parent.mkdir(parents=True, exist_ok=True)
    NAMES_PATH.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def get_map() -> dict[str, str]:
    """file → friendly, for dropdown labelling."""
    return {k: v.get("friendly", "") for k, v in load_names().items() if v.get("friendly")}


def set_name(
    file: str,
    friendly: str,
    *,
    source: str = "manual",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Store a friendly name. Manual names always win; automatic sources never
    overwrite a manual one. Empty friendly (manual) deletes the entry."""
    file = (file or "").strip()
    friendly = (friendly or "").strip()
    with _lock:
        data = load_names()
        cur = data.get(file) or {}
        if source != "manual" and cur.get("source") == "manual":
            return cur  # user's word is law
        fam = cur.get("family")  # a hand-set family survives a rename
        if not friendly and source == "manual":
            if fam:
                data[file] = {"friendly": "", "source": "auto", "family": fam}
            else:
                data.pop(file, None)
            _save(data)
            return data.get(file) or {}
        entry = {"friendly": friendly, "source": source, **(extra or {})}
        if fam:
            entry["family"] = fam
        data[file] = entry
        _save(data)
        return entry


def set_family(file: str, family: str) -> dict[str, Any]:
    """Pin a model to a family. Empty (or unknown) family = back to automatic."""
    file = (file or "").strip()
    family = (family or "").strip().lower()
    if family not in FAMILIES:
        family = ""
    with _lock:
        data = load_names()
        cur = dict(data.get(file) or {})
        if family:
            cur["family"] = family
            cur.setdefault("friendly", "")
            cur.setdefault("source", "auto")
        else:
            cur.pop("family", None)
        if cur.get("friendly") or cur.get("family"):
            data[file] = cur
        else:
            data.pop(file, None)
            cur = {}
        _save(data)
        return cur


# ── putting a model in the folder its family belongs in ──────────────
_KIND_DIRS = ("checkpoints", "stable-diffusion", "diffusion_models", "unet")
# Files beside a model that are NOT sidecars (other models, half-downloads).
_NOT_SIDECAR = {".safetensors", ".gguf", ".ckpt", ".pt", ".pth", ".bin", ".partial"}


def _norm(n: str) -> str:
    return str(n or "").replace(chr(92), "/").strip("/").lower()


def plan_move(name: str, family: str) -> dict[str, Any] | None:
    """Where a model should live for its family. None = already there, or not
    findable. Krea 2 and Flux are diffusion models (diffusion_models/). SDXL /
    Illustrious is a checkpoint (checkpoints/illustrious/). Anima stays on the
    side (checkpoint or diffusion model) it is already on, in an anima/ folder.
    Raises ValueError when something is in the way."""
    family = (family or "").strip().lower()
    if family not in FAMILIES:
        return None
    src = find_checkpoint_path(name)
    if src is None:
        return None
    kind = next((p for p in src.parents if p.name.lower() in _KIND_DIRS), None)
    if kind is None:
        return None
    base = kind.parent
    in_unet = kind.name.lower() in ("diffusion_models", "unet")
    ck = next((base / n for n in ("checkpoints", "Stable-Diffusion") if (base / n).is_dir()),
              base / "checkpoints")
    dm = base / "diffusion_models"
    if family == "krea2":
        dest_dir, kd = dm, dm
    elif family == "flux":
        dest_dir, kd = dm / "flux", dm
    elif family == "illustrious":
        dest_dir, kd = ck / "illustrious", ck
    else:  # anima
        kd = dm if in_unet else ck
        dest_dir = kd / "anima"
    if src.parent == dest_dir:
        return None
    dest = dest_dir / src.name
    if dest.exists():
        raise ValueError(f"A file named {src.name} is already in {dest_dir}. Nothing was moved.")
    return {"src": src, "dest": dest, "kind_dest": kd}


def do_move(plan: dict[str, Any], old_name: str) -> str:
    """Move the file (and its preview/info files), re-key its Registry entry,
    and return the model's new Comfy name."""
    src, dest = plan["src"], plan["dest"]
    dest.parent.mkdir(parents=True, exist_ok=True)
    stem = src.name[: -len(src.suffix)] if src.suffix else src.name
    side = [p for p in src.parent.iterdir()
            if p.is_file() and p != src and p.name.startswith(stem + ".")
            and p.suffix.lower() not in _NOT_SIDECAR]
    shutil.move(str(src), str(dest))
    for p in side:
        try:
            if not (dest.parent / p.name).exists():
                shutil.move(str(p), str(dest.parent / p.name))
        except OSError:
            pass
    new_name = os.sep.join(dest.relative_to(plan["kind_dest"]).parts)
    with _lock:
        data = load_names()
        o = _norm(old_name)
        for k in [k for k in data if _norm(k) == o]:
            data[new_name] = data.pop(k)
        _save(data)
    return new_name


def family_overrides() -> dict[str, str]:
    """file -> family pinned by hand. Cached until the names file changes."""
    global _ov_cache
    try:
        mt = NAMES_PATH.stat().st_mtime
    except OSError:
        return {}
    if _ov_cache[0] == mt:
        return _ov_cache[1]
    out: dict[str, str] = {}
    for k, v in load_names().items():
        f = str((v or {}).get("family") or "").lower()
        if f in FAMILIES:
            out[k] = f
            out[k.replace("\\", "/").lower()] = f
    _ov_cache = (mt, out)
    return out


def family_override(name: str) -> str:
    ov = family_overrides()
    if not ov:
        return ""
    n = str(name or "")
    return ov.get(n) or ov.get(n.replace("\\", "/").lower()) or ""


def prettify(filename: str) -> str:
    """Fallback: turn 'animosity_animaV20Base.safetensors' into something readable."""
    n = Path(filename).name
    n = re.sub(r"\.(safetensors|gguf|ckpt|pt)$", "", n, flags=re.I)
    n = n.replace("_", " ").replace("-", " ")
    n = re.sub(r"\s+", " ", n).strip()
    # "v1 0" was "v1-0"/"v1_0" — restore the dot
    n = re.sub(r"\b([vV]\d+) (\d+)\b", r"\1.\2", n)
    return n


def find_checkpoint_path(name: str) -> Path | None:
    """Resolve a comfy-listed checkpoint name to a real file on disk."""
    base = Path(name.replace("\\", "/")).name
    for root in _ckpt_roots():
        if not root.is_dir():
            continue
        direct = root / name.replace("\\", "/")
        if direct.is_file():
            return direct
        for hit in root.rglob(base):
            if hit.is_file():
                return hit
    return None


def sha256_file(path: Path, *, chunk: int = 8 * 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


# ── background auto-namer (hash → CivitAI lookup) ────────────────────
_auto_state: dict[str, Any] = {"running": False, "done": 0, "total": 0, "current": "", "log": []}


def auto_status() -> dict[str, Any]:
    with _lock:
        return {k: (list(v) if isinstance(v, list) else v) for k, v in _auto_state.items()}


def start_auto_name(files: list[str], api_key: str | None, *, force: bool = False) -> bool:
    """Hash each unnamed checkpoint, ask CivitAI by-hash, store the model name.
    Falls back to a prettified filename when the hash is unknown."""
    with _lock:
        if _auto_state["running"]:
            return False
        known = load_names()
        todo = [
            f
            for f in files
            if force or not (known.get(f) or {}).get("friendly")
        ]
        _auto_state.update(running=True, done=0, total=len(todo), current="", log=[])
    threading.Thread(target=_auto_worker, args=(todo, api_key), daemon=True).start()
    return True


def _auto_worker(files: list[str], api_key: str | None) -> None:
    from prompt_factory.downloads.civitai import CivitaiClient

    client = CivitaiClient(api_key)
    try:
        for f in files:
            with _lock:
                _auto_state["current"] = f
            friendly, source, extra = "", "auto", {}
            try:
                p = find_checkpoint_path(f)
                if p:
                    digest = sha256_file(p)
                    r = client.by_hash(digest)
                    if r and not r.get("error") and r.get("model_name"):
                        friendly = str(r["model_name"]).strip()
                        ver = str(r.get("version_name") or "").strip()
                        if ver and ver.lower() not in friendly.lower():
                            friendly = f"{friendly} · {ver}"
                        source = "civitai"
                        extra = {"page": r.get("page"), "hash": digest[:12]}
            except Exception as e:  # network/hash issues → fallback below
                with _lock:
                    _auto_state["log"].append(f"{f}: {e}")
            if not friendly:
                friendly = prettify(f)
                source = "auto"
            set_name(f, friendly, source=source, extra=extra)
            with _lock:
                _auto_state["done"] += 1
                _auto_state["log"].append(f"{f} → {friendly} ({source})")
    finally:
        with _lock:
            _auto_state["running"] = False
            _auto_state["current"] = ""
