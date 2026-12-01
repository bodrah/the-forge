"""Krea 2 models must live in models/diffusion_models/.

Krea 2 is a diffusion model with its own text encoder, loaded by ComfyUI's
UNETLoader, which only lists `diffusion_models/`. A Krea 2 file that lands in
`checkpoints/` (or in the Flux folders, because "krea" used to be filed with
Flux) is invisible to it, and the model never shows in Forge's list.

Three layers, so one wrong guess cannot lose a file:
  1. the family / folder chosen when a model is searched (see civitai.py, hf.py)
  2. `route_subdir()` at enqueue time, which corrects a wrong folder from the page
  3. `reroute_after_download()`, which reads the finished file's header and moves
     a Krea 2 model out of checkpoints/ into diffusion_models/

Flux Krea (a different model, "Flux.1 Krea dev") is NOT Krea 2 and is left alone.
"""
from __future__ import annotations

import json
import re
import struct
from pathlib import Path

KREA2_SUBDIR = "diffusion_models"

# "krea2", "krea 2", "krea-2", "Krea_2" and the K2 fine-tune family name "Kroma".
# A bare "krea" (Flux Krea) does not match.
_NAME_RX = re.compile(r"krea[\s_\-]?2(?!\d)|kroma", re.IGNORECASE)

# Files that are NOT whole models stay where their own type puts them.
_NOT_A_MODEL = {"lora", "locon", "lycoris", "vae", "textualinversion", "embedding",
                "controlnet", "upscaler", "hypernetwork", "wildcards", "poses"}

# Folders a whole Krea 2 model should be moved out of.
_WRONG_PREFIXES = ("checkpoints", "unet", "diffusion_models/flux", "diffusion_models/anima",
                   "diffusion_models/illustrious", "other", "")


def looks_krea2_name(*texts: str | None) -> bool:
    return any(t and _NAME_RX.search(str(t)) for t in texts)


def route_subdir(subdir: str | None, *, filename: str | None = None, family: str | None = None,
                 model_type: str | None = None, repo_id: str | None = None) -> str:
    """The folder a download should really go to. Only ever changes a whole Krea 2
    model that was headed somewhere ComfyUI cannot load it from."""
    sub = (subdir or "").replace("\\", "/").strip("/")
    if (model_type or "").strip().lower() in _NOT_A_MODEL:
        return subdir or ""
    if (family or "").lower() != "krea2" and not looks_krea2_name(filename, repo_id):
        return subdir or ""
    low = sub.lower()
    if low == KREA2_SUBDIR or (low.startswith(KREA2_SUBDIR + "/") and not any(
            low == w or low.startswith(w + "/") for w in _WRONG_PREFIXES if w)):
        return subdir or ""                        # already somewhere ComfyUI loads it from
    if any(low == w or low.startswith(w + "/") for w in _WRONG_PREFIXES):
        return KREA2_SUBDIR
    return subdir or ""


def _header_keys(path: Path) -> set[str] | None:
    """Tensor names in a .safetensors file, read from its header only."""
    try:
        with open(path, "rb") as f:
            raw = f.read(8)
            if len(raw) < 8:
                return None
            n = struct.unpack("<Q", raw)[0]
            if n <= 0 or n > 64 * 1024 * 1024:
                return None
            h = json.loads(f.read(n))
        return {k for k in h if k != "__metadata__"}
    except (OSError, ValueError, struct.error):
        return None


def is_krea2_checkpoint(path: Path | str) -> bool:
    """True for a Krea 2 diffusion model (with or without the `model.diffusion_model.` prefix)."""
    keys = _header_keys(Path(path))
    if not keys:
        return False
    names = {k[len("model.diffusion_model."):] if k.startswith("model.diffusion_model.") else k for k in keys}
    return "blocks.0.attn.gate.weight" in names and any(k.startswith("txtfusion.") for k in names)


def _unique(target: Path) -> Path:
    if not target.exists():
        return target
    n = 2
    while True:
        cand = target.with_name(f"{target.stem}-{n}{target.suffix}")
        if not cand.exists():
            return cand
        n += 1


def reroute_after_download(dest: Path | str) -> Path | None:
    """If a finished download is a Krea 2 model sitting under checkpoints/, move it
    into diffusion_models/ and return the new path. Otherwise None (nothing changed).
    The models folder is found from the path itself, so this needs no config."""
    dest = Path(dest)
    if dest.suffix.lower() != ".safetensors" or not dest.is_file():
        return None
    root = None
    for parent in dest.parents:
        if parent.name.lower() == "checkpoints":
            root = parent.parent
            break
    if root is None or not is_krea2_checkpoint(dest):
        return None
    target_dir = root / KREA2_SUBDIR
    target_dir.mkdir(parents=True, exist_ok=True)
    target = _unique(target_dir / dest.name)
    dest.replace(target)
    return target
