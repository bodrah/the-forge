"""Pre-run dependency checks for image profiles (Anima CLIP/VAE, etc.).

Detects missing Comfy models, offers local copy from known paths, or download
(HF primary for Qwen support files; CivitAI key discovery for paid assets).
"""
from __future__ import annotations

import json
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.request import urlopen, Request
from urllib.error import URLError

from prompt_factory.downloads.keys import get_civitai_key, get_hf_token, load_download_keys
from prompt_factory.profiles import get_image_profile


ROOT = Path(__file__).resolve().parents[1]


@dataclass
class MissingAsset:
    role: str  # clip | vae | checkpoint | other
    comfy_folder: str  # vae | text_encoders | checkpoints | diffusion_models
    wanted_names: list[str]  # acceptable Comfy names (any match = ok)
    display_name: str
    found_on_disk: str | None = None  # absolute path if we can local-copy
    download: dict[str, Any] | None = None  # HF/civit recipe
    status: str = "missing"  # ok | missing | can_copy | can_download

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# Known download recipes (HuggingFace — free for Qwen Image support files)
_DOWNLOAD_RECIPES: dict[str, dict[str, Any]] = {
    "qwen_image_vae": {
        "source": "huggingface",
        "repo_id": "Comfy-Org/Qwen-Image_ComfyUI",
        "repo_file": "split_files/vae/qwen_image_vae.safetensors",
        "filename": "qwen_image_vae.safetensors",
        "subdir": "vae/QwenImage",
        "comfy_name": r"QwenImage\qwen_image_vae.safetensors",
        "url": "https://huggingface.co/Comfy-Org/Qwen-Image_ComfyUI/resolve/main/split_files/vae/qwen_image_vae.safetensors",
        "needs_hf": False,  # public
        "needs_civitai": False,
    },
    "qwen_3_600m": {
        "source": "huggingface",
        "repo_id": "Comfy-Org/Qwen-Image_ComfyUI",
        "repo_file": "split_files/text_encoders/qwen_3_600m.safetensors",
        "filename": "qwen_3_600m.safetensors",
        "subdir": "text_encoders",
        "comfy_name": "qwen_3_600m.safetensors",
        # Fallback URL pattern — may need alternate repo; preflight will try
        "url": "https://huggingface.co/Comfy-Org/Qwen-Image_ComfyUI/resolve/main/split_files/text_encoders/qwen_3_600m.safetensors",
        "alt_urls": [
            "https://huggingface.co/Qwen/Qwen3-0.6B/resolve/main/model.safetensors",
        ],
        "needs_hf": False,
        "needs_civitai": False,
    },
}


def _norm(name: str) -> str:
    return (name or "").replace("/", "\\").strip().lower()


def _comfy_list(base_url: str, folder: str) -> list[str]:
    try:
        with urlopen(base_url.rstrip("/") + f"/models/{folder}", timeout=4) as r:
            data = json.loads(r.read().decode("utf-8", errors="ignore") or "[]")
        if isinstance(data, list):
            return [str(x) for x in data]
    except Exception:
        pass
    return []


def _name_in_list(wanted: list[str], available: list[str]) -> str | None:
    avail_norm = {_norm(a): a for a in available}
    for w in wanted:
        if _norm(w) in avail_norm:
            return avail_norm[_norm(w)]
        # basename match
        wb = Path(w.replace("\\", "/")).name.lower()
        for a in available:
            if Path(a.replace("\\", "/")).name.lower() == wb:
                return a
    return None


def _search_disk(filename: str) -> Path | None:
    """Find a file by basename under common model roots."""
    base = Path(filename.replace("\\", "/")).name
    # Model roots are discovered for THIS machine — a fixed list of one
    # developer's drive letters found nothing on anyone else's computer,
    # and nothing at all on Linux.
    from prompt_factory.model_roots import model_roots

    roots = model_roots()
    # Also subdirs commonly used
    for root in roots:
        if not root.is_dir():
            continue
        # direct
        for p in root.rglob(base):
            if p.is_file() and p.stat().st_size > 1000:
                return p
    return None


def _models_root(cfg: dict[str, Any]) -> Path:
    from prompt_factory.downloads.manager import models_root_from_cfg

    return models_root_from_cfg(cfg)


def _local_dest_for_recipe(cfg: dict[str, Any], recipe: dict[str, Any]) -> Path:
    root = _models_root(cfg)
    sub = recipe.get("subdir") or "misc"
    # Prefer Swarm VAE path if Swarm models exist (Comfy already sees them)
    swarm_vae = ((_swarm_models_root() or Path()) / "VAE")
    swarm_te = ((_swarm_models_root() or Path()) / "text_encoders")
    fname = recipe.get("filename") or "download.bin"
    if "vae" in sub.lower() and swarm_vae.is_dir():
        dest = swarm_vae / "QwenImage" / fname if "QwenImage" in sub or "qwen" in fname.lower() else swarm_vae / fname
        if "QwenImage" in (recipe.get("comfy_name") or ""):
            dest = swarm_vae / "QwenImage" / fname
        return dest
    if "text" in sub.lower() and swarm_te.is_dir():
        return swarm_te / fname
    return root / sub.replace("\\", "/") / fname


def anima_requirements(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """List role/wanted names for Anima from profile + config overrides."""
    gen = cfg.get("generation") or {}
    prof = get_image_profile("anima") or {}
    defaults = dict(prof.get("defaults") or {})
    clip = gen.get("clip_name") or defaults.get("clip_name") or "qwen_3_600m.safetensors"
    vae = gen.get("vae_name") or defaults.get("vae_name") or r"QwenImage\qwen_image_vae.safetensors"
    return [
        {
            "role": "clip",
            "comfy_folder": "text_encoders",
            "wanted_names": [
                clip,
                "qwen_3_600m.safetensors",
                "qwen_3_06b_base.safetensors",
                r"qwen\qwen_3_600m.safetensors",
            ],
            "display_name": "Anima text encoder (Qwen 0.6B)",
            "recipe_key": "qwen_3_600m",
        },
        {
            "role": "vae",
            "comfy_folder": "vae",
            "wanted_names": [
                vae,
                r"QwenImage\qwen_image_vae.safetensors",
                "qwen_image_vae.safetensors",
                r"QwenImage/qwen_image_vae.safetensors",
            ],
            "display_name": "Anima VAE (qwen_image_vae)",
            "recipe_key": "qwen_image_vae",
        },
    ]


def profile_requirements(profile_id: str, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    pid = (profile_id or "").lower().strip()
    if pid == "anima":
        return anima_requirements(cfg)
    # illustrious: checkpoint only checked lightly (user picks it)
    return []


def _auto_fix_profile(profile_id: str, checkpoint: str | None) -> tuple[str, str | None]:
    """Return (profile, note) with architecture inferred from checkpoint name."""
    pid = (profile_id or "illustrious").lower().strip()
    ck = (checkpoint or "").lower().replace("\\", "/")
    note = None
    if not ck:
        return pid, None
    looks_anima = "anima" in ck and "illustrious" not in ck and "illust" not in ck
    looks_flux = any(x in ck for x in ("flux", "krea"))
    if looks_anima and pid != "anima":
        note = f"Self-heal: checkpoint looks Anima — profile {pid} → anima"
        pid = "anima"
    elif looks_flux and pid not in ("fluxkrea2", "flux", "krea", "flux_krea"):
        note = f"Self-heal: checkpoint looks Flux — profile {pid} → fluxkrea2"
        pid = "fluxkrea2"
    return pid, note


def _persist_generation_patch(cfg: dict[str, Any], patch: dict[str, Any]) -> None:
    """Best-effort write generation.* keys into config.yaml."""
    try:
        from prompt_factory.generation_settings import set_generation_in_yaml

        path = cfg.get("_config_path") or (ROOT / "config.yaml")
        set_generation_in_yaml(Path(path), patch)
    except Exception:
        pass


def run_preflight(
    cfg: dict[str, Any],
    *,
    profile_id: str,
    checkpoint: str | None = None,
    self_heal: bool = False,
) -> dict[str, Any]:
    """Return ready/missing assets + key status for UI.

    If ``self_heal`` is True, automatically (local only — no network download):
      - fix profile from checkpoint name
      - prefer Comfy alternate filenames already listed
      - copy files found on disk into Comfy-visible paths
      - re-check once
    Downloads are never auto-started; the UI offers them only if still missing.
    """
    from prompt_factory.comfy.client import ComfyClient
    from prompt_factory.comfy.discover import ensure_comfy_url

    heal_log: list[str] = []
    pid, prof_note = _auto_fix_profile(profile_id, checkpoint)
    if prof_note:
        heal_log.append(prof_note)
        if self_heal:
            _persist_generation_patch(cfg, {"image_profile": pid})

    try:
        heal = ensure_comfy_url(cfg, persist=True)
        if heal.get("url"):
            cfg.setdefault("paths", {})["comfy_url"] = heal["url"]
        if heal.get("healed"):
            heal_log.append(
                f"Comfy port self-healed: {heal.get('previous')} → {heal.get('url')}"
            )
    except Exception:
        pass
    comfy_url = (cfg.get("paths") or {}).get("comfy_url") or "http://127.0.0.1:8188"
    client = ComfyClient(comfy_url)
    comfy_ok = client.alive()

    keys = load_download_keys(cfg)
    civ_key, civ_src = get_civitai_key(cfg)
    hf_key, hf_src = get_hf_token(cfg)

    reqs = profile_requirements(pid, cfg)
    missing: list[MissingAsset] = []
    ok_assets: list[dict[str, Any]] = []

    folder_cache: dict[str, list[str]] = {}
    if comfy_ok:
        for folder in {r["comfy_folder"] for r in reqs}:
            folder_cache[folder] = _comfy_list(comfy_url, folder)

    for req in reqs:
        folder = req["comfy_folder"]
        wanted = list(req["wanted_names"])
        available = folder_cache.get(folder) or []
        hit = _name_in_list(wanted, available) if comfy_ok else None
        if hit:
            ok_assets.append(
                {
                    "role": req["role"],
                    "status": "ok",
                    "comfy_name": hit,
                    "display_name": req["display_name"],
                }
            )
            continue

        # Not visible to Comfy — search disk for copy
        found: Path | None = None
        for w in wanted:
            found = _search_disk(w)
            if found:
                break

        recipe = _DOWNLOAD_RECIPES.get(req.get("recipe_key") or "")
        asset = MissingAsset(
            role=req["role"],
            comfy_folder=folder,
            wanted_names=wanted,
            display_name=req["display_name"],
            found_on_disk=str(found) if found else None,
            download=recipe,
            status="can_copy" if found else ("can_download" if recipe else "missing"),
        )
        missing.append(asset)

    # Checkpoint presence (soft)
    ckpt_note = None
    if checkpoint and comfy_ok:
        ckpts = _comfy_list(comfy_url, "checkpoints")
        if not _name_in_list([checkpoint], ckpts):
            # try unets
            unets = _comfy_list(comfy_url, "diffusion_models")
            if not _name_in_list([checkpoint], unets + ckpts):
                ckpt_note = f"Checkpoint not listed in Comfy: {checkpoint}"

    blocking = [m for m in missing if m.status in ("missing", "can_copy", "can_download")]
    ready = comfy_ok and len(blocking) == 0

    needs_civit = any(
        (m.download or {}).get("needs_civitai") for m in missing if m.status == "can_download"
    )
    needs_hf = any(
        (m.download or {}).get("needs_hf") for m in missing if m.status == "can_download"
    )

    messages: list[str] = []
    if not comfy_ok:
        messages.append(f"ComfyUI offline at {comfy_url} — start Swarm/Comfy first.")
    if missing:
        messages.append(
            f"{len(missing)} required file(s) missing for profile '{pid}'."
        )
    if needs_civit and not civ_key:
        messages.append("CivitAI API key needed for some downloads — not found on this PC yet.")
    if needs_hf and not hf_key:
        messages.append("HuggingFace token recommended for gated models (optional for public Qwen files).")
    messages.extend(heal_log)

    # If Comfy has a matching file under an alternate name, patch config to that name
    if self_heal and comfy_ok and missing:
        gen_patch: dict[str, Any] = {}
        still_missing: list[MissingAsset] = []
        for m in missing:
            hit = _name_in_list(m.wanted_names, folder_cache.get(m.comfy_folder) or [])
            if hit:
                if m.role == "clip":
                    gen_patch["clip_name"] = hit
                    heal_log.append(f"Self-heal: use Comfy CLIP name {hit}")
                elif m.role == "vae":
                    gen_patch["vae_name"] = hit
                    heal_log.append(f"Self-heal: use Comfy VAE name {hit}")
                ok_assets.append(
                    {
                        "role": m.role,
                        "status": "ok",
                        "comfy_name": hit,
                        "display_name": m.display_name,
                    }
                )
            else:
                still_missing.append(m)
        if gen_patch:
            _persist_generation_patch(cfg, gen_patch)
            # reload cfg generation for subsequent heal steps
            try:
                from prompt_factory.config import load_config

                cfg = load_config()
            except Exception:
                pass
        missing = still_missing
        blocking = [m for m in missing if m.status in ("missing", "can_copy", "can_download")]
        ready = comfy_ok and len(blocking) == 0

    result = {
        "ok": ready,
        "ready": ready,
        "profile": pid,
        "checkpoint": checkpoint,
        "comfy_ok": comfy_ok,
        "comfy_url": comfy_url,
        "missing": [m.to_dict() for m in missing],
        "ok_assets": ok_assets,
        "checkpoint_note": ckpt_note,
        "keys": {
            "civitai_set": bool(civ_key),
            "civitai_source": civ_src,
            "civitai_hint": keys.civitai_hint,
            "hf_set": bool(hf_key),
            "hf_source": hf_src,
            "hf_hint": keys.hf_hint,
        },
        "needs_civitai_key": bool(needs_civit and not civ_key),
        "needs_hf_token": bool(needs_hf and not hf_key),
        "messages": messages,
        "can_proceed": ready,
        "heal_log": heal_log,
        "self_healed": False,
    }

    if not self_heal or ready:
        return result

    # ── Self-heal pass: LOCAL only (copy / rename). Never auto-download. ──
    actions: list[dict[str, Any]] = []
    for m in list(missing):
        ad = m.to_dict()
        if m.status == "can_copy" and m.found_on_disk:
            r = fix_local_copy(cfg, ad)
            actions.append({"role": m.role, "action": "copy", **r})
            if r.get("ok"):
                heal_log.append(f"Self-heal: copied {m.display_name} → {r.get('dest')}")
            else:
                heal_log.append(
                    f"Self-heal: copy failed {m.display_name}: {r.get('error') or r}"
                )
        elif m.status == "can_download":
            heal_log.append(
                f"Self-heal: {m.display_name} not on disk — download offered (not auto-started)"
            )
        else:
            heal_log.append(
                f"Self-heal: cannot fix {m.display_name} automatically"
            )

    # Re-scan after local copies
    again = run_preflight(
        cfg,
        profile_id=pid,
        checkpoint=checkpoint,
        self_heal=False,
    )
    again["heal_log"] = heal_log + list(again.get("heal_log") or [])
    again["heal_actions"] = actions
    again["self_healed"] = True
    again["profile"] = pid
    # Offer download only when still blocked after local heal
    still = again.get("missing") or []
    can_dl = [m for m in still if (m.get("status") == "can_download" or m.get("download"))]
    again["offer_download"] = bool(can_dl) and not again.get("ready")
    if actions and again.get("ready"):
        again.setdefault("messages", []).append(
            "Self-heal fixed missing files (local copy) — ready to run."
        )
    elif again.get("ready"):
        again.setdefault("messages", []).append("Self-heal complete — ready to run.")
    elif can_dl:
        again.setdefault("messages", []).append(
            "Self-heal could not find files on this PC. Download is available below."
        )
    elif still:
        again.setdefault("messages", []).append(
            "Self-heal could not fix remaining files. Restart Comfy if you just copied them."
        )
    return again


def fix_local_copy(cfg: dict[str, Any], asset: dict[str, Any]) -> dict[str, Any]:
    """Copy a disk-found file into Swarm/PF models so Comfy can see the expected name."""
    src = asset.get("found_on_disk")
    if not src or not Path(src).is_file():
        return {"ok": False, "error": "No local file to copy"}

    recipe = asset.get("download") or {}
    # Prefer comfy name path structure
    comfy_name = (recipe.get("comfy_name") or asset.get("wanted_names", [None])[0] or Path(src).name)
    role = asset.get("role") or "other"

    if role == "vae":
        dest = ((_swarm_models_root() or Path()) / "VAE") / Path(
            str(comfy_name).replace("/", "\\")
        )
        # ensure QwenImage subfolder when needed
        if "qwen_image_vae" in Path(src).name.lower() and "QwenImage" not in str(dest):
            dest = ((_swarm_models_root() or Path()) / "VAE" / "QwenImage") / Path(src).name
    elif role == "clip":
        dest = ((_swarm_models_root() or Path()) / "text_encoders") / Path(src).name
    else:
        dest = _local_dest_for_recipe(cfg, recipe) if recipe else Path(src)

    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.resolve() == Path(src).resolve():
            return {"ok": True, "dest": str(dest), "action": "already_in_place"}
        if not dest.is_file():
            shutil.copy2(src, dest)
        # Also mirror into PF models for extra_model_paths
        pf_root = Path(cfg.get("paths", {}).get("models_root") or (ROOT / "models"))
        if role == "vae":
            pf_dest = pf_root / "vae" / "QwenImage" / Path(src).name
        elif role == "clip":
            pf_dest = pf_root / "text_encoders" / Path(src).name
        else:
            pf_dest = None
        if pf_dest and pf_dest.resolve() != Path(src).resolve() and not pf_dest.is_file():
            pf_dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, pf_dest)
        return {
            "ok": True,
            "dest": str(dest),
            "pf_dest": str(pf_dest) if pf_dest else None,
            "action": "copied",
            "note": "Restart Comfy or refresh model list if it still doesn't appear.",
        }
    except Exception as e:
        return {"ok": False, "error": str(e)}


def enqueue_download(cfg: dict[str, Any], asset: dict[str, Any]) -> dict[str, Any]:
    """Queue HF/Civit download for a missing asset."""
    from prompt_factory.downloads import download_manager, get_civitai_key, get_hf_token

    recipe = asset.get("download") or {}
    if not recipe:
        return {"ok": False, "error": "No download recipe for this asset"}

    if recipe.get("needs_civitai"):
        k, _ = get_civitai_key(cfg)
        if not k:
            return {
                "ok": False,
                "error": "civitai_key_required",
                "message": "CivitAI API key required. Paste it in the dialog.",
            }
    if recipe.get("needs_hf"):
        k, _ = get_hf_token(cfg)
        if not k:
            return {
                "ok": False,
                "error": "hf_token_required",
                "message": "HuggingFace token required for this file.",
            }

    civ, _ = get_civitai_key(cfg)
    hf, _ = get_hf_token(cfg)
    root = _models_root(cfg)
    # Prefer Swarm-visible roots for Anima support files
    if asset.get("role") == "vae":
        root = (_swarm_models_root() or Path())
        subdir = "VAE/QwenImage"
    elif asset.get("role") == "clip":
        root = (_swarm_models_root() or Path())
        subdir = "text_encoders"
    else:
        subdir = recipe.get("subdir") or "misc"

    url = recipe.get("url") or ""
    job = download_manager.enqueue(
        url=url,
        filename=recipe.get("filename") or "download.bin",
        subdir=subdir,
        models_root=root,
        source=recipe.get("source") or "url",
        api_key=civ,
        hf_token=hf,
        repo_id=recipe.get("repo_id"),
        repo_file=recipe.get("repo_file"),
        model_type=asset.get("role"),
        family="anima",
        meta={"preflight": True, "role": asset.get("role")},
    )
    return {"ok": True, "job": job.to_dict()}
