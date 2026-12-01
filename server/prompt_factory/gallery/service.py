"""Gallery listing, pretty names, multi-select delete."""
from __future__ import annotations

import json
import os
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from prompt_factory.gallery.naming import build_gallery_filename, build_gallery_stem

# A render still being written is on disk but incomplete, and the gallery
# showed it as a broken tile. Only freshly-touched files can be half-written,
# so the completeness check is limited to those — an old file is never
# re-read, and the scan of thousands of images stays fast.
_FRESH_SECS = 90


def is_written(path: Path) -> bool:
    """False while a WebP is still being written.

    A WebP starts with "RIFF", a 4-byte little-endian length, then "WEBP".
    The finished file is exactly that length + 8 bytes, so a short file is
    one the renderer has not finished flushing.
    """
    try:
        st = path.stat()
        if st.st_size < 12:
            return False
        if time.time() - st.st_mtime > _FRESH_SECS:
            return True                      # settled long ago — trust it
        with path.open("rb") as fh:
            head = fh.read(12)
        if head[:4] != b"RIFF" or head[8:12] != b"WEBP":
            return False                     # header not even down yet
        declared = int.from_bytes(head[4:8], "little") + 8
        return st.st_size >= declared
    except OSError:
        return False


def outputs_root(cfg: dict) -> Path:
    """Absolute outputs directory (relative paths resolve against project root)."""
    p = Path(cfg["paths"]["outputs"])
    if not p.is_absolute():
        root = Path(cfg.get("_root") or Path(__file__).resolve().parents[2])
        p = root / p
    return p.resolve()


def gallery_roots(cfg: dict) -> list[tuple[str, Path]]:
    """Every folder the gallery should scan, as (instance_id, path).

    The Forge's own outputs folder always comes first. A remote box adds a
    second root when it has an `output_path` this machine can actually read
    (a mapped share or mount) — that is how another machine's renders show up
    here without changing anything on that machine.

    Unreadable paths are skipped rather than raising: a box being offline must
    never break the gallery.
    """
    roots: list[tuple[str, Path]] = []
    seen: set[str] = set()
    try:
        from prompt_factory import instances as _inst

        default_id = _inst.default_instance(cfg)["id"]
    except Exception:
        default_id = "local"

    base = outputs_root(cfg)
    roots.append((default_id, base))
    seen.add(str(base).lower())
    if cfg.get("_scoped"):
        # One person's folder only: never fold in another box's renders.
        return roots

    try:
        from prompt_factory import instances as _inst

        for i in _inst.load(cfg):
            p = (i.get("output_path") or "").strip()
            if not p or i["id"] == default_id:
                continue
            path = Path(p)
            if str(path).lower() in seen:
                continue
            try:
                if path.is_dir():
                    roots.append((i["id"], path.resolve()))
                    seen.add(str(path).lower())
            except OSError:
                continue  # share down / no permission — skip quietly
    except Exception:
        pass
    return roots


def list_runs(cfg: dict) -> list[dict[str, Any]]:
    root = outputs_root(cfg)
    if not root.is_dir():
        return []
    runs = []
    for p in sorted(root.iterdir(), reverse=True):
        if p.is_dir() and not p.name.startswith("."):
            runs.append({"run_id": p.name, "path": str(p)})
    return runs


# ── Sidecar cache ───────────────────────────────────────────────────
#
# Listing the gallery used to re-read and re-parse every sidecar on disk, on
# every single call. At a few thousand pictures — with both GPUs writing to
# the same disk — that was taking the better part of a minute, and the UI
# polls this. So a picture's metadata is read once and kept until the file
# actually changes.
#
# Keyed on (mtime, size) of the sidecar, so an edited or replaced file is
# picked up on the next call without any manual invalidation. Where the
# sidecar LIVES is cached too: locating it costs up to three stat() calls,
# which is its own tax at this scale.
_META_CACHE: dict[str, tuple[float, int, dict]] = {}
_SIDECAR_CACHE: dict[str, str] = {}
_CACHE_MAX = 40000

# Whole-listing cache. Short on purpose: it exists to collapse the burst of
# overlapping polls, not to serve stale results.
_LIST_CACHE: dict[tuple, tuple[float, list]] = {}
_LIST_TTL = 2.5

# The finished, compressed reply for /api/gallery, so several browsers asking in
# the same moment share one build. Cleared with the listing above.
RESP_CACHE: dict[tuple, tuple[float, bytes, bytes]] = {}
RESP_TTL = 3.0


def forget_listing() -> None:
    """Anything that adds, removes or moves a picture calls this."""
    _LIST_CACHE.clear()
    RESP_CACHE.clear()


def _sidecar_path(webp: Path) -> Path | None:
    from prompt_factory.layout import sidecar_for

    key = str(webp)
    hit = _SIDECAR_CACHE.get(key)
    if hit:
        p = Path(hit)
        try:
            if p.is_file():
                return p
        except OSError:
            pass
        _SIDECAR_CACHE.pop(key, None)      # moved or gone — look again
    found = sidecar_for(webp)
    if found is not None:
        if len(_SIDECAR_CACHE) > _CACHE_MAX:
            _SIDECAR_CACHE.clear()
        _SIDECAR_CACHE[key] = str(found)
    return found


def _meta_for(webp: Path) -> dict[str, Any]:
    # Sidecars live in a json/ folder under the day/character layout, and
    # beside the image for anything made before the move. sidecar_for knows
    # both, so old and new renders both keep their metadata.
    meta_path = _sidecar_path(webp)
    if meta_path is None:
        return {}
    try:
        st = meta_path.stat()
    except OSError:
        return {}
    key = str(meta_path)
    hit = _META_CACHE.get(key)
    if hit is not None and hit[0] == st.st_mtime and hit[1] == st.st_size:
        return hit[2]
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception:
        data = {}
    if len(_META_CACHE) > _CACHE_MAX:
        _META_CACHE.clear()
    _META_CACHE[key] = (st.st_mtime, st.st_size, data)
    return data


def forget_cached(paths: list[str] | None = None) -> None:
    """Drop cache entries after a delete, move or restore.

    Passing nothing clears the lot. The (mtime, size) check already catches an
    edited file; this is for files that MOVED, where the old key would linger.
    """
    if not paths:
        _META_CACHE.clear()
        _SIDECAR_CACHE.clear()
        _ITEM_CACHE.clear()
        return
    for p in paths:
        s = str(p)
        _META_CACHE.pop(s, None)
        _SIDECAR_CACHE.pop(s, None)
        _ITEM_CACHE.pop(s, None)
        _ITEM_CACHE.pop("D|" + s, None)


def _pretty_from_meta(
    cfg: dict,
    meta: dict,
    pack: dict | None = None,
    *,
    fallback_stem: str = "image",
) -> str:
    gcfg = cfg.get("gallery") or {}
    naming = gcfg.get("naming") or {}
    style = naming.get("style", "pascal")
    max_len = int(naming.get("max_segment_len", 80))
    pack = pack or {}
    if not pack.get("display_name") and meta.get("character_name"):
        pack = {**pack, "display_name": meta.get("character_name")}
    mut = meta.get("mutable") or {}
    if meta.get("category") and not mut.get("nsfw_level"):
        mut = {**mut, "nsfw_level": str(meta.get("category", "SFW")).lower()}
    if meta.get("setting") and not mut.get("setting"):
        mut = {**mut, "setting": meta["setting"]}
    setting_fallback = (
        meta.get("setting")
        or meta.get("pretty")
        or fallback_stem
        or "image"
    )
    return build_gallery_filename(
        pack
        if pack.get("display_name")
        else {
            "display_name": meta.get("display_name")
            or pack.get("display_name")
            or "Character"
        },
        mut
        if mut
        else {"nsfw_level": "sfw", "setting": setting_fallback},
        style=style,
        max_segment_len=max_len,
        ext="webp",
    )


def list_gallery(
    cfg: dict,
    *,
    run_id: str | None = None,
    source: str = "all",  # all | generated | detailed | ltx
    character_pack: dict | None = None,
) -> list[dict[str, Any]]:
    """Every image from every render box.

    Walks each root from gallery_roots() and stamps items with the box they
    came from, so the gallery's per-box checkboxes have something to filter on.
    A root that fails (share offline) is skipped, never fatal.

    The result is held for a couple of seconds. The UI polls this while a run
    is going, and every poll used to start its own full walk of the outputs
    tree — several of them overlapping, all fighting the renders for the same
    disk. A short window is enough to collapse that, while still feeling live;
    anything that changes the library calls forget_listing() anyway.
    """
    key = (
        str(run_id or ""),
        str(source or ""),
        str((cfg.get("paths") or {}).get("outputs") or ""),
        # A different character pack renames things, so it is part of the key.
        str((character_pack or {}).get("display_name") or ""),
    )
    hit = _LIST_CACHE.get(key)
    if hit is not None and (time.time() - hit[0]) < _LIST_TTL:
        return hit[1]

    out: list[dict[str, Any]] = []
    for iid, root in gallery_roots(cfg):
        try:
            rows = _list_gallery_root(
                cfg, root, run_id=run_id, source=source, character_pack=character_pack
            )
        except Exception:
            continue
        for r in rows:
            r.setdefault("instance", iid)
        out.extend(rows)
    if len(_LIST_CACHE) > 32:
        _LIST_CACHE.clear()
    _LIST_CACHE[key] = (time.time(), out)
    return out


# ── Fast listing ───────────────────────────────────────────────────────────
#
# 10,000 pictures used to cost ~10 file lookups EACH on every refresh (resolve(),
# is_file(), stat() ...), 5-20 seconds of CPU, and 35 MB of JSON for the page to
# swallow. Now: ONE walk of the folders that gets every file's size and time for
# free from the directory listing, a per-file cache that rebuilds an entry only
# when the picture, its sidecar or the naming rule changed, and a slimmed copy of
# the sidecar (the prompt text shortened, the big unused fields left out).
_ITEM_CACHE: dict[str, tuple] = {}
_ITEM_CACHE_MAX = 80000

# Large sidecar fields the page never reads. They stay on disk, untouched.
_META_DROP = frozenset({
    "stack_note", "webp_path", "embeddings_positive", "source_meta", "source_filename",
    "ffrince_notes", "character_state", "comfy_prompt_id",
})
# Fields kept whole however big (they are small in practice and the page reads them).
_META_KEEP_WHOLE = frozenset({"loras", "lora", "mutable", "face_redraw"})
# The prompt is kept long enough for the search box; the full text is one click
# away (/api/gallery/prompt-fields).
_META_CAPS = {"positive": 700, "negative": 260}
_META_TEXT_CAP = 240
_META_NEST_CAP = 400


def _slim_meta(meta: dict[str, Any]) -> dict[str, Any]:
    """A light copy of a sidecar for the list. Never used to write anything back."""
    out: dict[str, Any] = {}
    for k, v in meta.items():
        if k in _META_DROP:
            continue
        if isinstance(v, str):
            cap = _META_CAPS.get(k, _META_TEXT_CAP)
            out[k] = v if len(v) <= cap else v[:cap] + "\u2026"
        elif isinstance(v, (dict, list)):
            if k not in _META_KEEP_WHOLE:
                try:
                    if len(json.dumps(v, ensure_ascii=False)) > _META_NEST_CAP:
                        continue
                except (TypeError, ValueError):
                    continue
            out[k] = v
        else:
            out[k] = v
    return out


def _walk_media(top: str, jsons: dict[str, tuple]) -> list[tuple]:
    """Every .webp under `top` as (path, mtime_ns, size, mtime); every .json is
    noted in `jsons`. The size and time come with the directory listing itself,
    so this costs no extra lookups per file. Does not follow folder links."""
    out: list[tuple] = []
    stack = [top]
    while stack:
        d = stack.pop()
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            for e in it:
                try:
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                        continue
                    low = e.name.lower()
                    if low.endswith(".webp"):
                        st = e.stat()
                        out.append((e.path, st.st_mtime_ns, st.st_size, st.st_mtime))
                    elif low.endswith(".json"):
                        st = e.stat()
                        jsons[e.path.lower()] = (st.st_mtime_ns, st.st_size, e.path)
                except OSError:
                    continue
    return out


def _find_sidecar(path: str, jsons: dict[str, tuple]) -> tuple | None:
    """The same three places layout.sidecar_for() looks, in the same order, but
    answered from the walk instead of touching the disk."""
    d, name = os.path.split(path)
    stem = os.path.splitext(name)[0]
    for cand in (
        os.path.join(d, "json", stem + ".json"),                       # new layout
        os.path.join(d, stem + ".json"),                               # legacy, beside it
        os.path.join(os.path.dirname(d), "json", stem + ".json"),      # parent's json/
    ):
        hit = jsons.get(cand.lower())
        if hit:
            return hit
    return None


def _read_sidecar_file(path: str) -> dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _list_gallery_root(
    cfg: dict,
    root: Path,
    *,
    run_id: str | None = None,
    source: str = "all",
    character_pack: dict | None = None,
) -> list[dict[str, Any]]:
    if not root.is_dir():
        return []
    if run_id and (("/" in run_id) or ("\\" in run_id) or run_id in (".", "..")):
        return []                            # a run is ONE folder name, never a path

    root_s = str(root)
    cut = len(root_s) + 1
    if run_id:
        rpath = os.path.join(root_s, run_id)
        if not os.path.isdir(rpath):
            return []
        rds = [(run_id, rpath)]
    else:
        try:
            rds = [(e.name, e.path) for e in os.scandir(root_s) if e.is_dir()]
        except OSError:
            return []

    jsons: dict[str, tuple] = {}
    walked = [(rid, rpath, _walk_media(rpath, jsons)) for rid, rpath in rds]
    root_json = os.path.join(root_s, "json")      # a sidecar may sit one level up
    if os.path.isdir(root_json):
        _walk_media(root_json, jsons)

    naming = (cfg.get("gallery") or {}).get("naming") or {}
    nsig = (naming.get("style", "pascal"), int(naming.get("max_segment_len", 80)),
            (character_pack or {}).get("display_name"))
    det_name = (cfg.get("detail") or {}).get("detailed_dirname", "detailed")
    want_gen = source in ("all", "generated", "ltx")
    want_det = source in ("all", "detailed")
    now = time.time()
    rows: list[tuple[float, dict[str, Any]]] = []

    if len(_ITEM_CACHE) > _ITEM_CACHE_MAX:
        _ITEM_CACHE.clear()

    for rid, rpath, webps in walked:
        det_dir = os.path.join(rpath, det_name).lower()
        for path, mtime_ns, size, mtime in webps:
            rel = path[cut:].replace("\\", "/")
            relparts = set(rel.split("/"))
            in_detailed_tree = "detailed" in relparts or "detailed_tmp" in relparts
            is_det_row = want_det and os.path.dirname(path).lower() == det_dir
            if not ((want_gen and not in_detailed_tree) or is_det_row):
                continue
            if size < 12:
                continue                     # still rendering — not a broken tile
            if now - mtime <= _FRESH_SECS and not is_written(Path(path)):
                continue
            sc = _find_sidecar(path, jsons)
            sig = (mtime_ns, size, sc, nsig)

            if want_gen and not in_detailed_tree:
                hit = _ITEM_CACHE.get(path)
                if hit is not None and hit[0] == sig:
                    item, is_ltx = hit[1], hit[2]
                else:
                    meta = _read_sidecar_file(sc[2]) if sc else {}
                    stem = os.path.splitext(os.path.basename(path))[0]
                    pretty = _pretty_from_meta(cfg, meta, character_pack, fallback_stem=stem)
                    is_ltx = (
                        meta.get("kind") == "ltx_i2v_animated_webp"
                        or "/ltx/" in f"/{rel}/"
                        or stem.endswith("_anim")
                    )
                    item = {
                        "id": rel,
                        "path": path,
                        "rel_path": rel,
                        "run_id": rid,
                        "bucket": "ltx" if is_ltx else "generated",
                        "display_name": stem if is_ltx else Path(pretty).stem,
                        "filename": os.path.basename(path) if is_ltx else pretty,
                        # change stamp: the page puts it in the picture's URL so the
                        # browser can keep each version for good (see /api/file)
                        "v": mtime_ns,
                        "job_id": meta.get("job_id"),
                        "seed": meta.get("seed"),
                        "round": meta.get("round"),
                        "meta": _slim_meta(meta),
                    }
                    _ITEM_CACHE[path] = (sig, item, is_ltx)
                if not ((source == "generated" and is_ltx) or (source == "ltx" and not is_ltx)):
                    rows.append((mtime, dict(item)))

            if is_det_row:
                key = "D|" + path
                hit = _ITEM_CACHE.get(key)
                if hit is not None and hit[0] == sig:
                    ditem = hit[1]
                else:
                    meta = _read_sidecar_file(sc[2]) if sc else {}
                    stem = os.path.splitext(os.path.basename(path))[0]
                    ditem = {
                        "id": rel,
                        "path": path,
                        "rel_path": rel,
                        "run_id": rid,
                        "bucket": "detailed",
                        "display_name": stem,
                        "filename": os.path.basename(path),
                        "v": mtime_ns,
                        "job_id": meta.get("job_id"),
                        "seed": meta.get("seed"),
                        "round": meta.get("round"),
                        "meta": _slim_meta(meta),
                    }
                    _ITEM_CACHE[key] = (sig, ditem, False)
                rows.append((mtime, dict(ditem)))

    # newest first by mtime
    rows.sort(key=lambda t: t[0], reverse=True)
    return [r for _, r in rows]


def _fmt_loras(loras: Any) -> str:
    """'name @ 1.0, other @ 0.8' — or 'none'."""
    if not loras:
        return "none"
    out = []
    for lo in loras:
        if isinstance(lo, dict):
            nm = str(lo.get("name") or "?").rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
            nm = nm[:-12] if nm.endswith(".safetensors") else nm
            w = lo.get("weight")
            out.append(f"{nm} @ {w}" if w is not None else nm)
        else:
            out.append(str(lo))
    return ", ".join(out) or "none"


def _short_ckpt(name: Any) -> str:
    s = str(name or "").replace("\\", "/").rsplit("/", 1)[-1]
    return s[:-12] if s.endswith(".safetensors") else (s or "unknown")


# The shapes the size picker offers, so a card says "4:3", not "9:7".
_ASPECTS = [(1, 1), (4, 3), (3, 2), (8, 5), (16, 9), (21, 9),
            (3, 4), (2, 3), (5, 8), (9, 16), (9, 21)]


def _size_text(w: Any, h: Any) -> str:
    """'1152x896 (4:3)' - or '' when the size is not known."""
    try:
        w, h = int(w), int(h)
    except (TypeError, ValueError):
        return ""
    if w <= 0 or h <= 0:
        return ""
    ratio = w / h
    best = min(_ASPECTS, key=lambda a: abs(a[0] / a[1] - ratio))
    if abs(best[0] / best[1] - ratio) / ratio <= 0.05:
        shape = f"{best[0]}:{best[1]}"
    else:
        from math import gcd

        g = gcd(w, h)
        shape = f"{w // g}:{h // g}"
    return f"{w}x{h} ({shape})"


def prompt_card(cfg: dict, meta: dict) -> str:
    """Render a sidecar into the copy-to-clipboard recipe card.

    Face-redraw model/steps/cfg are not written per-image, so they come from
    the `detail` config block; an empty redraw checkpoint means it reused the
    main one.
    """
    gen = cfg.get("generation") or {}
    det = cfg.get("detail") or {}

    fr = meta.get("face_redraw") or {}
    did_face = bool(fr.get("ok")) and not fr.get("skipped")
    if not fr and meta.get("preview_is_face_redraw"):
        did_face = True

    ck = _short_ckpt(meta.get("checkpoint") or gen.get("checkpoint"))
    fr_model = _short_ckpt(det.get("checkpoint")) if det.get("checkpoint") else ck
    fr_steps = det.get("steps", meta.get("steps", gen.get("steps", "")))
    fr_cfg = det.get("cfg", meta.get("cfg", gen.get("cfg", "")))

    src = meta.get("source_meta") if isinstance(meta.get("source_meta"), dict) else {}
    seed = meta.get("seed")  # the picture's own seed; a face repaint keeps it
    if seed in (None, ""):
        seed = src.get("seed", "")

    lines = [
        f"positive prompt: {meta.get('positive') or ''}",
        f"negative prompt: {meta.get('negative') or ''}",
        f"check point: {ck}",
        f"lora(s): {_fmt_loras(meta.get('loras'))}",
        f"size: {_size_text(meta.get('width') or src.get('width'), meta.get('height') or src.get('height')) or 'unknown'}",
        f"steps: {meta.get('steps', gen.get('steps', ''))}",
        f"cfg: {meta.get('cfg', gen.get('cfg', ''))}",
        f"seed: {seed}",
        f"face redraw: {'yes' if did_face else 'no'}",
    ]
    if did_face:
        lines += [f"model: {fr_model}", f"steps: {fr_steps}", f"cfg: {fr_cfg}"]
    return "\n".join(lines)


def resolve_gallery_path(cfg: dict, rel: str) -> Path:
    """Turn a gallery-relative path into a real file, whichever box owns it.

    Items from a remote box are relative to THAT box's root, so every root is
    tried. The containment check still runs per root, so a crafted path can
    never escape into the wider filesystem.
    """
    rel = (rel or "").replace("\\", "/").lstrip("/")
    for _iid, root in gallery_roots(cfg):
        try:
            path = (root / rel).resolve()
            path.relative_to(root.resolve())
        except (ValueError, OSError):
            continue
        if path.is_file():
            return path
    raise FileNotFoundError(f"not found in any render box: {rel}")


def prompt_card_for(cfg: dict, rel: str) -> str:
    """Same, resolved from a gallery-relative image path."""
    path = resolve_gallery_path(cfg, rel)
    meta = _meta_for(path if path.suffix else path.with_suffix(".webp"))
    if not meta:
        raise FileNotFoundError(f"no metadata for {rel}")
    src = meta.get("source_meta") if isinstance(meta.get("source_meta"), dict) else {}
    if not ((meta.get("width") and meta.get("height")) or (src.get("width") and src.get("height"))):
        # Older pictures never wrote their size. Read it off the picture.
        try:
            from PIL import Image

            with Image.open(path) as im:
                meta = {**meta, "width": im.width, "height": im.height}
        except Exception:
            pass
    return prompt_card(cfg, meta)


def prompt_fields_for(cfg: dict, rel: str) -> dict[str, Any]:
    """The raw recipe values for one image, for loading BACK into a tab.

    prompt_card_for gives a human-readable block for the clipboard; this
    gives the actual fields (positive/negative/seed/checkpoint/loras) so
    Quick Conjure can be repopulated from a gallery pick.
    """
    path = resolve_gallery_path(cfg, rel)
    meta = _meta_for(path if path.suffix else path.with_suffix(".webp"))
    if not meta:
        raise FileNotFoundError(f"no metadata for {rel}")
    src = meta.get("source_meta") if isinstance(meta.get("source_meta"), dict) else {}

    def pick(*keys):
        for k in keys:
            for d in (meta, src):
                v = d.get(k)
                if v not in (None, ""):
                    return v
        return None

    loras = meta.get("loras") or src.get("loras") or []
    lora_out = []
    for lr in loras:
        if isinstance(lr, dict) and lr.get("name"):
            lora_out.append({"name": lr["name"],
                             "weight": lr.get("weight", 1.0)})
    return {
        "positive": pick("positive", "positive_prompt", "prompt") or "",
        "negative": pick("negative", "negative_prompt") or "",
        "seed": pick("seed"),
        "checkpoint": pick("checkpoint"),
        "width": pick("width"),
        "height": pick("height"),
        "steps": pick("steps"),
        "cfg": pick("cfg", "cfg_scale"),
        "loras": lora_out,
        "image_profile": pick("image_profile"),
    }


# What the gallery is willing to move. Stills and clips, nothing else.
_MOVABLE_SUFFIXES = {".webp", ".png", ".jpg", ".jpeg", ".mp4", ".webm", ".mkv", ".mov"}


def _own_day(path: Path, sidecar: Path | None) -> str:
    """The day a file BELONGS to — when it was made, not when it is moved.

    Moving a picture must not relabel it. A batch made across three nights
    lands back in those three night folders, so the gallery's date filter and
    the folder tree keep telling the same story.

    Best source first:
      1. the sidecar's own created_at — written at render time
      2. the run stamp in the filename (run_20260823_233230)
      3. a YYYY-MM-DD folder already in its path
      4. the file's modified time, as a last resort
    """
    from prompt_factory import layout as _layout

    if sidecar and sidecar.is_file():
        try:
            got = json.loads(sidecar.read_text(encoding="utf-8")).get("created_at")
            if got and _layout._DAY_RE.match(str(got)[:10]):
                return str(got)[:10]
        except Exception:
            pass
    got = _layout.date_from_name(path.name)
    if got:
        return got
    for part in reversed(path.parts):
        if _layout._DAY_RE.match(part):
            return part
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d")
    except OSError:
        return datetime.now().strftime("%Y-%m-%d")


def move_gallery_items(
    cfg: dict, rel_paths: list[str], character: str | None
) -> dict[str, Any]:
    """Move chosen files into ``outputs/<their own day>/<Character>/``.

    ``character`` blank moves them OUT of any character folder, back into the
    plain day folder. A name that differs only in case from a folder already
    on disk snaps onto that folder, so "Tom" never grows a "toM" twin.

    Every move is recorded in a ``reorg_manifest_*.json`` beside the project,
    which is the same file the gallery already consults when it is handed a
    path that has since moved — so links from before the move keep resolving.
    """
    from prompt_factory import layout as _layout

    root = outputs_root(cfg)
    who = _layout.resolve_character_name(root, character)
    moved: list[dict[str, str]] = []
    errors: list[str] = []
    skipped: list[str] = []

    for rel in rel_paths:
        rel = str(rel).replace("\\", "/").lstrip("/")
        try:
            src = (root / rel).resolve()
            src.relative_to(root)
        except (ValueError, OSError):
            errors.append(f"outside outputs: {rel}")
            continue
        if not src.is_file():
            errors.append(f"missing: {rel}")
            continue
        if src.suffix.lower() not in _MOVABLE_SUFFIXES:
            errors.append(f"not a picture or video: {rel}")
            continue

        sidecar = _layout.sidecar_for(src)
        day = _own_day(src, sidecar)
        dest_dir = _layout.character_dir(root, day, who)
        if src.parent.resolve() == dest_dir.resolve():
            skipped.append(rel)                     # already where it belongs
            continue

        try:
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = _layout.unique_path(dest_dir / src.name)
            shutil.move(str(src), str(dest))
            rec = {"src": str(src), "dst": str(dest)}

            # The sidecar has to follow, and follow the NEW stem — a collision
            # rename to "-2" would otherwise orphan it from its picture.
            if sidecar and sidecar.is_file():
                jdir = dest_dir / _layout.JSON_DIRNAME
                jdir.mkdir(parents=True, exist_ok=True)
                djson = jdir / f"{dest.stem}.json"
                shutil.move(str(sidecar), str(djson))
                rec["src_json"] = str(sidecar)
                rec["dst_json"] = str(djson)
                # Keep the sidecar honest: the gallery's Character filter reads
                # this, and it must not disagree with the folder tree.
                try:
                    data = json.loads(djson.read_text(encoding="utf-8"))
                    data["character_name"] = who
                    if dest.name != src.name:
                        data["gallery_filename"] = dest.name
                        data["display_name"] = dest.stem
                    djson.write_text(json.dumps(data, indent=1), encoding="utf-8")
                except Exception:
                    pass                            # a moved file beats a tidy one
            forget_cached([str(src), str(sidecar) if sidecar else ""])
            moved.append(rec)
        except Exception as exc:
            errors.append(f"{rel}: {exc}")

    manifest = ""
    if moved:
        try:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            mf = root.parent / f"reorg_manifest_{stamp}.json"
            mf.write_text(json.dumps(moved, indent=1), encoding="utf-8")
            manifest = str(mf)
        except Exception:
            pass                                    # the move itself still stands

    forget_listing()
    return {"moved": [m["dst"] for m in moved], "count": len(moved),
            "skipped": skipped, "errors": errors,
            "character": who, "manifest": manifest}


def delete_gallery_items(cfg: dict, rel_paths: list[str]) -> dict[str, Any]:
    """Send selected gallery files (picture + sidecar) to the recycle bin.

    This does NOT erase anything. Deleting used to call unlink() straight away,
    and one mis-aimed "Select all" destroyed a day's work with no way back.
    Files now move into recycle/ and can be restored to exactly where they came
    from, or removed for good, from Settings. They age out on their own after
    the configured number of days.
    """
    root = outputs_root(cfg)
    deleted: list[str] = []
    errors: list[str] = []
    for rel in rel_paths:
        rel = rel.replace("\\", "/").lstrip("/")
        path = (root / rel).resolve()
        try:
            path.relative_to(root.resolve())
        except ValueError:
            errors.append(f"outside outputs: {rel}")
            continue
        if not path.is_file():
            errors.append(f"missing: {rel}")
            continue
        # The gallery shows clips as well as stills, so a delete has to accept
        # both. It used to be webp-only, which meant deleting a video from the
        # grid failed with "not webp" and the tile stayed put.
        if path.suffix.lower() not in _MOVABLE_SUFFIXES:
            errors.append(f"not a picture or video: {rel}")
            continue
        try:
            # the sidecar may sit in the json/ folder now, not beside the
            # image — without this the delete leaves an orphan behind
            from prompt_factory import recycle as _recycle
            from prompt_factory.layout import sidecar_for

            js = sidecar_for(path)
            _recycle.send_to_bin(cfg, path, js if (js and js.is_file()) else None)
            forget_cached([str(path), str(js) if js else ""])
            deleted.append(rel)
            # orphan temp for same stem under detailed_tmp
            for tmp in root.rglob("detailed_tmp"):
                for f in tmp.glob(f"{path.stem}*"):
                    try:
                        f.unlink()
                    except Exception:
                        pass
        except Exception as exc:
            errors.append(f"{rel}: {exc}")
    forget_listing()
    return {"deleted": deleted, "errors": errors}
