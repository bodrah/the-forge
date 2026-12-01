"""LTX 2.3 I2V animation backend (production path in PF)."""

BACKEND = {
    "id": "ltx",
    "label": "LTX 2.3 I2V",
    "status": "production",
    "min_vram_gb": 8,
    "recommended_vram_gb": 12,
    "modes": ["i2v"],
    "video_vae_only": True,
    "audio": False,
    "output": "animated_webp",
    # Labels only — live pick is prompt_factory.ltx.hardware (disk scan + VRAM)
    "quants": {
        "8": "Q3_K_M/Q4 distilled · max_long 768 · len 97",
        "12": "Q4_K_M · max_long 1024 · len 121",
        "16": "Q4_K_M · max_long 1280 · len 193",
        "24": "Q4_K_M+ · max_long 1344 · len 193",
    },
    "auto_hw": True,
    "workflow_bundle": [
        "workflows/ltx/LTX-23_9in1.json",
        "workflows/ltx/LTX23_I2V_Master_UI.json",
    ],
    "required_nodes": [
        "ComfyUI-GGUF",
        "ComfyUI-LTXVideo",
        "ComfyUI-VideoHelperSuite",
    ],
    "pipeline_module": "prompt_factory.ltx.pipeline",
}
