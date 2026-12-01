"""Instruction-based image editing (Qwen-Image-Edit 2511).

Upload a picture, say what to change in plain words, get an edited picture.
Runs on the Forge's own image engine — the models were already visible to it,
so nothing new had to be downloaded.

Saves the way every other Forge render does: into
outputs/<YYYY-MM-DD>/<Character>/ with the sidecar in that folder's json/,
so edits show up in the gallery next to the images they came from.
"""
from __future__ import annotations

import json
import shutil
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from prompt_factory.comfy.client import ComfyClient, ComfyError
from prompt_factory.comfy.graphs.qwen_edit import (
    DEFAULT_CLIP,
    DEFAULT_LORA,
    DEFAULT_NEGATIVE,
    DEFAULT_UNET,
    DEFAULT_VAE,
    build_edit_workflow,
)
from prompt_factory import layout


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def edit_defaults(cfg: dict) -> dict[str, Any]:
    """What the UI should show. config `edit:` overrides the proven values."""
    e = (cfg.get("edit") or {})
    return {
        "unet_name": e.get("unet_name") or DEFAULT_UNET,
        "clip_name": e.get("clip_name") or DEFAULT_CLIP,
        "vae_name": e.get("vae_name") or DEFAULT_VAE,
        "lora_name": e.get("lora_name", DEFAULT_LORA),
        "steps": int(e.get("steps", 8)),
        "cfg": float(e.get("cfg", 1.0)),
        "denoise": float(e.get("denoise", 1.0)),
        "shift": float(e.get("shift", 3.0)),
        "negative": e.get("negative") or DEFAULT_NEGATIVE,
        "timeout_sec": int(e.get("timeout_sec", 1800)),
    }


def _source_meta(src: Path) -> dict[str, Any]:
    side = layout.sidecar_for(src)
    if not side:
        return {}
    try:
        return json.loads(side.read_text(encoding="utf-8"))
    except Exception:
        return {}


def run_edit(
    cfg: dict,
    *,
    image_path: str | Path,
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
    """Edit ONE image. Returns {ok, out, meta, source, instruction}.

    `on_preview_bytes` receives the live latent preview while it samples, so
    the UI can show the picture forming instead of a dead status line."""
    say = log or (lambda m: None)
    src = Path(image_path)
    if not src.is_file():
        raise FileNotFoundError(str(src))
    instruction = (instruction or "").strip()
    if not instruction:
        raise ValueError("an edit instruction is required")

    d = edit_defaults(cfg)
    url = (cfg.get("paths") or {}).get("comfy_url", "http://127.0.0.1:7823")
    client = ComfyClient(url)
    if not client.alive():
        raise ComfyError(f"image engine not reachable at {url}")

    # Free the prompt LLMs first — same rule as every other GPU render here.
    try:
        from prompt_factory.vram.efficiency import free_prompt_llms

        free_prompt_llms(cfg, say)
    except Exception as e:  # noqa: BLE001
        say(f"free_prompt_llms warn: {e}")

    say(f"edit: {src.name}")
    say(f'  "{instruction[:110]}"')

    with tempfile.TemporaryDirectory(prefix="pf_edit_") as td:
        # ComfyUI wants a plain image file; PNG keeps it lossless on the way in
        from PIL import Image

        png = Path(td) / "src.png"
        with Image.open(src) as im:
            im.convert("RGB").save(png)
        uploaded = client.upload_image(png, name=f"pf_edit_{uuid.uuid4().hex[:8]}.png")

        wf = build_edit_workflow(
            image_name=uploaded,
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
            say(f"  queued on the engine ({pid[:8]}) — {d['steps']} steps")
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
            raise ComfyError("the edit produced no image")
        info = imgs[0]
        raw = Path(td) / info["filename"]
        client.download_image(
            filename=info["filename"],
            subfolder=info.get("subfolder", ""),
            folder_type=info.get("type", "output"),
            dest=raw,
        )

        # Save where every other render goes: day / character / json
        smeta = _source_meta(src)
        who = smeta.get("character_name") or (smeta.get("source_meta") or {}).get("character_name")
        day = datetime.now().strftime("%Y-%m-%d")
        outputs = Path(cfg["paths"]["outputs"])
        if not outputs.is_absolute():
            outputs = Path(cfg.get("_root") or ".") / outputs
        cdir, jdir = layout.ensure_dirs(outputs.resolve(), day, who)

        stem = f"{src.stem}__edit_{datetime.now().strftime('%H%M%S')}"
        out = layout.unique_path(cdir / f"{stem}.webp")
        try:
            from prompt_factory.export.webp import webp_from_cfg

            webp_from_cfg(raw, out, cfg)
        except Exception:
            shutil.copy2(raw, out.with_suffix(raw.suffix))
            out = out.with_suffix(raw.suffix)

        meta = {
            "kind": "qwen_image_edit",
            "created_at": _now(),
            "source": str(src),
            "instruction": instruction,
            "negative": negative or d["negative"],
            "seed": int(seed),
            "steps": int(steps if steps is not None else d["steps"]),
            "cfg": float(cfg_scale if cfg_scale is not None else d["cfg"]),
            "denoise": float(denoise if denoise is not None else d["denoise"]),
            "model": d["unet_name"],
            "clip": d["clip_name"],
            "vae": d["vae_name"],
            "lora": d["lora_name"],
            "comfy_prompt_id": pid,
            "character_name": who,
            "display_name": out.stem,
            "gallery_filename": out.name,
            # keep the original recipe so the gallery can still show it
            "source_meta": smeta or None,
        }
        mp = jdir / f"{out.stem}.json"
        mp.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")

    say(f"  done -> {out}")
    return {"ok": True, "out": str(out), "meta": str(mp),
            "source": str(src), "instruction": instruction}
