"""Model unload + tiled VAE policy (outline §5).

Below VRAM threshold: force unload between stages + VAEDecodeTiled/VAEEncodeTiled.
Above threshold: optional (caller may still unload).
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
VRAM_PROFILES = ROOT / "manifests" / "vram_profiles.json"

# Force efficiency when total VRAM is at or below this (GB)
DEFAULT_FORCE_THRESHOLD_GB = 16.0


@dataclass
class EfficiencyPolicy:
    vram_gb: float
    force_tiled_vae: bool
    force_model_unload: bool
    tiled_vae_tile_size: int = 512
    tiled_vae_overlap: int = 64
    tier_id: str | None = None
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _load_tiers() -> list[dict[str, Any]]:
    if not VRAM_PROFILES.is_file():
        return []
    try:
        doc = json.loads(VRAM_PROFILES.read_text(encoding="utf-8"))
        return list(doc.get("tiers") or [])
    except Exception:
        return []


def tier_for_vram(vram_gb: float) -> dict[str, Any] | None:
    tiers = _load_tiers()
    if not tiers:
        return None
    if vram_gb <= 0:
        return tiers[-1]
    for t in tiers:
        if vram_gb <= float(t.get("max_vram_gb") or 999):
            return t
    return tiers[-1]


def policy_for_vram(vram_gb: float) -> EfficiencyPolicy:
    t = tier_for_vram(vram_gb)
    if t:
        return EfficiencyPolicy(
            vram_gb=vram_gb,
            force_tiled_vae=bool(t.get("force_tiled_vae")),
            force_model_unload=bool(t.get("force_model_unload")),
            tier_id=t.get("id"),
            notes=f"From vram_profiles {t.get('label')}",
        )
    force = vram_gb > 0 and vram_gb <= DEFAULT_FORCE_THRESHOLD_GB
    return EfficiencyPolicy(
        vram_gb=vram_gb,
        force_tiled_vae=force,
        force_model_unload=force,
        notes="Default threshold policy",
    )


def should_force_tiled_vae(vram_gb: float) -> bool:
    return policy_for_vram(vram_gb).force_tiled_vae


def should_force_unload(vram_gb: float) -> bool:
    return policy_for_vram(vram_gb).force_model_unload


def inject_tiled_vae_decode(
    graph: dict[str, Any],
    *,
    tile_size: int = 512,
    overlap: int = 64,
) -> dict[str, Any]:
    """Replace VAEDecode nodes with VAEDecodeTiled (copy graph)."""
    out = {k: dict(v) if isinstance(v, dict) else v for k, v in graph.items()}
    for nid, node in list(out.items()):
        if not isinstance(node, dict):
            continue
        if node.get("class_type") == "VAEDecode":
            inputs = dict(node.get("inputs") or {})
            inputs.setdefault("tile_size", tile_size)
            inputs.setdefault("overlap", overlap)
            inputs.setdefault("temporal_size", 64)    # required by newer ComfyUI
            inputs.setdefault("temporal_overlap", 8)
            out[nid] = {"class_type": "VAEDecodeTiled", "inputs": inputs}
        elif node.get("class_type") == "VAEEncode":
            inputs = dict(node.get("inputs") or {})
            inputs.setdefault("tile_size", tile_size)
            inputs.setdefault("overlap", overlap)
            inputs.setdefault("temporal_size", 64)    # required by newer ComfyUI
            inputs.setdefault("temporal_overlap", 8)
            out[nid] = {"class_type": "VAEEncodeTiled", "inputs": inputs}
    return out


def append_unload_nodes(graph: dict[str, Any]) -> dict[str, Any]:
    """Best-effort: append Easy-Use cleaners if present in graph end.

    Comfy may ignore unknown class_types at validation — only add if we already
    use Easy-Use elsewhere; otherwise no-op. Callers can still use /free API.
    """
    # Prefer API free over graph nodes for reliability across installs
    return graph


def comfy_free_memory(comfy_url: str, *, unload_models: bool = True) -> dict[str, Any]:
    """Explicit eviction via Comfy /free (mandatory below threshold between stages)."""
    try:
        import requests

        base = comfy_url.rstrip("/")
        r = requests.post(
            f"{base}/free",
            json={"unload_models": unload_models, "free_memory": True},
            timeout=15,
        )
        return {"ok": r.status_code == 200, "status": r.status_code, "text": (r.text or "")[:200]}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def free_prompt_llms(cfg: dict, log=lambda m: None) -> None:
    """Free VRAM held by prompt-writing LLMs before a Comfy image/video gen.

    Stops the Gemma llama-server AND gracefully unloads any Ollama model
    (muse-glimmer, etc.), then waits until VRAM is actually released. Content-
    neutral GPU housekeeping — unloading never harms a model (read-only weights).
    """
    import json
    import subprocess
    import time
    import urllib.request

    # 1) Gemma llama-server
    try:
        from prompt_factory.llm.server import stop_server

        st = stop_server(cfg)
        if st.get("killed_pids"):
            log(f"freed gemma LLM VRAM (pids {st['killed_pids']})")
    except Exception as e:
        log(f"gemma stop warn: {e}")

    # 2) Ollama models (muse) — graceful unload of whatever is loaded, then wait
    ourl = str(
        ((cfg.get("ltx") or {}).get("vision_llm") or {}).get("ollama_url")
        or "http://127.0.0.1:11434"
    ).rstrip("/")

    def _loaded() -> list[str]:
        try:
            ps = json.load(urllib.request.urlopen(ourl + "/api/ps", timeout=5))
            return [str(m.get("name") or m.get("model") or "") for m in (ps.get("models") or [])]
        except Exception:
            return []

    names = _loaded()
    if not names:
        return
    log(f"unloading Ollama model(s) from VRAM: {names}")
    for n in names:
        ok = False
        try:
            ok = subprocess.run(["ollama", "stop", n], capture_output=True, timeout=20).returncode == 0
        except Exception:
            ok = False
        if not ok:
            try:
                urllib.request.urlopen(
                    urllib.request.Request(
                        ourl + "/api/generate",
                        data=json.dumps({"model": n, "prompt": "", "keep_alive": 0}).encode(),
                        headers={"Content-Type": "application/json"}, method="POST",
                    ), timeout=20)
            except Exception:
                pass
    deadline = time.time() + 90
    while time.time() < deadline:
        if not _loaded():
            log("Ollama VRAM freed")
            return
        time.sleep(2)
    log("warn: Ollama model still loaded after 90s — proceeding")
