"""Auto face redraw after generate (Swarm-style YOLO detect + masked img2img).

Uses ultralytics face detectors already under models/ultralytics, then Comfy
img2img with optional alternate checkpoint — same idea as Swarm <segment:yolo-…>
+ Segment Model, but as a PF post-pass on each finished WebP.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

from prompt_factory.detail.detectors import list_detectors, resolve_detailers
from prompt_factory.detail.service import run_detail

DEFAULT_STATE_NAME = "face_redraw.yaml"


def face_redraw_state_path(cfg: dict) -> Path:
    root = Path(cfg.get("_root") or Path(__file__).resolve().parents[2])
    return root / "data" / DEFAULT_STATE_NAME


def default_face_redraw_state() -> dict[str, Any]:
    return {
        "enabled": False,
        "detector_kind": "bbox",
        "detector_name": "face_yolov8m.pt",
        "checkpoint": "",  # empty = use generation checkpoint
        "extra_prompt": "",
        "denoise": 0.35,
        "steps": 20,
        "cfg": 5.0,
        "conf": 0.35,
    }


def load_face_redraw_state(cfg: dict | None = None) -> dict[str, Any]:
    """Saved face-redraw settings, with a per-run override.

    A single run (Quick Conjure's "Repaint faces" tick) can override the saved
    state by putting `detail.face_redraw_override` into its own cfg copy. The
    override wins over both the state file and config defaults, and only lives
    for that run's cfg — the saved state on disk is never touched.
    """
    base = default_face_redraw_state()
    if cfg is None:
        return base
    override = ((cfg.get("detail") or {}).get("face_redraw_override") or {})
    p = face_redraw_state_path(cfg)
    if not p.is_file():
        # optional defaults from config.yaml detail.face_redraw
        d = ((cfg.get("detail") or {}).get("face_redraw") or {})
        base.update({k: v for k, v in d.items() if v is not None})
        if override:
            base.update({k: v for k, v in override.items() if v is not None})
            return base
        return base
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        base.update({k: v for k, v in data.items() if v is not None})
    except Exception:
        pass
    if override:
        base.update({k: v for k, v in override.items() if v is not None})
    return base


def save_face_redraw_state(cfg: dict, state: dict[str, Any]) -> dict[str, Any]:
    clean = default_face_redraw_state()
    clean["enabled"] = bool(state.get("enabled"))
    clean["detector_kind"] = str(state.get("detector_kind") or "bbox")
    clean["detector_name"] = str(state.get("detector_name") or clean["detector_name"])
    clean["checkpoint"] = str(state.get("checkpoint") or "")
    clean["extra_prompt"] = str(state.get("extra_prompt") or "")
    try:
        clean["denoise"] = float(state.get("denoise", 0.35))
    except Exception:
        clean["denoise"] = 0.35
    try:
        clean["steps"] = max(1, min(100, int(state.get("steps", 20))))
    except Exception:
        clean["steps"] = 20
    try:
        clean["cfg"] = float(state.get("cfg", 5.0))
    except Exception:
        clean["cfg"] = 5.0
    try:
        clean["conf"] = float(state.get("conf", 0.35))
    except Exception:
        clean["conf"] = 0.35
    p = face_redraw_state_path(cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        yaml.safe_dump(clean, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    return clean


def list_face_detectors(cfg: dict) -> list[dict[str, str]]:
    """Prefer face/head detectors; fall back to all bbox+segm."""
    catalog = list_detectors(cfg)
    all_items: list[dict[str, str]] = []
    for kind in ("bbox", "segm"):
        for it in catalog.get(kind) or []:
            all_items.append(it)
    facey = [
        it
        for it in all_items
        if any(k in it["name"].lower() for k in ("face", "head", "fface", "adetailers_face"))
    ]
    return facey or all_items


def run_face_redraw_on_image(
    cfg: dict,
    *,
    image_path: str | Path,
    run_id: str,
    state: dict[str, Any] | None = None,
    positive_hint: str = "",
    negative_hint: str = "",
    seed: int = 0,
    loras: list | None = None,
    log=None,
) -> dict[str, Any]:
    """
    If enabled: YOLO face detect → masked img2img → overwrite image_path WebP.
    Returns status dict (skipped / ok / error).
    """
    st = state or load_face_redraw_state(cfg)
    log = log or (lambda m: None)
    if not st.get("enabled"):
        return {"ok": True, "skipped": True, "reason": "disabled"}
    # Blank "Extra face prompt" = skip the redraw entirely. Quick per-run
    # off-switch without touching the Enable checkbox (was: silently fell
    # back to a canned default prompt and redrew anyway).
    if not (st.get("extra_prompt") or "").strip():
        log("face redraw: skipped — Extra face prompt is empty")
        return {"ok": True, "skipped": True, "reason": "no_face_prompt"}

    src = Path(image_path)
    if not src.is_file():
        return {"ok": False, "error": f"missing image {src}"}

    det_name = st.get("detector_name") or "face_yolov8m.pt"
    det_kind = st.get("detector_kind") or "bbox"
    try:
        resolved = resolve_detailers(
            cfg, [{"kind": det_kind, "name": det_name}]
        )
    except Exception as e:
        # try opposite kind
        alt = "segm" if det_kind == "bbox" else "bbox"
        try:
            resolved = resolve_detailers(
                cfg, [{"kind": alt, "name": det_name}]
            )
            det_kind = alt
        except Exception:
            return {"ok": False, "error": f"detector not found: {det_name} ({e})"}

    # Patch cfg for this pass (denoise/steps/cfg + optional checkpoint)
    # Redraw model may be a *different architecture* than main gen (e.g. Anima
    # stills + Illustrious face). VAE/CLIP follow the redraw checkpoint only.
    cfg2 = dict(cfg)
    detail = dict(cfg.get("detail") or {})
    detail["denoise"] = float(st.get("denoise", 0.35))
    detail["steps"] = int(st.get("steps", 20))
    detail["cfg"] = float(st.get("cfg", 5.0))
    detail["conf"] = float(st.get("conf", 0.35))
    # Optional explicit family for ambiguous checkpoint names
    rprof = str(st.get("profile") or st.get("redraw_profile") or "").strip().lower()
    if rprof in ("anima", "illustrious", "fluxkrea2", "krea2"):
        detail["redraw_profile"] = rprof
    cfg2["detail"] = detail
    gen = dict(cfg.get("generation") or {})
    ckpt = (st.get("checkpoint") or "").strip()
    if ckpt:
        gen["checkpoint"] = ckpt
    cfg2["generation"] = gen

    from prompt_factory.detail.service import _infer_detail_profile

    redraw_profile = _infer_detail_profile(cfg2, ckpt or gen.get("checkpoint") or "")
    log(
        f"face redraw: detector={det_name} ckpt={ckpt or gen.get('checkpoint') or 'default'} "
        f"profile={redraw_profile} (VAE/CLIP for redraw model, not main gen)"
    )

    extra = (st.get("extra_prompt") or "").strip()
    pos = extra or positive_hint or "detailed face, sharp eyes, intricate details, beautiful face"
    neg = negative_hint or "blurry, low quality, deformed face, bad anatomy"

    try:
        # Prefer explicit prompts (extra prompt + master negative) when available
        if extra or positive_hint or negative_hint:
            from prompt_factory.detail.service import run_detail_with_prompts

            result = run_detail_with_prompts(
                cfg2,
                run_id=run_id,
                source_path=str(src),
                detailers=[{"kind": det_kind, "name": det_name}],
                positive=pos,
                negative=neg,
                seed=seed,
                loras=loras,
            )
        else:
            result = run_detail(
                cfg2,
                run_id=run_id,
                source_path=str(src),
                detailers=[{"kind": det_kind, "name": det_name}],
                dry_run=False,
            )
    except Exception as e:
        return {"ok": False, "error": str(e)}

    boxes = result.get("boxes") or []
    if not boxes:
        log("face redraw: no face detected — left image as-is")
        return {
            "ok": True,
            "skipped": True,
            "reason": "no_detection",
            "boxes": 0,
            "detect_error": (result.get("meta") or {}).get("detect_error"),
        }

    temp_path = result.get("temp_path")
    if not temp_path or not Path(temp_path).is_file() or Path(temp_path).resolve() == src.resolve():
        return {"ok": False, "error": "no temp output from detail"}

    # Overwrite finished WebP with refined temp
    import shutil

    bak = src.with_suffix(src.suffix + ".pre_face.webp")
    try:
        if not bak.is_file():
            shutil.copy2(src, bak)
        shutil.copy2(temp_path, src)
    except Exception as e:
        return {"ok": False, "error": f"overwrite failed: {e}"}

    # Write sidecar note
    note = {
        "face_redraw": True,
        "detector": det_name,
        "checkpoint": ckpt or gen.get("checkpoint"),
        "boxes": len(boxes),
        "extra_prompt": extra,
        "backup": str(bak),
    }
    try:
        meta_path = src.with_suffix(".json")
        meta = {}
        if meta_path.is_file():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["face_redraw"] = note
        meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass

    log(f"face redraw OK ({len(boxes)} region(s)) → {src.name}")
    return {
        "ok": True,
        "skipped": False,
        "boxes": len(boxes),
        "path": str(src),
        "backup": str(bak),
    }
