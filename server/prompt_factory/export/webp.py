"""HQ WebP export helpers."""
from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

from PIL import Image


def is_real_webp(path: str | Path) -> bool:
    p = Path(path)
    if not p.is_file() or p.stat().st_size < 16:
        return False
    head = p.read_bytes()[:16]
    return head[:4] == b"RIFF" and head[8:12] == b"WEBP"


def save_hq_webp(
    source: str | Path | Image.Image,
    dest: str | Path,
    *,
    lossless: bool = True,
    quality: int = 100,
    method: int = 6,
) -> Path:
    """
    Save image as HQ WebP (always .webp extension + WEBP container).
    lossless=True is the factory default for archival quality.
    """
    dest = Path(dest)
    if dest.suffix.lower() != ".webp":
        dest = dest.with_suffix(".webp")
    dest.parent.mkdir(parents=True, exist_ok=True)

    if isinstance(source, Image.Image):
        img = source.convert("RGBA") if source.mode not in ("RGB", "RGBA") else source
        owns = False
    else:
        img = Image.open(source)
        owns = True
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGBA")

    try:
        save_kwargs: dict[str, Any] = {"format": "WEBP", "method": int(method)}
        if lossless:
            save_kwargs["lossless"] = True
            save_kwargs["quality"] = 100
        else:
            save_kwargs["lossless"] = False
            save_kwargs["quality"] = int(quality)
        img.save(dest, **save_kwargs)
    finally:
        if owns:
            img.close()

    if not is_real_webp(dest):
        raise RuntimeError(f"WebP encode failed (not a WEBP file): {dest}")
    return dest


def webp_from_cfg(source: str | Path | Image.Image, dest: str | Path, cfg: dict) -> Path:
    w = (cfg.get("output") or {}).get("webp") or {}
    return save_hq_webp(
        source,
        dest,
        lossless=bool(w.get("lossless", True)),
        quality=int(w.get("quality", 100)),
        method=int(w.get("method", 6)),
    )


def comfy_output_root(cfg: dict) -> Path:
    """ComfyUI/output directory (where SaveImage drops PNGs)."""
    paths = cfg.get("paths") or {}
    if paths.get("comfy_output"):
        return Path(paths["comfy_output"])
    cm = Path(paths.get("comfy_models") or "")
    if cm.name.lower() == "models" and cm.parent.is_dir():
        out = cm.parent / "output"
        if out.is_dir():
            return out
    # last resort: ComfyUI's usual place in the home folder
    return Path.home() / "ComfyUI" / "output"


def _prune_empty_dirs(start: Path, root: Path) -> None:
    """Walk up from a just-emptied folder removing empty dirs, stopping at root.

    Comfy makes a run_YYYYmmdd_HHMMSS/rXX shell per job. Deleting only the PNG
    left the shells behind — 1683 of them / 1.8 GB found the day this was
    written. rmdir only succeeds on an empty dir, so a folder still holding
    anything stops the walk.
    """
    try:
        root = root.resolve()
        cur = start.resolve()
    except OSError:
        return
    while cur != root and root in cur.parents:
        try:
            cur.rmdir()
        except OSError:
            return
        cur = cur.parent


def delete_comfy_temp_image(cfg: dict, img_info: dict[str, str]) -> bool:
    """
    Remove intermediate Comfy SaveImage PNG after we've converted to WebP.
    Honors output.keep_temp_png (default False → delete).
    """
    if (cfg.get("output") or {}).get("keep_temp_png", False):
        return False
    fn = img_info.get("filename") or ""
    if not fn:
        return False
    sub = (img_info.get("subfolder") or "").replace("/", "\\").strip("\\")

    # A REMOTE box's engine wrote its copy on its own disk. The gen itself is
    # saved on this PC (the download that got us here); the engine's original
    # must die too, or the box quietly accumulates every render it ever did —
    # 229 files / 190 MB found the day this was written.
    url = str((cfg.get("paths") or {}).get("comfy_url") or "")
    if url and "127.0.0.1" not in url and "localhost" not in url:
        try:
            from prompt_factory import instances as _inst
            from prompt_factory.remote import ssh as _ssh
            import shlex as _shlex

            inst = next((i for i in _inst.load(cfg)
                         if i.get("url", "").rstrip("/") == url.rstrip("/")), None)
            eng = str((inst or {}).get("engine_output") or "").rstrip("/")
            if inst and eng:
                rel = (img_info.get("subfolder") or "").replace("\\", "/").strip("/")
                rpath = f"{eng}/{rel}/{fn}" if rel else f"{eng}/{fn}"
                code, _out = _ssh.run(_ssh.host_of(inst),
                                      f"rm -f {_shlex.quote(rpath)}", timeout=20)
                return code == 0
        except Exception:  # noqa: BLE001
            return False
        return False

    root = comfy_output_root(cfg)
    target = root / sub / fn if sub else root / fn
    try:
        target = target.resolve()
        target.relative_to(root.resolve())
    except Exception:
        return False
    if target.is_file() and target.suffix.lower() in (".png", ".jpg", ".jpeg"):
        try:
            target.unlink()
        except OSError:
            return False
        _prune_empty_dirs(target.parent, root)
        return True
    return False


def _with_exif(data: bytes, exif: bytes) -> bytes:
    """The same WebP with this EXIF in it. The picture itself is copied as it is.

    A WebP is a row of parts: name (4 bytes), length, content. EXIF is a part of
    its own, behind the picture, and needs the head part VP8X that announces it."""
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise ValueError("not a WebP file")
    parts, at = [], 12
    end = 8 + int.from_bytes(data[4:8], "little")
    while at + 8 <= end:
        size = int.from_bytes(data[at + 4:at + 8], "little")
        if at + 8 + size > len(data):
            raise ValueError("the WebP file is cut off")
        parts.append((data[at:at + 4], data[at + 8:at + 8 + size]))
        at += 8 + size + size % 2
    names = [n for n, _ in parts]
    if names and names[0] == b"VP8X":
        head = bytearray(parts.pop(0)[1])
    elif names == [b"VP8L"] and parts[0][1][:1] == b"\x2f":
        bits = int.from_bytes(parts[0][1][1:5], "little")       # width-1 (14 bits), height-1 (14), has alpha (1)
        head = bytearray(10)
        head[0] = 0x10 if bits >> 28 & 1 else 0
        head[4:7] = (bits & 0x3FFF).to_bytes(3, "little")
        head[7:10] = (bits >> 14 & 0x3FFF).to_bytes(3, "little")
    elif names == [b"VP8 "] and parts[0][1][3:6] == b"\x9d\x01\x2a":              # not lossless
        c, head = parts[0][1], bytearray(10)
        head[4:7] = ((int.from_bytes(c[6:8], "little") & 0x3FFF) - 1).to_bytes(3, "little")
        head[7:10] = ((int.from_bytes(c[8:10], "little") & 0x3FFF) - 1).to_bytes(3, "little")
    else:
        raise ValueError("another kind of WebP")
    head[0] |= 0x08                                              # "there is EXIF"
    parts = [p for p in parts if p[0] != b"EXIF"]
    behind = next((i for i, p in enumerate(parts) if p[0] == b"XMP "), len(parts))
    parts.insert(behind, (b"EXIF", exif))
    body = b"WEBP" + b"".join(n + len(c).to_bytes(4, "little") + c + b"\0" * (len(c) % 2)
                              for n, c in [(b"VP8X", bytes(head)), *parts])
    return b"RIFF" + len(body).to_bytes(4, "little") + body


def embed_webp_meta(path: str | Path, meta: dict, cfg: dict | None = None) -> bool:
    """Stamp generation metadata into the WebP's EXIF so a lone file still
    tells you its seed/prompt (exiftool: ImageDescription) — SwarmUI-style.
    The picture is not packed again: that took as long as the first time (10 s,
    40 s while ComfyUI draws) and gave the same file. Only a kind of WebP that
    _with_exif does not know goes the old way."""
    try:
        p = Path(path)
        img = Image.open(p)             # (reads only the head of the file)
        exif = Image.Exif()
        exif[0x010E] = json.dumps(meta, ensure_ascii=False)  # ImageDescription
        exif[0x0131] = "PromptFactory"                        # Software
        # CivitAI / A1111 "parameters" text in the Exif UserComment, so the
        # picture's prompt, seed, sampler, model and LoRAs show on CivitAI.
        # Never lets a failure here stop the save.
        if (((cfg or {}).get("output") or {}).get("civitai_meta", True)
                and not meta.get("error")):
            try:
                from prompt_factory.export.civitai_meta import parameters_text, user_comment

                text = parameters_text(meta, cfg, size=img.size)
                exif.get_ifd(0x8769)[0x9286] = user_comment(text)  # Exif IFD ▸ UserComment
            except Exception:  # noqa: BLE001
                pass
        w = ((cfg or {}).get("output") or {}).get("webp") or {}
        raw = exif.tobytes()
        try:
            new = _with_exif(p.read_bytes(), raw[6:] if raw[:6] == b"Exif\0\0" else raw)
            with Image.open(io.BytesIO(new)) as look:
                if look.size != img.size or not look.getexif().get(0x010E):
                    raise ValueError("the details are not in the new file")
        except Exception:  # noqa: BLE001
            img.load()
        else:
            img.close()
            p.write_bytes(new)
            return True
        img.save(
            p,
            format="WEBP",
            lossless=bool(w.get("lossless", True)),
            quality=int(w.get("quality", 100)),
            method=int(w.get("method", 4)),
            exif=raw,
        )
        return True
    except Exception:
        return False
