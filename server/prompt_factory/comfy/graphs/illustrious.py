"""Illustrious / SDXL graph — CheckpointLoaderSimple + dual CLIP from ckpt + 4ch VAE."""
from __future__ import annotations

from typing import Any

from prompt_factory.comfy.workflow import build_txt2img_workflow
from prompt_factory.comfy.prompt_parse import ParsedLora


def build_illustrious_txt2img(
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
    batch_size: int = 1,
) -> dict[str, Any]:
    return build_txt2img_workflow(
        checkpoint=checkpoint,
        positive=positive,
        negative=negative,
        seed=seed,
        width=width,
        height=height,
        steps=steps,
        cfg=cfg,
        sampler_name=sampler_name,
        scheduler=scheduler,
        loras=loras,
        filename_prefix=filename_prefix,
        tiled_vae=tiled_vae,
        batch_size=batch_size,
    )
