"""FluxKrea2 — Flux DiT: T5-XXL + CLIP-L, guidance-distilled.

Parsed from G: workflow 0-IMAGE/FLUX/FLUX KREA 6.json
"""

PROFILE = {
    "id": "fluxkrea2",
    "label": "FluxKrea2 (Flux DiT)",
    "family": "fluxkrea2",
    "architecture": "flux_dit",
    "compatible_lora_families": ["flux", "fluxkrea2"],
    "incompatible_lora_families": ["illustrious", "sdxl", "pony", "anima"],
    "text_encoders": ["t5xxl", "clip_l"],
    "vae_channels": 16,
    "prediction": "guidance_distilled",
    "min_vram_gb": 12,
    "recommended_vram_gb": 16,
    "default_size": [1024, 1024],
    "checkpoint_subdir": "checkpoints/flux",
    "lora_subdir": "loras/flux",
    "required_files": {
        "unet_examples": [
            "flux1-krea-dev.safetensors",
            "flux1-krea-dev-Q8_0.gguf",
            "flux1-dev-fp8.safetensors",
        ],
        "clip_l": "clip_l-for-gguf.safetensors",
        "t5": "t5xxl_fp8_e4m3fn.safetensors",
        "vae": "FLUX1/ae.safetensors",
    },
    "workflow_bundle": [
        "workflows/image/fluxkrea2/FLUX_KREA_6.json",
    ],
    "required_nodes": [
        "ComfyUI-GGUF",
        "ComfyUI-KJNodes",
        "rgthree-comfy",
    ],
    "key_node_types": [
        "DualCLIPLoader",
        "UnetLoaderGGUF",
        "UNETLoader",
        "FluxGuidance",
        "ImageResizeKJv2",
    ],
    "graph_module": "prompt_factory.comfy.graphs.fluxkrea2",
    "status": "production",
    "defaults": {
        "width": 1024,
        "height": 1024,
        "steps": 20,
        "cfg": 1.0,
        "sampler_name": "euler",
        "scheduler": "simple",
        "checkpoint": r"Flux-Krea\flux1-krea-dev.safetensors",
        "clip_l": "clip_l.safetensors",
        "t5xxl": "t5xxl_fp8_e4m3fn.safetensors",
        "vae_name": r"FLUX1\ae.safetensors",
        "guidance": 3.5,
        "use_gguf": False,
    },
}
