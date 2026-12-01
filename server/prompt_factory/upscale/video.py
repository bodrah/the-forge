"""Make a finished video bigger with the ESRGAN model, not with blur.

Why chunks: the upscaler holds every frame of a pass in VRAM at once, and it
works at the model's native 4x before we scale down to the target. A 6 second
clip is about 10 GB; a 60 second movie would be ~76 GB and cannot fit at any
setting. So we cut the video into frame-sized bites, grow each one, and join
them back with ffmpeg. Audio is copied from the original at the end, untouched.

Why "before joining": storyboard movies are stitched from clips. Growing each
clip first keeps every pass small. Growing the finished movie does not.
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable

from prompt_factory.comfy.client import ComfyClient, ComfyError

Log = Callable[[str], None]

# What the image tab makes at 2:3. Used as the "same size as my pictures"
# target for ANY shape, by matching the pixel count and keeping the aspect.
IMAGE_TAB_W, IMAGE_TAB_H = 832, 1216
IMAGE_TAB_PIXELS = IMAGE_TAB_W * IMAGE_TAB_H

MODES = ("match", "2x", "4x")

# Where the image engine writes. Its per-pass chunk copies are deleted after
# each pass; only the joined result is worth keeping.
# Discovered per machine. This was hard-coded to one developer's home
# folder, so on any other computer the chunk cleanup silently found
# nothing and left every intermediate pass on disk.
def _comfy_output_root(cfg: dict | None = None) -> Path:
    from prompt_factory.model_roots import model_roots

    # Ask config first — it already names the install we talk to. Guessing from
    # model roots alone picked SwarmUI's output/ folder, which is not where
    # ComfyUI writes, and the chunk cleanup then found nothing.
    cdir = str(((cfg or {}).get("ltx") or {}).get("comfy_dir") or "").strip()
    if cdir:
        cand = Path(cdir).expanduser() / "output"
        if cand.is_dir():
            return cand
    for r in model_roots(cfg):
        base = r.parent
        cand = base / "output"
        if cand.is_dir() and (base / "comfy_extras").is_dir():
            return cand
    for r in model_roots(cfg):
        cand = r.parent / "output"
        if cand.is_dir():
            return cand
    return Path.home() / "ComfyUI" / "output"
_NEEDED_NODES = (
    "VHS_LoadVideoPath",
    "VHS_VideoCombine",
    "UpscaleModelLoader",
    "ImageUpscaleWithModel",
    "ImageScale",
)


def _even(n: float) -> int:
    """h264 refuses odd dimensions."""
    return max(2, int(round(n / 2.0)) * 2)


def target_size(w: int, h: int, mode: str = "match") -> tuple[int, int]:
    """Target width/height for a source of w x h.

    match — same pixel count as the image tab (832x1216), same shape as the
            source, so portrait, landscape and square all land sensibly.
            Never shrinks: a source already that big is left alone.
    2x/4x — plain multiples.
    """
    if mode == "2x":
        return _even(w * 2), _even(h * 2)
    if mode == "4x":
        return _even(w * 4), _even(h * 4)
    if w <= 0 or h <= 0:
        raise ValueError("bad source size")
    scale = math.sqrt(IMAGE_TAB_PIXELS / float(w * h))
    if scale <= 1.0:
        return _even(w), _even(h)
    return _even(w * scale), _even(h * scale)


def is_webp(path: str | Path) -> bool:
    """True for a WebP file, judged by its CONTENT, not its name.

    Names lie: a file can arrive with no extension at all, or with the wrong
    one. Since webp needs a completely different reader from every other
    format here, getting this wrong means a silent failure later, so the
    first twelve bytes decide it.
    """
    try:
        with open(path, "rb") as fh:
            head = fh.read(12)
    except OSError:
        return False
    return head[:4] == b"RIFF" and head[8:12] == b"WEBP"


def _probe_webp(path: Path) -> dict[str, Any]:
    """Animated WebP, read with PIL.

    ffprobe reports 0x0 and one frame for animated webp, which made every
    grow look like "already that size". PIL reads the animation properly.
    """
    from PIL import Image

    with Image.open(path) as im:
        frames = int(getattr(im, "n_frames", 1) or 1)
        w, h = im.size
        # Per-frame delay in ms; webp files often omit it.
        delay = 0
        try:
            im.seek(0)
            delay = int(im.info.get("duration") or 0)
        except Exception:  # noqa: BLE001
            delay = 0
    fps = (1000.0 / delay) if delay > 0 else 24.0
    return {"width": int(w), "height": int(h), "fps": round(fps, 6),
            "frames": max(1, frames), "has_audio": False}


def probe(path: str | Path) -> dict[str, Any]:
    """width, height, fps, frames, has_audio for a video file."""
    p = Path(path)
    if is_webp(p):
        return _probe_webp(p)
    ffprobe = shutil.which("ffprobe") or "ffprobe"
    out = subprocess.run(
        [ffprobe, "-v", "error", "-print_format", "json",
         "-show_streams", "-show_format", str(path)],
        capture_output=True, text=True, timeout=120,
    )
    if out.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {out.stderr.strip()[:300]}")
    data = json.loads(out.stdout or "{}")
    streams = data.get("streams") or []
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not v:
        raise RuntimeError(f"no video stream in {path}")
    num, _, den = str(v.get("r_frame_rate") or "30/1").partition("/")
    try:
        fps = float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        fps = 30.0
    frames = int(v.get("nb_frames") or 0)
    if not frames:
        dur = float(v.get("duration") or data.get("format", {}).get("duration") or 0)
        frames = int(round(dur * fps))
    return {
        "width": int(v.get("width") or 0),
        "height": int(v.get("height") or 0),
        "fps": round(fps, 6),
        "frames": max(1, frames),
        "has_audio": any(s.get("codec_type") == "audio" for s in streams),
    }


def frames_per_chunk(w: int, h: int, budget_gb: float = 8.0) -> int:
    """How many frames fit in one pass.

    The model works at 4x native before the scale-down, so one frame costs
    (4w x 4h) pixels x 3 channels x 4 bytes. The 2.5 factor covers the input
    batch, the scaled output and the model's own working buffers.
    """
    per_frame = (4 * max(1, w)) * (4 * max(1, h)) * 3 * 4 * 2.5
    n = int((budget_gb * 1024 ** 3) / per_frame)
    return max(4, min(600, n))


def _build_chunk_workflow(
    *, video: str, skip: int, cap: int, model: str,
    tw: int, th: int, fps: float, prefix: str,
) -> dict[str, Any]:
    return {
        "1": {"class_type": "VHS_LoadVideoPath", "inputs": {
            "video": video,
            "force_rate": 0,
            "custom_width": 0,
            "custom_height": 0,
            "frame_load_cap": int(cap),
            "skip_first_frames": int(skip),
            "select_every_nth": 1,
            # "None" is essential: the default AnimateDiff format would resize
            # the frames to 512x512 behind our back.
            "format": "None",
        }},
        "2": {"class_type": "UpscaleModelLoader", "inputs": {"model_name": model}},
        "3": {"class_type": "ImageUpscaleWithModel",
              "inputs": {"upscale_model": ["2", 0], "image": ["1", 0]}},
        "4": {"class_type": "ImageScale", "inputs": {
            "image": ["3", 0], "upscale_method": "lanczos",
            "width": int(tw), "height": int(th), "crop": "disabled",
        }},
        # Audio is NOT passed here — it is copied from the original at the end,
        # so joined chunks cannot drift out of sync.
        "5": {"class_type": "VHS_VideoCombine", "inputs": {
            "images": ["4", 0],
            "frame_rate": float(fps),
            "loop_count": 0,
            "filename_prefix": prefix,
            "format": "video/h264-mp4",
            "pingpong": False,
            "save_output": True,
            "pix_fmt": "yuv420p",
            "crf": 17,
            "save_metadata": False,
            "trim_to_audio": False,
        }},
    }


def _webp_to_mp4(src: Path, dest: Path, fps: float, log: Log) -> Path:
    """Animated WebP → mp4, so the frame loader can read it.

    ffmpeg CANNOT decode animated webp (its webp decoder fails on the first
    frame — verified, not assumed). PIL can, so the frames come out through
    PIL and ffmpeg only does the encoding.
    """
    from PIL import Image, ImageSequence

    frames_dir = dest.parent / "webp_frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    n = 0
    with Image.open(src) as im:
        for i, frame in enumerate(ImageSequence.Iterator(im)):
            frame.convert("RGB").save(frames_dir / f"f{i:05d}.png")
            n = i + 1
    if not n:
        raise RuntimeError(f"{src.name}: no frames in that webp")
    log(f"webp → mp4: {n} frames pulled out")
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    r = subprocess.run(
        [ffmpeg, "-y", "-framerate", str(fps), "-i", str(frames_dir / "f%05d.png"),
         "-pix_fmt", "yuv420p", "-c:v", "libx264", "-crf", "12", str(dest)],
        capture_output=True, text=True, timeout=1800,
    )
    shutil.rmtree(frames_dir, ignore_errors=True)
    if r.returncode != 0 or not dest.is_file():
        raise RuntimeError(f"webp convert failed: {r.stderr.strip()[-300:]}")
    return dest


def _drop_engine_chunk(client: ComfyClient, out: dict[str, str], log: Log) -> None:
    """Delete the engine's own copy of a finished chunk.

    We already downloaded it. Keeping it doubles the disk cost of every grow
    and puts scratch files in the on-disk video list. The poster PNG the
    combiner writes alongside goes too. Best effort — a failure here must
    never fail the grow.
    """
    try:
        base = Path(_comfy_output_root()) / (out.get("subfolder") or "")
        stem = Path(out["filename"]).stem
        for f in base.glob(stem + ".*"):
            try:
                f.unlink()
            except OSError:
                pass
    except Exception as e:  # noqa: BLE001
        log(f"chunk cleanup warn: {e}")


def _concat(parts: list[Path], dest: Path) -> None:
    """Join chunk files without re-encoding."""
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    listing = dest.parent / "chunks.txt"
    # ABSOLUTE paths: ffmpeg resolves list entries relative to the list file.
    listing.write_text(
        "".join(f"file '{p.resolve().as_posix()}'\n" for p in parts),
        encoding="utf-8",
    )
    r = subprocess.run(
        [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(listing),
         "-c", "copy", str(dest)],
        capture_output=True, text=True, timeout=1800,
    )
    if r.returncode != 0:
        raise RuntimeError(f"join failed: {r.stderr.strip()[-400:]}")


def _remux_audio(video_only: Path, original: Path, dest: Path) -> None:
    """Put the original soundtrack back on the grown picture."""
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    r = subprocess.run(
        [ffmpeg, "-y", "-i", str(video_only), "-i", str(original),
         "-map", "0:v:0", "-map", "1:a:0", "-c", "copy", "-shortest", str(dest)],
        capture_output=True, text=True, timeout=1800,
    )
    if r.returncode != 0:
        raise RuntimeError(f"audio remux failed: {r.stderr.strip()[-400:]}")


def upscale_video(
    cfg: dict,
    source: str | Path,
    dest: str | Path | None = None,
    *,
    mode: str = "match",
    model_name: str | None = None,
    budget_gb: float | None = None,
    log: Log = lambda _m: None,
    cancelled: Callable[[], bool] = lambda: False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Grow one video. Returns {ok, out, from, to, chunks}.

    dest defaults to "<name>_grown.mp4" beside the source.
    """
    src = Path(source).resolve()
    if not src.is_file():
        raise FileNotFoundError(str(source))
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")

    info = probe(src)
    w, h = info["width"], info["height"]
    tw, th = target_size(w, h, mode)
    out_path = Path(dest).resolve() if dest else src.with_name(f"{src.stem}_grown.mp4")

    if tw == w and th == h:
        raise ValueError(f"{src.name} is already {w}x{h} — nothing to grow")

    ucfg = ((cfg or {}).get("upscale") or {})
    model = model_name or str(ucfg.get("model") or "4x-UltraSharp.pth")
    budget = float(budget_gb if budget_gb is not None else ucfg.get("vram_budget_gb", 8.0))
    per_chunk = frames_per_chunk(w, h, budget)
    n_chunks = max(1, math.ceil(info["frames"] / per_chunk))

    if dry_run:
        return {"ok": True, "dry_run": True, "from": f"{w}x{h}", "to": f"{tw}x{th}",
                "frames": info["frames"], "chunks": n_chunks, "out": str(out_path)}

    url = (cfg.get("paths", {}) or {}).get("comfy_url", "http://127.0.0.1:7823")
    client = ComfyClient(url)
    if not client.alive():
        raise ComfyError(f"ComfyUI offline at {url}")
    for node in _NEEDED_NODES:
        if not client.has_node(node):
            raise ComfyError(f"ComfyUI is missing {node} — cannot grow video")

    log(f"{src.name}: {w}x{h} -> {tw}x{th}, {info['frames']} frames, "
        f"{n_chunks} pass(es) of up to {per_chunk}")
    # An image model still loaded is what makes this run out of memory.
    client.free_memory(unload_models=True)

    work = Path(tempfile.mkdtemp(prefix="pf_grow_", dir=str(out_path.parent)))
    parts: list[Path] = []
    try:
        # A webp carries no sound, so a grown webp came out silent. The same
        # render usually wrote an mp4 twin next to it that DOES have audio —
        # borrow it rather than losing the soundtrack.
        audio_from = src
        if is_webp(src):
            twin = src.with_suffix(".mp4")
            if twin.is_file():
                try:
                    if probe(twin).get("has_audio"):
                        audio_from = twin
                        info["has_audio"] = True
                        log(f"sound will come from {twin.name}")
                except Exception:  # noqa: BLE001
                    pass
            src = _webp_to_mp4(src, work / "source.mp4", info["fps"], log)

        for i in range(n_chunks):
            if cancelled():
                raise RuntimeError("cancelled")
            skip = i * per_chunk
            wf = _build_chunk_workflow(
                video=src.as_posix(), skip=skip, cap=per_chunk, model=model,
                tw=tw, th=th, fps=info["fps"], prefix=f"pf_grow/{src.stem}_p{i:03d}",
            )
            pid = client.queue_prompt(wf)
            hist = client.wait_history(pid, timeout=float(ucfg.get("timeout_sec", 3600)))
            outs = client.collect_output_images(hist)
            vids = [o for o in outs if o["filename"].lower().endswith((".mp4", ".mkv", ".webm"))]
            if not vids:
                raise ComfyError(f"pass {i + 1}/{n_chunks} produced no video")
            part = work / f"p{i:03d}.mp4"
            client.download_image(
                filename=vids[-1]["filename"], subfolder=vids[-1].get("subfolder", ""),
                folder_type=vids[-1].get("type", "output"), dest=part,
            )
            parts.append(part)
            # The engine keeps its own copy of every chunk (and a poster PNG).
            # They are scratch: the joined file is what matters. Left alone
            # they pile up in ComfyUI's output folder and clutter every list.
            _drop_engine_chunk(client, vids[-1], log)
            log(f"pass {i + 1}/{n_chunks} done")

        joined = work / "joined.mp4" if len(parts) > 1 else parts[0]
        if len(parts) > 1:
            _concat(parts, joined)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if info["has_audio"]:
            _remux_audio(joined, audio_from, out_path)
        else:
            shutil.copy2(joined, out_path)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    size_mb = round(out_path.stat().st_size / 1024 ** 2, 1)
    log(f"grown: {out_path.name} ({tw}x{th}, {size_mb} MB)")
    return {"ok": True, "out": str(out_path), "from": f"{w}x{h}", "to": f"{tw}x{th}",
            "chunks": n_chunks, "size_mb": size_mb, "model": model}
