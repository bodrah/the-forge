"""Detail operation: temp lifecycle, accept/reject/rerun, Comfy refine."""
from __future__ import annotations

import json
import shutil
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from prompt_factory.comfy.client import ComfyClient, ComfyError
from prompt_factory.comfy.paths import comfy_model_path
from prompt_factory.comfy.prompt_parse import parse_loras
from prompt_factory.detail.detectors import (
    boxes_to_mask,
    detect_boxes,
    list_detectors,
    resolve_detailers,
)
from prompt_factory.export.webp import webp_from_cfg
from prompt_factory.gallery.naming import build_gallery_stem, unique_name
from prompt_factory.character.pack import load_pack
from prompt_factory.stitch.stitcher import stitch_prompt, MutableFields


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _detail_cfg(cfg: dict) -> dict:
    return cfg.get("detail") or {}


def _run_dir(cfg: dict, run_id: str) -> Path:
    return Path(cfg["paths"]["outputs"]) / run_id


def _temp_dir(cfg: dict, run_id: str) -> Path:
    dcfg = _detail_cfg(cfg)
    if dcfg.get("use_system_temp"):
        import tempfile

        p = Path(tempfile.gettempdir()) / "prompt_factory" / run_id / "detailed_tmp"
    else:
        p = _run_dir(cfg, run_id) / dcfg.get("temp_dirname", "detailed_tmp")
    p.mkdir(parents=True, exist_ok=True)
    return p


def _detailed_dir(cfg: dict, run_id: str) -> Path:
    p = _run_dir(cfg, run_id) / _detail_cfg(cfg).get("detailed_dirname", "detailed")
    p.mkdir(parents=True, exist_ok=True)
    return p


def _pretty_stem(cfg: dict, source_path: Path, meta: dict | None = None) -> str:
    meta = meta or {}
    from prompt_factory.layout import sidecar_for

    _side = sidecar_for(source_path)
    if _side:
        try:
            meta = {**json.loads(_side.read_text(encoding="utf-8")), **meta}
        except Exception:
            pass
    pack = {}
    try:
        pack = load_pack(cfg["paths"]["character_file"])
    except Exception:
        pass
    g = (cfg.get("gallery") or {}).get("naming") or {}
    name = pack.get("display_name") or meta.get("character_name") or meta.get("display_name") or "Character"
    mut = meta.get("mutable") or {}
    setting = mut.get("setting") or meta.get("setting") or source_path.stem
    nsfw = mut.get("nsfw_level") or meta.get("category") or "sfw"
    return build_gallery_stem(
        character_name=str(name),
        nsfw_level=str(nsfw),
        setting=str(setting),
        style=g.get("style", "pascal"),
        max_segment_len=int(g.get("max_segment_len", 80)),
    )


def list_available_detectors(cfg: dict) -> dict[str, list[dict[str, str]]]:
    return list_detectors(cfg)


def detect_only(
    cfg: dict,
    *,
    image_path: str,
    detailers: list[dict[str, str]],
) -> dict[str, Any]:
    dcfg = _detail_cfg(cfg)
    resolved = resolve_detailers(cfg, detailers)
    boxes = detect_boxes(
        image_path,
        resolved,
        conf=float(dcfg.get("conf", 0.35)),
        iou=float(dcfg.get("iou", 0.45)),
        max_det=int(dcfg.get("max_detections_per_detailer", 8)),
    )
    return {"boxes": boxes, "detailers": resolved, "count": len(boxes)}


def _infer_detail_profile(cfg: dict, checkpoint: str) -> str:
    """Profile for the *redraw* model (not main gen).

    Face redraw handoff is pixels (WebP) → encode with redraw model's VAE.
    So Anima main + Illustrious face (or vice versa) is valid; VAE/CLIP must
    match the redraw checkpoint only.
    """
    gen = cfg.get("generation") or {}
    # Explicit override from face_redraw / detail settings
    forced = (
        (cfg.get("detail") or {}).get("redraw_profile")
        or gen.get("redraw_profile")
        or ""
    ).strip().lower()
    if forced in ("krea2", "k2", "kroma", "chimera"):
        return "krea2"
    if forced in ("anima", "illustrious", "fluxkrea2", "flux", "krea"):
        return "fluxkrea2" if forced in ("flux", "krea") else forced

    ck = (checkpoint or "").lower().replace("\\", "/")
    # Prefer checkpoint filename — allows different family than main gen
    if ck:
        if "anima" in ck and "illustrious" not in ck and "illust" not in ck:
            return "anima"
        # Krea 2 before Flux: K2 filenames contain "krea" too (the official
        # release is krea2_turbo_fp8), and sending a K2 checkpoint to the Flux
        # graph fails — it has no t5xxl/clip_l pair to load.
        if any(x in ck for x in ("krea2", "krea_2", "krea-2", "kroma", "chimera")):
            return "krea2"
        if any(x in ck for x in ("flux", "krea")):
            return "fluxkrea2"
        if any(
            x in ck
            for x in (
                "illustrious",
                "illust",
                "noobai",
                "pony",
                "sdxl",
                "juggernaut",
                "realvisxl",
                "wai",
            )
        ):
            return "illustrious"

    # Same model as gen (empty redraw ckpt) → use gen profile
    pid = (gen.get("image_profile") or "").strip().lower()
    if pid in ("krea2", "k2", "kroma", "chimera"):
        return "krea2"
    if pid in ("anima", "fluxkrea2", "flux", "krea", "flux_krea", "illustrious"):
        return (
            "anima"
            if pid == "anima"
            else (
                "fluxkrea2"
                if pid in ("fluxkrea2", "flux", "krea", "flux_krea")
                else "illustrious"
            )
        )
    # Last resort: gen checkpoint name
    gck = (gen.get("checkpoint") or "").lower().replace("\\", "/")
    if "anima" in gck and "illustrious" not in gck:
        return "anima"
    return "illustrious"


def _stack_for_profile(cfg: dict, profile_id: str) -> tuple[str | None, str | None, str | None, str | None]:
    """Return (clip_name, vae_name, sampler, scheduler) for the redraw profile only.

    Never pass Anima's Qwen VAE into an Illustrious graph (or the reverse).
    """
    gen = cfg.get("generation") or {}
    pid = (profile_id or "illustrious").lower()
    if pid == "krea2":
        from prompt_factory.comfy.graphs.krea2 import DEFAULT_CLIP, DEFAULT_VAE

        # K2 needs its own Qwen3-VL encoder. Anima's qwen_3_600m is also
        # "qwen"-shaped but is a different model entirely, so match on the
        # qwen3vl name specifically or fall back to the K2 default.
        clip = gen.get("clip_name")
        vae = gen.get("vae_name")
        if not clip or "qwen3vl" not in (clip or "").lower():
            clip = DEFAULT_CLIP
        if not vae or "qwen_image" not in (vae or "").lower().replace("-", "_"):
            vae = DEFAULT_VAE
        return (
            clip,
            vae,
            gen.get("sampler_name") or "euler",
            gen.get("scheduler") or "simple",
        )
    if pid == "anima":
        from prompt_factory.comfy.graphs.anima import DEFAULT_CLIP, DEFAULT_VAE

        # Only use gen clip/vae if they look Qwen-related; else Anima defaults
        clip = gen.get("clip_name")
        vae = gen.get("vae_name")
        cl = (clip or "").lower()
        vl = (vae or "").lower()
        if not clip or not any(x in cl for x in ("qwen", "600m", "06b", "0.6")):
            clip = DEFAULT_CLIP
        if not vae or not any(x in vl for x in ("qwen", "anima")):
            vae = DEFAULT_VAE
        return (
            clip,
            vae,
            gen.get("sampler_name") or "euler",
            gen.get("scheduler") or "simple",
        )
    # Illustrious / SDXL — do NOT use gen's Anima Qwen VAE
    clip = None
    vae = gen.get("vae_name") if pid != "anima" else None
    vl = (vae or "").lower()
    if vae and any(x in vl for x in ("qwen", "flux", "ae.s")):
        vae = None  # wrong family; use baked checkpoint VAE
    # Optional SDXL VAE from detail settings only
    dvae = (cfg.get("detail") or {}).get("vae_name")
    if dvae and not any(x in str(dvae).lower() for x in ("qwen", "flux")):
        vae = dvae
    return (
        clip,
        vae,
        gen.get("sampler_name") if (gen.get("image_profile") or "").lower()
        in ("illustrious", "", "sdxl")
        else "euler_ancestral",
        gen.get("scheduler") if (gen.get("image_profile") or "").lower()
        in ("illustrious", "", "sdxl")
        else "normal",
    )


def _build_img2img_workflow(
    *,
    checkpoint: str,
    positive: str,
    negative: str,
    seed: int,
    denoise: float,
    steps: int,
    cfg: float,
    image_name: str,
    mask_name: str | None,
    loras: list,
    filename_prefix: str,
    profile_id: str = "illustrious",
    clip_name: str | None = None,
    vae_name: str | None = None,
    sampler_name: str | None = None,
    scheduler: str | None = None,
) -> dict[str, Any]:
    """Img2img (+ optional mask). Anima uses dedicated Qwen CLIP + VAE (ckpt VAE is None)."""
    from prompt_factory.comfy.prompt_parse import strip_lora_tags

    pid = (profile_id or "illustrious").lower().strip()
    g: dict[str, Any] = {}

    if pid == "anima":
        from prompt_factory.comfy.graphs.anima import (
            DEFAULT_CLIP,
            DEFAULT_VAE,
            _sanitize_anima_prompt,
        )

        pos = _sanitize_anima_prompt(strip_lora_tags(positive))
        neg = _sanitize_anima_prompt(strip_lora_tags(negative))
        model_file = comfy_model_path(checkpoint)
        clip = comfy_model_path(clip_name or DEFAULT_CLIP)
        vae = comfy_model_path(vae_name or DEFAULT_VAE)
        # Always load dedicated CLIP/VAE — Anima checkpoints ship without usable VAE
        g["1"] = {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": model_file},
        }
        g["2"] = {
            "class_type": "CLIPLoader",
            "inputs": {
                "clip_name": clip,
                "type": "qwen_image",
                "device": "default",
            },
        }
        g["3"] = {
            "class_type": "VAELoader",
            "inputs": {"vae_name": vae},
        }
        model_ref: list[Any] = ["1", 0]
        clip_ref: list[Any] = ["2", 0]
        vae_ref: list[Any] = ["3", 0]
        samp_name = sampler_name or "euler"
        sched_name = scheduler or "simple"
        nid = 10
    else:
        # Illustrious / SDXL-style: VAE usually baked into checkpoint
        pos = strip_lora_tags(positive)
        neg = strip_lora_tags(negative)
        g["1"] = {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": comfy_model_path(checkpoint)},
        }
        model_ref = ["1", 0]
        clip_ref = ["1", 1]
        vae_ref = ["1", 2]
        # Optional override VAE if config provides one (broken ckpts)
        if vae_name:
            g["99"] = {
                "class_type": "VAELoader",
                "inputs": {"vae_name": comfy_model_path(vae_name)},
            }
            vae_ref = ["99", 0]
        samp_name = sampler_name or "euler_ancestral"
        sched_name = scheduler or "normal"
        nid = 2

    # TURBO for ANIMA is ALWAYS in the stack — same hard-bake as the txt2img
    # graph: invisible, cannot be disabled, deduped against incoming loras.
    if pid == "anima":
        _TURBO = "TURBO_for_ANIMA_-less_steps-_-_v2-9.safetensors"
        _have = [
            (lr.name if hasattr(lr, "name") else str(lr.get("name", ""))).lower()
            for lr in (loras or [])
        ]
        if not any("turbo_for_anima" in n for n in _have):
            loras = [{"name": _TURBO, "weight": 1.0}, *list(loras or [])]

    for lr in loras or []:
        raw = lr.name if hasattr(lr, "name") else str(lr.get("name", ""))
        if not raw:
            continue
        name = comfy_model_path(raw)
        w = lr.weight if hasattr(lr, "weight") else float(lr.get("weight", 0.7))
        # Anima: skip LoRAs that look SDXL-only (optional safety)
        if pid == "anima" and any(
            x in name.lower() for x in ("illustrious", "illust", "sdxl", "pony")
        ):
            continue
        sid = str(nid)
        g[sid] = {
            "class_type": "LoraLoader",
            "inputs": {
                "lora_name": name,
                "strength_model": w,
                "strength_clip": w,
                "model": model_ref,
                "clip": clip_ref,
            },
        }
        model_ref = [sid, 0]
        clip_ref = [sid, 1]
        nid += 1

    img_id = str(nid)
    g[img_id] = {
        "class_type": "LoadImage",
        "inputs": {"image": image_name},
    }
    nid += 1

    enc_id = str(nid)
    g[enc_id] = {
        "class_type": "VAEEncode",
        "inputs": {"pixels": [img_id, 0], "vae": vae_ref},
    }
    latent_ref: list[Any] = [enc_id, 0]
    nid += 1

    if mask_name:
        mask_load = str(nid)
        g[mask_load] = {
            "class_type": "LoadImage",
            "inputs": {"image": mask_name},
        }
        nid += 1
        # ImageToMask — uses red channel of loaded image if RGB mask saved as L expanded
        i2m = str(nid)
        g[i2m] = {
            "class_type": "ImageToMask",
            "inputs": {"image": [mask_load, 0], "channel": "red"},
        }
        nid += 1
        setm = str(nid)
        g[setm] = {
            "class_type": "SetLatentNoiseMask",
            "inputs": {"samples": latent_ref, "mask": [i2m, 0]},
        }
        latent_ref = [setm, 0]
        nid += 1

    pos_id = str(nid)
    g[pos_id] = {
        "class_type": "CLIPTextEncode",
        "inputs": {"text": pos, "clip": clip_ref},
    }
    nid += 1
    neg_id = str(nid)
    g[neg_id] = {
        "class_type": "CLIPTextEncode",
        "inputs": {
            "text": neg or "worst quality, low quality, blurry",
            "clip": clip_ref,
        },
    }
    nid += 1
    samp = str(nid)
    g[samp] = {
        "class_type": "KSampler",
        "inputs": {
            "seed": int(seed),
            "steps": int(steps),
            "cfg": float(cfg),
            "sampler_name": samp_name,
            "scheduler": sched_name,
            "denoise": float(denoise),
            "model": model_ref,
            "positive": [pos_id, 0],
            "negative": [neg_id, 0],
            "latent_image": latent_ref,
        },
    }
    nid += 1
    dec = str(nid)
    g[dec] = {
        "class_type": "VAEDecode",
        "inputs": {"samples": [samp, 0], "vae": vae_ref},
    }
    nid += 1
    save = str(nid)
    g[save] = {
        "class_type": "SaveImage",
        "inputs": {"filename_prefix": filename_prefix, "images": [dec, 0]},
    }
    return g


def _upload_to_comfy(client: ComfyClient, path: Path, name: str | None = None) -> str:
    import requests

    name = name or path.name
    with path.open("rb") as f:
        r = requests.post(
            f"{client.base_url}/upload/image",
            files={"image": (name, f, "image/png")},
            data={"overwrite": "true"},
            timeout=120,
        )
    r.raise_for_status()
    data = r.json()
    # returns {name, subfolder, type}
    return data.get("name") or name


def run_detail_with_prompts(
    cfg: dict,
    *,
    run_id: str,
    source_path: str,
    detailers: list[dict[str, str]],
    positive: str,
    negative: str,
    seed: int = 0,
    dry_run: bool = False,
    loras: list | None = None,
) -> dict[str, Any]:
    """Like run_detail but uses explicit positive/negative (face-redraw extra prompt).

    ``loras`` — the SAME stack the main gen used, so the redraw matches the
    look of the image it is refining (plus the baked anima TURBO)."""
    dcfg = _detail_cfg(cfg)
    src = Path(source_path)
    if not src.is_file():
        raise FileNotFoundError(source_path)

    resolved = resolve_detailers(cfg, detailers)
    boxes: list[dict[str, Any]] = []
    detect_error = None
    try:
        boxes = detect_boxes(
            src,
            resolved,
            conf=float(dcfg.get("conf", 0.35)),
            iou=float(dcfg.get("iou", 0.45)),
            max_det=int(dcfg.get("max_detections_per_detailer", 8)),
        )
    except RuntimeError as e:
        boxes = []
        detect_error = str(e)

    pretty = _pretty_stem(cfg, src)
    temp_dir = _temp_dir(cfg, run_id)
    pass_id = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    temp_stem = f"{pretty}__face_{pass_id}"
    temp_webp = temp_dir / f"{temp_stem}.webp"
    temp_json = temp_dir / f"{temp_stem}.json"

    if dry_run or not boxes:
        return {
            "temp_path": str(src),
            "temp_id": temp_stem,
            "boxes": boxes,
            "detect_error": detect_error,
            "skipped": not boxes,
        }

    client = ComfyClient(cfg["paths"].get("comfy_url", "http://127.0.0.1:8188"))
    if not client.alive():
        raise ComfyError("ComfyUI offline")

    from PIL import Image
    import tempfile

    gen = cfg.get("generation") or {}
    checkpoint = gen.get("checkpoint") or "illustrious/illustrij_v21.safetensors"
    profile_id = _infer_detail_profile(cfg, checkpoint)
    clip_n, vae_n, samp_n, sched_n = _stack_for_profile(cfg, profile_id)

    with tempfile.TemporaryDirectory(prefix="pf_face_") as td:
        td_path = Path(td)
        png = td_path / "input.png"
        Image.open(src).convert("RGB").save(png)
        up_img = _upload_to_comfy(client, png, f"pf_face_{uuid.uuid4().hex[:8]}.png")
        mask = boxes_to_mask(src, boxes)
        mp = td_path / "mask.png"
        mask.convert("RGB").save(mp)
        mask_name = _upload_to_comfy(client, mp, f"pf_fmask_{uuid.uuid4().hex[:8]}.png")

        pos = (positive or "").strip() or "detailed face, sharp eyes, intricate details"
        neg = (negative or "").strip() or "blurry, low quality, deformed face"
        wf = _build_img2img_workflow(
            checkpoint=checkpoint,
            positive=pos,
            negative=neg,
            seed=int(seed) + 11,
            denoise=float(dcfg.get("denoise", 0.35)),
            steps=int(dcfg.get("steps", 20)),
            cfg=float(dcfg.get("cfg", 5.0)),
            image_name=up_img,
            mask_name=mask_name,
            loras=list(loras or []),
            filename_prefix=f"pf_face/{run_id}/{temp_stem}",
            profile_id=profile_id,
            clip_name=clip_n,
            vae_name=vae_n,
            sampler_name=samp_n,
            scheduler=sched_n,
        )
        pid = client.queue_prompt(wf)
        hist = client.wait_history(pid, timeout=float(gen.get("timeout", 900)))
        imgs = client.collect_output_images(hist)
        if not imgs:
            raise ComfyError("no face-redraw output images")
        info = imgs[0]
        raw = td_path / info["filename"]
        client.download_image(
            filename=info["filename"],
            subfolder=info.get("subfolder", ""),
            folder_type=info.get("type", "output"),
            dest=raw,
        )
        webp_from_cfg(raw, temp_webp, {"output": dcfg.get("output") or cfg.get("output")})

    meta = {
        "pretty": pretty,
        "source": str(src),
        "run_id": run_id,
        "boxes": boxes,
        "detect_error": detect_error,
        "created_at": _now(),
        "status": "temp",
        "face_redraw_prompts": True,
        "positive": positive,
        "negative": negative,
        "comfy_prompt_id": pid,
    }
    temp_json.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return {
        "temp_path": str(temp_webp),
        "temp_id": temp_stem,
        "meta": meta,
        "boxes": boxes,
        "pretty": pretty,
    }


def run_detail(
    cfg: dict,
    *,
    run_id: str,
    source_path: str,
    detailers: list[dict[str, str]],
    dry_run: bool = False,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Detect → mask → Comfy img2img into TEMP only.
    Does not write detailed/ until accept().

    overrides are the Repair Bay tab's per-run knobs. Anything absent or blank
    falls back to the saved config, so an untouched tab behaves exactly as it
    always did. Recognised: checkpoint, extra_prompt, negative, denoise, steps,
    cfg, conf, max_detections.
    """
    dcfg = dict(_detail_cfg(cfg))
    ov = {k: v for k, v in (overrides or {}).items() if v not in (None, "")}
    for key in ("denoise", "steps", "cfg", "conf", "max_detections"):
        if key in ov:
            dcfg["max_detections_per_detailer" if key == "max_detections" else key] = ov[key]
    src = Path(source_path)
    if not src.is_file():
        raise FileNotFoundError(source_path)

    resolved = resolve_detailers(cfg, detailers)
    boxes: list[dict[str, Any]] = []
    try:
        boxes = detect_boxes(
            src,
            resolved,
            conf=float(dcfg.get("conf", 0.35)),
            iou=float(dcfg.get("iou", 0.45)),
            max_det=int(dcfg.get("max_detections_per_detailer", 8)),
        )
    except RuntimeError as e:
        # ultralytics missing — still allow full-image soft refine
        boxes = []
        detect_error = str(e)
    else:
        detect_error = None

    pretty = _pretty_stem(cfg, src)
    temp_dir = _temp_dir(cfg, run_id)
    pass_id = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    temp_stem = f"{pretty}__p{pass_id}"
    temp_webp = temp_dir / f"{temp_stem}.webp"
    temp_json = temp_dir / f"{temp_stem}.json"

    meta = {
        "pretty": pretty,
        "source": str(src),
        "source_rel": str(src),
        "run_id": run_id,
        "detailers": [{"kind": d.get("kind"), "name": d["name"]} for d in resolved],
        "boxes": boxes,
        "detect_error": detect_error,
        "created_at": _now(),
        "status": "temp",
        "pass_id": pass_id,
    }

    # load source meta if any (json/ folder or legacy beside-the-image)
    from prompt_factory.layout import sidecar_for

    _ssrc = sidecar_for(src)
    if _ssrc:
        try:
            meta["source_meta"] = json.loads(_ssrc.read_text(encoding="utf-8"))
        except Exception:
            pass

    if dry_run:
        # copy source to temp as placeholder
        from PIL import Image

        img = Image.open(src)
        webp_from_cfg(img, temp_webp, {"output": dcfg.get("output") or cfg.get("output")})
        meta["dry_run"] = True
        temp_json.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        return {
            "temp_path": str(temp_webp),
            "temp_id": temp_stem,
            "meta": meta,
            "boxes": boxes,
            "pretty": pretty,
        }

    client = ComfyClient(cfg["paths"].get("comfy_url", "http://127.0.0.1:8188"))
    if not client.alive():
        raise ComfyError("ComfyUI offline — start it or use dry_run detail")

    # prepare upload image + mask
    from PIL import Image
    import tempfile

    with tempfile.TemporaryDirectory(prefix="pf_det_") as td:
        td_path = Path(td)
        png = td_path / "input.png"
        Image.open(src).convert("RGB").save(png)
        up_img = _upload_to_comfy(client, png, f"pf_{uuid.uuid4().hex[:8]}.png")

        mask_name = None
        if boxes:
            mask = boxes_to_mask(src, boxes)
            # Save mask as RGB white/black for ImageToMask red channel
            mask_rgb = mask.convert("RGB")
            mp = td_path / "mask.png"
            mask_rgb.save(mp)
            mask_name = _upload_to_comfy(client, mp, f"pf_mask_{uuid.uuid4().hex[:8]}.png")

        # detail prompt: face/quality focused from character pack
        pack = load_pack(cfg["paths"]["character_file"])
        mut = MutableFields.from_dict((meta.get("source_meta") or {}).get("mutable") or {})
        stitched = stitch_prompt(pack, mut)
        # bias prompt toward detail
        extra = str(ov.get("extra_prompt") or "").strip()
        positive = stitched.positive + ", detailed face, sharp eyes, intricate details"
        if extra:
            positive = f"{positive}, {extra}"
        negative = str(ov.get("negative") or "").strip() or stitched.negative
        loras = parse_loras(stitched.positive)
        gen = cfg.get("generation") or {}
        checkpoint = (str(ov.get("checkpoint") or "").strip()
                      or gen.get("checkpoint")
                      or "illustrious/illustrij_v21.safetensors")
        seed = int((meta.get("source_meta") or {}).get("seed") or 0) + 7
        profile_id = _infer_detail_profile(cfg, checkpoint)
        clip_n, vae_n, samp_n, sched_n = _stack_for_profile(cfg, profile_id)
        # Anima TE cannot take SDXL embeddings / many Illustrious LoRAs
        detail_loras = loras
        if profile_id == "anima":
            detail_loras = []

        wf = _build_img2img_workflow(
            checkpoint=checkpoint,
            positive=positive,
            negative=negative,
            seed=seed,
            denoise=float(dcfg.get("denoise", 0.35)),
            steps=int(dcfg.get("steps", 20)),
            cfg=float(dcfg.get("cfg", 5.0)),
            image_name=up_img,
            mask_name=mask_name,
            loras=detail_loras,
            filename_prefix=f"pf_detail/{run_id}/{temp_stem}",
            profile_id=profile_id,
            clip_name=clip_n,
            vae_name=vae_n,
            sampler_name=samp_n,
            scheduler=sched_n,
        )
        pid = client.queue_prompt(wf)
        hist = client.wait_history(pid, timeout=float(gen.get("timeout", 900)))
        imgs = client.collect_output_images(hist)
        if not imgs:
            raise ComfyError("no detail output images")
        info = imgs[0]
        raw = td_path / info["filename"]
        client.download_image(
            filename=info["filename"],
            subfolder=info.get("subfolder", ""),
            folder_type=info.get("type", "output"),
            dest=raw,
        )
        webp_from_cfg(raw, temp_webp, {"output": dcfg.get("output") or cfg.get("output")})
        # Outline §5 — free between Detail and next stage when VRAM-constrained
        try:
            from prompt_factory.resources import sample_resources
            from prompt_factory.vram import comfy_free_memory, should_force_unload

            vram = float(sample_resources().vram_total_gb or 0)
            if should_force_unload(vram):
                comfy_free_memory(cfg["paths"].get("comfy_url", "http://127.0.0.1:8188"))
        except Exception:
            pass

    meta["status"] = "temp"
    meta["comfy_prompt_id"] = pid if not dry_run else None
    temp_json.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return {
        "temp_path": str(temp_webp),
        "temp_id": temp_stem,
        "meta": meta,
        "boxes": boxes,
        "pretty": pretty,
    }


def list_temps(cfg: dict, run_id: str) -> list[dict[str, Any]]:
    td = _temp_dir(cfg, run_id)
    out = []
    for webp in sorted(td.glob("*.webp"), reverse=True):
        meta = {}
        if webp.with_suffix(".json").is_file():
            try:
                meta = json.loads(webp.with_suffix(".json").read_text(encoding="utf-8"))
            except Exception:
                pass
        out.append(
            {
                "temp_id": webp.stem,
                "path": str(webp),
                "pretty": meta.get("pretty") or webp.stem.split("__")[0],
                "meta": meta,
            }
        )
    return out


def reject_temp(cfg: dict, run_id: str, temp_id: str) -> dict[str, Any]:
    """Delete temp only — never source."""
    td = _temp_dir(cfg, run_id)
    webp = td / f"{temp_id}.webp"
    js = td / f"{temp_id}.json"
    deleted = []
    for p in (webp, js):
        if p.is_file():
            p.unlink()
            deleted.append(str(p))
    return {"deleted": deleted, "source_untouched": True}


def accept_temp(cfg: dict, run_id: str, temp_id: str) -> dict[str, Any]:
    """Promote temp → detailed/ (and overwrite source when it was a library still)."""
    dcfg = _detail_cfg(cfg)
    td = _temp_dir(cfg, run_id)
    webp = td / f"{temp_id}.webp"
    js = td / f"{temp_id}.json"
    if not webp.is_file():
        raise FileNotFoundError(f"temp not found: {temp_id}")

    meta = {}
    if js.is_file():
        meta = json.loads(js.read_text(encoding="utf-8"))
    pretty = meta.get("pretty") or temp_id.split("__")[0]
    lib = _detailed_dir(cfg, run_id)
    replace = bool(dcfg.get("replace_on_accept", True))
    overwrite_source = bool(dcfg.get("overwrite_source_on_accept", True))

    dest_name = f"{pretty}.webp"
    if not replace:
        dest_name = unique_name(lib, dest_name)
    dest = lib / dest_name
    dest_js = dest.with_suffix(".json")

    # Always replace the file the user detailed from (when under outputs/),
    # so Accept truly "saves over the original" for re-detail runs.
    # Also write/update detailed/{pretty}.webp library copy.
    source_path = Path(meta.get("source") or "")
    replaced_source: str | None = None
    outputs_root = Path(cfg["paths"]["outputs"]).resolve()
    if (
        overwrite_source
        and source_path.is_file()
        and source_path.suffix.lower() in (".webp", ".png", ".jpg", ".jpeg")
    ):
        try:
            source_path.resolve().relative_to(outputs_root)
            under_outputs = True
        except ValueError:
            under_outputs = False
        if under_outputs and "detailed_tmp" not in source_path.parts:
            # Primary write target = original still
            dest = source_path
            dest_js = source_path.with_suffix(".json")
            dest_name = source_path.name
            # keep pretty stem for library name when source is 00.webp
            if source_path.stem.isdigit() or source_path.stem in {
                f"{i:02d}" for i in range(20)
            }:
                pass  # keep computed pretty for library copy
            else:
                pretty = source_path.stem
            replaced_source = str(source_path)

    # history merge
    history = {"display_name": pretty, "passes": []}
    if dest_js.is_file():
        try:
            history = json.loads(dest_js.read_text(encoding="utf-8"))
        except Exception:
            pass
    history.setdefault("passes", [])
    history["display_name"] = pretty
    history["updated_at"] = _now()
    history["source_original"] = meta.get("source") or history.get("source_original")
    history["passes"].append(
        {
            "pass": len(history["passes"]) + 1,
            "detectors": meta.get("detailers"),
            "accepted_at": _now(),
            "parent": meta.get("source"),
            "temp_id": temp_id,
            "boxes": len(meta.get("boxes") or []),
        }
    )
    if meta.get("source_meta"):
        history["job_id"] = meta["source_meta"].get("job_id")
        history["seed"] = meta["source_meta"].get("seed")
        history["mutable"] = meta["source_meta"].get("mutable")
        history["category"] = (meta["source_meta"].get("mutable") or {}).get("nsfw_level", "sfw")
        history["setting"] = (meta["source_meta"].get("mutable") or {}).get("setting")
        history["character_name"] = meta["source_meta"].get("character_name")
        history["positive"] = meta["source_meta"].get("positive")
        history["negative"] = meta["source_meta"].get("negative")

    dest.parent.mkdir(parents=True, exist_ok=True)
    # Overwrite original (or detailed target)
    shutil.copy2(webp, dest)
    dest_js.write_text(json.dumps(history, indent=2), encoding="utf-8")

    # Always keep/update detailed/{pretty}.webp library entry
    lib_copy = lib / f"{pretty}.webp"
    lib_js = lib_copy.with_suffix(".json")
    if replace:
        try:
            if dest.resolve() != lib_copy.resolve():
                shutil.copy2(webp, lib_copy)
                lib_js.write_text(json.dumps(history, indent=2), encoding="utf-8")
        except Exception:
            pass

    webp.unlink(missing_ok=True)
    js.unlink(missing_ok=True)
    return {
        "library_path": str(lib_copy if lib_copy.is_file() else dest),
        "library_name": (lib_copy if lib_copy.is_file() else dest).name,
        "temp_deleted": True,
        "replaced_source": replaced_source,
        "history": history,
    }


def rerun_detail(
    cfg: dict,
    *,
    run_id: str,
    temp_id: str | None = None,
    source_path: str | None = None,
    detailers: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """
    Re-run: delete existing temp (if any), run again into new temp.
    Source file is never deleted.
    """
    src = source_path
    dets = detailers
    if temp_id:
        td = _temp_dir(cfg, run_id)
        old_js = td / f"{temp_id}.json"
        if old_js.is_file():
            meta = json.loads(old_js.read_text(encoding="utf-8"))
            src = src or meta.get("source")
            if not dets:
                dets = meta.get("detailers") or []
        reject_temp(cfg, run_id, temp_id)
    if not src:
        raise ValueError("source_path required for re-run")
    if not dets:
        raise ValueError("detailers required for re-run")
    return run_detail(cfg, run_id=run_id, source_path=src, detailers=dets)


def _png_to_gallery_webp(png: Path, source: Path, scale: float) -> Path:
    """The Gallery lists .webp files only, so an upscale saved as .png was
    invisible there. Save it as .webp (same as every other picture), carry the
    source picture's recipe over so "Copy prompt" still works, and drop the
    temporary .png. If anything goes wrong the .png is kept and returned."""
    try:
        from PIL import Image

        dest = png.with_suffix(".webp")
        with Image.open(png) as im:
            im.convert("RGB").save(dest, "WEBP", quality=95, method=4)
        if not dest.is_file() or dest.stat().st_size < 12:
            raise OSError("webp not written")
        try:
            from prompt_factory.layout import sidecar_for, sidecar_target

            sc = sidecar_for(source)
            meta = json.loads(sc.read_text(encoding="utf-8")) if sc else {}
            from datetime import datetime, timezone

            meta["created_at"] = datetime.now(timezone.utc).isoformat()
            meta["upscaled_from"] = source.name
            meta["upscale_scale"] = scale
            tgt = sidecar_target(dest)
            tgt.parent.mkdir(parents=True, exist_ok=True)
            tgt.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        except Exception:
            pass
        png.unlink(missing_ok=True)
        return dest
    except Exception:
        return png


def run_upscale(
    cfg: dict,
    *,
    run_id: str,
    source_path: str,
    scale: float = 2.0,
    model_name: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """SwarmUI-style model upscale: LoadImage -> UpscaleModelLoader ->
    ImageUpscaleWithModel (native 4x) -> ImageScaleBy (down to target) -> Save.

    scale is the NET factor vs the source (2.0 = 2x). The ESRGAN model upscales
    4x, so we scale the result by scale/4 to land on the requested factor.
    """
    dcfg = _detail_cfg(cfg)
    src = Path(source_path)
    if not src.is_file():
        # UI may pass a path relative to the outputs dir
        alt = Path(cfg.get("paths", {}).get("outputs", "outputs")) / source_path
        if alt.is_file():
            src = alt
        else:
            raise FileNotFoundError(source_path)

    model_name = model_name or str(dcfg.get("upscale_model") or "4x-UltraSharp.pth")
    url = cfg.get("paths", {}).get("comfy_url", "http://127.0.0.1:7823")
    client = ComfyClient(url)
    if not client.alive():
        raise ComfyError(f"ComfyUI offline at {url}")
    for req in ("UpscaleModelLoader", "ImageUpscaleWithModel", "ImageScaleBy", "SaveImage"):
        if not client.has_node(req):
            raise ComfyError(f"Comfy missing node {req} for upscale")

    pretty = _pretty_stem(cfg, src)
    if dry_run:
        return {"ok": True, "dry_run": True,
                "note": f"would {scale:g}x upscale {src.name} with {model_name}"}

    image_name = client.upload_image(src)
    scale_by = float(scale) / 4.0  # ESRGAN native 4x -> net = 4 * scale_by
    prefix = f"pf_upscale/{pretty}_x{scale:g}"
    wf = {
        "1": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "2": {"class_type": "UpscaleModelLoader", "inputs": {"model_name": model_name}},
        "3": {"class_type": "ImageUpscaleWithModel",
              "inputs": {"upscale_model": ["2", 0], "image": ["1", 0]}},
        "4": {"class_type": "ImageScaleBy",
              "inputs": {"upscale_method": "lanczos", "scale_by": scale_by, "image": ["3", 0]}},
        "5": {"class_type": "SaveImage",
              "inputs": {"filename_prefix": prefix, "images": ["4", 0]}},
    }
    pid = client.queue_prompt(wf)
    hist = client.wait_history(pid, timeout=float(dcfg.get("timeout_sec", 600)))
    imgs = client.collect_output_images(hist)
    if not imgs:
        raise ComfyError("no upscaled image produced")
    pick = imgs[0]
    out_dir = _detailed_dir(cfg, run_id)
    out_path = out_dir / f"{pretty}_x{scale:g}.png"
    client.download_image(
        filename=pick["filename"], subfolder=pick.get("subfolder", ""),
        folder_type=pick.get("type", "output"), dest=out_path,
    )
    out_path = _png_to_gallery_webp(out_path, src, scale)
    return {"ok": True, "out": str(out_path), "scale": scale,
            "model": model_name, "source": str(src)}
