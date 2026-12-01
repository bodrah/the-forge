"""Combine up to five pictures into one, with Qwen-Image-Edit.

Sits beside `service.py` rather than inside it. The single-image edit path is
in daily use and is deliberately left untouched; this is its own entry point
using its own graph (`qwen_merge5`) and its own 5-slot encoder node. If this
file were deleted the existing Repair Bay would carry on exactly as before.

The instruction refers to sources by slot number:

    "Put the woman from picture 1 into the room from picture 2,
     wearing the jacket from picture 3."

Slot 1 is special: it sets the output framing, because it is the one that
gets size-snapped and encoded as the canvas the sampler paints on.
"""
from __future__ import annotations

import json
import shutil
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from prompt_factory.comfy.client import ComfyClient, ComfyError
from prompt_factory.comfy.graphs.qwen_merge5 import MAX_IMAGES, build_merge_workflow
from prompt_factory.edit.service import _now, _source_meta, edit_defaults
from prompt_factory import layout


def run_merge(
    cfg: dict,
    *,
    image_paths: list[str | Path],
    instruction: str,
    negative: str = "",
    seed: int = 0,
    steps: int | None = None,
    cfg_scale: float | None = None,
    denoise: float | None = None,
    log: Callable[[str], None] | None = None,
    on_preview_bytes: Callable[[bytes, str], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Blend 2..5 images into ONE new picture. Returns {ok, out, meta, sources}."""
    say = log or (lambda m: None)
    srcs = [Path(p) for p in (image_paths or []) if str(p).strip()]
    missing = [str(p) for p in srcs if not p.is_file()]
    if missing:
        raise FileNotFoundError(f"missing: {missing[:3]}")
    if len(srcs) < 2:
        raise ValueError("pick at least two pictures to combine")
    if len(srcs) > MAX_IMAGES:
        raise ValueError(f"at most {MAX_IMAGES} pictures ({len(srcs)} given)")
    instruction = (instruction or "").strip()
    if not instruction:
        raise ValueError("say what to build from them")

    d = edit_defaults(cfg)
    url = (cfg.get("paths") or {}).get("comfy_url", "http://127.0.0.1:7823")
    client = ComfyClient(url)
    if not client.alive():
        raise ComfyError(f"image engine not reachable at {url}")

    # The 5-slot encoder is a custom node; fail with a clear reason rather
    # than a confusing graph error if the engine has not loaded it.
    try:
        oi = client.object_info("TextEncodeQwenImageEditPlus5")
        if not oi.get("TextEncodeQwenImageEditPlus5"):
            raise KeyError
    except Exception:
        raise ComfyError(
            "the 5-image encoder node is not loaded on the engine "
            "(custom_nodes/qwen_edit5) — restart the image engine"
        )

    try:
        from prompt_factory.vram.efficiency import free_prompt_llms

        free_prompt_llms(cfg, say)
    except Exception as e:  # noqa: BLE001
        say(f"free_prompt_llms warn: {e}")

    say(f"merge: {len(srcs)} picture(s)")
    for i, s in enumerate(srcs, start=1):
        say(f"  picture {i}: {s.name}")
    say(f'  "{instruction[:110]}"')

    with tempfile.TemporaryDirectory(prefix="pf_merge_") as td:
        from PIL import Image

        uploaded: list[str] = []
        for i, s in enumerate(srcs, start=1):
            png = Path(td) / f"src{i}.png"
            with Image.open(s) as im:
                im.convert("RGB").save(png)
            uploaded.append(
                client.upload_image(png, name=f"pf_merge_{uuid.uuid4().hex[:8]}.png")
            )

        wf = build_merge_workflow(
            image_names=uploaded,
            instruction=instruction,
            negative=negative or d["negative"],
            seed=int(seed),
            steps=int(steps if steps is not None else d["steps"]),
            cfg=float(cfg_scale if cfg_scale is not None else d["cfg"]),
            denoise=float(denoise if denoise is not None else d["denoise"]),
            shift=d["shift"],
            unet_name=d["unet_name"],
            clip_name=d["clip_name"],
            vae_name=d["vae_name"],
            lora_name=d["lora_name"],
        )

        listening = False
        if on_preview_bytes is not None:
            try:
                client.start_progress_listen(on_preview_bytes=on_preview_bytes)
                listening = True
            except Exception as e:  # noqa: BLE001
                say(f"preview listener unavailable: {e}")
        try:
            pid = client.queue_prompt(wf)
            say(f"  queued on the engine ({pid[:8]})")
            if listening:
                try:
                    client.set_progress_prompt_id(pid)
                except Exception:
                    pass
            hist = client.wait_history(
                pid,
                timeout=float(d["timeout_sec"]),
                already_listening=listening,
                should_cancel=should_cancel,
            )
        finally:
            if listening:
                try:
                    client.stop_progress_listen()
                except Exception:
                    pass

        imgs = client.collect_output_images(hist)
        if not imgs:
            raise ComfyError("the merge produced no image")
        info = imgs[0]
        raw = Path(td) / info["filename"]
        client.download_image(
            filename=info["filename"],
            subfolder=info.get("subfolder", ""),
            folder_type=info.get("type", "output"),
            dest=raw,
        )

        smeta = _source_meta(srcs[0])
        who = smeta.get("character_name") or (smeta.get("source_meta") or {}).get("character_name")
        day = datetime.now().strftime("%Y-%m-%d")
        outputs = Path(cfg["paths"]["outputs"])
        if not outputs.is_absolute():
            outputs = Path(cfg.get("_root") or ".") / outputs
        cdir, jdir = layout.ensure_dirs(outputs.resolve(), day, who)

        stem = f"{srcs[0].stem}__merge{len(srcs)}_{datetime.now().strftime('%H%M%S')}"
        out = layout.unique_path(cdir / f"{stem}.webp")
        try:
            from prompt_factory.export.webp import webp_from_cfg

            webp_from_cfg(raw, out, cfg)
        except Exception:
            shutil.copy2(raw, out.with_suffix(raw.suffix))
            out = out.with_suffix(raw.suffix)

        meta = {
            "kind": "qwen_image_merge",
            "created_at": _now(),
            "sources": [str(s) for s in srcs],
            "instruction": instruction,
            "negative": negative or d["negative"],
            "seed": int(seed),
            "steps": int(steps if steps is not None else d["steps"]),
            "cfg": float(cfg_scale if cfg_scale is not None else d["cfg"]),
            "denoise": float(denoise if denoise is not None else d["denoise"]),
            "model": d["unet_name"],
            "comfy_prompt_id": pid,
            "character_name": who,
            "display_name": out.stem,
            "gallery_filename": out.name,
            "source_meta": smeta or None,
        }
        mp = jdir / f"{out.stem}.json"
        mp.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")

    say(f"  done -> {out}")
    return {"ok": True, "out": str(out), "meta": str(mp),
            "sources": [str(s) for s in srcs], "instruction": instruction}
