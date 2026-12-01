"""Anima — DiT (Cosmos-Predict2-based): Qwen3-0.6B adapter, 16ch VAE, flow-matching.

Not SDXL-family — Illustrious/Pony LoRAs are hard-incompatible.

Parsed from G: Comfy workflows:
  anima_simple_txt2img.json, 0-IMAGE/ANIMA.json, master_workflow_v4.5_anima.json
"""

PROFILE = {
    "id": "anima",
    "label": "Anima (DiT / Cosmos)",
    "family": "anima",
    "architecture": "dit_cosmos",
    "compatible_lora_families": ["anima"],
    "incompatible_lora_families": ["illustrious", "sdxl", "pony", "flux", "fluxkrea2"],
    "text_encoders": ["qwen3_0.6b_adapter"],
    "vae_channels": 16,
    "prediction": "flow_matching",
    "min_vram_gb": 8,
    "recommended_vram_gb": 12,
    "default_size": [832, 1216],
    "checkpoint_subdir": "checkpoints/anima",
    "lora_subdir": "loras/anima",
    # From local G: workflows (CLIPLoader + VAELoader + Checkpoint/UNET)
    "required_files": {
        # Prefer exact Comfy list names on this machine (Swarm Models/)
        "text_encoder": "qwen_3_600m.safetensors",  # was qwen_3_06b_base on lab
        "vae": "QwenImage/qwen_image_vae.safetensors",
        "checkpoint_examples": [
            "Anima/animaV1TurboAIO_v2.safetensors",
            "Anima/fnMomentAnimaTurbo_v20.safetensors",
            "anima-preview3-base.safetensors",
        ],
        "turbo_lora_example": "anima-turbo-lora-v0.1.safetensors",
    },
    "workflow_bundle": [
        "workflows/image/anima/anima_simple_txt2img.json",
        "workflows/image/anima/ANIMA.json",
        "workflows/image/anima/master_v4.5_anima.json",
        "workflows/image/anima/lonecat_simple_anima.json",
    ],
    "required_nodes": [
        "ComfyUI-Anima-NAG",  # present on G: install
        "rgthree-comfy",  # Power Lora Loader in ANIMA.json
        "ComfyUI-Lora-Manager",
        "ComfyUI-FilterLoRATriggers",
    ],
    "graph_module": "prompt_factory.comfy.graphs.anima",
    "status": "production",
    "defaults": {
        "width": 832,
        "height": 1216,
        "steps": 30,
        "cfg": 4.0,
        "sampler_name": "euler",
        "scheduler": "simple",
        "checkpoint": r"Anima\anima_baseV10_txt.safetensors",
        "clip_name": "qwen_3_600m.safetensors",
        "vae_name": r"QwenImage\qwen_image_vae.safetensors",
    },
}
