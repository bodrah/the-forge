"""Summon from this PC: a model file the user already downloaded is MOVED into
the right ComfyUI models folder (checkpoints, loras/anima, vae, ...).

The type is read from the file itself (the .safetensors header, the GGUF
metadata), not guessed from its name only; the user can pick another type.
The move runs as a job in the download list (source "local"), so it shows with
a progress bar, and it gets the same after-steps as a download: the Krea 2
re-route, the model rescan and the "this model needs more files" offers.
"""
from __future__ import annotations

import json
import os
import struct
from pathlib import Path
from typing import Any

MODEL_EXT = {".safetensors", ".gguf", ".ckpt", ".pt", ".pth", ".bin", ".onnx", ".sft"}

# Types the user can pick (id, words). "auto" = read the file.
TYPES: list[tuple[str, str]] = [
    ("auto", "Auto (read the file)"),
    ("Checkpoint", "Checkpoint (picture model)"),
    ("UNET", "Diffusion model / UNET / GGUF"),
    ("LORA", "LoRA"),
    ("VAE", "VAE"),
    ("TextEncoder", "Text encoder / CLIP"),
    ("Upscaler", "Upscaler"),
    ("TextualInversion", "Embedding"),
    ("Controlnet", "ControlNet"),
    ("Detector", "Face / part finder (ultralytics)"),
    ("LLM", "AI writer model (llm_gguf)"),
    ("Other", "Other"),
]
EXTRA_SUBDIR = {"TextEncoder": "text_encoders", "Detector": "ultralytics/bbox", "LLM": "llm_gguf"}


def subdir_for(mtype: str, family: str = "") -> str:
    from prompt_factory.downloads.civitai import FAMILY_SUBDIR, TYPE_TO_SUBDIR

    fam = {"flux": "fluxkrea2"}.get(family, family)
    if fam and mtype in (FAMILY_SUBDIR.get(fam) or {}):
        return FAMILY_SUBDIR[fam][mtype]
    return EXTRA_SUBDIR.get(mtype) or TYPE_TO_SUBDIR.get(mtype, "other")


# ── reading the file ────────────────────────────────────────────────────────
def _st_header(path: Path) -> dict[str, Any] | None:
    try:
        with path.open("rb") as f:
            n = struct.unpack("<Q", f.read(8))[0]
            if n <= 0 or n > 200_000_000:
                return None
            hdr = json.loads(f.read(n).decode("utf-8", "replace"))
        return hdr if isinstance(hdr, dict) else None
    except Exception:  # noqa: BLE001
        return None


def _gguf_arch(path: Path) -> str:
    """general.architecture from a GGUF file's metadata ("" if not found)."""
    try:
        with path.open("rb") as f:
            if f.read(4) != b"GGUF":
                return ""
            version = struct.unpack("<I", f.read(4))[0]
            if version < 2:
                return ""
            struct.unpack("<Q", f.read(8))          # tensor count
            kv = struct.unpack("<Q", f.read(8))[0]
            sizes = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}

            def read_str() -> str:
                ln = struct.unpack("<Q", f.read(8))[0]
                if ln > 1_000_000:
                    raise ValueError("bad string")
                return f.read(ln).decode("utf-8", "replace")

            def skip(vt: int) -> None:
                if vt in sizes:
                    f.seek(sizes[vt], 1)
                elif vt == 8:
                    read_str()
                elif vt == 9:
                    at = struct.unpack("<I", f.read(4))[0]
                    cnt = struct.unpack("<Q", f.read(8))[0]
                    if at in sizes:
                        f.seek(sizes[at] * cnt, 1)
                    else:
                        for _ in range(cnt):
                            skip(at)
                else:
                    raise ValueError("unknown type")

            for _ in range(min(kv, 400)):
                key = read_str()
                vt = struct.unpack("<I", f.read(4))[0]
                if key == "general.architecture" and vt == 8:
                    return read_str().lower()
                skip(vt)
    except Exception:  # noqa: BLE001
        return ""
    return ""


_LLM_ARCH = ("llama", "gemma", "qwen", "mistral", "phi", "deepseek", "glm", "command", "granite", "olmo", "smollm")
_IMAGE_GGUF = {"flux": "fluxkrea2", "ltxv": "ltx", "qwen_image": "anima", "sdxl": "illustrious"}


def classify(path: Path) -> dict[str, Any]:
    """{"type", "family", "why"} for one model file, read from the file."""
    name = path.name.lower()
    ext = path.suffix.lower()
    size = path.stat().st_size if path.is_file() else 0
    if ext in (".pt", ".pth", ".onnx") and any(w in name for w in ("yolo", "face_", "hand_", "person_", "-seg")):
        return {"type": "Detector", "family": "", "why": "a face / part finder (its name)"}
    if ext in (".pth", ".onnx"):
        return {"type": "Upscaler", "family": "", "why": "a .pth/.onnx file: an upscaler"}
    if ext == ".pt":
        if size < 2_000_000:
            return {"type": "TextualInversion", "family": "", "why": "a small .pt file: an embedding"}
        return {"type": "Upscaler", "family": "", "why": "a .pt file"}
    if ext == ".ckpt":
        return {"type": "Checkpoint", "family": "", "why": "a .ckpt file: an old full checkpoint"}
    if ext == ".bin":
        if size < 2_000_000:
            return {"type": "TextualInversion", "family": "", "why": "a small .bin file: an embedding"}
        return {"type": "Other", "family": "", "why": "a .bin file of an unknown kind"}
    if ext == ".gguf":
        arch = _gguf_arch(path)
        if "mmproj" in name or arch == "clip":
            return {"type": "LLM", "family": "", "why": "the picture reader part of an AI model (mmproj)"}
        if arch.startswith(_LLM_ARCH):
            return {"type": "TextEncoder", "family": "", "why": f"a {arch} language model: used as a text encoder "
                    "(pick 'AI writer model' if it is for the writer)"}
        fam = _IMAGE_GGUF.get(arch, "")
        return {"type": "UNET", "family": fam, "why": f"a GGUF picture model ({arch or 'unknown kind'})"}
    hdr = _st_header(path) if ext in (".safetensors", ".sft") else None
    if hdr is None:
        return {"type": "Other", "family": "", "why": "its contents could not be read"}
    keys = [k for k in hdr if k != "__metadata__"]
    meta = {str(k): str(v) for k, v in (hdr.get("__metadata__") or {}).items()}
    declared = str(meta.get("modelspec.architecture") or "").lower()
    prefixes = {k.split(".")[0] for k in keys}
    sample = " ".join(keys[:800]).lower()
    from prompt_factory.lora_upload import detect_family

    fam_info = detect_family(hdr, path.name)
    fam = {"flux": "fluxkrea2", "other": ""}.get(fam_info["family"], fam_info["family"])
    if fam_info["looks_like_lora"]:
        return {"type": "LORA", "family": fam, "why": "a LoRA" + (f" for {fam_info['family']}" if fam else "")}
    if len(keys) <= 8 and any(k in ("emb_params", "clip_l", "clip_g", "string_to_param") or k.startswith("string_to_param")
                              for k in keys):
        return {"type": "TextualInversion", "family": "", "why": "an embedding"}
    if "control_model" in prefixes or "input_hint_block" in sample or "controlnet_" in sample:
        return {"type": "Controlnet", "family": "", "why": "a ControlNet"}
    if prefixes <= {"encoder", "decoder", "quant_conv", "post_quant_conv", "first_stage_model"} and "decoder" in " ".join(prefixes):
        return {"type": "VAE", "family": "", "why": "a VAE (only encoder/decoder layers)"}
    if ("text_model" in prefixes or "shared" in prefixes or "encoder.block" in sample
            or ("model" in prefixes and "embed_tokens" in sample and "diffusion_model" not in sample)
            or "language_model" in prefixes):
        return {"type": "TextEncoder", "family": "", "why": "a text encoder"}
    if {"model", "first_stage_model"} <= prefixes or "conditioner" in prefixes or "cond_stage_model" in prefixes:
        fam = "illustrious" if ("conditioner" in prefixes or "xl" in declared) else ""
        return {"type": "Checkpoint", "family": fam, "why": "a full checkpoint" + (" (SDXL / Illustrious)" if fam else "")}
    if "txtfusion" in sample:
        return {"type": "UNET", "family": "krea2", "why": "a Krea 2 model"}
    if ("anima" in declared or "qwen" in declared or "cross_attn_k_proj" in sample
            or "cross_attn.k_proj" in sample or "adaln_modulation_cross_attn" in sample):
        return {"type": "Checkpoint", "family": "anima", "why": "an Anima model"}
    if "double_blocks" in sample or "single_blocks" in sample:
        return {"type": "UNET", "family": "fluxkrea2", "why": "a Flux model"}
    if "adaln_single" in sample and "transformer_blocks" in sample:
        return {"type": "UNET", "family": "ltx", "why": "an LTX video model"}
    if len(keys) < 300 and size < 200_000_000 and ("conv_first" in sample or "model.0.weight" in sample or "body." in sample):
        return {"type": "Upscaler", "family": "", "why": "an upscaler"}
    if "diffusion_model" in prefixes or "model" in prefixes or "transformer_blocks" in sample:
        return {"type": "UNET", "family": "", "why": "a diffusion model without its VAE and text encoder"}
    return {"type": "Other", "family": "", "why": "a .safetensors file of an unknown kind"}


# ── planning ─────────────────────────────────────────────────────────────────
def _clean(raw: str) -> Path:
    s = str(raw or "").strip().strip('"').strip("'").strip()
    return Path(os.path.expandvars(os.path.expanduser(s)))


def plan(raw_path: str, models_root: Path, mtype: str = "auto") -> dict[str, Any]:
    """What would be moved where. A folder: every model file directly in it."""
    src = _clean(raw_path)
    if not str(raw_path or "").strip():
        return {"ok": False, "error": "Type or pick a file or folder on this PC."}
    if not src.exists():
        return {"ok": False, "error": f"Not found on this PC: {src}"}
    root = models_root.resolve()
    files = sorted(p for p in src.iterdir() if p.is_file() and p.suffix.lower() in MODEL_EXT) if src.is_dir() else [src]
    if src.is_dir() and not files:
        return {"ok": False, "error": "That folder has no model files (" + ", ".join(sorted(MODEL_EXT)) + ")."}
    items = []
    for p in files:
        rp = p.resolve()
        item: dict[str, Any] = {"path": str(rp), "filename": p.name, "size": p.stat().st_size}
        if p.suffix.lower() not in MODEL_EXT:
            item.update(skip="not a model file (" + ", ".join(sorted(MODEL_EXT)) + ")")
        elif rp.is_relative_to(root):
            item.update(skip="it is already in the models folder")
        else:
            info = classify(rp) if mtype == "auto" else {"type": mtype, "family": "", "why": "picked by you"}
            if mtype == "LORA":
                info = {**info, "family": classify(rp).get("family", "")}
            item.update(type=info["type"], family=info.get("family", ""), why=info["why"],
                        subdir=subdir_for(info["type"], info.get("family", "")))
            dest = root / item["subdir"] / p.name
            item["dest"] = str(dest)
            if dest.exists():
                item.update(skip="a file with this name is already there")
        items.append(item)
    return {"ok": True, "folder": src.is_dir(), "items": items, "models_root": str(root)}
