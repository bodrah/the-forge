"""Profile-specific Comfy API graphs (outline §1)."""
from __future__ import annotations

from typing import Any

from prompt_factory.comfy.graphs.illustrious import build_illustrious_txt2img
from prompt_factory.comfy.graphs.anima import build_anima_txt2img
from prompt_factory.comfy.graphs.fluxkrea2 import build_fluxkrea2_txt2img
from prompt_factory.comfy.graphs.krea2 import build_krea2_txt2img
from prompt_factory.comfy.prompt_parse import ParsedLora


def build_profile_workflow(
    profile_id: str,
    *,
    model: str,
    positive: str,
    negative: str,
    seed: int,
    width: int,
    height: int,
    steps: int,
    cfg: float,
    sampler_name: str,
    scheduler: str,
    loras: list[ParsedLora] | None = None,
    filename_prefix: str = "pf",
    tiled_vae: bool = False,
    profile_opts: dict[str, Any] | None = None,
    batch_size: int = 1,
) -> dict[str, Any]:
    """Dispatch to the correct independent graph (no sharing across architectures)."""
    pid = (profile_id or "illustrious").lower().strip()
    opts = profile_opts or {}
    bsz = max(1, min(int(batch_size or opts.get("batch_size") or 1), 10))
    if pid == "anima":
        return build_anima_txt2img(
            checkpoint=model,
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
            clip_name=opts.get("clip_name"),
            vae_name=opts.get("vae_name"),
            unet_name=opts.get("unet_name"),
            weight_dtype=opts.get("weight_dtype") or "default",
            batch_size=bsz,
        )
    # Krea 2 (K2) — its own architecture. Keep these ids away from the
    # fluxkrea2 set below: that one is FLUX.1 Krea dev, a different model.
    if pid in ("krea2", "k2", "kroma", "chimera"):
        return build_krea2_txt2img(
            unet_name=model,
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
            clip_name=opts.get("clip_name"),
            vae_name=opts.get("vae_name"),
            clip_device=opts.get("clip_device") or "default",
            use_gguf=bool(opts.get("use_gguf", str(model).lower().endswith(".gguf"))),
            weight_dtype=opts.get("weight_dtype") or "default",
            batch_size=bsz,
        )
    if pid in ("fluxkrea2", "flux", "krea", "flux_krea"):
        return build_fluxkrea2_txt2img(
            unet_name=model,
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
            clip_l=opts.get("clip_l"),
            t5xxl=opts.get("t5xxl"),
            vae_name=opts.get("vae_name"),
            guidance=float(opts.get("guidance") or 3.5),
            use_gguf=bool(opts.get("use_gguf", str(model).lower().endswith(".gguf"))),
            weight_dtype=opts.get("weight_dtype") or "default",
            batch_size=bsz,
        )
    # default Illustrious / SDXL
    return build_illustrious_txt2img(
        checkpoint=model,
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
        batch_size=bsz,
    )


__all__ = [
    "build_profile_workflow",
    "build_illustrious_txt2img",
    "build_anima_txt2img",
    "build_fluxkrea2_txt2img",
    "build_krea2_txt2img",
]
