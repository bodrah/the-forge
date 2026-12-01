"""Put a LoRA from another computer into this Forge.

Why this is more than "save the file":

  * They are big (46 MB to 7.6 GB here) and the link may be a phone on Tailscale, so the file goes up in
    8 MB pieces that can be resumed. A dropped connection costs one piece, not the whole file.
  * The models drive is a USB drive that has reset and even changed its letter. Every step checks the drive is
    there and says what is wrong, instead of failing with a stack trace.
  * `.pt` / `.ckpt` / `.bin` files are Python pickles: loading one can run code. Only `.safetensors` is accepted.
  * A half-sent or damaged file must never reach ComfyUI. The header is checked against the real file size.
  * The same file under another name is noticed (by content), not stored twice. Disk is tight.
  * The picker decides which LoRAs to offer by FAMILY. A file called `my_lora.safetensors` tells nobody which
    model it fits, so the family is read from the file itself (its metadata and key names) and remembered.
  * The disk work runs off the web server's event loop, so a stalled USB drive cannot freeze the whole Forge.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import struct
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

CHUNK = 8 * 1024 * 1024
MAX_CHUNK = 64 * 1024 * 1024
MAX_HEADER = 64 * 1024 * 1024
DEFAULT_MAX_GB = 16.0            # the LTX distilled LoRA here is 7.6 GB
SESSION_DAYS = 3

# id -> (label, folder under loras/, what the LoRA picker calls this family)
# The folders match what the downloader already uses (downloads/civitai.py FAMILY_SUBDIR).
FAMILIES: dict[str, tuple[str, str, set[str]]] = {
    "illustrious": ("Illustrious / SDXL / Pony", "illustrious", {"sdxl"}),
    "anima": ("Anima", "anima", {"anima"}),
    "krea2": ("Krea 2", "", {"krea2"}),
    "flux": ("Flux", "flux", {"flux"}),
    "ltx": ("LTX video", "LTX-2.3", {"video"}),
    "other": ("Other / not sure", "", {"other"}),
}


class LoraError(Exception):
    """A problem the user can act on. `status` is the HTTP code to answer with."""

    def __init__(self, message: str, status: int = 400, **extra: Any):
        super().__init__(message)
        self.message = message
        self.status = status
        self.extra = extra


# ── where things live ──────────────────────────────────────────────────
def _state_path() -> Path:
    return Path(os.environ.get("FORGE_UPLOAD_STATE") or ROOT / "data" / "lora_uploads.json")


def _families_path() -> Path:
    return Path(os.environ.get("FORGE_LORA_FAMILIES") or ROOT / "data" / "lora_families.json")


def models_root(cfg: dict[str, Any]) -> Path:
    from prompt_factory.downloads import manager

    return manager.models_root_from_cfg(cfg)


def loras_dir(cfg: dict[str, Any]) -> Path:
    """The loras folder, or a LoraError that says exactly what is missing. Called before every step."""
    root = models_root(cfg)
    try:
        ok = root.is_dir()
    except OSError:
        ok = False
    if not ok:
        raise LoraError(
            f"The models folder is not available: {root}\n"
            "If the Samsung drive came back under a different letter, give it its old letter back "
            "(or fix paths in config.yaml), then try again. Nothing was lost.",
            status=503)
    return root / "loras"


def max_bytes(cfg: dict[str, Any]) -> int:
    return int(float((cfg.get("lora_upload") or {}).get("max_gb", DEFAULT_MAX_GB)) * 1024 ** 3)


# ── names ──────────────────────────────────────────────────────────────
_BAD = re.compile(r'[<>:"|?*\x00-\x1f\\/]')
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def safe_name(name: str) -> str:
    """A file name that cannot escape the folder or break Windows. Raises LoraError if it is not a .safetensors."""
    base = Path(str(name or "").replace("\\", "/")).name
    base = _BAD.sub("_", base).strip().rstrip(". ")
    stem, ext = os.path.splitext(base)
    if ext.lower() != ".safetensors":
        raise LoraError(
            "Only .safetensors files are accepted. Older .pt / .ckpt / .bin files are Python pickles and can run "
            "code when they are loaded, so the Forge will not take them. Ask where you got it for a .safetensors "
            "copy, or convert it first.", status=415)
    stem = stem.strip().rstrip(". ")
    if not stem:
        raise LoraError("That file has no usable name.")
    if stem.lower() in _RESERVED:
        stem = "_" + stem
    return stem[:140] + ".safetensors"


def _inside(base: Path, p: Path) -> bool:
    try:
        p.resolve().relative_to(base.resolve())
        return True
    except (ValueError, OSError):
        return False


# ── reading the file ───────────────────────────────────────────────────
def read_header(path: Path) -> tuple[dict[str, Any], int]:
    """The .safetensors header, checked against the real file size. Raises LoraError if it is not a whole,
    valid file. Returns (header, tensor count)."""
    size = path.stat().st_size
    if size < 16:
        raise LoraError("That file is too small to be a LoRA.")
    with open(path, "rb") as f:
        n = struct.unpack("<Q", f.read(8))[0]
        if n <= 0 or n > MAX_HEADER or 8 + n > size:
            raise LoraError("That is not a valid .safetensors file (its header is wrong). "
                            "It may be damaged or cut short. Try sending it again.")
        raw = f.read(n)
    try:
        hdr = json.loads(raw.decode("utf-8"))
    except Exception:
        raise LoraError("That is not a valid .safetensors file (its header cannot be read).") from None
    if not isinstance(hdr, dict):
        raise LoraError("That is not a valid .safetensors file.")
    end, tensors = 0, 0
    for k, v in hdr.items():
        if k == "__metadata__":
            continue
        try:
            b, e = v["data_offsets"]
            if not (isinstance(b, int) and isinstance(e, int) and 0 <= b <= e):
                raise ValueError
        except Exception:
            raise LoraError("That is not a valid .safetensors file (a tensor entry is broken).") from None
        end = max(end, e)
        tensors += 1
    if tensors == 0:
        raise LoraError("That file contains no weights.")
    if size < 8 + n + end:
        raise LoraError(f"The file is incomplete: it should be {8 + n + end:,} bytes but only {size:,} arrived. "
                        "Send it again.")
    return hdr, tensors


_LORA_KEY = re.compile(r"lora_|\.alpha$|lokr|loha|hada_|\.diff(_b)?$|lora[AB]\b|dora_scale", re.I)


def detect_family(hdr: dict[str, Any], filename: str = "") -> dict[str, Any]:
    """Which model family does this LoRA fit? Read from the file itself, not just its name.

    Built from the LoRAs actually in this library: Anima, Krea 2 and SDXL write their family into the file's
    metadata; LTX and Flux are recognised by their layer names. Returns the family id, how sure we are
    ("high" = the file says so, "medium" = its layer names say so, "low" = only its file name hints), and why.
    """
    meta = {str(k): str(v) for k, v in (hdr.get("__metadata__") or {}).items()}
    keys = [k for k in hdr if k != "__metadata__"]
    ident = " ".join(meta.get(k, "") for k in ("modelspec.architecture", "ss_base_model_version")).lower()
    sample = " ".join(keys[:600]).lower()
    reasons: list[str] = []
    fam, conf = "", "unknown"

    def has(s: str) -> bool:
        return s in sample

    def ctx_dim() -> int | None:
        for k in keys:
            lk = k.lower()
            if ("attn2_to_k" in lk or "attn2.to_k" in lk) and ("lora_down" in lk or "lora_a" in lk):
                shape = hdr[k].get("shape") or []
                if len(shape) == 2:
                    return int(shape[1])
        return None

    # 1. the file says what it is
    for needle, f in (("krea2", "krea2"), ("krea 2", "krea2"), ("anima", "anima"), ("flux", "flux"), ("ltx", "ltx"),
                      ("stable-diffusion-xl", "illustrious"), ("sdxl", "illustrious"),
                      ("illustrious", "illustrious"), ("pony", "illustrious"), ("noob", "illustrious")):
        if needle in ident:
            fam, conf = f, "high"
            reasons.append(f'its metadata says "{needle}"')
            break
    # 2. its layer names say what it is
    if not fam:
        if has(".attn.gate") and has("diffusion_model.blocks."):
            fam, conf = "krea2", "medium"; reasons.append("its layers match a Krea 2 LoRA")
        elif has("cross_attn_k_proj") or has("adaln_modulation_cross_attn"):
            fam, conf = "anima", "medium"; reasons.append("its layers match an Anima LoRA")
        elif has("double_blocks") or has("single_blocks") or has("single_transformer_blocks"):
            fam, conf = "flux", "medium"; reasons.append("its layers match a Flux LoRA")
        elif has("transformer_blocks") and (has("adaln_single") or ctx_dim() == 4096):
            fam, conf = "ltx", "medium"; reasons.append("its layers match an LTX video LoRA")
        elif has("lora_te2_") or ctx_dim() == 2048:
            fam, conf = "illustrious", "medium"; reasons.append("its layers match an SDXL / Illustrious LoRA")
        elif ctx_dim() == 768 or has("lora_te_"):
            fam, conf = "other", "medium"; reasons.append("it looks like an old Stable Diffusion 1.5 LoRA")
    # 3. last resort: the file name (the old way)
    if not fam:
        s = filename.lower()
        for rx, f in ((r"ltx|wan[_-]?2|hunyuan", "ltx"), (r"anima(?![a-z])|qwen", "anima"), (r"krea", "krea2"),
                      (r"flux", "flux"), (r"illustrious|illust|ilxl|noob|pony|sdxl|\bxl\b", "illustrious")):
            if re.search(rx, s):
                fam, conf = f, "low"; reasons.append("only its file name hints at this")
                break
    looks_like_lora = any(_LORA_KEY.search(k) for k in keys[:300])
    return {
        "family": fam,
        "confidence": conf,
        "reasons": reasons,
        "looks_like_lora": looks_like_lora,
        "base": meta.get("ss_base_model_version", ""),
        "architecture": meta.get("modelspec.architecture", ""),
        "title": meta.get("modelspec.title") or meta.get("ss_output_name") or "",
        "trigger_hints": _tag_hints(meta),
    }


def _tag_hints(meta: dict[str, str], n: int = 8) -> list[str]:
    """The most frequent training tags (kohya writes them into the file). Only a hint: not always trigger words."""
    try:
        freq = json.loads(meta.get("ss_tag_frequency") or "{}")
    except Exception:
        return []
    total: dict[str, int] = {}
    for _ds, tags in (freq or {}).items():
        if isinstance(tags, dict):
            for t, c in tags.items():
                total[str(t).strip()] = total.get(str(t).strip(), 0) + int(c or 0)
    return [t for t, _ in sorted(total.items(), key=lambda kv: -kv[1])[:n] if t]


# ── the family memory (what the LoRA picker reads) ─────────────────────
_fam_cache: dict[str, Any] = {"mtime": None, "data": {}}
_fam_lock = threading.Lock()


def _load_families() -> dict[str, str]:
    p = _families_path()
    try:
        mt = p.stat().st_mtime_ns
    except OSError:
        return {}
    if _fam_cache["mtime"] != mt:
        try:
            _fam_cache["data"] = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            _fam_cache["data"] = {}
        _fam_cache["mtime"] = mt
    return _fam_cache["data"]


def _key(ref: str) -> str:
    return Path(str(ref or "").replace("\\", "/")).name.lower()


def family_override(ref: str) -> set[str]:
    """The picker families saved for this LoRA (empty = none saved: fall back to the folder and file name)."""
    fam = _load_families().get(_key(ref))
    return set(FAMILIES[fam][2]) if fam in FAMILIES else set()


def set_family(ref: str, family: str) -> None:
    if family not in FAMILIES:
        raise LoraError("Unknown family.")
    with _fam_lock:
        p = _families_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        data = dict(_load_families())
        data[_key(ref)] = family
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(tmp, p)
        _fam_cache["mtime"] = None


# ── upload sessions ────────────────────────────────────────────────────
_lock = threading.RLock()

# What the background "check it and file it" step is doing, per upload. In memory only: if the Forge restarts the
# page simply asks again and the upload session on disk is still there.
_runtime: dict[str, dict[str, Any]] = {}
STAGES = {
    "checking": "Checking the file",
    "hashing": "Verifying every byte",
    "comparing": "Looking for a duplicate",
    "filing": "Filing it in the right folder",
    "done": "Done",
    "error": "Stopped",
}


def _load_sessions() -> dict[str, dict[str, Any]]:
    try:
        return json.loads(_state_path().read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_sessions(data: dict[str, dict[str, Any]]) -> None:
    p = _state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def get_session(uid: str) -> dict[str, Any]:
    with _lock:
        s = _load_sessions().get(uid)
    if not s:
        raise LoraError("That upload is not known any more. Start it again.", 404)
    return s


def part_size(sess: dict[str, Any]) -> int:
    try:
        return Path(sess["part"]).stat().st_size
    except OSError:
        return 0


def open_part(sess: dict[str, Any]):
    p = Path(sess["part"])
    p.parent.mkdir(parents=True, exist_ok=True)
    return open(p, "ab")


def sync_close(fh) -> None:
    try:
        fh.flush()
        os.fsync(fh.fileno())      # the data must be on the drive before we say "got it": a reset would lose it
    finally:
        fh.close()


def _purge_old(data: dict[str, dict[str, Any]]) -> None:
    cutoff = time.time() - SESSION_DAYS * 86400
    for uid in [u for u, s in data.items() if s.get("created", 0) < cutoff]:
        try:
            Path(data[uid]["part"]).unlink(missing_ok=True)
        except OSError:
            pass
        data.pop(uid, None)


def start(cfg: dict[str, Any], *, name: str, size: int, family: str = "auto", overwrite: bool = False,
          friendly: str = "", triggers: str = "") -> dict[str, Any]:
    """Begin (or resume) one upload. Everything that can be refused is refused HERE, before any bytes are sent."""
    final = safe_name(name)
    try:
        size = int(size)
    except (TypeError, ValueError):
        raise LoraError("The file size is missing.") from None
    if size < 16:
        raise LoraError("That file is empty.")
    if size > max_bytes(cfg):
        raise LoraError(f"That file is {size / 1024 ** 3:.1f} GB. The limit is {max_bytes(cfg) / 1024 ** 3:.0f} GB "
                        "(change lora_upload.max_gb in config.yaml).", 413)
    if family != "auto" and family not in FAMILIES:
        raise LoraError("Unknown family.")
    base = loras_dir(cfg)
    try:
        free = shutil.disk_usage(models_root(cfg)).free
    except OSError as e:
        raise LoraError(f"The models drive did not answer: {e}", 503) from None
    if free < size * 1.05 + 1024 ** 3:
        raise LoraError(f"Not enough free space on the models drive: {free / 1024 ** 3:.1f} GB free, "
                        f"{size / 1024 ** 3:.1f} GB needed (plus 1 GB spare).", 507)
    # An upload of the same file that was cut off earlier: carry on from where it stopped.
    with _lock:
        data = _load_sessions()
        _purge_old(data)
        for uid, s in data.items():
            if s["name"] == final and s["size"] == size and part_size(s) <= size:
                s.update(family=family, overwrite=bool(overwrite), friendly=friendly, triggers=triggers)
                _save_sessions(data)
                return _public(uid, s)
        # Only one place a new file can go before we know its family; the exact folder is chosen at the end.
        # (compared by name, not with a glob: a name like "a[1].safetensors" would be read as a pattern)
        existing = [p for p in base.rglob("*.safetensors")
                    if p.name.lower() == final.lower() and "_removed" not in p.parts] if base.is_dir() else []
        if existing and not overwrite:
            raise LoraError(
                f"A LoRA named {final} is already here ({existing[0].relative_to(base).as_posix()}). "
                "Tick 'Replace it' to overwrite, or rename the file.", 409, exists=True,
                same_size=existing[0].stat().st_size == size)
        uid = secrets.token_hex(8)
        part = base / f".upload-{uid}-{final}.part"
        s = {"name": final, "size": size, "family": family, "overwrite": bool(overwrite), "friendly": friendly,
             "triggers": triggers, "part": str(part), "created": time.time()}
        data[uid] = s
        _save_sessions(data)
    base.mkdir(parents=True, exist_ok=True)
    return _public(uid, s)


def _public(uid: str, s: dict[str, Any]) -> dict[str, Any]:
    return {"id": uid, "name": s["name"], "size": s["size"], "received": part_size(s), "chunk": CHUNK}


def abort(uid: str) -> None:
    with _lock:
        data = _load_sessions()
        s = data.pop(uid, None)
        _save_sessions(data)
    if s:
        try:
            Path(s["part"]).unlink(missing_ok=True)
        except OSError:
            pass


def sha256_file(path: Path, progress=None) -> str:
    h = hashlib.sha256()
    total = path.stat().st_size
    done = 0
    with open(path, "rb") as f:
        while True:
            b = f.read(CHUNK)
            if not b:
                break
            h.update(b)
            done += len(b)
            if progress:
                progress(done, total)
    return h.hexdigest()


def _find_same_content(base: Path, part: Path, size: int, digest: str) -> Path | None:
    """Another LoRA with exactly these bytes (same size first, so only a few files are ever hashed)."""
    for p in base.rglob("*.safetensors"):
        if p == part or "_removed" in p.parts:
            continue
        try:
            if p.stat().st_size == size and sha256_file(p) == digest:
                return p
        except OSError:
            continue
    return None


def finish(cfg: dict[str, Any], uid: str, progress=None) -> dict[str, Any]:
    """Check the finished upload, work out its family, file it, and make it visible to ComfyUI.

    `progress(stage, done, total)` is told what it is doing, so the page can show it. The slow "refresh ComfyUI's
    lists" step is NOT done here: the file is usable the moment it is filed, and the refresh follows in the
    background (see _run_finish)."""
    def prog(stage: str, done: int = 0, total: int = 0) -> None:
        if progress:
            progress(stage, done, total)

    sess = get_session(uid)
    base = loras_dir(cfg)
    prog("checking")
    part = Path(sess["part"])
    size = part_size(sess)
    if size != sess["size"]:
        raise LoraError(f"Not all of the file arrived: {size:,} of {sess['size']:,} bytes. Carry on sending it.",
                        409, received=size)
    hdr, _n = read_header(part)                        # raises if it is damaged or incomplete
    det = detect_family(hdr, sess["name"])
    warnings: list[str] = []
    if not det["looks_like_lora"]:
        warnings.append("This does not look like a LoRA. It may be a full model (checkpoint). It was still saved, "
                        "but it will not work in the LoRA list.")

    digest = sha256_file(part, lambda d, t: prog("hashing", d, t))
    prog("comparing")
    twin = _find_same_content(base, part, size, digest) if base.is_dir() else None
    if twin is not None and not sess.get("overwrite"):
        part.unlink(missing_ok=True)
        abort(uid)
        return {"ok": True, "duplicate": True, "name": sess["name"], "duplicate_of": twin.relative_to(base).as_posix(),
                "message": f"You already have this exact file as {twin.relative_to(base).as_posix()}. "
                           "Nothing new was added."}

    # Which family? Your choice wins; otherwise what the file says; otherwise the root folder.
    chosen = sess["family"]
    fam = chosen if chosen != "auto" else (det["family"] or "")
    if chosen != "auto" and det["family"] and det["family"] != chosen and det["confidence"] in ("high", "medium"):
        warnings.append(f"You chose {FAMILIES[chosen][0]}, but the file looks like {FAMILIES[det['family']][0]} "
                        f"({'; '.join(det['reasons'])}). It was filed under your choice.")
    if not fam:
        warnings.append("The file does not say which model it fits, so it went into the main loras folder. "
                        "Set its family under 'Your LoRAs' so it shows for the right models.")
    folder = FAMILIES[fam][1] if fam in FAMILIES else ""
    dest_dir = base / folder if folder else base
    dest = dest_dir / sess["name"]
    if not _inside(base, dest):
        raise LoraError("That name would land outside the loras folder.")
    if dest.exists() and not sess.get("overwrite"):
        raise LoraError(f"{sess['name']} is already in {folder or 'loras'}. Tick 'Replace it' to overwrite.", 409)
    prog("filing")
    dest_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(part, dest)                         # one step: the file appears whole or not at all
    except PermissionError:
        raise LoraError("That file is in use right now (a render may be using it). Try again in a minute.", 423) from None
    except OSError as e:
        raise LoraError(f"The drive refused the file: {e}", 503) from None
    for d in (dest_dir, base):                         # ComfyUI re-reads a folder only when its modified time moves
        try:
            os.utime(d, None)
        except OSError:
            pass

    side = {"name": sess.get("friendly") or det["title"] or "", "triggers": sess.get("triggers") or "",
            "family": fam or None, "source": "upload", "sha256": digest,
            "uploaded": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    try:
        dest.with_suffix(".json").write_text(json.dumps(side, indent=1), encoding="utf-8")
    except OSError:
        warnings.append("The trigger words could not be saved next to the file.")
    if fam:
        set_family(dest.name, fam)
    if sess.get("friendly"):
        try:
            from prompt_factory import model_names

            model_names.set_name(dest.name, sess["friendly"], source="manual")
        except Exception:
            pass
    with _lock:
        data = _load_sessions()
        data.pop(uid, None)
        _save_sessions(data)

    rel = dest.relative_to(base).as_posix()
    return {"ok": True, "duplicate": False, "name": dest.name, "rel": rel, "ref": rel.replace("/", "\\"),
            "family": fam or None, "detected": det, "warnings": warnings, "sha256": digest, "size": size,
            "refresh": "background"}


# ── finishing in the background, with progress anyone can read ─────────
def _record(kind: str, sess: dict[str, Any], cfg: dict[str, Any], **kw: Any) -> None:
    """Leave a line in the downloads history ("Completed rituals"), so an upload is not a thing that just vanished."""
    try:
        from prompt_factory.downloads import manager

        manager.record_external(source="upload", filename=sess["name"], subdir="loras (upload)",
                                dest=kw.pop("dest", f"loras/{sess['name']}"), size=int(sess["size"]), status=kind, **kw)
    except Exception:
        pass


def finish_async(cfg: dict[str, Any], uid: str) -> dict[str, Any]:
    """Start the check-and-file step and return AT ONCE. A 7 GB file takes a while to verify, and a page that says
    nothing for a minute looks broken. Ask status(uid) how it is going."""
    sess = get_session(uid)
    got = part_size(sess)
    if got != sess["size"]:
        raise LoraError(f"Not all of the file arrived: {got:,} of {sess['size']:,} bytes. Carry on sending it.",
                        409, received=got)
    with _lock:
        cur = _runtime.get(uid)
        if cur and cur.get("running"):
            return {"started": True, "already": True}
        _runtime[uid] = {"running": True, "stage": "checking", "done": 0, "total": sess["size"], "result": None,
                         "error": None, "name": sess["name"], "started": time.time()}
        cutoff = time.time() - 3600
        for k in [k for k, v in _runtime.items() if not v.get("running") and v.get("started", 0) < cutoff]:
            _runtime.pop(k, None)
    threading.Thread(target=_run_finish, args=(cfg, uid, sess), daemon=True, name=f"lora-finish-{uid[:6]}").start()
    return {"started": True}


def _run_finish(cfg: dict[str, Any], uid: str, sess: dict[str, Any]) -> None:
    def prog(stage: str, done: int = 0, total: int = 0) -> None:
        with _lock:
            rt = _runtime.get(uid)
            if rt:
                rt.update(stage=stage, done=done, total=total or rt["total"])

    try:
        out = finish(cfg, uid, progress=prog)
    except LoraError as e:
        with _lock:
            _runtime[uid].update(running=False, stage="error", error={"detail": e.message, "status": e.status, **e.extra})
        if e.status != 409:                            # 409 = "not all arrived": still resumable, not a failure
            _record("error", sess, cfg, error=e.message)
        if e.status in (400, 413, 415):                # a damaged or wrong file cannot be fixed by resuming:
            abort(uid)                                 # drop the leftover so nothing sits "active" forever
        return
    except Exception as e:                             # never leave the page waiting on a thread that died
        with _lock:
            _runtime[uid].update(running=False, stage="error", error={"detail": f"{type(e).__name__}: {e}", "status": 500})
        _record("error", sess, cfg, error=f"{type(e).__name__}: {e}")
        return
    with _lock:
        _runtime[uid].update(running=False, stage="done", result=out)
    _record("done", sess, cfg, dest=out.get("rel") or "", family=out.get("family"))
    if not out.get("duplicate"):
        try:                                           # slow (scans every model folder): after the file is usable
            from prompt_factory.downloads import manager

            manager.post_download_refresh(cfg)
        except Exception:
            pass


def status(uid: str) -> dict[str, Any]:
    """Where an upload is: still sending, or which step of the check-and-file it is on, or how it ended."""
    with _lock:
        rt = dict(_runtime[uid]) if uid in _runtime else None
    if rt:
        return {"id": uid, "name": rt["name"], "stage": rt["stage"], "stage_label": STAGES.get(rt["stage"], rt["stage"]),
                "done": rt["done"], "total": rt["total"], "running": rt["running"], "result": rt["result"],
                "error": rt["error"], "elapsed": round(time.time() - rt["started"], 1)}
    return _public(uid, get_session(uid))


def job_rows() -> list[dict[str, Any]]:
    """Uploads in progress, shaped like downloads, so "Active rituals" shows them with a progress bar."""
    rows: list[dict[str, Any]] = []
    with _lock:
        sessions = _load_sessions()
        runtime = {k: dict(v) for k, v in _runtime.items()}
    for uid, s in sessions.items():
        rt = runtime.get(uid)
        sent = part_size(s)
        try:
            idle = time.time() - Path(s["part"]).stat().st_mtime
        except OSError:
            idle = time.time() - s.get("created", time.time())
        if rt and rt.get("running"):
            what = STAGES.get(rt["stage"], rt["stage"])
            done, total = (rt["done"], rt["total"]) if rt["stage"] == "hashing" else (s["size"], s["size"])
            status_ = "running"
        else:
            what = "sending" if sent < s["size"] else "waiting to be filed"
            done, total = sent, s["size"]
            status_ = "running" if idle < 120 else "paused"          # nothing for 2 minutes: the upload was cut off
        rows.append({"id": "up-" + uid, "source": "upload", "url": "", "dest": f"loras/{s['name']}",
                     "filename": s["name"], "subdir": f"upload · {what}", "box": "", "status": status_,
                     "bytes_done": done, "bytes_total": total, "error": None, "family": s.get("family"),
                     "model_type": "LORA", "created_at": s.get("created", 0), "finished_at": None,
                     "meta": {"upload": True, "idle_seconds": int(idle)}})
    return rows


# ── the library: look at, re-file and remove what is there ─────────────
def library(cfg: dict[str, Any], limit: int = 3000) -> dict[str, Any]:
    base = loras_dir(cfg)
    saved = _load_families()
    items: list[dict[str, Any]] = []
    if base.is_dir():
        for p in base.rglob("*.safetensors"):
            if "_removed" in p.parts or p.name.startswith(".upload-"):
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            rel = p.relative_to(base).as_posix()
            fam, src = saved.get(p.name.lower()), "saved"
            if fam not in FAMILIES:
                fam, src = None, ""
                top = rel.split("/")[0].lower() if "/" in rel else ""
                for fid, (_lbl, folder, _s) in FAMILIES.items():
                    if folder and top == folder.lower():
                        fam, src = fid, "folder"
            items.append({"rel": rel, "name": p.name, "size": st.st_size, "mtime": st.st_mtime,
                          "family": fam, "family_source": src})
    items.sort(key=lambda i: -i["mtime"])
    return {"root": str(base), "count": len(items), "items": items[:limit],
            "families": {k: v[0] for k, v in FAMILIES.items()}}


def set_family_for(cfg: dict[str, Any], rel: str, family: str) -> None:
    base = loras_dir(cfg)
    p = base / rel
    if not _inside(base, p) or not p.is_file():
        raise LoraError("No such LoRA.", 404)
    set_family(p.name, family)


def remove(cfg: dict[str, Any], rel: str) -> str:
    """Move a LoRA (and its notes) to _removed/ instead of erasing it, so a mistake can be undone by hand."""
    base = loras_dir(cfg)
    p = base / rel
    if not _inside(base, p) or not p.is_file() or "_removed" in p.parts:
        raise LoraError("No such LoRA.", 404)
    trash = models_root(cfg) / "_removed" / "loras" / Path(rel)
    trash.parent.mkdir(parents=True, exist_ok=True)
    if trash.exists():
        trash = trash.with_name(f"{trash.stem}.{int(time.time())}{trash.suffix}")
    try:
        shutil.move(str(p), str(trash))
        side = p.with_suffix(".json")
        if side.is_file():
            shutil.move(str(side), str(trash.with_suffix(".json")))
        os.utime(p.parent, None)
    except OSError as e:
        raise LoraError(f"Could not move it: {e}", 503) from None
    return str(trash)
