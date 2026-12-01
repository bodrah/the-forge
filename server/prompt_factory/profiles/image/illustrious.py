"""Illustrious — SDXL: CLIP-L+OpenCLIP-G, 4ch VAE, U-Net, eps/v-pred."""

PROFILE = {
    "id": "illustrious",
    "label": "Illustrious (SDXL)",
    "family": "illustrious",
    "architecture": "sdxl_unet",
    "compatible_lora_families": ["illustrious", "sdxl", "pony"],
    "incompatible_lora_families": ["anima", "flux", "fluxkrea2"],
    "text_encoders": ["clip_l", "clip_g"],
    "vae_channels": 4,
    "prediction": "eps_or_v",
    "min_vram_gb": 6,
    "recommended_vram_gb": 8,
    "default_size": [832, 1216],
    "checkpoint_subdir": "checkpoints/illustrious",
    "lora_subdir": "loras/illustrious",
    "required_files": {
        "checkpoint_examples": [
            "illustrious/waiNSFWIllustrious_v140.safetensors",
        ],
    },
    "workflow_bundle": [
        "workflows/image/illustrious/master_v4.5_illustrious.json",
    ],
    "graph_module": "prompt_factory.comfy.graphs.illustrious",
    "status": "production",
    "defaults": {
        "width": 832,
        "height": 1216,
        "steps": 28,
        "cfg": 5.5,
        "sampler_name": "euler_ancestral",
        "scheduler": "normal",
        "checkpoint": "illustrious/waiNSFWIllustrious_v140.safetensors",
    },
}
