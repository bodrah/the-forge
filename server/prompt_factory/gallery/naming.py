"""Gallery / library pretty filenames: Character_Category_Setting.webp"""
from __future__ import annotations

import re
from typing import Any


_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_SPACE = re.compile(r"\s+")


def _pascal_segment(text: str, max_len: int = 80) -> str:
    text = _INVALID.sub(" ", str(text or "").strip())
    text = _SPACE.sub(" ", text)
    if not text:
        return "Unknown"
    parts = re.split(r"[\s,_-]+", text)
    out = "".join(p[:1].upper() + p[1:] for p in parts if p)
    out = re.sub(r"[^A-Za-z0-9]+", "", out) or "Unknown"
    return out[:max_len]


def _underscore_segment(text: str, max_len: int = 80) -> str:
    text = _INVALID.sub(" ", str(text or "").strip().lower())
    text = _SPACE.sub("_", text)
    text = re.sub(r"[^a-z0-9_]+", "", text)
    text = re.sub(r"_+", "_", text).strip("_")
    return (text or "unknown")[:max_len]


def category_label(nsfw_level: str | None) -> str:
    lvl = (nsfw_level or "sfw").strip().lower()
    if lvl in ("nsfw", "explicit", "xxx"):
        return "NSFW"
    if lvl in ("suggestive", "borderline"):
        return "NSFW"  # or SUGGESTIVE later; map to NSFW for two-bucket scheme
    return "SFW"


def build_gallery_stem(
    *,
    character_name: str,
    nsfw_level: str | None,
    setting: str,
    style: str = "pascal",
    max_segment_len: int = 80,
) -> str:
    """
    Return stem only (no extension):
      CharacterName_SFW_SettingName
    """
    seg = _pascal_segment if style != "underscore" else _underscore_segment
    char = seg(character_name, max_segment_len)
    cat = category_label(nsfw_level)
    sett = seg(setting, max_segment_len)
    return f"{char}_{cat}_{sett}"


def build_gallery_filename(
    character_pack: dict[str, Any],
    mutable: dict[str, Any] | None,
    *,
    style: str = "pascal",
    max_segment_len: int = 80,
    ext: str = "webp",
) -> str:
    mut = mutable or {}
    name = (
        character_pack.get("display_name")
        or character_pack.get("name")
        or "Character"
    )
    stem = build_gallery_stem(
        character_name=str(name),
        nsfw_level=str(mut.get("nsfw_level") or "sfw"),
        setting=str(mut.get("setting") or "Scene"),
        style=style,
        max_segment_len=max_segment_len,
    )
    ext = ext.lstrip(".")
    return f"{stem}.{ext}"


def build_batch_filename(
    batch_name: str,
    mutable: dict[str, Any] | None,
    *,
    index: int = 1,
    ext: str = "webp",
    max_segment_len: int = 60,
) -> str:
    """
    Named-round filename:  Lucy_cowgirl-01.webp
      {batch}_{action_or_setting}-{NN}.webp
    """
    mut = mutable or {}
    batch = _pascal_segment(batch_name, max_segment_len) if batch_name else "Run"
    action = (
        mut.get("action")
        or mut.get("pose")
        or mut.get("setting")
        or "scene"
    )
    # keep action readable: cowgirl / doggy_style → Cowgirl / DoggyStyle for pascal middle
    action_seg = _underscore_segment(str(action), max_segment_len)
    if not action_seg:
        action_seg = "scene"
    n = max(1, int(index))
    ext = ext.lstrip(".")
    return f"{batch}_{action_seg}-{n:02d}.{ext}"


def build_run_slot_stem(
    run_id: str,
    *,
    round_num: int,
    job_num: int,
    image_num: int,
) -> str:
    """
    Unique generation stem — never collides across rounds/jobs/slots:

      run_20260808_221723_1_1_1
        └─ run_id ────────┘ │ │ └─ image (1-based)
                            │ └─── job   (1-based)
                            └───── round (1-based; internal 0 → 1)

    Round 2 job 1 image 1 → run_…_2_1_1
    """
    rid = re.sub(r"[^\w.\-]+", "_", str(run_id or "run").strip()) or "run"
    rid = rid.strip("._") or "run"
    r = max(1, int(round_num) + 1)  # r00 → 1, r01 → 2
    j = max(1, int(job_num))
    n = max(1, int(image_num))
    return f"{rid}_{r}_{j}_{n}"


def build_run_slot_filename(
    run_id: str,
    *,
    round_num: int,
    job_num: int,
    image_num: int,
    ext: str = "webp",
    batch_name: str | None = None,
) -> str:
    """Filename for a single still: optional batch prefix + unique run slot."""
    stem = build_run_slot_stem(
        run_id, round_num=round_num, job_num=job_num, image_num=image_num
    )
    if batch_name and str(batch_name).strip():
        prefix = _pascal_segment(str(batch_name).strip(), 40)
        stem = f"{prefix}_{stem}"
    ext = (ext or "webp").lstrip(".")
    return f"{stem}.{ext}"


def unique_name(directory, filename: str) -> str:
    """If filename exists, append _2, _3, ... before extension."""
    from pathlib import Path

    directory = Path(directory)
    path = directory / filename
    if not path.exists():
        return filename
    stem, ext = path.stem, path.suffix
    n = 2
    while True:
        candidate = f"{stem}_{n}{ext}"
        if not (directory / candidate).exists():
            return candidate
        n += 1
