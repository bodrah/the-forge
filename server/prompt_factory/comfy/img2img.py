"""Image to image: start a normal text-to-image graph from a picture.

Every Forge image graph (Illustrious, Anima, Krea 2, Flux Krea 2) starts its
sampler from an EmptyLatentImage. For image to image that blank latent is
swapped for the start picture: LoadImage -> ImageScale (to the run's size) ->
VAEEncode (with the graph's own VAE). The sampler's denoise then says how much
of the picture changes (0 = nothing, 1 = everything).

Works on the finished graph, so no profile builder had to change.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

# One upload per picture per box per server life. The Comfy-side name holds a
# hash of the file, so re-uploading the same picture is harmless anyway.
_uploaded: dict[tuple[str, str, float], str] = {}


def _upload(client: Any, path: Path) -> str:
    key = (str(getattr(client, "base_url", "")), str(path), path.stat().st_mtime)
    if key in _uploaded:
        return _uploaded[key]
    h = hashlib.sha1(path.read_bytes()).hexdigest()[:12]
    name = f"pf_i2i_{h}{path.suffix.lower() or '.png'}"
    got = client.upload_image(path, name=name, overwrite=True)
    _uploaded[key] = got
    return got


def apply_init_image(
    workflow: dict[str, Any],
    *,
    client: Any,
    image_path: str,
    denoise: float,
    width: int,
    height: int,
) -> dict[str, Any]:
    """Return the graph with its blank latent replaced by the start picture."""
    # Already done (a retry re-sending the same graph): leave it alone.
    if any(isinstance(n, dict) and (n.get("_meta") or {}).get("title") == "pf_i2i"
           for n in workflow.values()):
        return workflow
    src = Path(image_path)
    if not src.is_file():
        raise RuntimeError(f"img2img: start picture is missing: {image_path}")
    empty = [k for k, n in workflow.items()
             if isinstance(n, dict) and n.get("class_type") == "EmptyLatentImage"]
    if not empty:
        raise RuntimeError("img2img: this model's graph has no blank latent to replace")
    lat_id = empty[0]
    batch = int((workflow[lat_id].get("inputs") or {}).get("batch_size") or 1)

    # The graph's own VAE: whatever its decoder uses.
    vae_ref = None
    for n in workflow.values():
        if isinstance(n, dict) and n.get("class_type") in ("VAEDecode", "VAEDecodeTiled"):
            vae_ref = (n.get("inputs") or {}).get("vae")
            if vae_ref:
                break
    if not vae_ref:
        raise RuntimeError("img2img: could not find the graph's VAE")

    name = _upload(client, src)
    nums = [int(k) for k in workflow if str(k).isdigit()]
    nxt = (max(nums) if nums else 0) + 100

    def nid() -> str:
        nonlocal nxt
        nxt += 1
        return str(nxt)

    load_id, scale_id, enc_id = nid(), nid(), nid()
    workflow[load_id] = {"class_type": "LoadImage", "inputs": {"image": name},
                         "_meta": {"title": "pf_i2i"}}
    workflow[scale_id] = {
        "class_type": "ImageScale",
        "inputs": {
            "image": [load_id, 0],
            "upscale_method": "lanczos",
            "width": int(width),
            "height": int(height),
            "crop": "center",
        },
    }
    workflow[enc_id] = {
        "class_type": "VAEEncode",
        "inputs": {"pixels": [scale_id, 0], "vae": vae_ref},
    }
    out_ref = [enc_id, 0]
    if batch > 1:
        rep_id = nid()
        workflow[rep_id] = {
            "class_type": "RepeatLatentBatch",
            "inputs": {"samples": [enc_id, 0], "amount": batch},
        }
        out_ref = [rep_id, 0]

    d = max(0.0, min(float(denoise), 1.0))
    for n in workflow.values():
        if not isinstance(n, dict):
            continue
        inp = n.get("inputs") or {}
        for k, v in list(inp.items()):
            if isinstance(v, list) and len(v) == 2 and str(v[0]) == str(lat_id):
                inp[k] = list(out_ref)
                if "denoise" in inp:
                    inp["denoise"] = d
    del workflow[lat_id]
    return workflow
