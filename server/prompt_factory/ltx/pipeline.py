"""LTX 2.3 I2V → animated WebP (dry-run placeholder; live Comfy Master UI graph)."""
from __future__ import annotations

import json
import random
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from prompt_factory.character.pack import load_pack
from prompt_factory.gallery.naming import build_gallery_stem, category_label
from prompt_factory.ltx.loras import build_ltx_lora_stack, to_dasiwa_loader_json


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class LtxJobResult:
    source: str
    pretty: str
    out_path: Path | None
    meta_path: Path | None
    dry_run: bool
    loras: list[dict[str, Any]] = field(default_factory=list)
    vision_prompt: str = ""
    error: str | None = None
    prompt_id: str | None = None


def _ltx_cfg(cfg: dict) -> dict:
    return cfg.get("ltx") or {}


def _out_dir(cfg: dict, run_id: str) -> Path:
    p = Path(cfg["paths"]["outputs"]) / run_id / "ltx"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _load_source_meta(path: Path) -> dict[str, Any]:
    js = path.with_suffix(".json")
    if js.is_file():
        try:
            return json.loads(js.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


# Re-export — implementation in vision_prompt.py
from prompt_factory.ltx.vision_prompt import build_vision_motion_prompt  # noqa: E402


def make_placeholder_animated_webp(
    source: Path,
    dest: Path,
    *,
    frames: int = 12,
    fps: float = 12.0,
    max_width: int = 768,
    quality: int = 80,
) -> Path:
    """
    Dry-run / fallback: short animated WebP by oscillating the still slightly.
    Not real LTX — for pipeline/UI trial only.
    """
    import math
    from PIL import Image, ImageChops, ImageDraw, ImageEnhance

    dest.parent.mkdir(parents=True, exist_ok=True)
    raw = Image.open(source).convert("RGBA")
    # Tiny dry-run stills (solid placeholders) get a readable canvas so animation is visible
    if source.stat().st_size < 512 or min(raw.size) < 64:
        canvas = Image.new("RGBA", (max(512, raw.width), max(288, raw.height)), (28, 32, 48, 255))
        thumb = raw.copy()
        thumb.thumbnail((canvas.width // 2, canvas.height - 40), Image.Resampling.NEAREST)
        ox = (canvas.width - thumb.width) // 2
        oy = (canvas.height - thumb.height) // 2
        canvas.paste(thumb, (ox, oy), thumb if thumb.mode == "RGBA" else None)
        d0 = ImageDraw.Draw(canvas)
        d0.rectangle([8, 8, canvas.width - 8, 32], fill=(20, 24, 36, 220))
        d0.text((14, 12), f"LTX dry-run · {source.name}", fill=(200, 210, 230, 255))
        img = canvas
    else:
        img = raw

    w, h = img.size
    if w > max_width:
        nh = int(h * (max_width / w))
        img = img.resize((max_width, max(1, nh)), Image.Resampling.LANCZOS)
        w, h = img.size

    n = max(4, min(int(frames), 24))
    seq = []
    for i in range(n):
        factor = 0.88 + 0.12 * (0.5 + 0.5 * math.sin(i / n * 6.283185))
        frame = ImageEnhance.Brightness(img).enhance(factor)
        # multi-pixel pan so encoders keep distinct frames
        ox = int(6 * math.sin(i / n * 6.283185))
        oy = int(3 * math.cos(i / n * 6.283185))
        frame = ImageChops.offset(frame, ox, oy)
        rgb = frame.convert("RGB")
        draw = ImageDraw.Draw(rgb)
        # moving marker — guarantees frame uniqueness
        mx = 12 + int((w - 36) * (i / max(n - 1, 1)))
        draw.ellipse([mx, 10, mx + 14, 24], fill=(255, 70, 90))
        draw.rectangle([0, h - 18, w, h], fill=(0, 0, 0))
        draw.text((6, h - 16), f"dry-run frame {i + 1}/{n}", fill=(180, 190, 200))
        seq.append(rgb)

    duration_ms = max(40, int(1000 / max(fps, 1)))
    seq[0].save(
        dest,
        format="WEBP",
        save_all=True,
        append_images=seq[1:],
        duration=duration_ms,
        loop=0,
        quality=quality,
        method=4,
        minimize_size=False,
    )
    return dest


def enforce_size_budget(path: Path, max_mb: float = 10.0) -> dict[str, Any]:
    """If file too large, re-encode smaller (best-effort)."""
    max_bytes = int(max_mb * 1024 * 1024)
    size = path.stat().st_size
    info = {"path": str(path), "bytes": size, "ok": size <= max_bytes, "passes": 0}
    if size <= max_bytes:
        return info

    from PIL import Image

    # Prefer quality reduction over resolution scale so motion stays sharp longer.
    q = 90
    w_scale = 1.0
    for pass_i in range(6):
        im = Image.open(path)
        frames = []
        try:
            for i in range(getattr(im, "n_frames", 1)):
                im.seek(i)
                fr = im.convert("RGB")
                if w_scale < 0.999:
                    nw = max(64, int(fr.width * w_scale))
                    nh = max(64, int(fr.height * w_scale))
                    # keep 32-aligned for LTX-ish dimensions when possible
                    nw = max(64, (nw // 32) * 32)
                    nh = max(64, (nh // 32) * 32)
                    frames.append(fr.resize((nw, nh), Image.Resampling.LANCZOS))
                else:
                    frames.append(fr)
        except Exception:
            frames = [im.convert("RGB")]
        tmp = path.with_suffix(".tmp.webp")
        frames[0].save(
            tmp,
            format="WEBP",
            save_all=True,
            append_images=frames[1:] if len(frames) > 1 else [],
            duration=int(1000 / 12),
            loop=0,
            quality=q,
            method=4,
        )
        info["passes"] += 1
        if tmp.stat().st_size <= max_bytes:
            tmp.replace(path)
            info["bytes"] = path.stat().st_size
            info["ok"] = True
            info["reencode_quality"] = q
            info["reencode_scale"] = w_scale
            return info
        # first drops: quality only; then scale
        if pass_i < 3:
            q = max(55, q - 10)
        else:
            q = max(50, q - 5)
            w_scale *= 0.92
        tmp.unlink(missing_ok=True)

    info["bytes"] = path.stat().st_size
    info["ok"] = path.stat().st_size <= max_bytes
    return info


def resolve_anyvid_bat(cfg_bat: str | None = None) -> Path | None:
    """Locate anyVid2Awebp.bat / anyvif2webp.bat (config path, scripts/, PATH)."""
    import shutil

    candidates: list[Path] = []
    if cfg_bat:
        candidates.append(Path(cfg_bat))
    # package scripts/ next to prompt_factory/
    root = Path(__file__).resolve().parents[2]
    candidates.extend(
        [
            root / "scripts" / "anyVid2Awebp.bat",
            root / "scripts" / "anyvif2webp.bat",
        ]
    )
    for name in ("anyVid2Awebp.bat", "anyvif2webp.bat"):
        which = shutil.which(name)
        if which:
            candidates.append(Path(which))
    for p in candidates:
        if p and p.is_file():
            return p
    return None


def ensure_mp4_h265_audio_track(mp4: Path) -> dict[str, Any]:
    """
    Ensure the delivery MP4 has an audio stream (silent AAC if missing).

    VHS HEVC encode is often video-only; many players/uploaders expect a real
    A/V MP4. Does not invent LTX speech — silence only unless audio already present.
    """
    import shutil
    import subprocess
    import tempfile

    mp4 = Path(mp4)
    info: dict[str, Any] = {"path": str(mp4), "had_audio": False, "muxed_silent": False}
    if not mp4.is_file():
        info["ok"] = False
        info["error"] = "mp4 missing"
        return info

    ffprobe = shutil.which("ffprobe") or "ffprobe"
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    try:
        probe = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-select_streams",
                "a",
                "-show_entries",
                "stream=codec_type",
                "-of",
                "csv=p=0",
                str(mp4),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if "audio" in (probe.stdout or "").lower():
            info["had_audio"] = True
            info["ok"] = True
            return info
    except Exception as e:
        info["probe_error"] = str(e)

    # Mux silent stereo AAC, copy video (works for h265 in mp4)
    # NOTE: mkstemp() opens the file — close the fd immediately, or Windows keeps
    # a handle open and the unlink/replace below fails with WinError 32.
    import os as _os

    _fd, _tmp_path = tempfile.mkstemp(suffix=".mp4", prefix="pf_av_")
    _os.close(_fd)
    tmp = Path(_tmp_path)
    try:
        tmp.unlink(missing_ok=True)
        cmd = [
            ffmpeg,
            "-y",
            "-i",
            str(mp4),
            "-f",
            "lavfi",
            "-i",
            "anullsrc=channel_layout=stereo:sample_rate=44100",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-shortest",
            "-movflags",
            "+faststart",
            str(tmp),
        ]
        subprocess.run(cmd, check=True, capture_output=True, timeout=600)
        tmp.replace(mp4)
        info["muxed_silent"] = True
        info["ok"] = True
    except FileNotFoundError:
        info["ok"] = False
        info["error"] = "ffmpeg not found — cannot mux silent audio"
    except Exception as e:
        info["ok"] = False
        info["error"] = str(e)[:300]
        tmp.unlink(missing_ok=True)
    return info


def convert_mp4_to_webp_via_bat(
    mp4: Path,
    dest_webp: Path,
    *,
    bat_path: Path | None = None,
    max_bytes: int = 4 * 1024 * 1024,
) -> dict[str, Any]:
    """Call scripts/anyVid2Awebp.bat (or anyvif2webp.bat) for a single file."""
    import os
    import subprocess

    mp4 = Path(mp4)
    dest_webp = Path(dest_webp)
    dest_webp.parent.mkdir(parents=True, exist_ok=True)
    bat = bat_path or resolve_anyvid_bat()
    info: dict[str, Any] = {
        "source_mp4": str(mp4),
        "webp": str(dest_webp),
        "method": "bat",
        "bat": str(bat) if bat else None,
        "ok": False,
    }
    if not bat:
        info["error"] = "anyVid2Awebp.bat not found"
        return info
    env = os.environ.copy()
    env["PF_ANYVID_NOPAUSE"] = "1"
    try:
        r = subprocess.run(
            ["cmd.exe", "/c", str(bat), str(mp4), str(dest_webp)],
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
            env=env,
        )
        info["returncode"] = r.returncode
        info["stdout"] = (r.stdout or "")[-500:]
        if dest_webp.is_file() and dest_webp.stat().st_size > 0:
            info["bytes"] = dest_webp.stat().st_size
            info["ok"] = dest_webp.stat().st_size <= max_bytes or dest_webp.stat().st_size > 0
            if dest_webp.stat().st_size > max_bytes:
                info["note"] = "webp over max_bytes (bat lowest quality)"
            return info
        info["error"] = (r.stderr or r.stdout or "bat produced no webp")[:400]
    except Exception as e:
        info["error"] = str(e)[:300]
    return info


def convert_mp4_to_webp_anyvid(
    mp4: Path,
    dest_webp: Path,
    *,
    max_bytes: int = 4 * 1024 * 1024,
    max_w: int = 800,
    max_h: int = 450,
    skip_alt_frames: bool = False,
    allow_frame_skip: bool = True,
    start_q: int = 75,
    start_fps: int | None = None,
    method: str = "python",
    bat_path: str | Path | None = None,
) -> dict[str, Any]:
    """
    Dual-delivery step 2: MP4 → animated WebP (anyVid2Awebp / anyvif2webp).

    method:
      - python (default): ffmpeg libwebp ladder; preserves wall-clock duration
      - bat: call scripts/anyVid2Awebp.bat (or anyvif2webp.bat)
      - auto: try bat if present, else python

    skip_alt_frames: start with half-frame select (usually leave False).
    allow_frame_skip: if False, never enable select/skip ladder as last-resort size cut.
    """
    import shutil
    import subprocess

    method_l = (method or "python").strip().lower()
    bat = resolve_anyvid_bat(str(bat_path) if bat_path else None)
    if method_l in ("bat", "anyvid", "anyvif", "anyvid2awebp"):
        return convert_mp4_to_webp_via_bat(
            mp4, dest_webp, bat_path=bat, max_bytes=max_bytes
        )
    if method_l == "auto" and bat is not None:
        info = convert_mp4_to_webp_via_bat(
            mp4, dest_webp, bat_path=bat, max_bytes=max_bytes
        )
        if info.get("ok"):
            return info
        # fall through to python

    mp4 = Path(mp4)
    dest_webp = Path(dest_webp)
    dest_webp.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"

    # Probe source fps so we don't accidentally speed-ramp the webp
    src_fps = 24.0
    try:
        probe = subprocess.run(
            [
                shutil.which("ffprobe") or "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=r_frame_rate,avg_frame_rate",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(mp4),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        for line in (probe.stdout or "").splitlines():
            line = line.strip()
            if not line or "/" not in line:
                continue
            try:
                a, b = line.split("/", 1)
                val = float(a) / float(b) if float(b) else float(a)
                if 1.0 <= val <= 120.0:
                    src_fps = val
                    break
            except ValueError:
                continue
    except Exception:
        pass

    q = int(start_q)
    # Match source timing by default (24 → 24); only lower for size budget
    fps = int(start_fps) if start_fps is not None else max(8, int(round(src_fps)))
    do_skip = bool(skip_alt_frames)
    info: dict[str, Any] = {
        "source_mp4": str(mp4),
        "webp": str(dest_webp),
        "ok": False,
        "passes": 0,
        "source_fps": src_fps,
        "method": "python",
    }

    def _vf(fps_v: int, skip: bool) -> str:
        parts = [
            f"scale='min({max_w},iw)':'min({max_h},ih)':force_original_aspect_ratio=decrease:force_divisible_by=2"
        ]
        if skip:
            # Keep wall-clock duration: half the frames, each lasting 2× as long
            parts.append("select='not(mod(n\\,2))'")
            parts.append("setpts=2*PTS")
        # fps filter keeps duration; only changes frame density
        parts.append(f"fps=fps={fps_v}")
        return ",".join(parts)

    for _ in range(14):
        info["passes"] += 1
        vf = _vf(fps, do_skip)
        cmd = [
            ffmpeg,
            "-y",
            "-i",
            str(mp4),
            "-vcodec",
            "libwebp",
            "-filter:v",
            vf,
            "-lossless",
            "0",
            "-compression_level",
            "6",
            "-q:v",
            str(q),
            "-loop",
            "0",
            "-preset",
            "default",
            "-an",
            "-vsync",
            "0",
            str(dest_webp),
        ]
        try:
            subprocess.run(
                cmd,
                check=True,
                capture_output=True,
                timeout=600,
            )
        except FileNotFoundError as e:
            raise RuntimeError(
                "ffmpeg not found on PATH — required for anyVid2Awebp conversion"
            ) from e
        except subprocess.CalledProcessError as e:
            err = (e.stderr or b"").decode("utf-8", errors="replace")[:400]
            raise RuntimeError(f"ffmpeg webp convert failed: {err}") from e

        size = dest_webp.stat().st_size if dest_webp.is_file() else 0
        info["bytes"] = size
        info["quality"] = q
        info["fps"] = fps
        info["skip_alt_frames"] = do_skip
        if size and size <= max_bytes:
            info["ok"] = True
            return info
        # Size ladder: quality → fps → (optional) half-frames with 2× duration
        if q > 10:
            q = max(10, q - 10)
        elif fps > 10:
            fps = max(10, fps - 2)
            q = int(start_q)
        elif allow_frame_skip and not do_skip:
            do_skip = True  # last resort for size; duration still preserved via setpts=2*PTS
            q = int(start_q)
            fps = max(10, int(round(src_fps / 2)))
        else:
            info["ok"] = False
            info["note"] = (
                "could not fit under max_bytes"
                + (" (frame skip disabled)" if not allow_frame_skip else "")
            )
            return info
    return info


def _prepare_upload_png(source: Path, tmp_dir: Path) -> Path:
    """Comfy LoadImage is happiest with PNG; convert webp/etc."""
    from PIL import Image

    dest = tmp_dir / f"pf_ltx_{uuid.uuid4().hex[:10]}.png"
    img = Image.open(source)
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGBA")
    img.save(dest, format="PNG")
    return dest


def _run_live_comfy_ltx(
    cfg: dict,
    *,
    source: Path,
    out_webp: Path,
    vision_prompt: str,
    stack,
    seed: int,
    pretty: str,
    progress: Callable[[str], None],
) -> dict[str, Any]:
    """Upload still → queue LTX graph → download HEVC MP4 (9in1) or WebP (master)."""
    from prompt_factory.comfy.client import ComfyClient, ComfyError
    from prompt_factory.comfy.discover import ensure_comfy_url
    from prompt_factory.ltx.hardware import apply_hw_profile_to_ltx_cfg
    from prompt_factory.ltx.workflow import workflow_from_cfg
    from prompt_factory.vram import comfy_free_memory, policy_for_vram

    # VRAM-aware overrides (quant / max long / length / post_scale / VAE tiles)
    cfg, hw = apply_hw_profile_to_ltx_cfg(cfg)
    progress(
        f"LTX hw profile {hw.tier_id} (~{hw.vram_gb:.0f}GB): "
        f"unet={hw.selected_unet or '?'} quant={hw.selected_quant or '?'} "
        f"max_long={hw.max_long_side} len={hw.length} post_scale={hw.post_scale}"
    )
    for n in hw.notes[:3]:
        progress(f"  · {n}")

    ltx = _ltx_cfg(cfg)
    i2v = ltx.get("i2v") or {}
    out_cfg = ltx.get("output") or {}
    pipeline = str(i2v.get("pipeline") or out_cfg.get("pipeline") or "validated").lower()
    is_validated = pipeline in ("validated", "standalone", "7999")
    is_nine = is_validated or pipeline in ("ninein1", "9in1", "distilled", "hevc", "mp4")
    if is_validated:
        # Validated 2026-08-12 recipe: LTX goes DIRECTLY to the standalone
        # ComfyUI (torch/ROCm 7.10) — never SwarmUI's backend.
        url = str(ltx.get("comfy_url") or "http://127.0.0.1:7999")
        client = ComfyClient(url)
        if not client.alive():
            progress(f"LTX ComfyUI offline at {url} — auto-starting…")
            _autostart_ltx_comfy(ltx, progress)
            client = ComfyClient(url)
        if not client.alive():
            raise ComfyError(
                f"LTX ComfyUI offline at {url} and auto-start failed — see "
                f"Documents/ltx-work/README.md for the launch command"
            )
    else:
        try:
            heal = ensure_comfy_url(cfg, persist=True)
            if heal.get("healed"):
                progress(
                    f"Comfy port self-healed: {heal.get('previous')} → {heal.get('url')}"
                )
            if heal.get("url"):
                cfg.setdefault("paths", {})["comfy_url"] = heal["url"]
        except Exception:
            pass
        url = cfg["paths"].get("comfy_url", "http://127.0.0.1:8188")
        client = ComfyClient(url)
        if not client.alive():
            raise ComfyError(f"ComfyUI offline at {url}")

    # 9in1 uses LoraLoaderModelOnly chain; master prefers DaSiWa when present
    if is_validated:
        # Template has everything baked (GGUF model, LoRA stack, fp32 tiled
        # decode). Only sanity-check the two make-or-break node classes.
        for req in ("UnetLoaderGGUF", "LTXVSpatioTemporalTiledVAEDecode"):
            if not client.has_node(req):
                raise ComfyError(
                    f"LTX ComfyUI at {url} missing node {req} — wrong server?"
                )
    use_dasiwa = False if is_nine else True
    if stack and use_dasiwa and not client.has_node("DaSiWa_LTX2LoraLoader"):
        progress("DaSiWa_LTX2LoraLoader missing — using LoraLoaderModelOnly chain")
        use_dasiwa = False
    if is_nine and i2v.get("use_dasiwa_loader"):
        use_dasiwa = bool(client.has_node("DaSiWa_LTX2LoraLoader"))

    # Image-condition node: Lightricks pack preferred; core Inplace is drop-in.
    i2v_cond_node = None
    required: tuple[str, ...] = ()
    if is_validated:
        pass  # template is self-contained; sanity check already done above
    elif is_nine:
        if client.has_node("LTXVImgToVideoConditionOnly"):
            i2v_cond_node = "LTXVImgToVideoConditionOnly"
        elif client.has_node("LTXVImgToVideoInplace"):
            i2v_cond_node = "LTXVImgToVideoInplace"
            progress("LTXVImgToVideoConditionOnly missing — using core LTXVImgToVideoInplace")
        required = (
            "UnetLoaderGGUF",
            "DualCLIPLoader",
            "EmptyLTXVLatentVideo",
            "LTXVConditioning",
            "LTXVPreprocess",
            "CFGGuider",
            "KSamplerSelect",
            "ManualSigmas",
            "RandomNoise",
            "SamplerCustomAdvanced",
            "VAEDecodeTiled",
            "VHS_VideoCombine",
        )
    else:
        required = (
            "UnetLoaderGGUF",
            "DualCLIPLoader",
            "LTXVImgToVideo",
            "LTXVConditioning",
            "LTXVPreprocess",
            "ModelSamplingLTXV",
            "SaveAnimatedWEBP",
        )
    for req in required:
        if not client.has_node(req):
            raise ComfyError(
                f"Comfy missing node class {req} — install ComfyUI-GGUF / LTXVideo / "
                f"VideoHelperSuite / core extras"
            )
    if is_nine and not is_validated and not i2v_cond_node:
        raise ComfyError(
            "Comfy missing LTXVImgToVideoConditionOnly and LTXVImgToVideoInplace — "
            "update ComfyUI-LTXVideo or enable core LTX extras"
        )

    # Default: use source still resolution (Illustrious 832×1216 etc.).
    # Only downscale if max_long_side is set. Never force landscape 832×480.
    fit_mode = str(i2v.get("fit_mode") or "match_source").lower()
    target_w = int(i2v.get("width", 832))
    target_h = int(i2v.get("height", 1216 if is_nine else 480))
    if is_validated:
        # Exact validated sizes only — a source-matched size can exceed the
        # decoder's proven envelope and wedge the server. Center-crop to target.
        fit_mode = "cover"
        target_w = int(i2v.get("width", 512))
        target_h = int(i2v.get("height", 320))
        i2v = dict(i2v)
        i2v["max_long_side"] = None
    max_long = i2v.get("max_long_side")
    if max_long in (None, "", 0, "0", "null"):
        max_long_side = None
    else:
        max_long_side = int(max_long)

    with tempfile.TemporaryDirectory(prefix="pf_ltx_up_") as td:
        from prompt_factory.ltx.image_fit import fit_still_for_ltx

        fit_png = Path(td) / f"ltx_fit_{uuid.uuid4().hex[:10]}.png"
        fit_info = fit_still_for_ltx(
            source,
            fit_png,
            target_w=target_w,
            target_h=target_h,
            fit_mode=fit_mode,
            pad_color=tuple(i2v.get("pad_color") or (0, 0, 0)),
            max_long_side=max_long_side,
        )
        tw, th = int(fit_info["width"]), int(fit_info["height"])
        progress(
            f"fit still {fit_info.get('source_size')} → {tw}x{th} "
            f"mode={fit_info.get('fit_mode')} pipeline={pipeline}"
        )
        progress(f"upload {fit_png.name} → Comfy…")
        image_name = client.upload_image(fit_png)

    if is_nine:
        prefix = str(out_cfg.get("filename_prefix") or "VIDEO/LTX/img2vid")
        # keep per-job uniqueness in prefix
        prefix = f"{prefix.rstrip('/')}/{pretty}"[:180]
    else:
        prefix = f"ltx_i2v/{pretty}"[:180]

    if is_validated:
        from prompt_factory.ltx.workflow import (
            build_ltx_validated_workflow,
            ltx_variant_overrides,
        )

        # Free ALL prompt-writer VRAM before the video model loads: stop the
        # fallback Gemma llama-server AND gracefully unload the Ollama prompt
        # model (muse), WAITING until it is actually out of VRAM.
        _free_prompt_llms(cfg, ltx, progress)

        seconds = int(i2v.get("duration_sec") or 5)
        var_model, var_cfg = ltx_variant_overrides(ltx)
        if var_model:
            progress(f"SFW variant: {var_model} @ cfg {var_cfg}")
        wf = build_ltx_validated_workflow(
            image_name=image_name,
            positive=vision_prompt,
            negative=str(ltx.get("negative") or "") or None,
            width=tw,
            height=th,
            seconds=seconds,
            seed=seed,
            filename_prefix=prefix,
            temporal_x2=bool(i2v.get("temporal_x2")),
            model_name=var_model,
            cfg=var_cfg,
        )
    else:
        wf = workflow_from_cfg(
            cfg,
            image_name=image_name,
            positive=vision_prompt,
            loras=stack,
            seed=seed,
            filename_prefix=prefix,
            use_dasiwa_loader=use_dasiwa,
            width=tw,
            height=th,
            img_to_video_class=i2v_cond_node if is_nine else None,
        )
    timeout = float(i2v.get("timeout_sec") or (ltx.get("timeout_sec") or 1800))
    progress(
        f"queue LTX I2V [{pipeline}] seed={seed} ({tw}x{th} "
        f"len={i2v.get('length') or i2v.get('duration_sec')} "
        f"post_scale={i2v.get('post_scale')} unet={((ltx.get('model') or {}).get('comfy_name') or '')})…"
    )
    def _strip_ltx_audio(workflow: dict) -> bool:
        """Drop LTX's generated audio so the save is video-only. The audio
        reaches SaveVideo via CreateVideo's `audio` input — removing it (and
        cutting the empty-audio latent branch) yields a silent clip whose
        expensive video decode is still Comfy-cached, so the re-save is fast."""
        changed = False
        for n in workflow.values():
            if isinstance(n, dict) and n.get("class_type") == "CreateVideo":
                if (n.get("inputs") or {}).pop("audio", None) is not None:
                    changed = True
        return changed

    def _is_audio_encode_fail(err: Exception) -> bool:
        s = str(err).lower()
        return any(
            k in s for k in ("avcodec_send_frame", "nan/+-inf", "near) nan", "[aac]", "savevideo")
        )

    # Segmented live progress (shared board with t2v) — real step events
    from prompt_factory.ltx import progress as ltx_prog

    ltx_prog.begin("i2v", pretty)
    client.start_progress_listen(on_progress=ltx_prog.event)
    prompt_id = client.queue_prompt(wf)
    client.set_progress_prompt_id(prompt_id)
    ltx_prog.set_prompt_id(prompt_id)
    progress(f"waiting prompt_id={prompt_id} (timeout {timeout}s)…")
    try:
        hist = client.wait_history(prompt_id, timeout=timeout, poll=2.0)
    except ComfyError as e:
        # LTX's generated audio track sometimes decodes to NaN and kills the
        # AAC mux at save time — the VIDEO is fine. Retry once, video-only.
        if _is_audio_encode_fail(e) and _strip_ltx_audio(wf):
            progress("  audio track was NaN — re-saving video-only (video decode is cached)…")
            prompt_id = client.queue_prompt(wf)
            client.set_progress_prompt_id(prompt_id)
            hist = client.wait_history(prompt_id, timeout=timeout, poll=2.0)
        else:
            ltx_prog.finish(error=str(e)[:200])
            client.stop_progress_listen()
            raise
    except Exception as e:
        ltx_prog.finish(error=str(e)[:200])
        client.stop_progress_listen()
        raise
    client.stop_progress_listen()
    ltx_prog.finish()
    imgs = client.collect_output_images(hist)
    if not imgs:
        raise ComfyError(f"no images/gifs/videos in history for {prompt_id}")

    out_webp.parent.mkdir(parents=True, exist_ok=True)
    out_mp4: Path | None = None
    convert_info: dict[str, Any] | None = None
    budget: dict[str, Any]

    if is_nine:
        pick = next(
            (x for x in imgs if x["filename"].lower().endswith((".mp4", ".webm", ".mkv"))),
            None,
        )
        if not pick:
            # fallback: any output
            pick = imgs[0]
        out_mp4 = out_webp.with_suffix(".mp4")
        if not pick["filename"].lower().endswith(".mp4"):
            out_mp4 = out_webp.with_suffix(Path(pick["filename"]).suffix)
        progress(f"download {pick['filename']} → {out_mp4.name}")
        client.download_image(
            filename=pick["filename"],
            subfolder=pick.get("subfolder", ""),
            folder_type=pick.get("type", "output"),
            dest=out_mp4,
        )
        # Dual delivery defaults: keep H.265 MP4 (with audio track) + animated WebP
        keep_mp4 = out_cfg.get("keep_mp4", True) is not False
        audio_info: dict[str, Any] | None = None
        if out_cfg.get("ensure_audio_track", True) is not False:
            progress("ensure MP4 audio track (silent AAC if video-only HEVC)…")
            audio_info = ensure_mp4_h265_audio_track(out_mp4)
            if audio_info.get("muxed_silent"):
                progress("  muxed silent AAC into H.265 MP4")
            elif audio_info.get("had_audio"):
                progress("  MP4 already has audio")
            elif audio_info.get("error"):
                progress(f"  audio mux warn: {audio_info.get('error')}")

        # anyVid2Awebp / anyvif2webp → gallery animated webp
        webp_cfg = out_cfg.get("webp_convert") or {}
        if webp_cfg.get("enabled", True) is not False:
            conv_method = str(
                webp_cfg.get("method") or out_cfg.get("webp_method") or "auto"
            )
            progress(
                f"convert MP4 → animated WebP ({conv_method}: anyVid2Awebp / anyvif2webp)…"
            )
            fps_cfg = webp_cfg.get("fps", None)
            convert_info = convert_mp4_to_webp_anyvid(
                out_mp4,
                out_webp,
                max_bytes=int(
                    float(webp_cfg.get("max_mb", out_cfg.get("max_filesize_mb", 4)))
                    * 1024
                    * 1024
                ),
                max_w=int(webp_cfg.get("max_w", 800)),
                max_h=int(webp_cfg.get("max_h", 450)),
                skip_alt_frames=bool(webp_cfg.get("skip_alt_frames", False)),
                start_q=int(webp_cfg.get("quality", 80)),
                start_fps=int(fps_cfg) if fps_cfg not in (None, "", "null") else None,
                method=conv_method,
                bat_path=webp_cfg.get("bat"),
            )
            if not convert_info.get("ok") and conv_method in ("bat", "auto"):
                progress("  bat convert incomplete — retry python ladder…")
                convert_info = convert_mp4_to_webp_anyvid(
                    out_mp4,
                    out_webp,
                    max_bytes=int(
                        float(webp_cfg.get("max_mb", out_cfg.get("max_filesize_mb", 4)))
                        * 1024
                        * 1024
                    ),
                    max_w=int(webp_cfg.get("max_w", 800)),
                    max_h=int(webp_cfg.get("max_h", 450)),
                    skip_alt_frames=bool(webp_cfg.get("skip_alt_frames", False)),
                    start_q=int(webp_cfg.get("quality", 80)),
                    start_fps=int(fps_cfg) if fps_cfg not in (None, "", "null") else None,
                    method="python",
                )
            if convert_info is not None:
                convert_info["audio"] = audio_info
                convert_info["keep_mp4"] = keep_mp4
            if not keep_mp4 and out_mp4.is_file() and out_webp.is_file():
                try:
                    out_mp4.unlink()
                    out_mp4 = None  # type: ignore[assignment]
                except OSError:
                    pass
            budget = {
                "path": str(out_webp),
                "bytes": convert_info.get("bytes") or (
                    out_webp.stat().st_size if out_webp.is_file() else 0
                ),
                "ok": bool(convert_info.get("ok")),
                "passes": convert_info.get("passes", 0),
                "mp4_bytes": out_mp4.stat().st_size if out_mp4 and out_mp4.is_file() else 0,
                "dual": bool(out_mp4 and out_mp4.is_file() and out_webp.is_file()),
            }
        else:
            budget = {
                "path": str(out_mp4),
                "bytes": out_mp4.stat().st_size,
                "ok": True,
                "passes": 0,
                "audio": audio_info,
            }
    else:
        pick = next((x for x in imgs if x["filename"].lower().endswith(".webp")), imgs[0])
        client.download_image(
            filename=pick["filename"],
            subfolder=pick.get("subfolder", ""),
            folder_type=pick.get("type", "output"),
            dest=out_webp,
        )
        budget = enforce_size_budget(out_webp, float(out_cfg.get("max_filesize_mb", 10)))

    # Low-VRAM: free Comfy caches after each still
    if hw.force_model_unload or policy_for_vram(hw.vram_gb).force_model_unload:
        try:
            progress("free Comfy memory (hw / low-VRAM policy)…")
            comfy_free_memory(url)
        except Exception as e:
            progress(f"comfy free memory warn: {e}")

    return {
        "prompt_id": prompt_id,
        "comfy_filename": pick["filename"],
        "comfy_subfolder": pick.get("subfolder", ""),
        "filesize": budget,
        "use_dasiwa_loader": use_dasiwa,
        "seed": seed,
        "image_name": image_name,
        "fit": fit_info,
        "i2v_size": [tw, th],
        "pipeline": pipeline,
        "mp4": str(out_mp4) if out_mp4 else None,
        "webp_convert": convert_info,
        "hw_profile": hw.to_dict(),
    }


def run_ltx_job(
    cfg: dict,
    *,
    source_path: str | Path,
    run_id: str,
    conn=None,
    dry_run: bool = True,
    extra_lora_names: list[str] | None = None,
    seed: int | None = None,
    vision_prompt_override: str | None = None,
    refresh_vision: bool = False,
    progress: Callable[[str], None] | None = None,
) -> LtxJobResult:
    """
    One still → animated WebP.
    dry_run: vision template + placeholder animated webp + full meta (no Comfy).
    live: upload → Master UI LTX graph → download animated WebP (≤10s/10MB targets).
    vision_prompt_override: optional UI-edited / refreshed motion prompt.
    """
    log = progress or (lambda m: None)
    src = Path(source_path)
    if not src.is_file():
        return LtxJobResult(str(src), "", None, None, dry_run, error="source missing")

    meta_src = _load_source_meta(src)
    pack = {}
    try:
        pack = load_pack(cfg["paths"]["character_file"])
    except Exception:
        pass

    mut = meta_src.get("mutable") or {}
    pretty_base = build_gallery_stem(
        character_name=str(
            pack.get("display_name")
            or meta_src.get("character_name")
            or "Character"
        ),
        nsfw_level=str(mut.get("nsfw_level") or "sfw"),
        setting=str(mut.get("setting") or meta_src.get("setting") or src.stem),
    )
    # Unique suffix so multi-still batches from same job don't clobber
    uniq = ""
    jid = meta_src.get("job_id")
    if jid is not None and str(jid) != "":
        jid_s = str(jid)
        uniq += f"_{jid_s}" if jid_s.lower().startswith("j") else f"_j{jid_s}"
    if meta_src.get("seed") is not None:
        uniq += f"_s{meta_src['seed']}"
    if not uniq:
        parent = src.parent.name
        uniq = f"_{parent}_{src.stem}" if parent else f"_{src.stem}"
    pretty = f"{pretty_base}{uniq}"
    out_dir = _out_dir(cfg, run_id)
    # NEVER overwrite an earlier clip.
    #
    # The file name comes from the source still (character + setting + job id +
    # seed) and nothing else - not the prompt, not the time. So the same still
    # in the same run id always lands on the SAME path. Animating one still
    # three times with three different prompts left ONE file: each run silently
    # destroyed the last, and because the URL never changed the browser kept
    # showing the first video. "It used the old prompt" - it did not; the new
    # render was on disk, under an address the browser had already cached.
    # A version suffix keeps every take and gives each its own address.
    _base_pretty = pretty
    _take = 1
    while any((out_dir / f"{pretty}_anim{_ext}").exists()
              for _ext in (".webp", ".mp4", ".json")):
        _take += 1
        pretty = f"{_base_pretty}_take{_take}"
    out_webp = out_dir / f"{pretty}_anim.webp"
    out_json = out_dir / f"{pretty}_anim.json"

    stack = build_ltx_lora_stack(
        cfg, conn=conn, extra_names=extra_lora_names or []
    )
    # Resolve HW profile early so dry-run meta also shows planned settings
    from prompt_factory.ltx.hardware import apply_hw_profile_to_ltx_cfg

    cfg_hw, hw_prof = apply_hw_profile_to_ltx_cfg(cfg)
    ltx = _ltx_cfg(cfg_hw)
    i2v = ltx.get("i2v") or {}
    out_cfg = ltx.get("output") or {}
    job_seed = int(seed if seed is not None else (meta_src.get("seed") or random.randint(1, 2**31 - 1)))

    log(f"vision prompt for {src.name}…")
    if vision_prompt_override and str(vision_prompt_override).strip():
        vision_prompt = str(vision_prompt_override).strip()
        log("using UI / override vision prompt")
    else:
        vision_prompt = build_vision_motion_prompt(
            cfg,
            src,
            meta_src,
            dry_run=dry_run,
            refresh=refresh_vision,
        )

    job_meta: dict[str, Any] = {
        "kind": "ltx_i2v_animated_webp",
        "dry_run": dry_run,
        "created_at": _now(),
        "source": str(src.resolve()),
        "pretty": pretty,
        "seed": job_seed,
        "category": category_label(mut.get("nsfw_level")),
        "setting": mut.get("setting"),
        "character_name": pack.get("display_name"),
        "vision_prompt": vision_prompt,
        "negative": ltx.get("negative") or (
            "blurry, soft focus, out of focus, depth of field blur, motion blur, "
            "gaussian blur, low quality, morphing, distorted face, identity change, "
            "extra limbs, watermark, text, logo, jitter, oversaturated, "
            "mushy details, plastic skin"
        ),
        "loras": [s.to_dict() for s in stack],
        "dasiwa_loader_slots": to_dasiwa_loader_json(stack)[:3],
        "model": (ltx.get("model") or {}),
        "dual_clip": (ltx.get("dual_clip") or {}),
        "vae": (ltx.get("vae") or {}),
        "i2v": {
            "pipeline": i2v.get("pipeline", "ninein1"),
            "width": i2v.get("width", 832),
            "height": i2v.get("height", 1216),
            "length": i2v.get("length"),
            "duration_sec": i2v.get("duration_sec", 8),
            "frame_rate": i2v.get("frame_rate", 24),
            "duration_sec_est": (
                float(i2v["length"]) / float(i2v.get("frame_rate", 24) or 24)
                if i2v.get("length")
                else float(i2v.get("duration_sec", 8))
            ),
            "steps": i2v.get("steps"),
            "cfg": i2v.get("cfg", 1.0),
            "strength": i2v.get("strength", 0.7),
            "img_compression": i2v.get("img_compression", 18),
            "post_scale": i2v.get("post_scale", 1.5),
            "sampler_name": i2v.get("sampler_name", "euler"),
            "scheduler": i2v.get("scheduler"),
            "distilled_sigmas": i2v.get("distilled_sigmas"),
        },
        "output_targets": {
            "format": out_cfg.get("format", "video/h265-mp4"),
            "pix_fmt": out_cfg.get("pix_fmt", "yuv420p10le"),
            "crf": out_cfg.get("crf", 18),
            "max_duration_sec": out_cfg.get("max_duration_sec", 10),
            "max_filesize_mb": out_cfg.get("max_filesize_mb", 12),
            "fps": out_cfg.get("fps", 24),
            "quality": out_cfg.get("quality", 75),
            "webp_convert": out_cfg.get("webp_convert"),
        },
        "workflow_ui": ltx.get("workflow_ui"),
        "hw_profile": hw_prof.to_dict(),
    }

    try:
        if dry_run:
            frames = min(12, max(4, int(i2v.get("length", 97))))
            log(
                f"dry-run hw={hw_prof.tier_id} unet={hw_prof.selected_unet or '?'} "
                f"len={i2v.get('length')} max_long={i2v.get('max_long_side')} → {out_webp.name}"
            )
            make_placeholder_animated_webp(
                src,
                out_webp,
                frames=frames,
                fps=float(out_cfg.get("fps") or i2v.get("frame_rate") or 12),
                max_width=int(out_cfg.get("max_width", 768)),
                quality=int(out_cfg.get("quality", 80)),
            )
            job_meta["filesize"] = enforce_size_budget(
                out_webp, float(out_cfg.get("max_filesize_mb", 10))
            )
            job_meta["live_comfy"] = False
            job_meta["note"] = "dry_run: placeholder animated WebP + full meta (no Comfy GPU)"
            prompt_id = None
        else:
            live = _run_live_comfy_ltx(
                cfg_hw,
                source=src,
                out_webp=out_webp,
                vision_prompt=vision_prompt,
                stack=stack,
                seed=job_seed,
                pretty=pretty,
                progress=log,
            )
            job_meta["live_comfy"] = True
            job_meta["comfy_prompt_id"] = live.get("prompt_id")
            job_meta["comfy_filename"] = live.get("comfy_filename")
            job_meta["filesize"] = live.get("filesize")
            job_meta["use_dasiwa_loader"] = live.get("use_dasiwa_loader")
            job_meta["uploaded_image"] = live.get("image_name")
            job_meta["fit"] = live.get("fit")
            job_meta["pipeline"] = live.get("pipeline")
            job_meta["mp4"] = live.get("mp4")
            job_meta["webp_convert"] = live.get("webp_convert")
            if live.get("i2v_size"):
                job_meta["i2v"] = {
                    **(job_meta.get("i2v") or {}),
                    "width": live["i2v_size"][0],
                    "height": live["i2v_size"][1],
                    "fit_mode": (live.get("fit") or {}).get("fit_mode"),
                    "pipeline": live.get("pipeline"),
                }
            pipe = live.get("pipeline") or "ninein1"
            if pipe in ("ninein1", "9in1", "distilled", "hevc", "mp4"):
                job_meta["note"] = (
                    "live: 9in1-style I2V (distilled ManualSigmas) → HEVC MP4 → "
                    f"anyVid2Awebp WebP; fit={(live.get('fit') or {}).get('fit_mode', 'match_source')}"
                )
            else:
                job_meta["note"] = (
                    "live: Master-UI LTX graph → animated WebP; still fit via "
                    f"{(live.get('fit') or {}).get('fit_mode', 'contain')}"
                )
            prompt_id = live.get("prompt_id")

        out_json.write_text(json.dumps(job_meta, indent=2), encoding="utf-8")
        return LtxJobResult(
            source=str(src),
            pretty=pretty,
            out_path=out_webp,
            meta_path=out_json,
            dry_run=dry_run,
            loras=[s.to_dict() for s in stack],
            vision_prompt=vision_prompt,
            prompt_id=prompt_id,
        )
    except Exception as e:
        job_meta["error"] = str(e)
        job_meta["live_comfy"] = not dry_run
        try:
            out_json.write_text(json.dumps(job_meta, indent=2), encoding="utf-8")
        except Exception:
            pass
        return LtxJobResult(
            str(src),
            pretty,
            None,
            out_json if out_json.is_file() else None,
            dry_run,
            error=str(e),
            vision_prompt=vision_prompt,
            loras=[s.to_dict() for s in stack],
        )


def _comfy_ltx_available(cfg: dict) -> bool:
    try:
        from prompt_factory.comfy.client import ComfyClient

        return ComfyClient(cfg["paths"].get("comfy_url", "http://127.0.0.1:8188")).alive()
    except Exception:
        return False


def run_ltx_batch(
    cfg: dict,
    *,
    sources: list[str],
    run_id: str | None = None,
    dry_run: bool = True,
    conn=None,
    extra_lora_names: list[str] | None = None,
    vision_prompts: dict[str, str] | None = None,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Batch stills → animated WebPs under outputs/<run_id>/ltx/.

    vision_prompts: optional map source_path → motion prompt override.
    """
    log = progress or (lambda m: None)
    run_id = run_id or datetime.now().strftime("ltx_%Y%m%d_%H%M%S")
    vp_map = vision_prompts or {}
    results: list[LtxJobResult] = []
    total = len(sources)
    for idx, src in enumerate(sources):
        # A finished clip leaves the driver in the state that makes the NEXT
        # render come out rainbow, so a multi-still batch has to bounce
        # BETWEEN clips — not just once when the whole job ends. Skipped
        # before the first clip (nothing has run yet) and after the last
        # (the queue worker bounces when the job completes).
        if idx and not dry_run:
            try:
                from prompt_factory.vram.gpu_reset import reset_gpu

                log(f"GPU bounce between clips ({idx}/{total})…")
                reset_gpu(cfg, log, reason="between LTX clips")
            except Exception as e:  # noqa: BLE001
                log(f"between-clip bounce failed (continuing): {e}")
        mode = "dry-run" if dry_run else "LIVE"
        log(f"LTX [{mode}] ← {src}")
        # match override by exact path or normalized
        ov = vp_map.get(src) or vp_map.get(str(Path(src)))
        if not ov:
            for k, v in vp_map.items():
                if Path(k).resolve() == Path(src).resolve():
                    ov = v
                    break
        results.append(
            run_ltx_job(
                cfg,
                source_path=src,
                run_id=run_id,
                conn=conn,
                dry_run=dry_run,
                extra_lora_names=extra_lora_names,
                vision_prompt_override=ov,
                progress=progress,
            )
        )
    ok = sum(1 for r in results if r.error is None and r.out_path)
    fail = sum(1 for r in results if r.error)
    return {
        "run_id": run_id,
        "ok": ok,
        "fail": fail,
        "dry_run": dry_run,
        "comfy_alive": _comfy_ltx_available(cfg),
        "results": [
            {
                "source": r.source,
                "pretty": r.pretty,
                "out": str(r.out_path) if r.out_path else None,
                "meta": str(r.meta_path) if r.meta_path else None,
                "loras": r.loras,
                "vision_prompt": (r.vision_prompt or "")[:200],
                "error": r.error,
                "prompt_id": r.prompt_id,
            }
            for r in results
        ],
    }


def _autostart_ltx_comfy(ltx_cfg: dict, progress: Callable[[str], None]) -> None:
    """Start the standalone LTX ComfyUI and wait until it answers.
    Shared implementation (double-launch guard, console log, config overrides)
    lives in prompt_factory.ltx.autostart."""
    from prompt_factory.ltx.autostart import ensure_ltx_comfy

    res = ensure_ltx_comfy({"ltx": ltx_cfg}, on_status=progress)
    if res["alive"]:
        progress("  LTX ComfyUI is up")
    else:
        progress(f"  auto-start failed: {res.get('error')}")


def _free_prompt_llms(cfg: dict, ltx: dict, progress: Callable[[str], None]) -> None:
    """Release all VRAM held by prompt-writing LLMs before an LTX generation.

    1) Stop the fallback Gemma llama-server (hard stop, verified by port).
    2) Gracefully unload the Ollama prompt model (muse) — NO process kill, just
       an unload — then poll /api/ps until it is actually gone from VRAM.
    Unloading a model never damages it (weights are read-only on disk); this
    only frees GPU memory so the 15 GB video model has room.
    """
    import json
    import subprocess
    import time
    import urllib.request

    # 1) Gemma llama-server (the vision fallback writer)
    try:
        from prompt_factory.llm.server import stop_server

        st = stop_server(cfg)
        if st.get("killed_pids"):
            progress(f"stopped gemma LLM (pids {st['killed_pids']})")
    except Exception as e:
        progress(f"gemma stop warn: {e}")

    # 2) Ollama prompt model (muse) — graceful unload + wait for VRAM
    vl = ltx.get("vision_llm") or {}
    ourl = str(vl.get("ollama_url") or "http://127.0.0.1:11434").rstrip("/")
    model = vl.get("ollama_model") or vl.get("model_id")
    if not model:
        return
    base = str(model).split(":")[0]

    # Is it even loaded? (skip work if not)
    def _loaded_names() -> list[str]:
        try:
            ps = json.load(urllib.request.urlopen(ourl + "/api/ps", timeout=5))
            return [str(m.get("name") or m.get("model") or "") for m in (ps.get("models") or [])]
        except Exception:
            return []

    if not any(base in n for n in _loaded_names()):
        return  # already unloaded, nothing to wait on

    progress(f"unloading {model} from VRAM (graceful)…")
    # Graceful unload: prefer the CLI stop (direct unload), fall back to keep_alive=0.
    unloaded = False
    try:
        r = subprocess.run(["ollama", "stop", str(model)], capture_output=True, timeout=20)
        unloaded = r.returncode == 0
    except Exception:
        pass
    if not unloaded:
        try:
            req = urllib.request.Request(
                ourl + "/api/generate",
                data=json.dumps({"model": model, "prompt": "", "keep_alive": 0}).encode(),
                headers={"Content-Type": "application/json"}, method="POST",
            )
            urllib.request.urlopen(req, timeout=20)
        except Exception as e:
            progress(f"  unload request warn: {e}")

    # Wait until Ollama reports it gone (VRAM actually freed).
    deadline = time.time() + 90
    while time.time() < deadline:
        if not any(base in n for n in _loaded_names()):
            progress("  prompt model unloaded — VRAM freed for LTX")
            return
        time.sleep(2)
    progress("  warn: prompt model still shows loaded after 90s — proceeding anyway")
