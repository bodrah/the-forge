"""The name book: my model files -> the names CivitAI wants.

CivitAI does not know my file names. It wants an AIR, for example
``urn:air:krea2:unet:civitai:1234567@7654321``. The file name says nothing
reliable about that, so a file is looked up by its SHA-256: the same file is
the same model, whatever it is called here.

Saved in data/civitai_book.json:
    files   {"<path>|<size>|<mtime>": sha256}        (a file is read only once)
    air     {sha256: {"air", "name", "base", "why", "at"}}
"air" is "" when CivitAI does not have the file; "why" then says so.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path
from typing import Any, Callable

import requests

ROOT = Path(__file__).resolve().parents[2]
BOOK = ROOT / "data" / "civitai_book.json"
SITE = "https://civitai.com/api/v1"
EXT = (".safetensors", ".ckpt", ".pt", ".gguf", ".sft")
ASK_AGAIN = 7 * 86400          # a file CivitAI did not have is asked for again after a week
STILL = 20                     # a file that changed less than this many seconds ago may still be copied

# ComfyUI model folder names, per kind of loader.
FOLDERS = {
    "checkpoints": ("checkpoints", "Stable-Diffusion"),
    "diffusion_models": ("diffusion_models", "unet"),
    "loras": ("loras", "Lora", "LyCORIS"),
    "vae": ("vae", "VAE"),
    "clip": ("text_encoders", "clip"),
    "embeddings": ("embeddings", "Embeddings"),
}

# Text encoders and VAEs are not on CivitAI. They come from the makers' own
# public Hugging Face pages. Found by SHA-256 too, so a renamed copy still fits.
_HF = "huggingface"
KNOWN = {
    "54bd5144df0bbc25": ("urn:air:krea2:text_encoders:huggingface:Comfy-Org/Krea-2@main/"
                         "text_encoders/qwen3vl_4b_fp8_scaled.safetensors", "clip"),
    "36f3ff447ef59201": ("urn:air:krea2:text_encoders:huggingface:Comfy-Org/Krea-2@main/"
                         "text_encoders/qwen3vl_4b_bf16.safetensors", "clip"),
    "a70580f0213e6796": ("urn:air:krea2:vae:huggingface:Comfy-Org/Krea-2@main/"
                         "vae/qwen_image_vae.safetensors", "vae"),
    "cd2a512003e2f9f3": ("urn:air:anima:text_encoders:huggingface:circlestone-labs/Anima@main/"
                         "split_files/text_encoders/qwen_3_06b_base.safetensors", "clip"),
}

# When a maker takes a file off CivitAI, the same version in another file format
# can stand in for it: {"<SHA-256 of your file>": ("<AIR>", "<name>")}.
STAND_IN: dict[str, tuple[str, str]] = {}

_LOCK = threading.RLock()
_data: dict[str, Any] | None = None
_read_at = 0            # the change time of the book when it was read last
_index: dict[str, dict[str, Path]] = {}
_index_at = 0.0


def _load() -> dict[str, Any]:
    """The book. Read again when the other program (the Forge or the box) changed it."""
    global _data, _read_at, _index_at
    with _LOCK:
        try:
            changed = BOOK.stat().st_mtime_ns
        except OSError:
            changed = 0
        if _data is None or (changed and changed != _read_at):
            try:
                _data = json.loads(BOOK.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                _data = {}
            if _read_at:
                _index_at = 0.0         # it learned a new file: look at the folders again too
            _data.setdefault("files", {})
            _data.setdefault("air", {})
            for sha, (air, name) in STAND_IN.items():
                if not (_data["air"].get(sha) or {}).get("air"):
                    _data["air"][sha] = {"air": air, "name": name, "base": "Krea 2", "why": "", "at": time.time()}
            _read_at = changed
        return _data


def _save() -> None:
    global _read_at
    with _LOCK:
        BOOK.parent.mkdir(parents=True, exist_ok=True)
        tmp = BOOK.with_suffix(".tmp")
        tmp.write_text(json.dumps(_load(), indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(BOOK)
        _read_at = BOOK.stat().st_mtime_ns


def norm(name: str) -> str:
    return str(name or "").replace("\\", "/").strip("/").lower()


# ── files on this PC ──────────────────────────────────────────────────────
def files(cfg: dict | None = None, fresh: bool = False) -> dict[str, dict[str, Path]]:
    """{kind: {name as ComfyUI lists it, forward slashes: path}}."""
    global _index, _index_at
    with _LOCK:
        if _index and not fresh and time.time() - _index_at < 300:
            return _index
    from prompt_factory.model_roots import model_roots

    out: dict[str, dict[str, Path]] = {k: {} for k in FOLDERS}
    for root in model_roots(cfg):
        for kind, names in FOLDERS.items():
            for folder in names:
                base = root / folder
                if not base.is_dir():
                    continue
                for p in base.rglob("*"):
                    if p.suffix.lower() in EXT and p.is_file():
                        out[kind].setdefault(p.relative_to(base).as_posix(), p)
    with _LOCK:
        _index, _index_at = out, time.time()
    return out


def find(kind: str, name: str, cfg: dict | None = None) -> Path | None:
    """The file behind a name in a workflow. Folder and case may differ."""
    table = files(cfg).get(kind) or {}
    want = norm(name)
    for n, p in table.items():
        if norm(n) == want:
            return p
    base = want.rsplit("/", 1)[-1]
    if not base.endswith(EXT):
        base_stem = base
        hits = [p for n, p in table.items() if Path(n).stem.lower() == base_stem]
    else:
        hits = [p for n, p in table.items() if norm(n).rsplit("/", 1)[-1] == base]
    return hits[0] if hits else None


def _file_key(p: Path) -> str:
    st = p.stat()
    return f"{p}|{st.st_size}|{st.st_mtime_ns}"


def known_sha(p: Path) -> str:
    """The saved SHA-256 of a file, or "" when it was not read yet."""
    try:
        key = _file_key(p)
    except OSError:
        return ""
    got = _load()["files"].get(key)
    if got:
        return got
    try:                            # the Forge may have read this file already
        forge = json.loads((ROOT / "data" / "civitai_hashes.json").read_text(encoding="utf-8"))
        return str(forge.get(key) or "")
    except (OSError, ValueError):
        return ""


def sha_of(p: Path) -> str:
    got = known_sha(p)
    if not got:
        h = hashlib.sha256()
        with p.open("rb") as f:
            for chunk in iter(lambda: f.read(8 * 1024 * 1024), b""):
                h.update(chunk)
        got = h.hexdigest()
    with _LOCK:
        _load()["files"][_file_key(p)] = got
    return got


# ── CivitAI ───────────────────────────────────────────────────────────────
def ask(sha: str) -> dict[str, Any]:
    """What CivitAI calls the file with this SHA-256. Raises when it cannot be asked."""
    for start, (air, _kind) in KNOWN.items():
        if sha.startswith(start):
            return {"air": air, "name": air.rsplit("/", 1)[-1], "base": "", "why": "", "at": time.time()}
    r = requests.get(f"{SITE}/model-versions/by-hash/{sha}", timeout=30)
    if r.status_code == 404:
        return {"air": "", "name": "", "base": "", "why": "CivitAI does not have this file", "at": time.time()}
    r.raise_for_status()
    v = r.json()
    air = str(v.get("air") or "")
    files_ = v.get("files") or []
    mine = next((f for f in files_
                 if str((f.get("hashes") or {}).get("SHA256") or "").lower() == sha), None)
    # One version can hold several files (fp8, bf16 ...). Name the exact one,
    # or CivitAI loads the version's main file instead of mine.
    if air and mine and len(files_) > 1 and "+" not in air:
        air = f"{air}+{mine['id']}"
    model = v.get("model") or {}
    why = "" if air else "CivitAI gives no name for this file"
    return {"air": air, "name": f"{model.get('name') or ''} {v.get('name') or ''}".strip(),
            "base": str(v.get("baseModel") or ""), "why": why, "at": time.time(),
            "status": str(v.get("status") or "")}


def look_up(p: Path) -> dict[str, Any]:
    sha = sha_of(p)
    with _LOCK:
        hit = _load()["air"].get(sha)
    if hit and (hit.get("air") or time.time() - float(hit.get("at") or 0) < ASK_AGAIN):
        return hit
    got = ask(sha)
    with _LOCK:
        _load()["air"][sha] = got
        _save()
    return got


def _added(kind: str, name: str) -> dict[str, Any] | None:
    from prompt_factory.civitai_box import added

    return added.get(kind, name)


def entry(kind: str, name: str, cfg: dict | None = None) -> dict[str, Any] | None:
    """The saved answer for a name. None = not looked up yet. Never waits."""
    row = _added(kind, name)
    if row:
        return row
    p = find(kind, name, cfg)
    if p is None:
        return {"air": "", "why": "this file is not on this PC"}
    sha = known_sha(p)
    return _load()["air"].get(sha) if sha else None


def air_for(kind: str, name: str, cfg: dict | None = None) -> str:
    """The AIR for a name in a workflow; looks it up now if that was not done yet.

    Raises LookupError with a plain sentence when CivitAI cannot use the model.
    """
    if str(name).startswith("urn:air:"):
        return str(name)
    row = _added(kind, name)
    if row:
        return row["air"]
    p = find(kind, name, cfg)
    if p is None:
        raise LookupError(f"'{name}' is not on this PC, so I cannot tell which model CivitAI must use")
    got = look_up(p)
    if not got.get("air"):
        raise LookupError(f"CivitAI does not have the model '{Path(str(name).replace(chr(92), '/')).name}'")
    return got["air"]


def names(kind: str, cfg: dict | None = None) -> list[str]:
    """What the box lists to the Forge: my Krea 2 files CivitAI can use, and what was added by link."""
    from prompt_factory.civitai_box import added

    air = _load()["air"]
    out = list(added.rows().get(kind) or {})
    here = {norm(n).rsplit("/", 1)[-1] for n in out}
    for n, p in files(cfg).get(kind, {}).items():
        if norm(n).rsplit("/", 1)[-1] in here:
            continue
        sha = known_sha(p)
        if sha and ":krea2:" in str((air.get(sha) or {}).get("air") or "").lower():
            out.append(n)
    return sorted(out, key=str.lower)


def _here(p: Path) -> bool:
    """On a disk of this PC. A file on another PC takes far too long to read."""
    if str(p).startswith(("\\\\", "//")):
        return False
    try:
        import ctypes

        return ctypes.windll.kernel32.GetDriveTypeW(str(p)[:3]) != 4        # 4 = network drive
    except (AttributeError, OSError):
        return True


def learn(cfg: dict | None = None, log: Callable[[str], None] = lambda m: print(m, flush=True),
          stop: threading.Event | None = None) -> dict[str, int]:
    """Look up my Krea 2 models and my LoRAs. Only files that are not in the book yet.

    Files that were read before go first (no disk work). A new 13 GB model takes a minute.
    """
    from prompt_factory.generation_settings import _is_krea2

    n = {"known": 0, "found": 0, "missing": 0, "failed": 0, "later": 0}
    before = len(_load()["files"])
    table = files(cfg, fresh=True)
    todo = [("diffusion_models", k, p) for k, p in table["diffusion_models"].items() if _is_krea2(k, cfg)]
    todo += [(kind, k, p) for kind in ("vae", "clip", "loras") for k, p in table[kind].items()
             if kind == "loras" or any(x in k.lower() for x in ("qwen3vl", "qwen_image"))]
    todo = [t for t in todo if _here(t[2])]
    for kind, name, p in sorted(todo, key=lambda t: (not known_sha(t[2]), t[0] == "loras")):
        if stop is not None and stop.is_set():
            break
        had = _load()["air"].get(known_sha(p) or "?")
        if had and (had.get("air") or time.time() - float(had.get("at") or 0) < ASK_AGAIN):
            n["known"] += 1
            with _LOCK:
                _load()["files"].setdefault(_file_key(p), known_sha(p))
            continue
        try:
            if 0 <= time.time() - p.stat().st_mtime < STILL:
                n["later"] += 1
                continue
        except OSError:
            continue                    # it is gone again
        try:
            got = look_up(p)
            n["found" if got.get("air") else "missing"] += 1
            log(f"{kind}: {name} -> {got.get('air') or got.get('why')}")
        except Exception as e:  # noqa: BLE001 - one bad answer must not end the round
            n["failed"] += 1
            log(f"{kind}: {name} -> could not look it up: {e}")
        time.sleep(0.3)
    if n["found"] or n["missing"] or len(_load()["files"]) != before:
        _save()                         # a save tells the Forge to look again: only when there is news
    return n


if __name__ == "__main__":
    from prompt_factory.config import load_config

    print(learn(load_config(None)))
