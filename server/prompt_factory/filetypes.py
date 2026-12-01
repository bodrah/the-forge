"""Ask a file what it is, instead of believing its name.

File names lie. They arrive with no extension, with the wrong one, or with a
".webp" that is really a PNG. Every reader in PF picks its code path from the
extension, so a wrong name turns into a silent failure much later and much
harder to explain. These functions read the first bytes and answer honestly.
"""
from __future__ import annotations

from pathlib import Path

# (offset, magic bytes, extension). Order matters: the first match wins, so
# longer / more specific signatures come first.
_SIGNATURES: list[tuple[int, bytes, str]] = [
    (0, b"\x89PNG\r\n\x1a\n", ".png"),
    (0, b"\xff\xd8\xff", ".jpg"),
    (0, b"GIF87a", ".gif"),
    (0, b"GIF89a", ".gif"),
    (0, b"BM", ".bmp"),
    (0, b"II*\x00", ".tif"),
    (0, b"MM\x00*", ".tif"),
    (0, b"\x1a\x45\xdf\xa3", ".mkv"),   # also webm — sorted out below
    (0, b"OggS", ".ogg"),
    (0, b"fLaC", ".flac"),
    (0, b"%PDF", ".pdf"),
]

VIDEO_EXTS = frozenset({".mp4", ".webm", ".mkv", ".mov", ".gif", ".webp"})
IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"})


def sniff_extension(path: str | Path) -> str | None:
    """The extension this file SHOULD have, or None if unrecognised."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(4096)
    except OSError:
        return None
    if not head:
        return None

    # RIFF containers: the type lives at byte 8, not byte 0.
    if head[:4] == b"RIFF":
        tag = head[8:12]
        if tag == b"WEBP":
            return ".webp"
        if tag == b"AVI ":
            return ".avi"
        if tag == b"WAVE":
            return ".wav"

    # ISO base media (mp4 / mov): "ftyp" sits at byte 4, brand follows.
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        return ".mov" if brand in (b"qt  ",) else ".mp4"

    for offset, magic, ext in _SIGNATURES:
        if head[offset:offset + len(magic)] == magic:
            if ext == ".mkv":
                # Matroska and WebM share a header; the doctype names which.
                return ".webm" if b"webm" in head[:64] else ".mkv"
            return ext
    return None


def is_animated(path: str | Path) -> bool:
    """True when a webp or gif actually moves. Cheap: reads the header only."""
    p = Path(path)
    try:
        with open(p, "rb") as fh:
            head = fh.read(4096)
    except OSError:
        return False
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return b"ANMF" in head
    if head[:6] in (b"GIF87a", b"GIF89a"):
        # More than one image descriptor means more than one frame.
        try:
            with open(p, "rb") as fh:
                return fh.read().count(b"\x00\x2c") > 1
        except OSError:
            return False
    return False


def wrong_extension(path: str | Path) -> str | None:
    """The correct extension when the current one is missing or wrong.

    Returns None when the name is already right, or when the type cannot be
    identified — a file we do not understand is left completely alone.
    """
    p = Path(path)
    real = sniff_extension(p)
    if not real:
        return None
    have = p.suffix.lower()
    if have == real:
        return None
    # These pairs are the same thing under two spellings; not worth renaming.
    same = {(".jpeg", ".jpg"), (".jpg", ".jpeg"), (".tiff", ".tif"), (".tif", ".tiff")}
    if (have, real) in same:
        return None
    return real
