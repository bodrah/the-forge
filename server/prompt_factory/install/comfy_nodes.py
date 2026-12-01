"""Ensure required ComfyUI custom nodes are cloned/updated under custom_nodes/.

Outline §6 essential bundle + LTX stack.
"""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

# Core bundle required for PF stills + LTX anim
REQUIRED_NODES: list[dict[str, str]] = [
    {
        "name": "ComfyUI-Manager",
        "url": "https://github.com/ltdrdata/ComfyUI-Manager.git",
        "reason": "Node manager / dependency installs",
    },
    {
        "name": "ComfyUI-Custom-Scripts",
        "url": "https://github.com/pythongosssss/ComfyUI-Custom-Scripts.git",
        "reason": "UI quality-of-life (pythongosssss)",
    },
    {
        "name": "ComfyUI-Crystools",
        "url": "https://github.com/crystian/ComfyUI-Crystools.git",
        "reason": "Comfy-side resource monitoring",
    },
    {
        "name": "ComfyUI-Easy-Use",
        "url": "https://github.com/yolain/ComfyUI-Easy-Use.git",
        "reason": "GPU unload / cache clear nodes (VRAM efficiency)",
    },
    {
        "name": "ComfyUI-KJNodes",
        "url": "https://github.com/kijai/ComfyUI-KJNodes.git",
        "reason": "ImageResizeKJv2, VRAM_Debug",
    },
    {
        "name": "ComfyUI-VideoHelperSuite",
        "url": "https://github.com/Kosinkadink/ComfyUI-VideoHelperSuite.git",
        "reason": "VHS_LoadVideo / VHS_VideoCombine",
    },
    {
        "name": "ComfyUI-tbox",
        "url": "https://github.com/Lerc/ComfyUI-tbox.git",
        "reason": "VideoInfo (optional video metadata)",
    },
    {
        "name": "ComfyUI-GGUF",
        "url": "https://github.com/city96/ComfyUI-GGUF.git",
        "reason": "UnetLoaderGGUF for LTX GGUF",
    },
    {
        "name": "ComfyUI-LTXVideo",
        "url": "https://github.com/Lightricks/ComfyUI-LTXVideo.git",
        "reason": "LTX 2.3 I2V nodes",
    },
    {
        "name": "ComfyUI-Impact-Pack",
        "url": "https://github.com/ltdrdata/ComfyUI-Impact-Pack.git",
        "reason": "Detailer / detector stack",
    },
    # Profile extras (from G: Anima / FluxKrea workflow parse)
    {
        "name": "ComfyUI-Anima-NAG",
        "url": "https://github.com/hybskgks28275/ComfyUI-Anima-NAG.git",
        "reason": "Anima DiT workflow support (G: anima graphs)",
    },
    {
        "name": "rgthree-comfy",
        "url": "https://github.com/rgthree/rgthree-comfy.git",
        "reason": "Power Lora Loader used in Anima/Flux graphs",
    },
    {
        "name": "ComfyUI-Lora-Manager",
        "url": "https://github.com/willmiao/ComfyUI-Lora-Manager.git",
        "reason": "LoRA Text Loader in master_v4.5 anima/illustrious",
    },
]


def resolve_custom_nodes_dir(comfy_root: Path) -> Path | None:
    """Locate custom_nodes for portable, source, Desktop user-data, or nested layouts."""
    comfy_root = Path(comfy_root)
    candidates = [
        comfy_root / "custom_nodes",
        comfy_root / "ComfyUI" / "custom_nodes",
        comfy_root / "resources" / "ComfyUI" / "custom_nodes",
    ]
    for c in candidates:
        if c.is_dir():
            return c
    if (comfy_root / "main.py").is_file():
        d = comfy_root / "custom_nodes"
        d.mkdir(parents=True, exist_ok=True)
        return d
    if (comfy_root / "ComfyUI" / "main.py").is_file():
        d = comfy_root / "ComfyUI" / "custom_nodes"
        d.mkdir(parents=True, exist_ok=True)
        return d
    # Desktop-style user data: has models/ or already empty custom_nodes parent
    if comfy_root.is_dir() and (
        (comfy_root / "models").is_dir() or (comfy_root / "user").is_dir()
    ):
        d = comfy_root / "custom_nodes"
        try:
            d.mkdir(parents=True, exist_ok=True)
            return d
        except Exception:
            pass
    if comfy_root.is_dir():
        for child in comfy_root.iterdir():
            if (child / "main.py").is_file():
                d = child / "custom_nodes"
                d.mkdir(parents=True, exist_ok=True)
                return d
    return None


def _git(cmd: list[str], *, cwd: Path | None = None) -> tuple[int, str]:
    try:
        r = subprocess.run(
            cmd,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            timeout=600,
        )
        out = (r.stdout or "") + (r.stderr or "")
        return int(r.returncode), out.strip()
    except FileNotFoundError:
        return 127, "git not found on PATH"
    except Exception as e:
        return 1, str(e)


def ensure_custom_nodes(
    comfy_root: Path | None,
    *,
    nodes: list[dict[str, str]] | None = None,
    upgrade: bool = True,
) -> list[dict[str, Any]]:
    """Clone missing nodes; optionally git pull existing ones."""
    results: list[dict[str, Any]] = []
    if not comfy_root:
        return [{"ok": False, "name": "*", "message": "no ComfyUI path"}]

    cn = resolve_custom_nodes_dir(Path(comfy_root))
    if not cn:
        return [
            {
                "ok": False,
                "name": "*",
                "message": f"could not find custom_nodes under {comfy_root}",
            }
        ]

    print(f"\n[comfy-nodes] custom_nodes → {cn}")
    for spec in nodes or REQUIRED_NODES:
        name = spec["name"]
        url = spec["url"]
        dest = cn / name
        if dest.is_dir() and (dest / ".git").is_dir():
            if upgrade:
                print(f"  update {name}…")
                code, out = _git(["git", "-C", str(dest), "pull", "--ff-only"])
                if code != 0:
                    code, out = _git(["git", "-C", str(dest), "pull"])
                ok = code == 0
                results.append(
                    {
                        "ok": ok,
                        "name": name,
                        "path": str(dest),
                        "action": "pull",
                        "message": out[-500:] if out else ("ok" if ok else "pull failed"),
                    }
                )
                print(f"    {'ok' if ok else 'FAIL'}: {(out or '')[:120]}")
            else:
                results.append(
                    {
                        "ok": True,
                        "name": name,
                        "path": str(dest),
                        "action": "exists",
                        "message": "already installed",
                    }
                )
                print(f"  skip (exists) {name}")
            continue

        if dest.exists() and not (dest / ".git").is_dir():
            results.append(
                {
                    "ok": True,
                    "name": name,
                    "path": str(dest),
                    "action": "exists_nongit",
                    "message": "folder exists without .git — left alone",
                }
            )
            print(f"  skip (non-git folder) {name}")
            continue

        print(f"  clone {name}…")
        code, out = _git(["git", "clone", "--depth", "1", url, str(dest)])
        ok = code == 0 and dest.is_dir()
        results.append(
            {
                "ok": ok,
                "name": name,
                "path": str(dest) if ok else None,
                "action": "clone",
                "message": out[-500:] if out else ("ok" if ok else "clone failed"),
                "reason": spec.get("reason"),
            }
        )
        print(f"    {'ok' if ok else 'FAIL'}: {(out or '')[:120]}")

        req = dest / "requirements.txt"
        if ok and req.is_file():
            print(f"  pip install -r {name}/requirements.txt …")
            try:
                import sys

                r = subprocess.run(
                    [sys.executable, "-m", "pip", "install", "-r", str(req)],
                    capture_output=True,
                    text=True,
                    timeout=600,
                )
                if r.returncode != 0:
                    print(f"    pip warn: {(r.stderr or r.stdout or '')[:200]}")
            except Exception as e:
                print(f"    pip warn: {e}")

    return results


def install_workflow_bundle(comfy_root: Path | None, bundle_root: Path) -> list[str]:
    """Copy packaged workflows into Comfy user/default/workflows/PromptFactory/."""
    if not comfy_root or not bundle_root.is_dir():
        return []
    # locate user workflows dir
    candidates = [
        comfy_root / "user" / "default" / "workflows",
        comfy_root / "ComfyUI" / "user" / "default" / "workflows",
    ]
    dest_base = None
    for c in candidates:
        if c.parent.parent.is_dir() or c.is_dir():
            dest_base = c
            break
    if dest_base is None:
        # create under first existing comfy root
        dest_base = comfy_root / "user" / "default" / "workflows"
    dest = dest_base / "PromptFactory"
    dest.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    for src in bundle_root.rglob("*.json"):
        rel = src.relative_to(bundle_root)
        out = dest / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        try:
            import shutil

            shutil.copy2(src, out)
            copied.append(str(out))
        except Exception:
            pass
    if copied:
        print(f"\n[workflows] copied {len(copied)} → {dest}")
    return copied
