"""FluxKrea2 graph (from G: FLUX KREA 6 simplified to single txt2img).

  DualCLIPLoader (clip_l + t5xxl, type=flux)
  UNETLoader / UnetLoaderGGUF (flux1-krea-dev*)
  VAELoader (FLUX1/ae or ae.safetensors)
  CLIPTextEncode → FluxGuidance → KSampler (cfg≈1) → VAEDecode
"""
from __future__ import annotations

from typing import Any

from prompt_factory.comfy.paths import comfy_model_path
from prompt_factory.comfy.prompt_parse import ParsedLora, parse_loras, strip_lora_tags


DEFAULT_UNET = r"Flux-Krea\flux1-krea-dev.safetensors"
DEFAULT_CLIP_L = "clip_l.safetensors"
DEFAULT_T5 = "t5xxl_fp8_e4m3fn.safetensors"
DEFAULT_VAE = r"FLUX1\ae.safetensors"
# Fallbacks if FLUX1 path missing on some installs
ALT_VAE = "ae.safetensors"


def build_fluxkrea2_txt2img(
    *,
    unet_name: str,
    positive: str,
    negative: str,
    seed: int,
    width: int = 1024,
    height: int = 1024,
    steps: int = 20,
    cfg: float = 1.0,
    sampler_name: str = "euler",
    scheduler: str = "simple",
    loras: list[ParsedLora] | None = None,
    filename_prefix: str = "pf_flux",
    tiled_vae: bool = False,
    clip_l: str | None = None,
    t5xxl: str | None = None,
    vae_name: str | None = None,
    guidance: float = 3.5,
    use_gguf: bool = False,
    weight_dtype: str = "default",
    batch_size: int = 1,
) -> dict[str, Any]:
    from prompt_factory.comfy.workflow import _normalize_embedding_prompt

    parsed = parse_loras(positive) + parse_loras(negative)
    by_name = {lr.name.lower(): lr for lr in parsed}
    for lr in loras or []:
        by_name[lr.name.lower()] = lr
    loras = list(by_name.values())

    pos = _normalize_embedding_prompt(strip_lora_tags(positive))
    # Flux often uses empty negative; keep if provided
    neg = _normalize_embedding_prompt(strip_lora_tags(negative)) if negative else ""

    unet = comfy_model_path(unet_name or DEFAULT_UNET)
    cl = comfy_model_path(clip_l or DEFAULT_CLIP_L)
    t5 = comfy_model_path(t5xxl or DEFAULT_T5)
    vae = comfy_model_path(vae_name or DEFAULT_VAE)
    gguf = use_gguf or unet.lower().endswith(".gguf")

    g: dict[str, Any] = {}

    if gguf:
        g["1"] = {
            "class_type": "UnetLoaderGGUF",
            "inputs": {"unet_name": unet},
        }
    else:
        g["1"] = {
            "class_type": "UNETLoader",
            "inputs": {"unet_name": unet, "weight_dtype": weight_dtype or "default"},
        }

    g["2"] = {
        "class_type": "DualCLIPLoader",
        "inputs": {
            "clip_name1": cl,
            "clip_name2": t5,
            "type": "flux",
            "device": "default",
        },
    }
    g["3"] = {
        "class_type": "VAELoader",
        "inputs": {"vae_name": vae},
    }

    model_ref: list[Any] = ["1", 0]
    clip_ref: list[Any] = ["2", 0]
    vae_ref: list[Any] = ["3", 0]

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

    # FluxGuidance on positive conditioning
    guid_id = str(nid)
    g[guid_id] = {
        "class_type": "FluxGuidance",
        "inputs": {"conditioning": [pos_id, 0], "guidance": float(guidance)},
    }
    nid += 1

    neg_id = str(nid)
    g[neg_id] = {
        "class_type": "CLIPTextEncode",
        "inputs": {"text": neg, "clip": clip_ref},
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
    # Flux guidance-distilled: cfg typically 1.0
    g[samp_id] = {
        "class_type": "KSampler",
        "inputs": {
            "seed": int(seed),
            "steps": int(steps),
            "cfg": float(cfg if cfg is not None else 1.0),
            "sampler_name": sampler_name or "euler",
            "scheduler": scheduler or "simple",
            "denoise": 1.0,
            "model": model_ref,
            "positive": [guid_id, 0],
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
