"""Build ComfyUI API-format LTX 2.3 I2V graphs.

Default pipeline mirrors the **image→video** branch of
`LTX-23 9in1.json` (video latent only — no LTX audio VAE / AV concat):

  LoadImage → preprocess → EmptyLTXVLatent + ImgToVideoConditionOnly
  → DualCLIP encode → LTXVConditioning
  → UnetGGUF + distilled LoRA (+ optional enhancers)
  → CFGGuider + ManualSigmas + SamplerCustomAdvanced
  → VAEDecodeTiled → optional ImageScaleBy
  → VHS_VideoCombine (HEVC / video/h265-mp4)

Dual delivery (pipeline + post):
  1) Keep H.265 MP4; mux silent AAC if video-only (ensure_audio_track)
  2) anyVid2Awebp / anyvif2webp → animated WebP for gallery

Legacy Master-UI path (KSampler → SaveAnimatedWEBP) remains as
`pipeline: master` for fallback.
"""
from __future__ import annotations

import json
from typing import Any, Sequence

from prompt_factory.comfy.paths import comfy_model_path
from prompt_factory.ltx.loras import LtxLoraSlot, to_dasiwa_loader_json

DEFAULT_NEGATIVE = (
    "blurry, soft focus, out of focus, depth of field blur, motion blur, "
    "gaussian blur, low quality, morphing, distorted face, identity change, "
    "extra limbs, watermark, text, logo, jitter, oversaturated, "
    "mushy details, plastic skin"
)

# Official LTX distilled few-step sigma ladder (from 9in1 ManualSigmas)
DEFAULT_DISTILLED_SIGMAS = (
    "1.0, 0.99375, 0.9875, 0.98125, 0.975, 0.909375, 0.725, 0.421875, 0.0"
)


def _apply_lora_stack(
    g: dict[str, Any],
    *,
    model_ref: list[Any],
    clip_ref: list[Any],
    slots: list[LtxLoraSlot],
    use_dasiwa_loader: bool,
) -> tuple[list[Any], list[Any]]:
    """Wire LoRAs onto model (and clip if DaSiWa). Returns (model_ref, clip_ref)."""
    if not slots:
        return model_ref, clip_ref

    if use_dasiwa_loader:
        fixed = []
        for s in slots:
            d = s.to_dasiwa_slot()
            d["lora"] = comfy_model_path(d.get("lora") or "None")
            fixed.append(d)
        while len(fixed) < 10:
            fixed.append({"on": False, "lora": "None", "str": 1, "vs": 1, "as": 1})
        g["30"] = {
            "class_type": "DaSiWa_LTX2LoraLoader",
            "inputs": {
                "model": model_ref,
                "clip": clip_ref,
                "stack_data": json.dumps(fixed[:10]),
            },
        }
        return ["30", 0], ["30", 1]

    # LoraLoaderModelOnly chain (9in1 style)
    nid = 30
    for slot in slots:
        sid = str(nid)
        g[sid] = {
            "class_type": "LoraLoaderModelOnly",
            "inputs": {
                "model": model_ref,
                "lora_name": comfy_model_path(slot.comfy_ref),
                "strength_model": float(slot.strength) * float(slot.vs or 1.0),
            },
        }
        model_ref = [sid, 0]
        nid += 1
    return model_ref, clip_ref


def build_ltx_i2v_ninein1_workflow(
    *,
    image_name: str,
    positive: str,
    negative: str | None = None,
    unet_name: str,
    clip_name1: str,
    clip_name2: str,
    clip_type: str = "ltxv",
    vae_name: str,
    loras: Sequence[LtxLoraSlot] | None = None,
    width: int = 832,
    height: int = 1216,
    length: int = 193,
    batch_size: int = 1,
    strength: float = 0.7,
    frame_rate: float = 24.0,
    cfg: float = 1.0,
    sampler_name: str = "euler",
    seed: int = 0,
    img_compression: int = 18,
    distilled_sigmas: str = DEFAULT_DISTILLED_SIGMAS,
    post_scale: float = 1.5,
    vae_tile_size: int = 4096,
    vae_overlap: int = 64,
    vae_temporal_size: int = 512,
    vae_temporal_overlap: int = 64,
    filename_prefix: str = "VIDEO/LTX/img2vid",
    fps: float = 24.0,
    video_format: str = "video/h265-mp4",
    pix_fmt: str = "yuv420p10le",
    crf: int = 18,
    use_dasiwa_loader: bool = False,
    img_to_video_class: str | None = None,
) -> dict[str, Any]:
    """
    9in1-style video-only I2V → VHS HEVC MP4.

    Skips audio VAE / ConcatAV / SeparateAV — pure image-to-video.
    img_to_video_class: override condition node (default LTXVImgToVideoConditionOnly;
    use LTXVImgToVideoInplace when Lightricks pack is offline).
    """
    neg = (negative if negative is not None else DEFAULT_NEGATIVE) or ""
    slots = list(loras or [])
    g: dict[str, Any] = {}

    # --- loaders ---
    g["1"] = {
        "class_type": "LoadImage",
        "inputs": {"image": image_name},
    }
    g["3"] = {
        "class_type": "UnetLoaderGGUF",
        "inputs": {"unet_name": comfy_model_path(unet_name)},
    }
    g["4"] = {
        "class_type": "DualCLIPLoader",
        "inputs": {
            "clip_name1": comfy_model_path(clip_name1),
            "clip_name2": comfy_model_path(clip_name2),
            "type": clip_type or "ltxv",
            "device": "default",
        },
    }
    g["5"] = {
        "class_type": "VAELoader",
        "inputs": {"vae_name": comfy_model_path(vae_name)},
    }

    model_ref: list[Any] = ["3", 0]
    clip_ref: list[Any] = ["4", 0]
    model_ref, clip_ref = _apply_lora_stack(
        g,
        model_ref=model_ref,
        clip_ref=clip_ref,
        slots=slots,
        use_dasiwa_loader=use_dasiwa_loader,
    )

    # --- text ---
    g["6"] = {
        "class_type": "CLIPTextEncode",
        "inputs": {"text": positive, "clip": clip_ref},
    }
    g["7"] = {
        "class_type": "CLIPTextEncode",
        "inputs": {"text": neg, "clip": clip_ref},
    }
    g["8"] = {
        "class_type": "LTXVConditioning",
        "inputs": {
            "positive": ["6", 0],
            "negative": ["7", 0],
            "frame_rate": float(frame_rate),
        },
    }

    # --- image condition latent (video only) ---
    g["9"] = {
        "class_type": "LTXVPreprocess",
        "inputs": {
            "image": ["1", 0],
            "img_compression": int(img_compression),
        },
    }
    g["10"] = {
        "class_type": "EmptyLTXVLatentVideo",
        "inputs": {
            "width": int(width),
            "height": int(height),
            "length": int(length),
            "batch_size": int(batch_size),
        },
    }
    # Prefer Lightricks ConditionOnly; fall back to core LTXVImgToVideoInplace
    # (same ports: vae, image, latent, strength, bypass) when custom pack fails.
    g["11"] = {
        "class_type": img_to_video_class or "LTXVImgToVideoConditionOnly",
        "inputs": {
            "vae": ["5", 0],
            "image": ["9", 0],
            "latent": ["10", 0],
            "strength": float(strength),
            "bypass": False,
        },
    }

    # --- distilled custom sampler ---
    g["12"] = {
        "class_type": "CFGGuider",
        "inputs": {
            "model": model_ref,
            "positive": ["8", 0],
            "negative": ["8", 1],
            "cfg": float(cfg),
        },
    }
    g["13"] = {
        "class_type": "KSamplerSelect",
        "inputs": {"sampler_name": sampler_name or "euler"},
    }
    g["14"] = {
        "class_type": "ManualSigmas",
        "inputs": {"sigmas": distilled_sigmas or DEFAULT_DISTILLED_SIGMAS},
    }
    g["15"] = {
        "class_type": "RandomNoise",
        "inputs": {"noise_seed": int(seed)},
    }
    g["16"] = {
        "class_type": "SamplerCustomAdvanced",
        "inputs": {
            "noise": ["15", 0],
            "guider": ["12", 0],
            "sampler": ["13", 0],
            "sigmas": ["14", 0],
            "latent_image": ["11", 0],
        },
    }

    # --- decode + optional upscale ---
    # LTX-specific spatiotemporal tiled decode. The generic VAEDecodeTiled
    # mishandles LTX 2.3's 3D (temporal) video latent → rainbow/psychedelic
    # garbage with tile seams. This is the decode DaSiWa's working workflow uses.
    g["17"] = {
        "class_type": "LTXVSpatioTemporalTiledVAEDecode",
        "inputs": {
            "vae": ["5", 0],
            "latents": ["16", 0],
            "spatial_tiles": 4,
            "spatial_overlap": 1,
            "temporal_tile_length": 16,
            "temporal_overlap": 1,
            "last_frame_fix": False,
            "working_device": "auto",
            # Force fp32 decode: LTX bf16/fp16 VAE decode overflows on ROCm and
            # produces the rainbow/checkerboard blowout. fp32 is the safe path.
            "working_dtype": "float32",
        },
    }

    image_ref: list[Any] = ["17", 0]
    if post_scale and float(post_scale) > 1.001:
        g["18"] = {
            "class_type": "ImageScaleBy",
            "inputs": {
                "image": ["17", 0],
                "upscale_method": "lanczos",
                "scale_by": float(post_scale),
            },
        }
        image_ref = ["18", 0]

    # --- VHS HEVC MP4 (primary dual-delivery artifact; WebP via anyVid2Awebp post) ---
    # Format-specific widgets (pix_fmt, crf) are passed as extra inputs for VHS.
    # Audio: I2V graph does not emit speech; PF post may mux silent AAC for A/V MP4.
    g["19"] = {
        "class_type": "VHS_VideoCombine",
        "inputs": {
            "images": image_ref,
            "frame_rate": float(fps if fps else frame_rate),
            "loop_count": 0,
            "filename_prefix": filename_prefix,
            "format": video_format or "video/h265-mp4",
            "pingpong": False,
            "save_output": True,
            "pix_fmt": pix_fmt or "yuv420p10le",
            "crf": int(crf),
            "save_metadata": True,
        },
    }

    return g


def build_ltx_i2v_workflow(
    *,
    image_name: str,
    positive: str,
    negative: str | None = None,
    unet_name: str,
    clip_name1: str,
    clip_name2: str,
    clip_type: str = "ltxv",
    vae_name: str,
    loras: Sequence[LtxLoraSlot] | None = None,
    width: int = 832,
    height: int = 480,
    length: int = 97,
    batch_size: int = 1,
    strength: float = 0.78,
    frame_rate: float = 12.0,
    steps: int = 20,
    cfg: float = 1.0,
    sampler_name: str = "euler",
    scheduler: str = "simple",
    denoise: float = 1.0,
    seed: int = 0,
    model_sampling: Sequence[float] | None = None,
    img_compression: int = 0,
    filename_prefix: str = "ltx_i2v/anim",
    fps: float = 12.0,
    lossless: bool = False,
    quality: int = 95,
    method: str = "default",
    use_dasiwa_loader: bool = True,
) -> dict[str, Any]:
    """Legacy Master-UI path: KSampler → SaveAnimatedWEBP."""
    max_shift, base_shift = 2.05, 0.95
    if model_sampling and len(model_sampling) >= 2:
        max_shift, base_shift = float(model_sampling[0]), float(model_sampling[1])

    neg = (negative if negative is not None else DEFAULT_NEGATIVE) or ""
    slots = list(loras or [])
    g: dict[str, Any] = {}

    g["1"] = {"class_type": "LoadImage", "inputs": {"image": image_name}}
    g["3"] = {
        "class_type": "UnetLoaderGGUF",
        "inputs": {"unet_name": comfy_model_path(unet_name)},
    }
    g["4"] = {
        "class_type": "DualCLIPLoader",
        "inputs": {
            "clip_name1": comfy_model_path(clip_name1),
            "clip_name2": comfy_model_path(clip_name2),
            "type": clip_type or "ltxv",
            "device": "default",
        },
    }
    g["5"] = {
        "class_type": "VAELoader",
        "inputs": {"vae_name": comfy_model_path(vae_name)},
    }

    model_ref: list[Any] = ["3", 0]
    clip_ref: list[Any] = ["4", 0]
    model_ref, clip_ref = _apply_lora_stack(
        g,
        model_ref=model_ref,
        clip_ref=clip_ref,
        slots=slots,
        use_dasiwa_loader=use_dasiwa_loader,
    )

    g["6"] = {
        "class_type": "CLIPTextEncode",
        "inputs": {"text": positive, "clip": clip_ref},
    }
    g["7"] = {
        "class_type": "CLIPTextEncode",
        "inputs": {"text": neg, "clip": clip_ref},
    }
    g["8"] = {
        "class_type": "LTXVConditioning",
        "inputs": {
            "positive": ["6", 0],
            "negative": ["7", 0],
            "frame_rate": float(frame_rate),
        },
    }
    g["9"] = {
        "class_type": "LTXVPreprocess",
        "inputs": {"image": ["1", 0], "img_compression": int(img_compression)},
    }
    g["10"] = {
        "class_type": "LTXVImgToVideo",
        "inputs": {
            "positive": ["8", 0],
            "negative": ["8", 1],
            "vae": ["5", 0],
            "image": ["9", 0],
            "width": int(width),
            "height": int(height),
            "length": int(length),
            "batch_size": int(batch_size),
            "strength": float(strength),
        },
    }
    g["11"] = {
        "class_type": "ModelSamplingLTXV",
        "inputs": {
            "model": model_ref,
            "max_shift": float(max_shift),
            "base_shift": float(base_shift),
            "latent": ["10", 2],
        },
    }
    g["12"] = {
        "class_type": "KSampler",
        "inputs": {
            "seed": int(seed),
            "steps": int(steps),
            "cfg": float(cfg),
            "sampler_name": sampler_name,
            "scheduler": scheduler,
            "denoise": float(denoise),
            "model": ["11", 0],
            "positive": ["10", 0],
            "negative": ["10", 1],
            "latent_image": ["10", 2],
        },
    }
    g["13"] = {
        "class_type": "VAEDecode",
        "inputs": {"samples": ["12", 0], "vae": ["5", 0]},
    }
    g["14"] = {
        "class_type": "SaveAnimatedWEBP",
        "inputs": {
            "images": ["13", 0],
            "filename_prefix": filename_prefix,
            "fps": float(fps),
            "lossless": bool(lossless),
            "quality": int(quality),
            "method": method if method in ("default", "fastest", "slowest") else "default",
        },
    }
    return g


def _align_length(length: int) -> int:
    """LTX temporal: length = 8k+1 (e.g. 97, 121, 193)."""
    length = max(9, int(length))
    return ((length - 1) // 8) * 8 + 1


def workflow_from_cfg(
    cfg: dict,
    *,
    image_name: str,
    positive: str,
    negative: str | None = None,
    loras: Sequence[LtxLoraSlot] | None = None,
    seed: int = 0,
    filename_prefix: str | None = None,
    use_dasiwa_loader: bool = True,
    width: int | None = None,
    height: int | None = None,
    img_to_video_class: str | None = None,
) -> dict[str, Any]:
    """Build graph from config.yaml ltx section."""
    ltx = cfg.get("ltx") or {}
    model = ltx.get("model") or {}
    clip = ltx.get("dual_clip") or {}
    vae = ltx.get("vae") or {}
    i2v = ltx.get("i2v") or {}
    out = ltx.get("output") or {}
    sampling = i2v.get("model_sampling") or [2.05, 0.95]
    pipeline = str(i2v.get("pipeline") or out.get("pipeline") or "ninein1").lower()

    w = int(width if width is not None else i2v.get("width", 832))
    h = int(height if height is not None else i2v.get("height", 1216))
    neg = negative if negative is not None else (ltx.get("negative") or DEFAULT_NEGATIVE)

    common = dict(
        image_name=image_name,
        positive=positive,
        negative=neg,
        unet_name=str(model.get("comfy_name") or model.get("name") or ""),
        clip_name1=str(clip.get("clip_name1") or ""),
        clip_name2=str(clip.get("clip_name2") or ""),
        clip_type=str(clip.get("type") or "ltxv"),
        vae_name=str(vae.get("name") or ""),
        loras=loras,
        width=w,
        height=h,
        seed=int(seed),
    )

    if pipeline in ("ninein1", "9in1", "distilled", "hevc", "mp4"):
        # length from explicit length, or duration_sec * frame_rate
        fr = float(i2v.get("frame_rate", 24.0))
        if i2v.get("length") is not None:
            length = _align_length(int(i2v.get("length")))
        else:
            dur = float(i2v.get("duration_sec", 8.0))
            length = _align_length(int(round(dur * fr)) + 1)
        # 9in1 uses LoraLoaderModelOnly chain by default (matches UI)
        dasiwa = bool(i2v.get("use_dasiwa_loader", use_dasiwa_loader))
        if i2v.get("prefer_model_only_loras", True):
            dasiwa = False
        return build_ltx_i2v_ninein1_workflow(
            **common,
            length=length,
            strength=float(i2v.get("strength", 0.7)),
            frame_rate=fr,
            cfg=float(i2v.get("cfg", 1.0)),
            sampler_name=str(i2v.get("sampler_name", "euler")),
            img_compression=int(i2v.get("img_compression", 18)),
            distilled_sigmas=str(
                i2v.get("distilled_sigmas") or DEFAULT_DISTILLED_SIGMAS
            ),
            post_scale=float(i2v.get("post_scale", 1.5)),
            vae_tile_size=int(i2v.get("vae_tile_size", 4096)),
            vae_overlap=int(i2v.get("vae_overlap", 64)),
            vae_temporal_size=int(i2v.get("vae_temporal_size", 512)),
            vae_temporal_overlap=int(i2v.get("vae_temporal_overlap", 64)),
            filename_prefix=filename_prefix
            or str(out.get("filename_prefix", "VIDEO/LTX/img2vid")),
            fps=float(out.get("fps", fr)),
            video_format=str(out.get("format") or out.get("video_format") or "video/h265-mp4"),
            pix_fmt=str(out.get("pix_fmt", "yuv420p10le")),
            crf=int(out.get("crf", 18)),
            use_dasiwa_loader=dasiwa,
            img_to_video_class=img_to_video_class,
        )

    # master / legacy webp path
    return build_ltx_i2v_workflow(
        **common,
        length=int(i2v.get("length", 97)),
        strength=float(i2v.get("strength", 0.78)),
        frame_rate=float(i2v.get("frame_rate", 12.0)),
        steps=int(i2v.get("steps", 20)),
        cfg=float(i2v.get("cfg", 1.0)),
        sampler_name=str(i2v.get("sampler_name", "euler")),
        scheduler=str(i2v.get("scheduler", "simple")),
        denoise=float(i2v.get("denoise", 1.0)),
        model_sampling=sampling,
        img_compression=int(i2v.get("img_compression", 0)),
        filename_prefix=filename_prefix or str(out.get("filename_prefix", "ltx_i2v/anim")),
        fps=float(out.get("fps", 12.0)),
        lossless=bool(out.get("lossless", False)),
        quality=int(out.get("quality", 95)),
        method=str(out.get("method", "default")),
        use_dasiwa_loader=use_dasiwa_loader,
    )


# ---------------------------------------------------------------------------
# Validated recipe (2026-08-12): template-based build. See Documents/ltx-work.
# Runs ONLY on the standalone ComfyUI (:7999, torch/ROCm 7.10). LoRAs baked
# always-on (DaSiWa bodyphysics 0.8 + multi-step reasoning 0.6). No distilled
# LoRA (model is already distilled). fp32 spatiotemporal tiled decode.
# ---------------------------------------------------------------------------
_VALIDATED_TEMPLATE = None


def ltx_variant_overrides(ltx_cfg: dict) -> tuple[str | None, float | None]:
    """(model_name, cfg) for the SFW/NSFW toggle.

    variant "nsfw" (default) → (None, None): the template's baked dragonleap
    stack stays untouched. variant "sfw" → the distilled base GGUF at its
    native cfg 1.0 (no NSFW training, no surprise anatomy)."""
    if str(ltx_cfg.get("variant") or "nsfw").lower() != "sfw":
        return None, None
    sfw = ltx_cfg.get("model_sfw") or {}
    name = str(
        sfw.get("comfy_name") or sfw.get("name") or "ltx-2.3-22b-distilled-1.1-Q5_K_M.gguf"
    )
    return name, float(sfw.get("cfg") or 1.0)


def build_ltx_validated_workflow(
    *,
    image_name: str,
    positive: str,
    negative: str | None = None,
    width: int = 512,
    height: int = 320,
    seconds: int = 5,
    seed: int = 0,
    filename_prefix: str = "VIDEO/LTX/img2vid",
    temporal_x2: bool = False,
    text_to_video: bool = False,
    model_name: str | None = None,
    cfg: float | None = None,
) -> dict[str, Any]:
    """Load the validated LTX template and inject per-run parameters.

    seconds: 1-10; fps auto-scales to keep frames <= 121 (model ceiling ~126).
    width/height: multiples of 64. Validated: 512x320, 384x576, 576x384.

    text_to_video=True flips the template's built-in image-conditioning bypass
    (node 320:302) so the clip is generated from TEXT ONLY — no input still.
    Everything else (model, LoRAs, fp32 decode, RIFE, save) is identical to i2v.
    """
    global _VALIDATED_TEMPLATE
    if _VALIDATED_TEMPLATE is None:
        from pathlib import Path
        tpl = Path(__file__).parent / "templates" / "ltx_i2v_validated.json"
        _VALIDATED_TEMPLATE = json.loads(tpl.read_text(encoding="utf-8"))
    wf = json.loads(json.dumps(_VALIDATED_TEMPLATE))  # deep copy

    seconds = max(1, min(10, int(seconds)))
    # Native 30fps validated up to 10s/301 frames (2026-08-12). The old
    # "126-frame ceiling" was a contaminated-server artifact — see hard rule:
    # always RESTART the ComfyUI server after any gray/garbage output.
    fps = 30
    # T2V: flip the image-conditioning bypass (drives both ImgToVideoInplace
    # passes). The still is still loaded but ignored, so keep a valid name.
    if text_to_video:
        if "320:302" in wf:
            wf["320:302"]["inputs"]["value"] = True
    # SFW/NSFW checkpoint switch: swap the GGUF + its matching CFG
    # (dragonleap wants cfg 3, the distilled base wants cfg 1).
    if model_name:
        wf["500"]["inputs"]["unet_name"] = model_name
    if cfg is not None:
        for n in ("320:282", "320:314"):
            if n in wf and "cfg" in (wf[n].get("inputs") or {}):
                wf[n]["inputs"]["cfg"] = float(cfg)
    wf["269"]["inputs"]["image"] = image_name
    wf["320:319"]["inputs"]["value"] = positive
    wf["320:313"]["inputs"]["text"] = negative or DEFAULT_NEGATIVE
    wf["320:312"]["inputs"]["value"] = int(width)
    wf["320:299"]["inputs"]["value"] = int(height)
    wf["320:301"]["inputs"]["value"] = seconds
    wf["320:300"]["inputs"]["value"] = fps
    wf["320:276"]["inputs"]["noise_seed"] = int(seed)
    wf["320:277"]["inputs"]["noise_seed"] = int(seed) + 1
    wf["75"]["inputs"]["filename_prefix"] = filename_prefix

    # fp32 decode wedges ROCm when a spatial tile exceeds ~41k pixels
    # (proven: 512x320 @ 2x2). Scale tile count with output area.
    import math
    area = int(width) * int(height)
    tiles = max(2, min(8, math.ceil(math.sqrt(area / 41000))))
    wf["320:315"]["inputs"]["spatial_tiles"] = tiles

    # ...and scale the TEMPORAL window too. Spatial tiling adapted with size
    # but temporal_tile_length stayed pinned at 16, so the decode still held
    # 16 full-resolution frames in fp32 at once. At 832x1216 that is ~6x the
    # memory of the 512x320 the 16 was tuned for, and it OOM'd on the third
    # decode tile after the sampler had already finished — 22 minutes wasted.
    # Keep 16 at the proven size, shrink it as the frames get bigger.
    PROVEN_AREA = 512 * 320
    temporal = max(4, min(16, int(round(16 * PROVEN_AREA / max(1, area)))))
    wf["320:315"]["inputs"]["temporal_tile_length"] = temporal

    if temporal_x2:
        # 2x fps via RIFE pixel-space interpolation AFTER decode. (The LTX
        # latent temporal upscaler produced blurry in-betweens: interpolated
        # latents can't be refined — a 2x-frames sampler pass exceeds the
        # model's sequence ceiling and gray-collapses. RIFE stays sharp.)
        wf["700"] = {
            "class_type": "FrameInterpolationModelLoader",
            "inputs": {"model_name": "rife_v4.26.safetensors"},
            "_meta": {"title": "RIFE v4.26"},
        }
        wf["701"] = {
            "class_type": "FrameInterpolate",
            "inputs": {
                "interp_model": ["700", 0],
                "images": wf["320:310"]["inputs"]["images"],
                "multiplier": 2,
            },
            "_meta": {"title": "RIFE 2x frames"},
        }
        wf["320:310"]["inputs"]["images"] = ["701", 0]
        wf["702"] = {
            "class_type": "ComfyMathExpression",
            "inputs": {"expression": "a*2", "values.a": ["320:298", 0]},
            "_meta": {"title": "fps x2 for playback"},
        }
        wf["320:310"]["inputs"]["fps"] = ["702", 0]
    return wf
