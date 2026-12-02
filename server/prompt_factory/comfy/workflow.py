"""Build a minimal Illustrious/SDXL txt2img API workflow graph."""
from __future__ import annotations

from typing import Any

from prompt_factory.comfy.paths import comfy_model_path
from prompt_factory.comfy.prompt_parse import ParsedLora, parse_embeddings, strip_lora_tags


def _normalize_embedding_prompt(text: str) -> str:
    """
    Keep embedding: tokens at the front of CLIP text (Comfy loads them from
    embeddings folder). Normalize path separators to backslash on Windows.
    """
    embs = parse_embeddings(text)
    # strip existing embedding: tokens so we can re-emit cleanly
    import re

    body = re.sub(
        r"(?:^|[\s,])embedding:[^\s,]+",
        " ",
        " " + (text or ""),
        flags=re.IGNORECASE,
    )
    body = " ".join(body.split()).strip(" ,")
    emb_tokens = []
    seen: set[str] = set()
    for e in embs:
        # Comfy load_embed uses os.path.join — backslash subfolders OK on Windows
        name = e.replace("/", "\\").strip()
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        emb_tokens.append(f"embedding:{name}")
    if emb_tokens:
        return ", ".join(emb_tokens) + (", " + body if body else "")
    return body


def build_txt2img_workflow(
    *,
    checkpoint: str,
    positive: str,
    negative: str,
    seed: int,
    width: int = 832,
    height: int = 1216,
    steps: int = 28,
    cfg: float = 5.5,
    sampler_name: str = "euler_ancestral",
    scheduler: str = "normal",
    loras: list[ParsedLora] | None = None,
    filename_prefix: str = "pf",
    tiled_vae: bool = False,
    tiled_vae_tile_size: int = 512,
    tiled_vae_overlap: int = 64,
    batch_size: int = 1,
) -> dict[str, Any]:
    """
    Returns ComfyUI API-format prompt graph.

    - LoRAs: LoraLoader chain (NOT left as <lora:> text — A1111 tags alone do nothing in Comfy)
    - Embeddings: embedding:Name tokens in CLIPTextEncode text
    """
    # Pull loras from tags if caller forgot to pass them
    from prompt_factory.comfy.prompt_parse import parse_loras

    parsed = parse_loras(positive) + parse_loras(negative)
    by_name = {lr.name.lower(): lr for lr in parsed}
    for lr in loras or []:
        by_name[lr.name.lower()] = lr
    loras = list(by_name.values())

    pos = _normalize_embedding_prompt(strip_lora_tags(positive))
    neg = _normalize_embedding_prompt(strip_lora_tags(negative))

    g: dict[str, Any] = {}

    # 1 checkpoint — Windows Comfy wants backslash subfolders
    g["1"] = {
        "class_type": "CheckpointLoaderSimple",
        "inputs": {"ckpt_name": comfy_model_path(checkpoint)},
    }
    model_ref: list[Any] = ["1", 0]
    clip_ref: list[Any] = ["1", 1]
    vae_ref: list[Any] = ["1", 2]

    # 2.. LoRA chain (required for Comfy — text tags do not load weights)
    nid = 2
    for lr in loras:
        lora_name = comfy_model_path(lr.name)
        node_id = str(nid)
        g[node_id] = {
            "class_type": "LoraLoader",
            "inputs": {
                "lora_name": lora_name,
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
        "inputs": {"text": neg, "clip": clip_ref},
    }
    nid += 1

    latent_id = str(nid)
    g[latent_id] = {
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
            "sampler_name": sampler_name,
            "scheduler": scheduler,
            "denoise": 1.0,
            "model": model_ref,
            "positive": [pos_id, 0],
            "negative": [neg_id, 0],
            "latent_image": [latent_id, 0],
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
                "tile_size": int(tiled_vae_tile_size),
                "overlap": int(tiled_vae_overlap),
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

    save_id = str(nid)
    g[save_id] = {
        "class_type": "SaveImage",
        "inputs": {
            "filename_prefix": filename_prefix,
            "images": [dec_id, 0],
        },
    }

    return g
