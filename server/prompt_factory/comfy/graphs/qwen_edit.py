"""Qwen-Image-Edit 2511 — instruction-based image editing.

Say what to change in plain words ("remove the chair", "make it night") and
the model rewrites the picture. No mask, no inpainting brush.

The node recipe is a faithful port of the validated SwarmUI Simple-tab tile
(`CustomWorkflows/Qwen Image Edit.json`), which was proven on this exact GPU.
Only the ends differ: Forge uploads a real file (LoadImage) and saves to disk
(SaveImage) instead of SwarmUI's websocket base64 nodes.

Hard-won settings — do not "improve" these:
  * Q4_0 GGUF, never Q8. Q8 is 21 GB and cannot load on this box.
  * the 2.5-VL text encoder, never the qwen_3_* ones.
  * 8 steps + cfg 1.0, because the 8-step Lightning LoRA is baked in.
  * shift 3.0 on ModelSamplingAuraFlow.
"""
from __future__ import annotations

from typing import Any

# Defaults match the models already visible to the Forge engine.
DEFAULT_UNET = "qwen-image-edit-2511-Q4_0.gguf"
DEFAULT_CLIP = "qwen_2.5_vl_7b_fp8_scaled.safetensors"
DEFAULT_VAE = r"QwenImage\qwen_image_vae.safetensors"
DEFAULT_LORA = "Qwen-Image-Edit-2511-Lightning-8steps-V1.0-bf16.safetensors"

DEFAULT_NEGATIVE = (
    "blurry, low quality, jpeg artifacts, watermark, text, distorted, "
    "deformed hands, extra limbs"
)


def build_edit_workflow(
    *,
    image_name: str,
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
    filename_prefix: str = "pf_edit/edit",
) -> dict[str, Any]:
    """One edit pass. `image_name` is a file already uploaded to ComfyUI."""
    g: dict[str, Any] = {}

    g["37"] = {"class_type": "UnetLoaderGGUF",
               "inputs": {"unet_name": unet_name}}
    model_ref = ["37", 0]

    # The 8-step Lightning LoRA is what makes 8 steps / cfg 1 work at all.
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

    g["78"] = {"class_type": "LoadImage", "inputs": {"image": image_name}}
    # Snaps the source to a size the edit model actually likes.
    g["117"] = {"class_type": "FluxKontextImageScale",
                "inputs": {"image": ["78", 0]}}

    # Both conditioners see the image — that is what makes it an EDIT rather
    # than a fresh generation.
    for nid, text in (("111", instruction), ("110", negative or DEFAULT_NEGATIVE)):
        g[nid] = {"class_type": "TextEncodeQwenImageEditPlus",
                  "inputs": {"prompt": text, "clip": ["38", 0],
                             "vae": ["39", 0], "image1": ["117", 0]}}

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
