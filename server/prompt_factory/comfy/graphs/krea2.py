"""Krea 2 (K2) graph — the architecture Krea released as open weights.

NOT the same model as graphs/fluxkrea2.py. That one is FLUX.1 Krea dev, a
FLUX derivative with double_blocks/single_blocks and a clip_l + t5xxl pair.
Krea 2 is its own DiT (blocks/txtfusion/tproj) and takes a single Qwen3-VL-4B
text encoder. The two share a brand name and nothing else, so they get
separate graphs.

Recipe lifted from the reference workflow embedded in the Chimera Center
Kroma checkpoint metadata:

  UNETLoader / UnetLoaderGGUF (the K2 diffusion model)
  CLIPLoader (qwen3vl_4b, type=krea2)
  VAELoader (qwen_image_vae — K2 uses the 16-channel Qwen-Image VAE)
  CLIPTextEncode → KSampler (cfg 1.0, 12 steps, euler/simple) → VAEDecode

The model file loads through UNETLoader, which only lists ``diffusion_models``
— a K2 checkpoint sitting in ``checkpoints`` will not appear at all.
"""
from __future__ import annotations

from typing import Any

from prompt_factory.comfy.paths import comfy_model_path
from prompt_factory.comfy.prompt_parse import ParsedLora, parse_loras, strip_lora_tags


DEFAULT_UNET = "chimeraCenterKroma_v20Int8.safetensors"
# fp8 (5.2GB), not bf16 (8.3GB), because of what this box actually has.
# ROCm advertises a 43.87GB heap on the 8050S, but the machine only has
# 31.6GB of physical RAM and the iGPU borrows from that same pool. Comfy
# believes the 43.87 and loads whatever you ask, so bf16 + the 13.5GB model
# = 22.4GB resident, which the OS answers by killing Comfy outright. fp8
# brings the pair to ~18.7GB and leaves room to breathe.
DEFAULT_CLIP = "qwen3vl_4b_fp8_scaled.safetensors"
ALT_CLIP = "qwen3vl_4b_bf16.safetensors"
# Present twice on this host: bare in ComfyUI/models/vae, and under the
# SwarmUI root as QwenImage\. Bare name first, SwarmUI path as the fallback.
DEFAULT_VAE = "qwen_image_vae.safetensors"
ALT_VAE = r"QwenImage\qwen_image_vae.safetensors"


def text_encoder(clip_name: str | None) -> str:
    """The text encoder a job gets: the picked one when it belongs to Krea 2, else the default."""
    clip = clip_name or DEFAULT_CLIP
    return clip if "qwen3vl" in clip.lower().replace("-", "").replace("_", "") else DEFAULT_CLIP


def build_krea2_txt2img(
    *,
    unet_name: str,
    positive: str,
    negative: str,
    seed: int,
    width: int = 1024,
    height: int = 1024,
    steps: int = 12,
    cfg: float = 1.0,
    sampler_name: str = "euler",
    scheduler: str = "simple",
    loras: list[ParsedLora] | None = None,
    filename_prefix: str = "pf_krea2",
    tiled_vae: bool = False,
    clip_name: str | None = None,
    vae_name: str | None = None,
    clip_device: str = "default",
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
    neg = _normalize_embedding_prompt(strip_lora_tags(negative)) if negative else ""

    unet = comfy_model_path(unet_name or DEFAULT_UNET)

    # Refuse encoders and VAEs that belong to another family, whatever the
    # caller passed. The runner prefers the SAVED generation settings over a
    # profile's defaults, so switching to K2 from Anima arrives here carrying
    # anima's qwen_3_600m — and K2 then dies inside the sampler with
    # "expects 12x2560=30720 features ... but got 1024", which reads like a
    # model bug rather than the wrong file. Both names say "qwen", so only a
    # specific match is safe.
    clip = text_encoder(clip_name)
    vae = vae_name or DEFAULT_VAE
    if "qwen_image" not in vae.lower().replace("-", "_"):
        vae = DEFAULT_VAE

    clip = comfy_model_path(clip)
    vae = comfy_model_path(vae)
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

    # Single text encoder, not a dual pair — this is what makes K2 K2.
    #
    # Leave device on "default" rather than pinning to "cpu". Pinning sounds
    # like it saves memory, but on a shared-memory APU CPU and GPU draw on the
    # same pool, so it saves nothing — and torch's fp8 support on CPU is poor,
    # so an fp8 encoder wants to be on the GPU. Shrinking the encoder (see
    # DEFAULT_CLIP) is what actually buys the headroom. Pass clip_device="cpu"
    # only with the bf16 encoder, on a box with RAM to spare.
    g["2"] = {
        "class_type": "CLIPLoader",
        "inputs": {
            "clip_name": clip,
            "type": "krea2",
            "device": "cpu" if clip_device == "cpu" else "default",
        },
    }
    g["3"] = {
        "class_type": "VAELoader",
        "inputs": {"vae_name": vae},
    }

    model_ref: list[Any] = ["1", 0]
    clip_ref: list[Any] = ["2", 0]
    vae_ref: list[Any] = ["3", 0]
    if str(clip_device or "").startswith("gpu"):
        # Under --lowvram "default" means the CPU, and a new prompt can take
        # minutes to read there. This node is ComfyUI's own; see small_model.py.
        g["4"] = {"class_type": "SelectCLIPDevice", "inputs": {"clip": clip_ref, "device": clip_device}}
        clip_ref = ["4", 0]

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

    # K2 is guidance-distilled and runs at cfg 1.0, where the negative branch
    # is never evaluated. The reference workflow therefore zeroes the positive
    # instead of paying for a second text encode. Only encode real negative
    # text when there is some AND cfg is high enough for it to matter.
    neg_id = str(nid)
    if neg and float(cfg or 1.0) > 1.0:
        g[neg_id] = {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": neg, "clip": clip_ref},
        }
    else:
        g[neg_id] = {
            "class_type": "ConditioningZeroOut",
            "inputs": {"conditioning": [pos_id, 0]},
        }
    nid += 1

    # 4-channel zeros; KSampler reshapes to the model's 16 via
    # comfy.sample.fix_empty_latent_channels, so this is correct for K2.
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
            "cfg": float(cfg if cfg is not None else 1.0),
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
