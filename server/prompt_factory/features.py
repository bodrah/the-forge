"""Optional features: what each one needs, is it installed, and install it.

The core of The Forge (Conjure, Img2Img, Queue, Gallery, Jail, Shared) needs only
ComfyUI and a picture model. The features here need more: a program, model files
or ComfyUI nodes. The apps HIDE a feature that is not installed (its tab, its
buttons), and Settings > Features installs it for real: the files are downloaded
into ComfyUI's models folder, nodes are cloned into custom_nodes, settings are
written into config.yaml.

Every download link here was checked against the Hugging Face file lists.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import time
import traceback
import urllib.request
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

SERVER_DIR = Path(__file__).resolve().parents[1]
LAUNCH = SERVER_DIR / "data" / "launch.json"
HF = "https://huggingface.co/{repo}/resolve/main/{file}"

NODE_GGUF = {"name": "ComfyUI-GGUF", "url": "https://github.com/city96/ComfyUI-GGUF.git",
             "classes": ["UnetLoaderGGUF"]}
NODE_VHS = {"name": "ComfyUI-VideoHelperSuite", "url": "https://github.com/Kosinkadink/ComfyUI-VideoHelperSuite.git",
            "classes": ["VHS_VideoCombine"]}

# What each feature is for, in plain words. The apps show these.
INFO: dict[str, dict[str, str]] = {
    "writer": {
        "title": "AI writer and picture reader",
        "about": "A small AI that runs on this PC (Gemma 4, uncensored). It powers Transmute "
                 "(better prompts), the Vision tab (describes a picture), Storyboard, and the "
                 "prompt changes between rounds on The Mountain.",
    },
    "upscale": {
        "title": "Upscaler",
        "about": "Makes pictures and videos bigger and sharper (4x-UltraSharp). Used by Monster Lab "
                 "and Repair Bay.",
    },
    "faces": {
        "title": "Face finder",
        "about": "Finds faces in a picture so Repair Bay can redraw them with more detail.",
    },
    "edit": {
        "title": "Picture editing",
        "about": "Changes a picture from a sentence, or merges pictures into one (Qwen Image Edit "
                 "2511). Used by Repair Bay and Monster Lab.",
    },
    "video": {
        "title": "Video (LTX 2.3)",
        "about": "Turns a picture or a prompt into a short video (LTX Anim and Text to Video tabs).",
    },
}
ORDER = ["writer", "upscale", "faces", "edit", "video"]


# ── where things are ────────────────────────────────────────────────────────
def _models_root(cfg: dict) -> Path:
    from prompt_factory.preflight import _models_root as mr

    return mr(cfg)


def _roots(cfg: dict) -> list[Path]:
    """Only ComfyUI's own models folder (paths.comfy_models): a file in another
    model folder on this PC is not one ComfyUI can load, so it must not count."""
    return [_models_root(cfg)]


def _present(cfg: dict, subdirs: list[str], name: str) -> bool:
    """A model file is on disk: <root>/<subdir>/<name> (name may hold a subfolder)."""
    # A name with a subfolder ("QwenImage/qwen_image_vae.safetensors") must be found
    # exactly there: ComfyUI loads it by that path, so a copy elsewhere does not count.
    name = str(name or "").replace("\\", "/").strip("/")
    if not name:
        return False
    for root in _roots(cfg):
        for sub in subdirs:
            cand = root / sub / name
            try:
                if cand.is_file() and cand.stat().st_size > 0:
                    return True
            except OSError:
                continue
    return False


def _launch() -> dict:
    try:
        return json.loads(LAUNCH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def comfy_dir() -> Path | None:
    """The ComfyUI the installer made (it has a start script), or None."""
    start = str(_launch().get("comfy_start") or "")
    return Path(start).parent if start and Path(start).is_file() else None


def _comfy_url(cfg: dict) -> str:
    return str(_launch().get("comfy_url") or ((cfg.get("paths") or {}).get("comfy_url"))
               or "http://127.0.0.1:8188").rstrip("/")


_classes_cache: dict[str, Any] = {"t": 0.0, "names": None}


def _comfy_classes(cfg: dict) -> set[str] | None:
    """Node names ComfyUI knows (None = ComfyUI does not answer). Kept 60 s."""
    if _classes_cache["names"] is not None and time.time() - _classes_cache["t"] < 60:
        return _classes_cache["names"]
    try:
        with urllib.request.urlopen(_comfy_url(cfg) + "/object_info", timeout=4) as r:
            names = set(json.loads(r.read().decode("utf-8")).keys())
    except Exception:  # noqa: BLE001
        return None
    _classes_cache.update(t=time.time(), names=names)
    return names


def _node_present(cfg: dict, node: dict) -> bool:
    cd = comfy_dir()
    if cd is not None:
        return (cd / "custom_nodes" / node["name"]).is_dir()
    known = _comfy_classes(cfg)
    if known is None:
        return True          # a ComfyUI we did not make and cannot ask: do not hide on a guess
    return all(c in known for c in node["classes"])


def _vram(cfg: dict) -> float:
    try:
        from prompt_factory.ltx.hardware import _resolve_vram_gb

        return float(_resolve_vram_gb(cfg)[0] or 0)
    except Exception:  # noqa: BLE001
        return float(((cfg.get("ltx") or {}).get("vram_gb")) or 0)


def _hf(repo: str, file: str, subdir: str, size_gb: float, *, check: list[str] | None = None,
        name: str | None = None) -> dict:
    return {"url": HF.format(repo=repo, file=file), "filename": file.rsplit("/", 1)[-1],
            "subdir": subdir, "size_gb": size_gb, "check": check or [subdir],
            "name": name or file.rsplit("/", 1)[-1]}


# ── what each feature needs ────────────────────────────────────────────────
def _writer_pick(cfg: dict):
    from prompt_factory.install.vision_stack import pick_vision_model

    return pick_vision_model(vram_gb=_vram(cfg))


def _llm_endpoint_up(cfg: dict) -> bool:
    u = urlparse(str((cfg.get("llm") or {}).get("base_url") or "http://127.0.0.1:8088/v1"))
    try:
        with socket.create_connection((u.hostname or "127.0.0.1", u.port or 80), timeout=0.4):
            return True
    except OSError:
        return False


def needs(fid: str, cfg: dict) -> dict:
    """{"files": [...], "nodes": [...], "program": bool, "warn": str, "can_install": bool, "why_not": str}"""
    vram = _vram(cfg)
    if fid == "writer":
        pick = _writer_pick(cfg)
        sub = "llm_gguf"
        return {"files": [
            {"url": pick.model_url, "filename": pick.model_filename, "subdir": sub, "check": [sub],
             "size_gb": pick.model_size_gb, "name": pick.model_filename},
            {"url": pick.mmproj_url, "filename": pick.mmproj_filename, "subdir": sub, "check": [sub],
             "size_gb": pick.mmproj_size_gb, "name": pick.mmproj_filename},
        ], "nodes": [], "program": True, "warn": "", "can_install": True, "why_not": "", "pick": pick}
    if fid == "upscale":
        return {"files": [_hf("Kim2091/UltraSharp", "4x-UltraSharp.pth", "upscale_models", 0.07)],
                "nodes": [NODE_VHS], "program": False, "warn": "", "can_install": True, "why_not": ""}
    if fid == "faces":
        return {"files": [_hf("Bingsu/adetailer", "face_yolov8m.pt", "ultralytics/bbox", 0.05,
                              check=["ultralytics/bbox", "ultralytics"])],
                "nodes": [], "program": False, "warn": "", "can_install": True, "why_not": ""}
    if fid == "edit":
        from prompt_factory.edit.service import edit_defaults

        d = edit_defaults(cfg)
        # The proven model is Q4_0. A card under 12 GB gets the smaller Q3_K_S.
        unet = "qwen-image-edit-2511-Q4_0.gguf" if (vram == 0 or vram >= 12) else "qwen-image-edit-2511-Q3_K_S.gguf"
        unet_gb = 11.85 if "Q4_0" in unet else 9.27
        # The model set in config.yaml (edit.unet_name) is kept when it is there.
        use_unet = d["unet_name"] if _present(cfg, ["diffusion_models", "unet"], d["unet_name"]) else unet
        files = [
            {**_hf("unsloth/Qwen-Image-Edit-2511-GGUF", unet, "diffusion_models", unet_gb,
                   check=["diffusion_models", "unet"]), "name": use_unet},
            _hf("Comfy-Org/Qwen-Image_ComfyUI", "split_files/text_encoders/qwen_2.5_vl_7b_fp8_scaled.safetensors",
                "text_encoders", 9.38, check=["text_encoders", "clip"], name=d["clip_name"]),
            {**_hf("Comfy-Org/Qwen-Image_ComfyUI", "split_files/vae/qwen_image_vae.safetensors", "vae/QwenImage",
                   0.25, check=["vae"], name=d["vae_name"])},
            _hf("lightx2v/Qwen-Image-Edit-2511-Lightning", "Qwen-Image-Edit-2511-Lightning-8steps-V1.0-bf16.safetensors",
                "loras", 0.85, check=["loras"], name=d["lora_name"] or "Qwen-Image-Edit-2511-Lightning-8steps-V1.0-bf16.safetensors"),
        ]
        warn = ""
        if 0 < vram < 12:
            warn = (f"This graphics card has {vram:g} GB. Picture editing works best with 12 GB or more; "
                    "with less it is slow (parts wait in normal memory).")
        return {"files": files, "nodes": [NODE_GGUF], "program": False, "warn": warn,
                "can_install": True, "why_not": "", "unet": use_unet, "unet_configured": d["unet_name"]}
    if fid == "video":
        ltx = cfg.get("ltx") or {}
        model = ltx.get("model") or {}
        clip = ltx.get("dual_clip") or {}
        vae = ltx.get("vae") or {}
        files = [
            {"name": str(model.get("comfy_name") or model.get("name") or ""), "check": ["diffusion_models", "unet"], "size_gb": 0},
            {"name": str(clip.get("clip_name1") or ""), "check": ["text_encoders", "clip"], "size_gb": 0},
            {"name": str(clip.get("clip_name2") or ""), "check": ["text_encoders", "clip"], "size_gb": 0},
            {"name": str(vae.get("name") or ""), "check": ["vae"], "size_gb": 0},
        ]
        return {"files": [f for f in files if f["name"]], "nodes": [NODE_GGUF, NODE_VHS], "program": False,
                "warn": "", "can_install": False,
                "why_not": "Not installable from here yet. The video workflow needs a model set that must "
                           "first be tested on a strong graphics card. Files placed by hand (see "
                           "config.yaml, ltx:) are found and turn the video tabs on."}
    raise KeyError(fid)


def _writer_ready(cfg: dict) -> tuple[bool, list[str]]:
    from prompt_factory.llm.server import resolve_llama_server_exe

    llm = cfg.get("llm") or {}
    missing: list[str] = []
    if not str(llm.get("model") or "").strip():
        missing.append("no AI model is set up")
    # An LLM the owner runs another way (Ollama, a remote box) that answers counts.
    if not missing and _llm_endpoint_up(cfg):
        return True, []
    if str(llm.get("provider") or "llama_server") == "llama_server":
        if resolve_llama_server_exe(cfg) is None:
            missing.append("llama-server program")
        gguf = Path(str(llm.get("gguf_path") or ""))
        if not gguf.is_file():
            missing.append("AI model file")
    elif not missing:
        missing.append("the AI program does not answer")
    return (not missing), missing


def status(fid: str, cfg: dict) -> dict:
    n = needs(fid, cfg)
    missing: list[str] = []
    if fid == "writer":
        ok, missing = _writer_ready(cfg)
    else:
        for f in n["files"]:
            if not _present(cfg, f["check"], f["name"]):
                missing.append(f["name"].replace("\\", "/").rsplit("/", 1)[-1])
        if fid == "faces" and missing:
            try:
                from prompt_factory.detail.detectors import list_detectors

                if (list_detectors(cfg) or {}).get("bbox"):
                    missing = []          # any face model the owner added counts
            except Exception:  # noqa: BLE001
                pass
    for node in n["nodes"]:
        if not _node_present(cfg, node):
            missing.append(node["name"] + " (ComfyUI nodes)")
    size = sum(float(f.get("size_gb") or 0) for f in n["files"]
               if f.get("url") and not _present(cfg, f["check"], f["filename"]))
    return {
        "id": fid, **INFO[fid],
        "installed": not missing,
        "missing": missing,
        "download_gb": round(size, 2),
        "warn": n.get("warn", ""),
        "can_install": bool(n.get("can_install")),
        "why_not": n.get("why_not", ""),
        "job": _jobs.get(fid),
    }


_status_cache: dict[str, Any] = {"t": 0.0, "data": None}


def all_status(cfg: dict, fresh: bool = False) -> dict:
    """Every feature's status. Kept 5 s (the apps ask often)."""
    if not fresh and _status_cache["data"] and time.time() - _status_cache["t"] < 5:
        data = _status_cache["data"]
        for f in data["features"]:
            f["job"] = _jobs.get(f["id"])
        return data
    feats = []
    for fid in ORDER:
        try:
            feats.append(status(fid, cfg))
        except Exception as e:  # noqa: BLE001 - one broken check must not hide the others
            feats.append({"id": fid, **INFO[fid], "installed": False, "missing": [str(e)],
                          "download_gb": 0, "warn": "", "can_install": False, "why_not": str(e),
                          "job": _jobs.get(fid)})
    data = {"features": feats, "installed": {f["id"]: f["installed"] for f in feats},
            "vram_gb": _vram(cfg), "comfy_ours": comfy_dir() is not None}
    _status_cache.update(t=time.time(), data=data)
    return data


# ── installing ───────────────────────────────────────────────────────────────
_jobs: dict[str, dict] = {}
_lock = threading.Lock()


def start_install(fid: str, cfg_loader) -> dict:
    """Start installing one feature in the background. One install at a time."""
    if fid not in INFO:
        return {"ok": False, "error": "unknown feature"}
    with _lock:
        if any(j.get("state") == "running" for j in _jobs.values()):
            return {"ok": False, "error": "Another feature is installing. Wait until it is done."}
        cfg = cfg_loader()
        n = needs(fid, cfg)
        if not n.get("can_install"):
            return {"ok": False, "error": n.get("why_not") or "This feature cannot be installed from here."}
        _jobs[fid] = {"state": "running", "step": "Starting…", "percent": 0, "log": [],
                      "started": time.time(), "error": ""}
    threading.Thread(target=_run_install, args=(fid, cfg_loader), daemon=True,
                     name=f"feature-install-{fid}").start()
    return {"ok": True, "job": _jobs[fid]}


def _say(fid: str, text: str, percent: int | None = None) -> None:
    j = _jobs[fid]
    j["step"] = text
    j["log"] = (j["log"] + [time.strftime("%H:%M:%S ") + text])[-40:]
    if percent is not None:
        j["percent"] = max(0, min(100, int(percent)))


def _run_install(fid: str, cfg_loader) -> None:
    try:
        cfg = cfg_loader()
        n = needs(fid, cfg)
        if n.get("program"):
            _say(fid, "Getting the llama-server program…", 1)
            res = install_llama_server(SERVER_DIR)
            if not res.get("ok"):
                raise RuntimeError("llama-server: " + str(res.get("message")))
            _say(fid, "llama-server is ready.", 3)
        _download_files(fid, cfg, n["files"])
        added = _install_nodes(fid, n["nodes"])
        if fid == "writer":
            _say(fid, "Writing the AI settings into config.yaml…", 96)
            _write_llm_config(cfg, n["pick"])
            cfg = cfg_loader()
            _say(fid, "Starting the AI once to test it (this can take a minute)…", 97)
            from prompt_factory.llm.server import start_server, stop_server

            st = start_server(cfg)
            if not st.get("ok"):
                raise RuntimeError(f"The AI did not start: {st.get('status')} {st.get('hint', '')}".strip())
            stop_server()           # it starts by itself when a feature needs it (frees the graphics memory)
            _say(fid, "The AI answered.", 99)
        if fid == "edit" and n.get("unet") and n["unet"] != n.get("unet_configured"):
            _write_section(cfg, "edit", {"unet_name": n["unet"]})   # the smaller model this card got
        if added:
            from prompt_factory import comfy_autostart

            if comfy_dir() is not None:
                _say(fid, "Restarting ComfyUI so it loads the new nodes…", 99)
                _say(fid, comfy_autostart.restart(cfg))
            else:
                _say(fid, "Restart ComfyUI yourself so it loads the new nodes.")
        _classes_cache["names"] = None
        _status_cache["data"] = None
        _jobs[fid].update(state="done", percent=100)
        _say(fid, "Installed.", 100)
    except Exception as e:  # noqa: BLE001
        _jobs[fid].update(state="error", error=str(e))
        _say(fid, "Failed: " + str(e))
        traceback.print_exc()
    finally:
        _status_cache["data"] = None


def _download_files(fid: str, cfg: dict, files: list[dict]) -> None:
    from prompt_factory.downloads import download_manager, get_hf_token

    todo = [f for f in files if f.get("url") and not _present(cfg, f["check"], f["name"])
            and not _present(cfg, f["check"], f["filename"])]
    if not todo:
        return
    hf, _ = get_hf_token(cfg)
    root = _models_root(cfg)
    jobs = []
    for f in todo:
        _say(fid, f"Downloading {f['filename']} ({f['size_gb']:g} GB)…")
        job = download_manager.enqueue(url=f["url"], filename=f["filename"], subdir=f["subdir"],
                                       models_root=root, source="url", hf_token=hf,
                                       meta={"feature": fid})
        jobs.append((f, job.id))
    total_gb = sum(float(f["size_gb"]) for f, _ in jobs) or 1.0
    while True:
        done_gb, finished, errors = 0.0, 0, []
        for f, jid in jobs:
            j = download_manager.get_job(jid) or {}
            st = j.get("status")
            if st == "done":
                done_gb += float(f["size_gb"])
                finished += 1
            elif st in ("error", "cancelled"):
                errors.append(f"{f['filename']}: {j.get('error') or st}")
                finished += 1
            else:
                tot = float(j.get("bytes_total") or 0)
                if tot > 0:
                    done_gb += float(f["size_gb"]) * float(j.get("bytes_done") or 0) / tot
        _jobs[fid]["percent"] = 3 + int(90 * done_gb / total_gb)
        _jobs[fid]["step"] = f"Downloading… {done_gb:.1f} of {total_gb:.1f} GB"
        if finished == len(jobs):
            break
        time.sleep(1.5)
    if errors:
        raise RuntimeError("Download failed: " + "; ".join(errors))


def _pip_for(cd: Path) -> list[str] | None:
    for py in (cd / "venv" / "Scripts" / "python.exe", cd / "venv" / "bin" / "python",
               cd / ".venv" / "Scripts" / "python.exe", cd / ".venv" / "bin" / "python"):
        if py.is_file():
            return [str(py), "-m", "pip"]
    return None


def _install_nodes(fid: str, nodes: list[dict]) -> bool:
    """Clone missing ComfyUI node packs into the installer's ComfyUI. True = something was added."""
    cd = comfy_dir()
    want = [nd for nd in nodes if cd is None or not (cd / "custom_nodes" / nd["name"]).is_dir()]
    if not want:
        return False
    if cd is None:
        raise RuntimeError("This ComfyUI was not installed by The Forge, so its nodes cannot be added from here. "
                           "Add " + ", ".join(nd["name"] for nd in want) + " with ComfyUI-Manager.")
    git = shutil.which("git")
    if not git:
        raise RuntimeError("git is missing. Run the install command again; it installs git.")
    env = dict(os.environ, PYTHONUTF8="1", GIT_TERMINAL_PROMPT="0")
    for nd in want:
        dest = cd / "custom_nodes" / nd["name"]
        _say(fid, f"Adding ComfyUI nodes: {nd['name']}…")
        r = subprocess.run([git, "clone", "--depth", "1", nd["url"], str(dest)], capture_output=True,
                           text=True, timeout=600, env=env, creationflags=_NO_WINDOW)
        if r.returncode != 0:
            raise RuntimeError(f"git clone {nd['name']}: {(r.stderr or r.stdout).strip()[-300:]}")
        req = dest / "requirements.txt"
        pip = _pip_for(cd)
        if req.is_file() and pip:
            _say(fid, f"Installing what {nd['name']} needs…")
            r = subprocess.run(pip + ["install", "--quiet", "--disable-pip-version-check", "-r", str(req)],
                               capture_output=True, text=True, timeout=1800, env=env, creationflags=_NO_WINDOW)
            if r.returncode != 0:
                raise RuntimeError(f"pip for {nd['name']}: {(r.stderr or r.stdout).strip()[-300:]}")
    return True


_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def install_llama_server(root: Path) -> dict[str, Any]:
    """Put llama-server into <root>/bin. The Vulkan build: it uses NVIDIA, AMD and
    Intel graphics cards without extra runtime files. llama.cpp marks its builds as
    pre-releases (its "latest" release is an empty tag), so the newest build that
    has the file is taken from the release list."""
    bin_dir = root / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    exe = bin_dir / ("llama-server.exe" if os.name == "nt" else "llama-server")
    if exe.is_file() and exe.stat().st_size > 100_000:
        return {"ok": True, "path": str(exe), "message": "already there"}
    if os.name == "nt":
        prefs = ["-bin-win-vulkan-x64.zip", "-bin-win-cpu-x64.zip"]
    else:
        prefs = ["-bin-ubuntu-vulkan-x64.tar.gz", "-bin-ubuntu-x64.tar.gz"]
    try:
        req = urllib.request.Request("https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=20",
                                     headers={"User-Agent": "the-forge"})
        with urllib.request.urlopen(req, timeout=60) as r:
            releases = json.load(r)
        chosen = None
        for suffix in prefs:
            for rel in releases:
                for a in rel.get("assets") or []:
                    if str(a.get("name", "")).endswith(suffix):
                        chosen = a
                        break
                if chosen:
                    break
            if chosen:
                break
        if not chosen:
            return {"ok": False, "message": "no llama-server build found for this system"}
        archive = bin_dir / chosen["name"]
        urllib.request.urlretrieve(chosen["browser_download_url"], archive)
        extract = bin_dir / "_extract_llama"
        shutil.rmtree(extract, ignore_errors=True)
        extract.mkdir(parents=True)
        if archive.name.endswith(".zip"):
            with zipfile.ZipFile(archive) as z:
                z.extractall(extract)
        else:
            with tarfile.open(archive, "r:gz") as t:
                t.extractall(extract)
        found = list(extract.rglob(exe.name))
        if not found:
            return {"ok": False, "message": f"{exe.name} was not in {archive.name}"}
        src_dir = found[0].parent
        for f in src_dir.iterdir():           # the program and the libraries next to it
            if f.is_file():
                shutil.copy2(f, bin_dir / f.name)
        if os.name != "nt":
            exe.chmod(exe.stat().st_mode | 0o111)
        shutil.rmtree(extract, ignore_errors=True)
        archive.unlink(missing_ok=True)
        return {"ok": True, "path": str(exe), "message": f"installed {chosen['name']}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "message": str(e)}


# ── config.yaml ─────────────────────────────────────────────────────────────
def _config_path(cfg: dict) -> Path:
    return Path(cfg.get("_config_path") or (SERVER_DIR / "config.yaml"))


def _write_section(cfg: dict, section: str, patch: dict) -> None:
    """Set keys of one top-level section in config.yaml. Only that section's text
    is replaced, so the comments in the rest of the file stay."""
    import yaml

    path = _config_path(cfg)
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    data = yaml.safe_load(text) or {}
    sec = dict(data.get(section) or {})
    sec.update(patch)
    block = yaml.safe_dump({section: sec}, sort_keys=False, allow_unicode=True)
    lines = text.splitlines(keepends=True)
    start = next((i for i, ln in enumerate(lines) if ln.startswith(section + ":")), None)
    if start is None:
        new = text + ("" if text.endswith("\n") or not text else "\n") + block
    else:
        end = len(lines)
        for i in range(start + 1, len(lines)):
            ln = lines[i]
            if ln.strip() and not ln.startswith((" ", "\t", "#")):
                end = i
                break
        new = "".join(lines[:start]) + block + "".join(lines[end:])
    path.write_text(new, encoding="utf-8")


def _write_llm_config(cfg: dict, pick) -> None:
    root = _models_root(cfg)
    exe = SERVER_DIR / "bin" / ("llama-server.exe" if os.name == "nt" else "llama-server")
    _write_section(cfg, "llm", {
        "provider": "llama_server",
        "base_url": "http://127.0.0.1:8088/v1",
        "server_host": "127.0.0.1",
        "server_exe": exe.as_posix(),
        "model": pick.model_filename,
        "gguf_path": (root / "llm_gguf" / pick.model_filename).as_posix(),
        "mmproj_path": (root / "llm_gguf" / pick.mmproj_filename).as_posix(),
        "enable_mmproj": True,
        "n_gpu_layers": pick.n_gpu_layers,
        "ctx_size": pick.ctx_size,
        "start_timeout": 180,
    })
