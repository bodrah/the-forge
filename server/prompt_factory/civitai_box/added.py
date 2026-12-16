"""Models and LoRAs added with a CivitAI link. Their files need not be on this PC.

Saved in data/civitai_added.json:
    {"diffusion_models": {name: row}, "loras": {name: row}}
    row = {"air", "title", "base", "words", "buzz", "page", "at"}
"name" is the maker's own file name, so it fits when you download the file
later. The Forge writes this list; the box program only reads it.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

from prompt_factory.civitai_box import book

ROOT = Path(__file__).resolve().parents[2]
FILE = ROOT / "data" / "civitai_added.json"
KINDS = {"checkpoint": "diffusion_models", "unet": "diffusion_models", "lora": "loras", "locon": "loras", "dora": "loras"}

_LOCK = threading.RLock()
_rows: dict[str, dict[str, dict[str, Any]]] = {}
_short: dict[str, dict[str, str]] = {}          # kind -> {file name in small letters: name}
_seen: tuple[str, int] = ("", -1)


class NotAdded(Exception):
    """The link cannot be added. The text says why."""


def _bare(name: str) -> str:
    return book.norm(name).rsplit("/", 1)[-1]


def rows() -> dict[str, dict[str, dict[str, Any]]]:
    """The whole list. Read again only when the file changed."""
    global _rows, _short, _seen
    try:
        now = (str(FILE), FILE.stat().st_mtime_ns)
    except OSError:
        now = (str(FILE), 0)
    with _LOCK:
        if now != _seen:
            got: Any = {}
            if now[1]:
                try:
                    got = json.loads(FILE.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    if _seen[0] == now[0]:
                        return _rows            # being written right now: the old list still counts
            _rows = {k: dict((got or {}).get(k) or {}) for k in ("diffusion_models", "loras")}
            _short = {k: {_bare(n): n for n in t} for k, t in _rows.items()}
            _seen = now
        return _rows


def get(kind: str, name: str | None) -> dict[str, Any] | None:
    """The row of an added model, or None. Folder and big letters do not matter."""
    if not name:
        return None
    table = rows().get(kind)
    if not table:
        return None
    want = _bare(name)
    if not want.endswith(book.EXT):
        want += ".safetensors"
    hit = _short[kind].get(want)
    return table.get(hit) if hit else None


def _save(new: dict[str, dict[str, dict[str, Any]]]) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(new, indent=1, ensure_ascii=False), encoding="utf-8")
    for n in range(20):                         # Windows: the box program may read it this moment
        try:
            tmp.replace(FILE)
            return
        except PermissionError:
            if n == 19:
                raise
            time.sleep(0.05)


def parse(text: str) -> tuple[int | None, int | None]:
    """(model id, version id) out of a link to CivitAI, its short name (AIR), or a number."""
    s = str(text or "").strip()
    m = re.search(r"(?:^|:)(\d+)@(\d+)", s)
    if m:
        return int(m.group(1)), int(m.group(2))
    if s.isdigit():
        return int(s), None
    if not re.match(r"(?:https?://)?(?:[\w-]+\.)*civitai\.[a-z]+/", s, re.I):
        return None, None
    v = re.search(r"modelVersionId=(\d+)", s) or re.search(r"/(?:download/models|model-versions)/(\d+)", s)
    m = None if v and "/download/" in s else re.search(r"/models/(\d+)", s)
    return (int(m.group(1)) if m else None), (int(v.group(1)) if v else None)


def _krea2(base: Any) -> bool:
    return str(base or "").lower().replace(" ", "").startswith("krea2")


def _asked(got: dict[str, Any]) -> dict[str, Any]:
    if got.get("error"):
        raise NotAdded("CivitAI does not have this model" if got.get("status_code") == 404
                       else f"CivitAI does not answer: {got['error']}")
    return got


def test_job(kind: str, air: str) -> dict[str, Any]:
    """A normal small job with this model, only to ask what it costs."""
    step = {"engine": "comfy", "ecosystem": "krea2", "model": "raw", "operation": "createImage",
            "prompt": "a red apple on a table", "width": 832, "height": 1216, "steps": 8, "cfgScale": 1.0,
            "seed": 1, "sampler": "euler", "scheduler": "simple", "quantity": 1, "outputFormat": "png"}
    step.update({"loras": {air: 1.0}} if kind == "loras" else {"diffusionModel": air})
    return step


def add(link: str, site: Any, api: Any, mode: str, cfg: dict | None = None) -> tuple[str, str, dict[str, Any], bool]:
    """Put the model behind a link in the list: (kind, name, row, was it there already).

    site = CivitaiClient, api = Civitai. Costs nothing: CivitAI only says what a
    picture WOULD cost. If it refuses that, the model cannot be used at all.
    """
    mid, vid = parse(link)
    if not mid and not vid:
        raise NotAdded("This is not a link to a CivitAI model")
    if not vid:
        versions = _asked(site.model_info(mid)).get("modelVersions") or []
        vid = next((v["id"] for v in versions if _krea2(v.get("baseModel"))), None)
        if not vid:
            base = (versions[0].get("baseModel") if versions else "") or "unknown"
            raise NotAdded(f"This is a model for {base}. CivitAI makes Krea 2 pictures only")
    ver = _asked(site.version_info(vid))
    model = ver.get("model") or {}
    mid = ver.get("modelId") or mid
    kind = KINDS.get(str(model.get("type") or "").lower())
    if not kind:
        raise NotAdded(f"This is not a model or a LoRA ({model.get('type') or 'unknown'})")
    if not _krea2(ver.get("baseModel")):
        raise NotAdded(f"This is for {ver.get('baseModel') or 'unknown'}. CivitAI makes Krea 2 pictures only")
    air = str(ver.get("air") or "") or \
        f"urn:air:krea2:{'lora' if kind == 'loras' else 'checkpoint'}:civitai:{mid}@{vid}"

    for name, row in rows()[kind].items():
        if row["air"].endswith(f"@{vid}"):
            return kind, name, row, True
    for name in book.names(kind, cfg):
        if re.search(rf"@{vid}(?:\+|$)", str((book.entry(kind, name, cfg) or {}).get("air") or "")):
            return kind, name, {"air": air, "title": name}, True

    price = api.price(api.body(test_job(kind, air), mode))      # free; raises No when CivitAI will not
    files = [f for f in ver.get("files") or [] if str(f.get("name") or "").lower().endswith(".safetensors")]
    main = next((f for f in files if f.get("primary")), files[0] if files else {})
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", str(main.get("name") or f"civitai_{vid}.safetensors")).strip()
    with _LOCK:
        now = {k: dict(t) for k, t in rows().items()}
        if book.find(kind, name, cfg) or _bare(name) in {_bare(n) for n in now[kind]}:
            name = f"{Path(name).stem}_{vid}.safetensors"       # another model already has this file name
        row = {"air": air, "title": f"{model.get('name') or ''} {ver.get('name') or ''}".strip() or name,
               "base": str(ver.get("baseModel") or ""), "words": [str(w) for w in ver.get("trainedWords") or []],
               "buzz": price.get("cost"), "page": f"https://civitai.com/models/{mid}?modelVersionId={vid}",
               "at": time.time()}
        now[kind][name] = row
        _save(now)
    return kind, name, row, False


def remove(kind: str, name: str) -> bool:
    with _LOCK:
        now = {k: dict(t) for k, t in rows().items()}
        if now.get(kind, {}).pop(name, None) is None:
            return False
        _save(now)
        return True
