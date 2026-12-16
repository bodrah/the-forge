"""Illustrious / SDXL checkpoint listing and generation config helpers."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml

# Folder / name hints for "Illustrious family" stills models in the UI dropdown
ILLUSTRIOUS_HINTS = (
    "illust",
    "illustrious",
    "noobai",
    "noob",
    "wai",
    "anima",
    "rouwei",
    "nova",
    "pony",  # often used with similar workflow; listed under filter "family"
)


def generation_section(cfg: dict) -> dict[str, Any]:
    g = dict(cfg.get("generation") or {})
    g.setdefault("image_profile", "illustrious")
    g.setdefault("checkpoint", "illustrious/illustrij_v21.safetensors")
    g.setdefault("width", 832)
    g.setdefault("height", 1216)
    g.setdefault("steps", 28)
    g.setdefault("cfg", 5.5)
    g.setdefault("sampler_name", "euler_ancestral")
    g.setdefault("scheduler", "normal")
    return g


# ── Architecture sniffing ────────────────────────────────────────────────
# Filenames lie: "mygooV005Unturbo" is an Anima checkpoint, "novaAnimeAM" is
# anim-E not anim-A. The safetensors header does not lie — read it.
_ARCH_CACHE: dict[str, tuple[float, str]] = {}
# Discovered per machine — a fixed list of one developer's folders found
# nothing on any other computer, and nothing at all on Linux.
def _ckpt_search_roots():
    from prompt_factory.model_roots import model_roots

    return model_roots(subdirs=("Stable-Diffusion", "diffusion_models",
                                "unet", "checkpoints"))


def _find_checkpoint_file(cfg: dict, name: str) -> Path | None:
    """Locate a checkpoint on disk from the Comfy-listed name."""
    rel = str(name or "").replace("\\", "/").lstrip("/")
    if not rel:
        return None
    roots: list[Path] = []
    paths = cfg.get("paths") or {}
    for r in (paths.get("model_roots") or []) + [paths.get("models_root")]:
        if r:
            roots += [Path(str(r)) / "checkpoints", Path(str(r)) / "diffusion_models", Path(str(r))]
    roots += [Path(p) for p in _ckpt_search_roots()]
    for root in roots:
        try:
            p = root / rel
            if p.is_file():
                return p
        except OSError:
            continue
    # last resort: match by basename
    base = Path(rel).name.lower()
    for root in roots:
        try:
            if not root.is_dir():
                continue
            for p in root.glob("*"):
                if p.is_file() and p.name.lower() == base:
                    return p
        except OSError:
            continue
    return None


def _fam_override(name: str) -> str:
    """The family the user pinned in the Registry, or '' for automatic."""
    try:
        from prompt_factory import model_names

        return model_names.family_override(name)
    except Exception:
        return ""


def _is_krea2(name: str, cfg: dict | None = None) -> bool:
    """A Krea 2 model: pinned in the Registry, or named like one, or (new) its FILE says so.

    The name check alone missed models that do not say "krea2" in the file name (Krealism, Kreation, ...): they were
    left out of the Krea 2 list and shown in the Flux list instead. The tensor names in the file do not lie."""
    ov = _fam_override(name)
    if ov:
        return ov == "krea2"
    if _looks_krea2(name):
        return True
    try:
        return detect_arch(cfg or {}, name) == "krea2"
    except Exception:
        return False


def _is_flux(name: str, cfg: dict | None = None) -> bool:
    ov = _fam_override(name)
    if ov:
        return ov == "flux"
    if _is_krea2(name, cfg):
        return False
    return _looks_flux(name)


def detect_arch(cfg: dict, name: str) -> str | None:
    """'krea2' | 'anima' | 'illustrious' | 'flux' | None, from the file itself.

    Anima (Qwen-Image DiT) packs ~685 tensors; SDXL/Illustrious ~2515 with
    `conditioner`/`first_stage_model` keys. Cached by path+mtime.
    """
    import struct

    pinned = _fam_override(name)
    if pinned:
        return pinned
    p = _find_checkpoint_file(cfg, name)
    if p is None:
        from prompt_factory.civitai_box import added

        if added.get("diffusion_models", name):
            return "krea2"      # added with a CivitAI link: no file here to read
    if p is None or p.suffix.lower() != ".safetensors":
        return None  # gguf/unet etc. — caller falls back to the name heuristic
    try:
        key = str(p)
        mt = p.stat().st_mtime
        hit = _ARCH_CACHE.get(key)
        if hit and hit[0] == mt:
            return hit[1] or None
        with p.open("rb") as f:
            n = struct.unpack("<Q", f.read(8))[0]
            if n <= 0 or n > 200_000_000:
                return None
            hdr = json.loads(f.read(n).decode("utf-8", "replace"))
        meta = hdr.get("__metadata__") or {}
        declared = str(meta.get("modelspec.architecture") or "").lower()
        keys = [k for k in hdr if k != "__metadata__"]
        prefixes = {k.split(".")[0] for k in keys}
        if any(k.startswith("txtfusion.") or ".txtfusion." in k for k in keys):
            # Krea 2 (K2). This is the exact key ComfyUI identifies K2 by
            # (txtfusion.projector.weight), and it is checked FIRST because
            # the tensor-count buckets below would otherwise swallow it: the
            # int8 build of Chimera Center Kroma packs 878 tensors, landing
            # squarely in the "~685 = anima" range.
            arch = "krea2"
        elif "anima" in declared or "qwen" in declared:
            arch = "anima"
        elif "flux" in declared:
            arch = "flux"
        elif "stable-diffusion-xl" in declared or {"conditioner", "first_stage_model"} & prefixes:
            arch = "illustrious"
        elif 500 <= len(keys) <= 900:
            arch = "anima"  # Qwen-Image DiT signature (~685 tensors)
        elif len(keys) > 1500:
            arch = "illustrious"
        else:
            arch = ""
        _ARCH_CACHE[key] = (mt, arch)
        return arch or None
    except Exception:
        return None


def _looks_illustrious(name: str) -> bool:
    n = name.lower().replace("/", "\\")
    # pure Anima DiT packs are separate; easonAnima*illustrious hybrids still match
    if "anima" in n and "illustrious" not in n and "illust" not in n:
        return False
    return any(h in n for h in ILLUSTRIOUS_HINTS if h != "anima") or (
        "anima" in n and "illustrious" in n
    )


def _looks_anima(name: str) -> bool:
    n = name.lower().replace("/", "\\")
    return "anima" in n and "illustrious" not in n


def _looks_krea2(name: str) -> bool:
    """Krea 2 (K2) — its own DiT, not a Flux derivative.

    Checked before _looks_flux everywhere, because K2 filenames contain the
    bare word "krea" (the official release is krea2_turbo_fp8) and would
    otherwise be offered in the Flux dropdown.
    """
    n = name.lower().replace("/", "\\")
    return any(x in n for x in ("krea2", "krea_2", "krea-2", "kroma", "chimera"))


def _looks_flux(name: str) -> bool:
    n = name.lower().replace("/", "\\")
    if _looks_krea2(n):
        return False
    return any(x in n for x in ("flux", "krea"))


def list_checkpoints_from_comfy(cfg: dict) -> tuple[list[str], str | None]:
    """
    Return (names, error). Names are exactly as Comfy CheckpointLoaderSimple lists them.
    """
    if cfg.get("_paid"):
        return [], None             # the CivitAI box makes Krea 2 pictures only
    try:
        from prompt_factory.comfy.client import ComfyClient

        client = ComfyClient(cfg["paths"].get("comfy_url", "http://127.0.0.1:8188"))
        if not client.alive():
            return [], "Comfy offline"
        info = client.object_info("CheckpointLoaderSimple")
        node = info.get("CheckpointLoaderSimple") or info
        req = (node.get("input") or {}).get("required") or {}
        ckpt = req.get("ckpt_name")
        if not ckpt or not isinstance(ckpt, (list, tuple)):
            return [], "CheckpointLoaderSimple has no ckpt_name list"
        names = list(ckpt[0]) if ckpt and isinstance(ckpt[0], (list, tuple)) else list(ckpt)
        return [str(n) for n in names], None
    except Exception as e:
        return [], str(e)


def list_checkpoints_from_disk(cfg: dict) -> list[str]:
    """Fallback: scan model_roots/checkpoints for .safetensors."""
    if cfg.get("_paid"):
        return []                   # files on this PC say nothing about the CivitAI box
    roots = []
    paths = cfg.get("paths") or {}
    for r in paths.get("model_roots") or []:
        roots.append(Path(r))
    cm = paths.get("comfy_models")
    if cm:
        roots.append(Path(cm))
    found: list[str] = []
    seen: set[str] = set()
    for root in roots:
        cdir = root / "checkpoints"
        if not cdir.is_dir():
            continue
        for p in cdir.rglob("*.safetensors"):
            try:
                rel = str(p.relative_to(cdir)).replace("/", "\\")
            except ValueError:
                continue
            if rel.lower() in seen:
                continue
            seen.add(rel.lower())
            found.append(rel)
    found.sort(key=str.lower)
    return found


def list_unet_models_from_comfy(cfg: dict) -> tuple[list[str], str | None]:
    """UNETLoader + UnetLoaderGGUF filenames for Flux/Anima diffusion models."""
    if cfg.get("_paid"):
        from prompt_factory.civitai_box import book

        return book.names("diffusion_models", cfg), None
    try:
        from prompt_factory.comfy.client import ComfyClient

        client = ComfyClient(cfg["paths"].get("comfy_url", "http://127.0.0.1:8188"))
        if not client.alive():
            return [], "Comfy offline"
        names: list[str] = []
        for node_name, key in (
            ("UNETLoader", "unet_name"),
            ("UnetLoaderGGUF", "unet_name"),
        ):
            try:
                info = client.object_info(node_name)
                node = info.get(node_name) or info
                req = (node.get("input") or {}).get("required") or {}
                field = req.get(key)
                if field and isinstance(field, (list, tuple)):
                    opts = field[0] if field and isinstance(field[0], (list, tuple)) else field
                    names.extend(str(n) for n in opts)
            except Exception:
                continue
        return sorted(set(names), key=str.lower), None
    except Exception as e:
        return [], str(e)


def list_unet_models_from_disk(cfg: dict) -> list[str]:
    if cfg.get("_paid"):
        return []
    roots = []
    paths = cfg.get("paths") or {}
    for r in paths.get("model_roots") or []:
        roots.append(Path(r))
    cm = paths.get("comfy_models")
    if cm:
        roots.append(Path(cm))
    found: list[str] = []
    seen: set[str] = set()
    for root in roots:
        for sub in ("diffusion_models", "unet"):
            cdir = root / sub
            if not cdir.is_dir():
                continue
            for p in cdir.rglob("*"):
                if p.suffix.lower() not in (".safetensors", ".gguf"):
                    continue
                try:
                    rel = str(p.relative_to(cdir)).replace("/", "\\")
                except ValueError:
                    continue
                if rel.lower() in seen:
                    continue
                seen.add(rel.lower())
                found.append(rel)
    return sorted(found, key=str.lower)


def list_checkpoints(
    cfg: dict,
    *,
    filter_mode: str = "illustrious",
) -> dict[str, Any]:
    """
    filter_mode / profile:
      - illustrious: SDXL family checkpoints
      - anima: Anima AIO checkpoints (+ diffusion unets)
      - fluxkrea2 / flux: Flux UNET/GGUF list
      - all: every checkpoint Comfy knows
    """
    profile = filter_mode.lower()
    gen = generation_section(cfg)
    current = (cfg.get("generation") or {}).get("checkpoint") or ""

    # Krea 2 before Flux: both are UNET-list profiles and K2 names contain
    # "krea", so a shared branch would hand K2 files to the Flux graph.
    if profile in ("krea2", "k2", "kroma", "chimera"):
        names, err = list_unet_models_from_comfy(cfg)
        source = "comfy_unet"
        if not names:
            names = list_unet_models_from_disk(cfg)
            source = "disk_unet"
        filtered = [n for n in names if _is_krea2(n, cfg)]
        if not filtered:
            # Better to offer unrecognised diffusion models than an empty
            # dropdown — a K2 file named something unguessable still has to be
            # pickable. Flux files are excluded though: those are a different
            # architecture and picking one here can only fail.
            filtered = [n for n in names if not _is_flux(n, cfg)]
        return {
            "checkpoints": sorted(set(filtered), key=str.lower),
            "all_count": len(names),
            "filter": profile,
            "source": source,
            "comfy_error": err,
            "current": current,
            "generation": gen,
            "model_kind": "unet",
        }

    if profile in ("fluxkrea2", "flux", "krea"):
        names, err = list_unet_models_from_comfy(cfg)
        source = "comfy_unet"
        if not names:
            names = list_unet_models_from_disk(cfg)
            source = "disk_unet"
        filtered = [n for n in names if _is_flux(n, cfg)]
        if not filtered:
            # Same "better than empty" fallback as the K2 branch above, minus
            # the Krea 2 files — K2 is a different DiT and has no t5xxl/clip_l
            # pair, so offering one in the Flux dropdown only produces a
            # confusing load failure.
            filtered = [n for n in names if not _is_krea2(n, cfg)]
        return {
            "checkpoints": sorted(set(filtered), key=str.lower),
            "all_count": len(names),
            "filter": profile,
            "source": source,
            "comfy_error": err,
            "current": current,
            "generation": gen,
            "model_kind": "unet",
        }

    names, err = list_checkpoints_from_comfy(cfg)
    source = "comfy"
    if not names:
        names = list_checkpoints_from_disk(cfg)
        source = "disk"
        if not names and err:
            source = "none"

    def _fam(n: str, fallback) -> bool:
        """Trust the model file's own architecture; fall back to the name
        heuristic only when the file can't be read (gguf, remote, etc.)."""
        a = detect_arch(cfg, n)
        if a is not None:
            return a == profile
        return fallback(n)

    if profile == "anima":
        filtered = [n for n in names if _fam(n, _looks_anima)]
        # also pull diffusion unets that sniff/name as anima
        unets, _ = list_unet_models_from_comfy(cfg)
        if not unets:
            unets = list_unet_models_from_disk(cfg)
        for u in unets:
            if _fam(u, _looks_anima) and u not in filtered:
                filtered.append(u)
        if not filtered and names:
            filtered = [n for n in names if "anima" in n.lower()]
    elif profile == "illustrious":
        filtered = [n for n in names if _fam(n, _looks_illustrious)]
        if not filtered and names:
            filtered = names
    else:
        # "all" has to include diffusion_models as well, or UNET-only
        # architectures (Krea 2, Flux) are missing from the one view that
        # promises everything — they live in a different folder, and
        # CheckpointLoaderSimple never lists that folder.
        filtered = list(names)
        unets, _ = list_unet_models_from_comfy(cfg)
        if not unets:
            unets = list_unet_models_from_disk(cfg)
        seen = {n.lower() for n in filtered}
        for u in unets:
            if u.lower() not in seen:
                seen.add(u.lower())
                filtered.append(u)

    def sort_key(n: str) -> tuple:
        nl = n.lower().replace("/", "\\")
        prio = 0 if nl.startswith("illustrious") or nl.startswith("anima") else 1
        return (prio, nl)

    filtered = sorted(set(filtered), key=sort_key)
    return {
        "checkpoints": filtered,
        "all_count": len(names),
        "filter": profile,
        "source": source,
        "comfy_error": err,
        "current": current,
        "generation": gen,
        "model_kind": "checkpoint",
    }


def _yaml_scalar(v: Any) -> str:
    """One value as it should read in YAML. Strings with Windows backslashes or other special characters are
    single-quoted so the backslashes stay literal (a double-quoted backslash-i is an invalid YAML escape)."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    t = str(v)
    if re.search(r"[':#\[\]{}&*!|>%@`]", t) or "\\" in t or "/" in t or " " in t or t == "":
        return "'" + t.replace("'", "''") + "'"
    return t


def _replace_scalar_in_section(text: str, section: str, key: str, value_yaml: str) -> tuple[str, bool]:
    """Replace `key: ...` inside the top-level `section:` block. Returns (new text, whether the key was found)."""
    lines = text.split("\n")
    in_section = False
    for i, ln in enumerate(lines):
        if re.match(rf"^{re.escape(section)}:\s*(#.*)?$", ln):
            in_section = True
            continue
        if not in_section:
            continue
        if ln.strip() == "" or ln.lstrip().startswith("#"):
            continue
        if not ln.startswith((" ", "\t")):          # the next top-level key: the section is over
            in_section = False
            continue
        m = re.match(rf"^([ \t]+){re.escape(key)}:[ \t]*[^\n]*$", ln)
        if m:
            lines[i] = f"{m.group(1)}{key}: {value_yaml}"
            return "\n".join(lines), True
    return text, False


def set_generation_in_yaml(
    config_path: str | Path,
    updates: dict[str, Any],
) -> dict[str, Any]:
    """
    Patch generation.* keys in config.yaml, preserving other content as much as
    possible (line-level replace for known keys; else full YAML rewrite).
    """
    path = Path(config_path)
    text = path.read_text(encoding="utf-8")
    data = yaml.safe_load(text) or {}
    gen = data.setdefault("generation", {})
    for k, v in updates.items():
        if v is not None:
            gen[k] = v
    data["generation"] = gen

    # Surgical edit (keeps comments): change each key's own line inside the `generation:` section.
    #
    # This used to patch ONLY the checkpoint line and then `return`, so whenever a checkpoint was part of the save
    # (every Queue press, every "Save default") the image profile, width, height, steps and CFG were silently thrown
    # away. config.yaml kept saying 12 steps / CFG 2.5 whatever you had set, and the page reloaded those on every
    # refresh. Now every key is written; only if one has no line yet do we rewrite the whole file.
    new_text, all_found = text, True
    for k, v in updates.items():
        if v is None:
            continue
        new_text, hit = _replace_scalar_in_section(new_text, "generation", k, _yaml_scalar(v))
        all_found = all_found and hit
    if all_found:
        path.write_text(new_text, encoding="utf-8")
        return gen

    # Fallback: dump whole file (comments may be lost)
    path.write_text(
        yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    return gen
