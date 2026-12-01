"""Qwen-Image-Edit 2511 — combine up to FIVE pictures into one.

Separate from `qwen_edit.py` on purpose. That graph works and is in daily
use, so it is not touched: this is a copy with a five-image encoder and its
own entry point. Nothing that works today can break because of this file.

The difference from a normal edit: instead of one source image being
rewritten, several are handed over together and the instruction says what to
take from which. The prompt refers to them by slot:

    "Put the woman from picture 1 into the room from picture 2,
     wearing the jacket from picture 3."

The slot numbers are stable - picture 4 stays picture 4 even if slot 2 is
empty - because the custom node numbers by slot, not by fill order.

Which picture sets the output SIZE matters: the first one supplied is scaled
by FluxKontextImageScale and its latent is what the sampler paints on, so
put the image whose framing you want to keep in slot 1.

Honest limits, measured not assumed:
  * every reference is squeezed to ~384x384 for the vision encoder, so five
    references cost more context than three and each carries less weight;
  * the model was trained around a smaller number of reference pictures, so
    attention thins past three. Five is supported here, not guaranteed to
    look better than three.

Same hard-won settings as the single-image graph - do not "improve" them:
Q4_0 GGUF (never Q8, it is 21 GB), the 2.5-VL text encoder, 8 steps at
cfg 1.0 because the Lightning LoRA is baked in, shift 3.0.
"""
from __future__ import annotations

from typing import Any

from prompt_factory.comfy.graphs.qwen_edit import (
    DEFAULT_CLIP,
    DEFAULT_LORA,
    DEFAULT_NEGATIVE,
    DEFAULT_UNET,
    DEFAULT_VAE,
)

MAX_IMAGES = 5
ENCODER = "TextEncodeQwenImageEditPlus5"


def build_merge_workflow(
    *,
    image_names: list[str],
    instruction: str,
    negative: str = "",
    seed: int = 0,
    steps: int = 8,
    cfg: float = 1.0,
    denoise: float = 1.0,
    shift: float = 3.0,
    unet_name: str = DEFAULT_UNET,
    clip_name: str = DEFAULT_CLIP,
    vae_name: str = DEFAULT_VAE,
    lora_name: str | None = DEFAULT_LORA,
    lora_strength: float = 1.0,
    filename_prefix: str = "pf_merge/merge",
) -> dict[str, Any]:
    """Blend 1..5 already-uploaded images into a single new picture."""
    names = [n for n in (image_names or []) if str(n).strip()][:MAX_IMAGES]
    if not names:
        raise ValueError("give at least one image")

    g: dict[str, Any] = {}

    g["37"] = {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": unet_name}}
    model_ref = ["37", 0]
    if lora_name:
        g["89"] = {"class_type": "LoraLoaderModelOnly",
                   "inputs": {"lora_name": lora_name,
                              "strength_model": float(lora_strength),
                              "model": model_ref}}
        model_ref = ["89", 0]

    g["66"] = {"class_type": "ModelSamplingAuraFlow",
               "inputs": {"shift": float(shift), "model": model_ref}}
    g["38"] = {"class_type": "CLIPLoader",
               "inputs": {"clip_name": clip_name, "type": "qwen_image",
                          "device": "default"}}
    g["39"] = {"class_type": "VAELoader", "inputs": {"vae_name": vae_name}}

    # One loader per picture. Only the FIRST is size-snapped and used as the
    # canvas; the rest ride along purely as references, so a portrait source
    # does not get squashed by a landscape one.
    img_refs: dict[str, list] = {}
    for i, name in enumerate(names, start=1):
        load_id = f"78{i}"
        g[load_id] = {"class_type": "LoadImage", "inputs": {"image": name}}
        if i == 1:
            g["117"] = {"class_type": "FluxKontextImageScale",
                        "inputs": {"image": [load_id, 0]}}
            img_refs["image1"] = ["117", 0]
        else:
            img_refs[f"image{i}"] = [load_id, 0]

    for nid, text in (("111", instruction), ("110", negative or DEFAULT_NEGATIVE)):
        inputs: dict[str, Any] = {"prompt": text, "clip": ["38", 0], "vae": ["39", 0]}
        inputs.update(img_refs)
        g[nid] = {"class_type": ENCODER, "inputs": inputs}

    g["88"] = {"class_type": "VAEEncode",
               "inputs": {"pixels": ["117", 0], "vae": ["39", 0]}}
    g["3"] = {"class_type": "KSampler",
              "inputs": {"seed": int(seed), "steps": int(steps),
                         "cfg": float(cfg), "sampler_name": "euler",
                         "scheduler": "simple", "denoise": float(denoise),
                         "model": ["66", 0], "positive": ["111", 0],
                         "negative": ["110", 0], "latent_image": ["88", 0]}}
    g["8"] = {"class_type": "VAEDecode",
              "inputs": {"samples": ["3", 0], "vae": ["39", 0]}}
    g["9"] = {"class_type": "SaveImage",
              "inputs": {"images": ["8", 0], "filename_prefix": filename_prefix}}
    return g
