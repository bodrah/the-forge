"""Anima DiT graph (from G: anima_simple / ANIMA workflows).

Architecture (NOT SDXL):
  - UNETLoader OR CheckpointLoaderSimple (AIO packs)
  - CLIPLoader: qwen_3_06b_base, type=qwen_image
  - VAELoader: qwen_image_vae (16ch)
  - flow-matching friendly samplers (euler/simple or er_sde)

Anima TE is dual qwen3_06b + t5xxl — NOT SDXL CLIP. SDXL embeddings
(embedding:Lazy\\..., FFrince, WaiIL25PosC, etc.) break encode_token_weights
with TypeError on t5xxl_ids. Never re-emit embedding: tokens for Anima.
"""
from __future__ import annotations

import re
from typing import Any

from prompt_factory.comfy.paths import comfy_model_path
from prompt_factory.comfy.prompt_parse import ParsedLora, parse_loras, strip_lora_tags


# Local Swarm/Comfy names (not the G: lab paths from original docs)
# qwen_3_600m ≈ 0.6B base encoder; VAE lives under QwenImage/ on this install
DEFAULT_CLIP = "qwen_3_600m.safetensors"
DEFAULT_VAE = r"QwenImage\qwen_image_vae.safetensors"
# Common AIO / unet names from local F: / G: installs
DEFAULT_CKPT = r"Anima\anima_baseV10_txt.safetensors"

# SDXL/A1111 embeddings + unfilled stitch placeholders break Anima TE
_EMBEDDING_TOKEN_RE = re.compile(
    r"(?:^|[\s,])embedding:[^\s,]+",
    flags=re.IGNORECASE,
)
_PLACEHOLDER_RE = re.compile(r"\{[a-zA-Z_][a-zA-Z0-9_]*\}")


def _sanitize_anima_prompt(text: str) -> str:
    """Strip embedding: tokens and unfilled {field} placeholders for Anima TE."""
    body = _EMBEDDING_TOKEN_RE.sub(" ", " " + (text or ""))
    body = _PLACEHOLDER_RE.sub(" ", body)
    body = " ".join(body.split()).strip(" ,")
    return body


def build_anima_txt2img(
    *,
    checkpoint: str,
    positive: str,
    negative: str,
    seed: int,
    width: int = 1024,
    height: int = 1024,
    steps: int = 30,
    cfg: float = 4.0,
    sampler_name: str = "euler",
    scheduler: str = "simple",
    loras: list[ParsedLora] | None = None,
    filename_prefix: str = "pf_anima",
    tiled_vae: bool = False,
    clip_name: str | None = None,
    vae_name: str | None = None,
    unet_name: str | None = None,
    weight_dtype: str = "default",
    batch_size: int = 1,
) -> dict[str, Any]:
    """Minimal production Anima graph for local testing."""
    parsed = parse_loras(positive) + parse_loras(negative)
    by_name = {lr.name.lower(): lr for lr in parsed}
    for lr in loras or []:
        by_name[lr.name.lower()] = lr
    loras = list(by_name.values())

    # Do NOT use _normalize_embedding_prompt — Anima cannot load SDXL embeds
    pos = _sanitize_anima_prompt(strip_lora_tags(positive))
    neg = _sanitize_anima_prompt(strip_lora_tags(negative))

    clip = comfy_model_path(clip_name or DEFAULT_CLIP)
    vae = comfy_model_path(vae_name or DEFAULT_VAE)
    model_file = comfy_model_path(unet_name or checkpoint or DEFAULT_CKPT)
    is_unet_only = bool(unet_name) or any(
        x in model_file.lower().replace("\\", "/")
        for x in ("diffusion_models/", "unet/", "preview", "anima-preview")
    )
    # AIO packages live under checkpoints/Anima — use CheckpointLoaderSimple
    use_ckpt = (not is_unet_only) and not model_file.lower().endswith(".gguf")

    g: dict[str, Any] = {}
    # Separate CLIP + VAE always (Anima workflows override)
    g["2"] = {
        "class_type": "CLIPLoader",
        "inputs": {
            "clip_name": clip,
            "type": "qwen_image",
            "device": "default",
        },
    }
    g["3"] = {
        "class_type": "VAELoader",
        "inputs": {"vae_name": vae},
    }

    if use_ckpt:
        g["1"] = {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": model_file},
        }
        model_ref: list[Any] = ["1", 0]
        # Prefer dedicated Qwen CLIP/VAE over checkpoint bundles when present
        clip_ref: list[Any] = ["2", 0]
        vae_ref: list[Any] = ["3", 0]
    else:
        g["1"] = {
            "class_type": "UNETLoader",
            "inputs": {
                "unet_name": model_file,
                "weight_dtype": weight_dtype or "default",
            },
        }
        model_ref = ["1", 0]
        clip_ref = ["2", 0]
        vae_ref = ["3", 0]

    # TURBO for ANIMA is ALWAYS in the stack — hard-baked at the graph level:
    # never shown in the UI, no toggle, cannot be disabled. Dedupe in case a
    # prompt/lora tag already carries it.
    _TURBO = "TURBO_for_ANIMA_-less_steps-_-_v2-9.safetensors"
    if not any("turbo_for_anima" in (lr.name or "").lower() for lr in loras):
        loras = [ParsedLora(name=_TURBO, weight=1.0), *list(loras)]

    nid = 10
    for lr in loras:
        node_id = str(nid)
        g[node_id] = {
            "class_type": "LoraLoader",
            "inputs": {
                "lora_name": comfy_model_path(lr.name),
                "strength_model": float(lr.weight),
                "strength_clip": float(lr.weight),
                "model": model_ref,
                "clip": clip_ref,
            },
        }
        model_ref = [node_id, 0]
        clip_ref = [node_id, 1]
        nid += 1

    pos_id = str(nid)
    g[pos_id] = {
        "class_type": "CLIPTextEncode",
        "inputs": {"text": pos, "clip": clip_ref},
    }
    nid += 1
    neg_id = str(nid)
    g[neg_id] = {
        "class_type": "CLIPTextEncode",
        "inputs": {"text": neg or "worst quality, low quality, blurry", "clip": clip_ref},
    }
    nid += 1
    lat_id = str(nid)
    g[lat_id] = {
        "class_type": "EmptyLatentImage",
        "inputs": {
            "width": int(width),
            "height": int(height),
            "batch_size": max(1, min(int(batch_size or 1), 10)),
        },
    }
    nid += 1
    samp_id = str(nid)
    g[samp_id] = {
        "class_type": "KSampler",
        "inputs": {
            "seed": int(seed),
            "steps": int(steps),
            "cfg": float(cfg),
            "sampler_name": sampler_name or "euler",
            "scheduler": scheduler or "simple",
            "denoise": 1.0,
            "model": model_ref,
            "positive": [pos_id, 0],
            "negative": [neg_id, 0],
            "latent_image": [lat_id, 0],
        },
    }
    nid += 1
    dec_id = str(nid)
    if tiled_vae:
        g[dec_id] = {
            "class_type": "VAEDecodeTiled",
            "inputs": {
                "samples": [samp_id, 0],
                "vae": vae_ref,
                "tile_size": 512,
                "overlap": 64,
                "temporal_size": 64,      # newer ComfyUI requires these two on
                "temporal_overlap": 8,    # tiled VAE steps (only video uses them)
            },
        }
    else:
        g[dec_id] = {
            "class_type": "VAEDecode",
            "inputs": {"samples": [samp_id, 0], "vae": vae_ref},
        }
    nid += 1
    g[str(nid)] = {
        "class_type": "SaveImage",
        "inputs": {"filename_prefix": filename_prefix, "images": [dec_id, 0]},
    }
    return g
