"""Krea 2 (K2) — its own DiT: a single Qwen3-VL-4B encoder, Qwen-Image VAE.

Not a Flux derivative, despite the shared brand name with fluxkrea2. K2 has
blocks/txtfusion/tproj where Flux has double_blocks/single_blocks, and it
takes ONE text encoder instead of a t5xxl + clip_l pair. ComfyUI identifies
it by the key ``txtfusion.projector.weight``.

Recipe taken from the reference workflow embedded in the Chimera Center Kroma
checkpoint metadata, and confirmed by a real render on this box.

Memory: a 12.5GB fp8 checkpoint plus the 5GB encoder is 17.5GB of weights, so
this profile runs the engine in "streaming" mode (--lowvram, mmap on). See
prompt_factory/vram/engine_mode.py — switching happens automatically.
"""

PROFILE = {
    "id": "krea2",
    "label": "Krea 2 (K2 DiT)",
    "family": "krea2",
    "architecture": "krea2_dit",
    "compatible_lora_families": ["krea2"],
    "incompatible_lora_families": [
        "illustrious", "sdxl", "pony", "anima", "flux", "fluxkrea2",
    ],
    "text_encoders": ["qwen3vl_4b"],
    "vae_channels": 16,
    "prediction": "guidance_distilled",
    # The weights alone are ~17.5GB. It runs on this 31.6GB shared-memory box
    # only by streaming from disk, and the first render costs ~6 minutes of
    # load for ~71s of sampling. Below 24GB it works but it is not pleasant.
    "min_vram_gb": 16,
    "recommended_vram_gb": 32,
    "default_size": [1024, 1024],
    "checkpoint_subdir": "diffusion_models",
    "lora_subdir": "loras/krea2",
    "required_files": {
        # UNETLoader only lists diffusion_models — a K2 file left in
        # checkpoints/ never appears in the dropdown at all.
        "unet_examples": [
            "chimeraCenterKroma_v10Fp8.safetensors",
            "krea2_turbo_fp8_scaled.safetensors",
        ],
        "clip": "qwen3vl_4b_fp8_scaled.safetensors",
        "vae": "qwen_image_vae.safetensors",
    },
    "required_nodes": [],  # core ComfyUI >= 0.26.0 only
    "key_node_types": [
        "UNETLoader",
        "UnetLoaderGGUF",
        "CLIPLoader",
        "VAELoader",
        "ConditioningZeroOut",
    ],
    "graph_module": "prompt_factory.comfy.graphs.krea2",
    "status": "production",
    "defaults": {
        "width": 1024,
        "height": 1024,
        # The reference workflow's own numbers. K2 Turbo is distilled, so cfg
        # stays at 1.0 and the negative branch is never evaluated.
        "steps": 12,
        "cfg": 1.0,
        "sampler_name": "euler",
        "scheduler": "simple",
        "checkpoint": "chimeraCenterKroma_v10Fp8.safetensors",
        "clip_name": "qwen3vl_4b_fp8_scaled.safetensors",
        "vae_name": "qwen_image_vae.safetensors",
        "use_gguf": False,
    },
}
