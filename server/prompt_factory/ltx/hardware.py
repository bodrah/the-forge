"""VRAM-aware LTX 2.3 run profiles.

Sources:
  - User pack: ltx23LowVRAM8GB32G_v10 → distilled Q4 GGUF, EmptyLTXV 768×512, length 97,
    distilled ManualSigmas, separate spatial upscale stage (PF approximates with lower
    post_scale + tighter max long side instead of full 2-pass).
  - Community (8GB): generate safer base res (512–768), keep ~8s target with care,
    GGUF Q3/Q4, tiled VAE, unload between stages; 720p often needs staged upscale.
  - Higher VRAM: raise max_long_side / length / post_scale toward config defaults.

Does not replace missing GGUF files — picks best *available* match from model roots.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class LtxHwProfile:
    tier_id: str
    vram_gb: float
    # Geometry caps (applied after fit_mode)
    max_long_side: int | None
    # Preferred canvas when fit forces a box (low VRAM uses landscape-friendly 768×512)
    target_w: int
    target_h: int
    fit_mode: str  # match_source | contain
    length: int  # LTX 8k+1 frames
    frame_rate: float
    post_scale: float
    vae_tile_size: int
    vae_overlap: int
    vae_temporal_size: int
    vae_temporal_overlap: int
    force_model_unload: bool
    # Model selection
    quant_preference: list[str] = field(default_factory=list)
    unet_name_hints: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    # Resolved at apply time
    selected_unet: str | None = None
    selected_quant: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _tier_for_vram(vram_gb: float, uma: bool = False) -> str:
    v = float(vram_gb or 0)
    if v <= 0:
        return "vram_unknown"
    # Shared-UMA (AMD Strix Halo / APU): the reported total is host RAM shared with
    # the OS/apps, NOT dedicated VRAM. A 32GB UMA card cannot spend like a discrete
    # 24GB+ NVIDIA (which also offloads to system RAM). Route ≥20GB UMA to its own
    # tier tuned to keep the working-set peak well under the real ~32GB ceiling.
    if uma and v >= 20:
        return "vram_uma32"
    if v < 10:
        return "vram_8"
    if v < 14:
        return "vram_12"
    if v < 20:
        return "vram_16"
    return "vram_24"


def profile_for_vram(vram_gb: float, uma: bool = False) -> LtxHwProfile:
    """Return default LTX run profile for measured VRAM (GB).

    ``uma=True`` selects the shared-memory (AMD APU / Strix Halo) tier for large
    reported totals instead of the discrete-GPU 24GB+ tier, which peaks ~48GB and
    OOMs on unified memory.
    """
    tid = _tier_for_vram(vram_gb, uma=uma)
    v = float(vram_gb or 0)

    if tid == "vram_uma32":
        # Strix Halo / shared-UMA 32GB: keep high-ish geometry but bound the two
        # memory killers — latent post-upscale and the VAE temporal window — and
        # ALWAYS unload the DiT before VAE decode so the two never co-reside.
        # Discrete 24GB+ tier peaked ~48GB here (post_scale 1.5, temporal 512, no
        # unload); this targets a working set that stays under ~28GB.
        return LtxHwProfile(
            tier_id=tid,
            vram_gb=v,
            max_long_side=1280,
            target_w=832,
            target_h=1216,
            fit_mode="match_source",
            length=193,
            frame_rate=24.0,
            post_scale=1.25,
            vae_tile_size=2048,
            vae_overlap=64,
            vae_temporal_size=128,
            vae_temporal_overlap=16,
            force_model_unload=True,
            quant_preference=["Q4_K_M", "Q4_K_S", "Q5_K_M", "Q3_K_M"],
            unet_name_hints=["dragonleap", "dasiwa", "goldenLace", "Q4_K_M", "Q5"],
            notes=[
                "UMA-32 (AMD Strix Halo shared memory): full 193 frames (~8s@24fps) "
                "at <=1280 long side",
                "post_scale 1.25 (vs 1.5) + VAE temporal 128 (vs 512) cap peak VRAM",
                "force_model_unload=True - DiT freed before VAE decode (no co-residency)",
                "raise ltx.hw_override.post_scale / vae_temporal_size only if runs fit",
            ],
        )

    if tid == "vram_8":
        # Low-VRAM pack + Reddit 8GB practice: safer base, ~4s @ 24fps (97 frames),
        # no post scale-up (saves VRAM; user can upscale offline).
        return LtxHwProfile(
            tier_id=tid,
            vram_gb=v,
            max_long_side=768,
            target_w=768,
            target_h=512,
            fit_mode="contain",
            length=97,
            frame_rate=24.0,
            post_scale=1.0,
            vae_tile_size=512,
            vae_overlap=64,
            vae_temporal_size=64,
            vae_temporal_overlap=8,
            force_model_unload=True,
            quant_preference=["Q3_K_M", "Q3_K_S", "Q4_K_M", "Q4_K_S", "Q4_0"],
            unet_name_hints=[
                "distilled",
                "UD-Q4",
                "Q3_K",
                "Q4_K_M",
                "goldenLace",
                "dragonleap",
            ],
            notes=[
                "8GB profile from ltx23LowVRAM pack + community: max long 768, length 97 (~4s@24fps)",
                "Prefer distilled/Q3 GGUF if present; else Q4",
                "post_scale=1.0 (no latent upsample) to stay under VRAM",
            ],
        )

    if tid == "vram_12":
        return LtxHwProfile(
            tier_id=tid,
            vram_gb=v,
            max_long_side=1024,
            target_w=832,
            target_h=480,
            fit_mode="match_source",
            length=121,
            frame_rate=24.0,
            post_scale=1.25,
            vae_tile_size=1024,
            vae_overlap=64,
            vae_temporal_size=128,
            vae_temporal_overlap=16,
            force_model_unload=True,
            quant_preference=["Q4_K_M", "Q4_K_S", "Q3_K_M", "Q5_K_M"],
            unet_name_hints=["Q4_K_M", "goldenLace", "dragonleap", "distilled"],
            notes=["12GB: max long 1024, length 121 (~5s@24fps), light post_scale"],
        )

    if tid == "vram_16":
        return LtxHwProfile(
            tier_id=tid,
            vram_gb=v,
            max_long_side=1280,
            target_w=832,
            target_h=1216,
            fit_mode="match_source",
            length=193,
            frame_rate=24.0,
            post_scale=1.5,
            vae_tile_size=2048,
            vae_overlap=64,
            vae_temporal_size=256,
            vae_temporal_overlap=32,
            force_model_unload=False,
            quant_preference=["Q4_K_M", "Q5_K_M", "Q4_K_S"],
            unet_name_hints=["goldenLace", "dragonleap", "Q4_K_M", "Q5"],
            notes=["16GB: max long 1280, length 193 (~8s@24fps)"],
        )

    # 24GB+ / unknown with high VRAM
    return LtxHwProfile(
        tier_id=tid if tid != "vram_unknown" else "vram_24",
        vram_gb=v,
        max_long_side=1344,
        target_w=832,
        target_h=1216,
        fit_mode="match_source",
        length=193,
        frame_rate=24.0,
        post_scale=1.5,
        vae_tile_size=4096,
        vae_overlap=64,
        vae_temporal_size=512,
        vae_temporal_overlap=64,
        force_model_unload=False,
        quant_preference=["Q4_K_M", "Q5_K_M", "Q6_K", "Q4_K_S"],
        unet_name_hints=["goldenLace", "dragonleap", "Q4_K_M", "Q5", "Q6"],
        notes=["24GB+: max long 1344, length 193, full post_scale 1.5"],
    )


def _model_roots(cfg: dict[str, Any]) -> list[Path]:
    roots: list[Path] = []
    paths = cfg.get("paths") or {}
    for key in ("model_roots",):
        for r in paths.get(key) or []:
            p = Path(str(r))
            if p.is_dir():
                roots.append(p)
    for key in ("comfy_models",):
        p = Path(str(paths.get(key) or ""))
        if p.is_dir():
            roots.append(p)
    dl = (cfg.get("downloads") or {}).get("models_root")
    if dl:
        p = Path(str(dl))
        if p.is_dir():
            roots.append(p)
    # de-dupe
    out: list[Path] = []
    seen: set[str] = set()
    for r in roots:
        k = str(r.resolve()).lower()
        if k not in seen:
            seen.add(k)
            out.append(r)
    return out


def list_ltx_gguf_candidates(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Find *.gguf under diffusion_models that look like LTX."""
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for root in _model_roots(cfg):
        for sub in ("diffusion_models", "unet"):
            base = root / sub
            if not base.is_dir():
                continue
            for p in base.rglob("*.gguf"):
                name = p.name
                low = name.lower()
                if not any(x in low for x in ("ltx", "dasiwa", "golden", "dragon", "lace")):
                    # still allow if parent folder is LTX
                    if "ltx" not in str(p.parent).lower():
                        continue
                try:
                    rel = p.relative_to(root / sub)
                    comfy_ref = str(rel).replace("/", "\\")
                except ValueError:
                    comfy_ref = name
                key = comfy_ref.lower()
                if key in seen:
                    continue
                seen.add(key)
                quant = None
                m = re.search(r"(Q[2-8](?:_K(?:_M|_S)?)?|Q[2-8]_[01]|UD-Q[2-8][^\.]*)", name, re.I)
                if m:
                    quant = m.group(1).upper().replace("UD-", "UD-")
                found.append(
                    {
                        "name": name,
                        "comfy_name": comfy_ref,
                        "path": str(p),
                        "size_gb": round(p.stat().st_size / (1024**3), 2),
                        "quant": quant,
                    }
                )
    return found


def _score_unet(cand: dict[str, Any], prof: LtxHwProfile) -> int:
    name = (cand.get("name") or "").lower()
    quant = (cand.get("quant") or "").upper()
    score = 0
    for i, q in enumerate(prof.quant_preference):
        if q.upper() in quant or q.upper() in name.upper():
            score += 100 - i * 10
            break
    for i, hint in enumerate(prof.unet_name_hints):
        if hint.lower() in name:
            score += 50 - i * 3
    # prefer distilled on low VRAM
    if prof.tier_id == "vram_8" and "distill" in name:
        score += 40
    # slight preference for smaller files on low VRAM
    if prof.tier_id in ("vram_8", "vram_12"):
        score += max(0, 30 - int((cand.get("size_gb") or 0) * 2))
    return score


def pick_unet_for_profile(
    cfg: dict[str, Any],
    prof: LtxHwProfile,
    *,
    configured: str | None = None,
) -> tuple[str | None, str | None]:
    """Return (comfy_name, quant_label) best for profile; keep configured if it matches well."""
    cands = list_ltx_gguf_candidates(cfg)
    if not cands:
        return configured, None

    # If configured exists on disk, use it unless low-VRAM wants lighter and a better file exists
    cfg_name = (configured or "").replace("/", "\\")
    cfg_low = cfg_name.lower()

    scored = sorted(cands, key=lambda c: _score_unet(c, prof), reverse=True)
    best = scored[0]
    best_name = best["comfy_name"]
    best_quant = best.get("quant")

    if cfg_name:
        for c in cands:
            if c["comfy_name"].lower() == cfg_low or c["name"].lower() == Path(cfg_name).name.lower():
                # keep configured on 16GB+ always; on 8GB only if score competitive
                if prof.tier_id in ("vram_16", "vram_24", "vram_uma32", "vram_unknown"):
                    return c["comfy_name"], c.get("quant")
                if _score_unet(c, prof) >= _score_unet(best, prof) - 15:
                    return c["comfy_name"], c.get("quant")
                break

    return best_name, best_quant


def _resolve_vram_gb(cfg: dict[str, Any], explicit: float | None = None) -> tuple[float, str]:
    """Pick VRAM for LTX profiling.

    Priority:
      1. function arg ``explicit``
      2. config ``ltx.vram_gb`` (user pin — use this on AMD UMA / bad WMI)
      3. live Comfy ``/system_stats`` devices[0].vram_total
      4. host sampler (nvidia-smi / etc.)
      5. 0.0 (unknown — historically fell through to max profile; prefer config pin)

    Returns (vram_gb, source_label).
    """
    if explicit is not None and float(explicit) > 0:
        return float(explicit), "arg"

    ltx = cfg.get("ltx") or {}
    pinned = ltx.get("vram_gb")
    if pinned is not None:
        try:
            v = float(pinned)
            if v > 0:
                return v, "config:ltx.vram_gb"
        except (TypeError, ValueError):
            pass

    # Comfy is the best live source on ROCm (reports UMA heap correctly)
    try:
        from urllib.request import urlopen
        import json

        url = ((cfg.get("paths") or {}).get("comfy_url") or "http://127.0.0.1:8188").rstrip(
            "/"
        )
        with urlopen(url + "/system_stats", timeout=2.0) as r:
            data = json.loads(r.read().decode("utf-8", errors="ignore") or "{}")
        devices = data.get("devices") or []
        if devices:
            total = float(devices[0].get("vram_total") or 0)
            if total > 0:
                return round(total / (1024**3), 2), "comfy:/system_stats"
    except Exception:
        pass

    try:
        from prompt_factory.resources import sample_resources

        v = float(sample_resources().vram_total_gb or 0)
        if v > 0:
            return v, "host:sample_resources"
    except Exception:
        pass

    return 0.0, "unknown"


def _detect_uma(cfg: dict[str, Any]) -> tuple[bool, str]:
    """Is the GPU shared-memory (AMD APU / Strix Halo), not dedicated VRAM?

    Priority:
      1. config ``ltx.uma`` (explicit bool — authoritative)
      2. Comfy /system_stats device name (AMD / Radeon / Strix / gfx11 / APU)
    Returns (is_uma, source_label).
    """
    ltx = cfg.get("ltx") or {}
    pinned = ltx.get("uma")
    if isinstance(pinned, bool):
        return pinned, "config:ltx.uma"
    try:
        from urllib.request import urlopen
        import json

        url = ((cfg.get("paths") or {}).get("comfy_url") or "http://127.0.0.1:8188").rstrip("/")
        with urlopen(url + "/system_stats", timeout=2.0) as r:
            data = json.loads(r.read().decode("utf-8", errors="ignore") or "{}")
        for dev in data.get("devices") or []:
            name = str(dev.get("name") or "").lower()
            if any(k in name for k in ("strix", "radeon", "gfx11", "gfx12", " apu", "ryzen ai", "amd")):
                return True, f"comfy:device={dev.get('name')!r}"
    except Exception:
        pass
    return False, "not-detected"


def apply_hw_profile_to_ltx_cfg(
    cfg: dict[str, Any],
    *,
    vram_gb: float | None = None,
    enabled: bool | None = None,
) -> tuple[dict[str, Any], LtxHwProfile]:
    """
    Return a shallow-copied cfg with ltx.i2v / model tuned for hardware.

    config ltx.auto_hw: true (default) enables; false freezes config as-is.
    config ltx.vram_gb: optional explicit VRAM (e.g. 32) — preferred over probes.
    Optional ltx.hw_override dict merges on top of the profile.
    """
    import copy

    out = copy.deepcopy(cfg)
    ltx = out.setdefault("ltx", {})
    auto = ltx.get("auto_hw", True) if enabled is None else enabled

    resolved, vram_src = _resolve_vram_gb(out, vram_gb)
    is_uma, uma_src = _detect_uma(out)
    if auto is False:
        # still attach profile for logging / UI
        prof = profile_for_vram(float(resolved or 0), uma=is_uma)
        prof.notes.append("auto_hw disabled — using config.yaml as-is")
        prof.notes.append(f"vram source={vram_src} ({resolved} GB)")
        prof.notes.append(f"uma={is_uma} ({uma_src})")
        ltx["hw_profile"] = prof.to_dict()
        return out, prof

    prof = profile_for_vram(float(resolved or 0), uma=is_uma)
    prof.notes.append(f"vram source={vram_src} ({resolved} GB)")
    prof.notes.append(f"uma={is_uma} ({uma_src})")
    # optional user overrides
    ov = ltx.get("hw_override") or {}
    for k, v in ov.items():
        if hasattr(prof, k) and v is not None:
            setattr(prof, k, v)

    model = ltx.setdefault("model", {})
    configured = str(model.get("comfy_name") or model.get("name") or "")
    unet, quant = pick_unet_for_profile(out, prof, configured=configured or None)
    if unet:
        model["comfy_name"] = unet
        model["name"] = Path(unet).name
        if quant:
            model["quant"] = quant
        prof.selected_unet = unet
        prof.selected_quant = quant

    i2v = ltx.setdefault("i2v", {})
    # Only override geometry when auto_hw; user explicit lock via hw_lock_geometry
    if not i2v.get("hw_lock_geometry"):
        i2v["max_long_side"] = prof.max_long_side
        i2v["width"] = prof.target_w
        i2v["height"] = prof.target_h
        i2v["fit_mode"] = prof.fit_mode
        i2v["length"] = prof.length
        i2v["frame_rate"] = prof.frame_rate
        i2v["post_scale"] = prof.post_scale
        i2v["vae_tile_size"] = prof.vae_tile_size
        i2v["vae_overlap"] = prof.vae_overlap
        i2v["vae_temporal_size"] = prof.vae_temporal_size
        i2v["vae_temporal_overlap"] = prof.vae_temporal_overlap

    ltx["hw_profile"] = prof.to_dict()
    return out, prof
