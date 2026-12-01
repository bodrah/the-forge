"""Which models exist on which boxes — the truth behind load balancing.

The source of truth is each box's OWN ComfyUI (object_info), not a directory
listing. That sidesteps layouts entirely: whatever names the engine reports
are the names a workflow on that box must use. It also picks up new files
without a restart — ComfyUI re-scans folders by mtime on each object_info.

Case: Windows treats Foo.safetensors and foo.safetensors as the same file,
Linux does not. So matching is done on a case-INSENSITIVE key to find pairs,
but a pair only counts as PRESENT when the names agree case-exactly — anything
else is reported as a fixable mismatch instead of silently failing at render
time on one box.
"""
from __future__ import annotations

import json
import urllib.request
from typing import Any

# node -> input that lists the models of one type
_TYPE_NODES: dict[str, tuple[str, str]] = {
    "checkpoints": ("CheckpointLoaderSimple", "ckpt_name"),
    "loras": ("LoraLoader", "lora_name"),
    "vae": ("VAELoader", "vae_name"),
    "clip": ("CLIPLoader", "clip_name"),
    "diffusion_models": ("UNETLoader", "unet_name"),
    "upscale_models": ("UpscaleModelLoader", "model_name"),
    "detectors": ("UltralyticsDetectorProvider", "model_name"),
}


def _norm(name: str) -> str:
    """One name both OSes agree on: forward slashes. Case is preserved."""
    return str(name).replace("\\", "/")


def _fold(name: str) -> str:
    """The case-insensitive matching key."""
    return _norm(name).lower()


def box_models(url: str, timeout: float = 60) -> dict[str, list[str]]:
    """Every model list one box's engine reports, slash-normalised."""
    out: dict[str, list[str]] = {}
    for mtype, (node, field) in _TYPE_NODES.items():
        try:
            with urllib.request.urlopen(f"{url}/object_info/{node}", timeout=timeout) as r:
                info = json.loads(r.read())
            spec = info[node]["input"]["required"][field]
            names = spec[1].get("options") if len(spec) > 1 and isinstance(spec[1], dict) else None
            if names is None:
                names = spec[0] if isinstance(spec[0], list) else []
            out[mtype] = sorted(_norm(n) for n in names if isinstance(n, str))
        except Exception:  # noqa: BLE001
            out[mtype] = []
    return out


def compare(boxes: dict[str, dict[str, list[str]]]) -> dict[str, Any]:
    """Cross-box view: what is shared, what is missing where, what mismatches.

    boxes: {box_id: box_models(...)}. Returns per model type:
      shared      — names identical (case-exact) on EVERY box
      mismatched  — same file by case-insensitive name, but the cases differ;
                    includes each box's spelling so the fix is obvious
      only        — {box_id: [names on that box alone]}
    """
    ids = list(boxes)
    report: dict[str, Any] = {"boxes": ids, "types": {}}
    for mtype in _TYPE_NODES:
        folded: dict[str, dict[str, str]] = {}
        for bid in ids:
            for name in boxes[bid].get(mtype, []):
                folded.setdefault(_fold(name), {})[bid] = name
        shared, mismatched = [], []
        only: dict[str, list[str]] = {bid: [] for bid in ids}
        for _key, per_box in sorted(folded.items()):
            if len(per_box) == len(ids):
                distinct = set(per_box.values())
                if len(distinct) == 1:
                    shared.append(next(iter(distinct)))
                else:
                    # Present everywhere but spelled differently — a render
                    # would succeed on one box and fail on the other.
                    mismatched.append(dict(per_box))
            else:
                for bid, name in per_box.items():
                    only[bid].append(name)
        report["types"][mtype] = {
            "shared": shared,
            "mismatched": mismatched,
            "only": {k: v for k, v in only.items() if v},
        }
    return report


def job_is_portable(report: dict[str, Any], *, checkpoint: str = "",
                    loras: list[str] | None = None, vae: str = "",
                    clip: str = "") -> tuple[bool, list[str]]:
    """Can THIS job run on every box? Checks every model it touches.

    A checkpoint-only filter is not enough: a job that passes it can still
    fail on one box because a LoRA or the Anima CLIP/VAE is missing there.
    Returns (portable, list of human-readable blockers).
    """
    problems: list[str] = []

    def _check(mtype: str, name: str) -> None:
        if not name:
            return
        t = report["types"].get(mtype) or {}
        want = _norm(name)
        if want in (t.get("shared") or []):
            return
        for mm in t.get("mismatched") or []:
            if _fold(want) in {_fold(v) for v in mm.values()}:
                spellings = ", ".join(f"{k}: {v}" for k, v in mm.items())
                problems.append(f"{mtype[:-1]} '{name}' exists everywhere but the "
                                f"names differ by case ({spellings})")
                return
        problems.append(f"{mtype[:-1]} '{name}' is not on every box")

    _check("checkpoints", checkpoint)
    for lr in loras or []:
        _check("loras", str(lr).split("@", 1)[0])
    _check("vae", vae)
    _check("clip", clip)
    return (not problems), problems
