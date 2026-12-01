"""Resize stills for LTX I2V without center-cropping the subject."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Tuple

from PIL import Image


def _round32(n: int, minimum: int = 64) -> int:
    n = max(minimum, int(n))
    return max(minimum, (n // 32) * 32)


def compute_ltx_size(
    src_w: int,
    src_h: int,
    *,
    target_w: int = 832,
    target_h: int = 480,
    fit_mode: str = "match_source",
    max_long_side: int | None = None,
) -> Tuple[int, int]:
    """
    fit_mode:
      - match_source / source: use the still's size (32-aligned); only scale down
        if max_long_side is set and exceeded — never force 832×480 landscape.
      - contain / letterbox: keep full frame inside target box (pad)
      - cover / crop: fill target box (Comfy center-crop behavior)
    """
    mode = (fit_mode or "match_source").lower()
    tw, th = int(target_w), int(target_h)
    if src_w <= 0 or src_h <= 0:
        return _round32(tw), _round32(th)

    if mode in ("match_source", "preserve", "aspect", "source"):
        # Default: native source resolution (why we generate stills at 832×1216)
        w, h = float(src_w), float(src_h)
        if max_long_side and max_long_side > 0:
            long = max(w, h)
            if long > float(max_long_side):
                scale = float(max_long_side) / long
                w, h = w * scale, h * scale
        return _round32(int(round(w))), _round32(int(round(h)))

    # contain / cover both use configured target canvas size
    return _round32(tw), _round32(th)


def fit_still_for_ltx(
    source: Path,
    dest: Path,
    *,
    target_w: int = 832,
    target_h: int = 480,
    fit_mode: str = "match_source",
    pad_color: tuple[int, int, int] = (0, 0, 0),
    max_long_side: int | None = None,
) -> dict[str, Any]:
    """
    Write a PNG ready for Comfy LoadImage + LTXVImgToVideo.

    match_source: use source resolution (32-aligned); optional max_long_side only.
    contain: scale to fit entirely inside target_w×target_h, letterbox pad.
    cover: scale to fill then center-crop (old Comfy behavior).
    """
    src = Image.open(source).convert("RGB")
    sw, sh = src.size
    mode = (fit_mode or "match_source").lower()
    tw, th = compute_ltx_size(
        sw,
        sh,
        target_w=target_w,
        target_h=target_h,
        fit_mode=mode,
        max_long_side=max_long_side,
    )

    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)

    if mode in ("cover", "crop"):
        # scale to cover then center crop
        scale = max(tw / sw, th / sh)
        nw, nh = max(1, int(round(sw * scale))), max(1, int(round(sh * scale)))
        resized = src.resize((nw, nh), Image.Resampling.LANCZOS)
        left = max(0, (nw - tw) // 2)
        top = max(0, (nh - th) // 2)
        out = resized.crop((left, top, left + tw, top + th))
        fit_used = "cover"
    elif mode in ("match_source", "preserve", "aspect", "source"):
        # Prefer identity when already 32-aligned and no downscale
        if (sw, sh) == (tw, th):
            out = src
        else:
            out = src.resize((tw, th), Image.Resampling.LANCZOS)
        fit_used = "match_source"
    else:
        # contain / letterbox: full image visible
        scale = min(tw / sw, th / sh)
        nw, nh = max(1, int(round(sw * scale))), max(1, int(round(sh * scale)))
        resized = src.resize((nw, nh), Image.Resampling.LANCZOS)
        canvas = Image.new("RGB", (tw, th), pad_color)
        ox, oy = (tw - nw) // 2, (th - nh) // 2
        canvas.paste(resized, (ox, oy))
        out = canvas
        fit_used = "contain"

    out.save(dest, format="PNG", optimize=True)
    return {
        "path": str(dest),
        "width": tw,
        "height": th,
        "source_size": [sw, sh],
        "fit_mode": fit_used,
        "content_size": list(out.size),
    }
