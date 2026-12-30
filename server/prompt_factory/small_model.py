"""Settings > Decrees > "Krea 2 memory": Low (the default) or Full.

Low does two things for a Krea 2 picture that this PC's own ComfyUI makes:

1. An fp8 model file stays as small in memory as it is on the disk. ComfyUI can
   unpack it to bf16, twice the size, when it believes there is room for that.
2. The graphics card reads the prompt. ComfyUI started with --lowvram (the
   installer does that for cards under 10 GB) reads it on the CPU, which can take
   minutes for each new prompt. Its own node SelectCLIPDevice can say "gpu:0".
   Only when the text reader fits on the card. A LoRA that changes the text
   reader stays on the CPU: the node reads with the unchanged copy.

Full = as before. The choice is read for each picture, so no restart is needed.
"""
from __future__ import annotations

import json
import re
import struct
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

SETTING = "krea2.memory"
CHOICES = [["low", "Low (default)"], ["full", "Full"]]
SMALL = "fp8_e4m3fn"
KREA2 = ("krea2", "k2", "kroma", "chimera")
_seen: dict[tuple[str, int, int], bool] = {}
_has_it: set[str] = set()           # ComfyUI addresses that said yes to SelectCLIPDevice
_card: dict[str, Any] = {"at": 0.0, "url": "", "room": 0}


def choice(cfg: dict[str, Any] | None) -> str:
    """"low" or "full"; "low" when nothing was picked."""
    part = (cfg or {}).get("krea2")
    return "full" if isinstance(part, dict) and str(part.get("memory") or "").strip().lower() == "full" else "low"


def _own_engine(cfg: dict[str, Any]) -> str:
    """The address of this PC's ComfyUI, or "" for another PC (a dial-in box is a path on this address)."""
    raw = str((cfg.get("paths") or {}).get("comfy_url") or "http://127.0.0.1")
    url = urlparse(raw)
    return raw.rstrip("/") if url.hostname in ("127.0.0.1", "localhost") and not url.path.strip("/") else ""


def _wanted(profile_id: str | None, cfg: dict[str, Any], paid: bool) -> bool:
    return not paid and str(profile_id or "").lower() in KREA2 and choice(cfg) == "low" and bool(_own_engine(cfg))


def _head(path: Path) -> dict[str, Any]:
    """The list of parts at the start of a .safetensors file."""
    with path.open("rb") as f:
        n = struct.unpack("<Q", f.read(8))[0]
        if not 0 < n < 50_000_000:
            raise ValueError("not a safetensors file")
        return json.loads(f.read(n))


def _is_plain_fp8(path: Path) -> bool:
    """Most of the file is fp8, and it is not one of the scaled kinds that ComfyUI already keeps small."""
    st = path.stat()
    key = (str(path), st.st_mtime_ns, st.st_size)
    if key not in _seen:
        head = _head(path)
        meta = head.pop("__metadata__", None) or {}
        size = {True: 0, False: 0}
        for v in head.values():
            a, b = v["data_offsets"]
            size[v["dtype"] == "F8_E4M3"] += b - a
        scaled = "_quantization_metadata" in meta or any(
            k.endswith(("scaled_fp8", ".scale_weight", ".weight_scale", ".comfy_quant")) for k in head)
        _seen[key] = size[True] > size[False] and not scaled
    return _seen[key]


def weight_dtype(profile_id: str | None, model: str | None, cfg: dict[str, Any], *, paid: bool = False) -> str | None:
    """"fp8_e4m3fn" for a Krea 2 fp8 file on this PC, else None (= as before)."""
    try:
        name = str(model or "")
        if not name.lower().endswith(".safetensors") or not _wanted(profile_id, cfg, paid):
            return None
        from prompt_factory.generation_settings import _find_checkpoint_file

        path = _find_checkpoint_file(cfg, name)
        return SMALL if path is not None and _is_plain_fp8(path) else None
    except Exception:  # noqa: BLE001 - never a reason to lose a picture
        return None


def _model_file(cfg: dict[str, Any], folders: tuple[str, ...], name: str) -> Path | None:
    from prompt_factory.model_roots import model_roots

    paths = cfg.get("paths") or {}
    rel = str(name or "").replace("\\", "/").lstrip("/")
    roots = [Path(str(r)) for r in [paths.get("models_root"), *(paths.get("model_roots") or [])] if r]
    for path in [r / f / rel for r in roots for f in folders] + [Path(str(r)) / rel for r in model_roots(subdirs=folders)]:
        if rel and path.is_file():
            return path
    return None


def _changes_the_text_reader(name: str, cfg: dict[str, Any]) -> bool:
    path = _model_file(cfg, ("loras", "Lora"), name)
    if path is None:
        return True                          # not found: be careful
    st = path.stat()
    key = ("lora " + str(path), st.st_mtime_ns, st.st_size)
    if key not in _seen:
        _seen[key] = any(k.startswith(("text_enc", "lora_te", "te_", "te1", "te2", "clip_", "conditioner", "qwen"))
                         for k in _head(path))
    return _seen[key]


def _room_on_card(client: Any, url: str) -> int:
    """Bytes of memory on the card, but only when ComfyUI reads prompts on the CPU to save it. Else 0."""
    if _card["url"] != url or time.monotonic() - _card["at"] > 600 or not _card["at"]:
        try:
            d = client.system_stats() or {}
        except Exception:                    # it draws another picture now and is slow to answer
            if _card["url"] == url and _card["at"]:
                return _card["room"]         # the card is still the same one
            raise
        argv = " ".join(str(a) for a in (d.get("system") or {}).get("argv") or [])
        cards = d.get("devices") or []
        saves = re.search(r"--(lowvram|novram)\b", argv) is not None
        one = len(cards) == 1 and str(cards[0].get("type") or "").lower() == "cuda"      # NVIDIA, or AMD with ROCm
        _card.update(at=time.monotonic(), url=url, room=int(cards[0].get("vram_total") or 0) if saves and one else 0)
    return _card["room"]


def clip_device(profile_id: str | None, clip: str | None, cfg: dict[str, Any], loras: Any, client: Any,
                *, paid: bool = False) -> str | None:
    """"gpu:0" when the card should read the prompt, else None (= as before)."""
    try:
        if not _wanted(profile_id, cfg, paid):
            return None
        room = _room_on_card(client, _own_engine(cfg))
        if not room:
            return None
        from prompt_factory.comfy.graphs.krea2 import text_encoder

        path = _model_file(cfg, ("text_encoders", "clip"), text_encoder(clip))
        if path is None or path.stat().st_size * 1.15 + 2**30 > room:
            return None                      # it would not fit next to its working space
        if any(_changes_the_text_reader(str(lr.name), cfg) for lr in loras or []):
            return None
        # A yes is remembered: this is asked while ComfyUI draws the picture before,
        # and an answer that comes too late would put the prompt on the slow CPU.
        url = str(getattr(client, "base_url", "") or "")
        if url and url in _has_it:
            return "gpu:0"
        if not client.has_node("SelectCLIPDevice"):
            return None
        if url:
            _has_it.add(url)
        return "gpu:0"
    except Exception:  # noqa: BLE001 - never a reason to lose a picture
        return None
