"""ComfyUI instances — the Forge can drive more than one render box.

Design note: `paths.comfy_url` stays exactly as it was. 94 call sites read it,
and rewriting them all would be a bad trade. Instead this module keeps a LIST
in `comfy_instances:`, and the old key is simply instance #1's URL. Anything
that has not been taught about instances keeps working against the default.

Each instance is a plain dict:

    id        short slug, stable, used in saved state and job records
    name      what you see in the picker
    url       base URL of the ComfyUI API
    gpu       GPU name (auto-detected, editable)
    vram_gb   usable VRAM (auto-detected, EDITABLE — detection over-reports on
              unified-memory boxes, e.g. Strix Halo claims 43.9 of a real ~32)
    arch      "cuda" | "rocm" | "cpu" | "" (auto-detected, editable)
    api_key   optional; sent as a Bearer token when set
    features  which jobs this box may be offered (see FEATURES)
    enabled   false hides it everywhere without deleting it
    paid      true = every picture costs money (the CivitAI box). Such a box is
              never the default, only takes the owner's picture jobs, and is
              off until it is switched on (see box_state.py)
"""
from __future__ import annotations

import json
import re
import urllib.request
from pathlib import Path
from typing import Any

# Feature -> which tabs offer this instance.
FEATURES: dict[str, str] = {
    "images": "The Mountain, Quick Conjure",
    "video": "LTX Anim, Text-to-Video",
    "faceredraw": "Detail",
    "upscale": "Gallery",
    "vision": "Vision",
}

DEFAULT_ID = "local"


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(text or "").strip().lower()).strip("-")
    return s or "instance"


def normalize(inst: dict[str, Any]) -> dict[str, Any]:
    """Fill in missing keys so the rest of the app never has to guard."""
    feats = inst.get("features")
    if not isinstance(feats, list):
        feats = list(FEATURES)  # unspecified = can do everything
    return {
        "id": _slug(inst.get("id") or inst.get("name") or DEFAULT_ID),
        "name": str(inst.get("name") or inst.get("id") or "ComfyUI").strip(),
        "url": str(inst.get("url") or "").rstrip("/"),
        "gpu": str(inst.get("gpu") or ""),
        "vram_gb": float(inst.get("vram_gb") or 0),
        "arch": str(inst.get("arch") or ""),
        "api_key": str(inst.get("api_key") or ""),
        # Where THIS machine can read that box's renders. Remote boxes write to
        # their own disk, so the gallery needs a path it can actually open —
        # a mapped share (S:/SwarmUI/Output) or a mount. Blank = the Forge's
        # own outputs folder.
        "output_path": str(inst.get("output_path") or ""),
        # SSH host for running things ON the box (remote downloads, health).
        # Blank = derive from the url's IP; an ~/.ssh/config alias works too.
        "ssh_host": str(inst.get("ssh_host") or ""),
        # Where models live ON that box, as the box sees them. Needed because
        # boxes do not share disk and do not share layouts. model_subdirs maps
        # PF's model types onto the box's folder names (its ComfyUI's
        # extra_model_paths decides those, e.g. checkpoints -> Stable-Diffusion).
        "models_root": str(inst.get("models_root") or ""),
        "model_subdirs": dict(inst.get("model_subdirs") or {}),
        # Balanced-queue house rules: rest cooldown_secs after every
        # cooldown_every balanced jobs. 0 = never rests.
        "cooldown_every": int(inst.get("cooldown_every") or 0),
        "cooldown_secs": int(inst.get("cooldown_secs") or 0),
        # The box engine's own output folder, so PF can delete the engine's
        # intermediate copy after pulling a render to this PC.
        "engine_output": str(inst.get("engine_output") or ""),
        "features": [f for f in feats if f in FEATURES],
        "enabled": bool(inst.get("enabled", True)),
        "paid": bool(inst.get("paid", False)),
        # True for a box that dialled IN over the agent link. Such a box is
        # live-only: it exists while its agent is connected and is never
        # written to config.yaml.
        "agent": bool(inst.get("agent", False)),
        # The agent's own id. Kept separate because the instance id can gain a
        # suffix when a configured box already owns that name, and the hub is
        # keyed by the agent's real id.
        "agent_id": str(inst.get("agent_id") or ""),
    }


def live_agents(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Boxes currently dialled in through the agent link, as instances.

    Only CONNECTED boxes are listed. A dial-in box that is asleep or offline
    simply is not offered, which is honest: there is no address to fall back
    to, unlike a LAN box that might come back before the job runs.
    """
    try:
        from prompt_factory.agents import store as agent_store
        from prompt_factory.agents.hub import HUB, proxy_base_url
    except Exception:       # noqa: BLE001
        return []

    port = int((cfg.get("serve") or {}).get("port") or 7860)
    try:
        secret = agent_store.proxy_secret()
    except Exception:       # noqa: BLE001
        return []

    out: list[dict[str, Any]] = []
    for link in HUB.all():
        rec = agent_store.get(link.id) or {}
        if not rec.get("enabled", True):
            continue
        info = link.info or {}
        feats = rec.get("features") or info.get("features") or list(FEATURES)
        out.append(normalize({
            "id": rec.get("id") or link.id,
            "name": rec.get("name") or link.id,
            "url": proxy_base_url(port, secret, link.id),
            "gpu": str(info.get("gpu") or ""),
            "vram_gb": rec.get("vram_gb") or info.get("vram_gb") or 0,
            "arch": str(info.get("arch") or ""),
            "features": feats,
            "cooldown_every": rec.get("cooldown_every") or 0,
            "cooldown_secs": rec.get("cooldown_secs") or 0,
            "enabled": True,
            "agent": True,
            "agent_id": link.id,
            "models_root": info.get("models_root") or "",
        }))
    return out


def load(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Instances from config, plus any box dialled in right now."""
    raw = cfg.get("comfy_instances")
    if isinstance(raw, list) and raw:
        fixed = [normalize(i) for i in raw if isinstance(i, dict)]
        # This PC plus the CivitAI box: ComfyUI's port can change (comfy/discover.py
        # writes the new one to paths.comfy_url), so this PC's row follows it.
        own = [i for i in fixed if not i["paid"]]
        url = (cfg.get("paths") or {}).get("comfy_url")
        if len(own) == 1 and len(fixed) > 1 and own[0]["id"] == DEFAULT_ID and url:
            own[0]["url"] = normalize({"id": DEFAULT_ID, "url": url})["url"]
    else:
        # Migration path: no list yet — synthesize one from paths.comfy_url so
        # the UI has something to show on first run.
        url = (cfg.get("paths") or {}).get("comfy_url") or "http://127.0.0.1:8188"
        fixed = [normalize({
            "id": DEFAULT_ID,
            "name": "This PC",
            "url": url,
            "features": list(FEATURES),
        })]

    taken = {i["id"] for i in fixed}
    for box in live_agents(cfg):
        if box["id"] in taken:
            # A configured box already owns that id. Renaming keeps both
            # visible instead of one silently shadowing the other.
            box["id"] = f"{box['id']}-agent"
        taken.add(box["id"])
        fixed.append(box)
    return fixed


def by_id(cfg: dict[str, Any], iid: str | None) -> dict[str, Any] | None:
    if not iid:
        return None
    iid = str(iid).split("#", 1)[0]     # "civitai#2" = the second job at once of "civitai"
    for i in load(cfg):
        if i["id"] == iid:
            return i
    return None


def default_instance(cfg: dict[str, Any]) -> dict[str, Any]:
    """The one legacy code paths already talk to."""
    url = (cfg.get("paths") or {}).get("comfy_url") or ""
    rows = load(cfg)
    free = [i for i in rows if not i.get("paid")] or rows     # never a box that costs money
    for i in free:
        if url and i["url"].rstrip("/") == url.rstrip("/"):
            return i
    return free[0]


def for_feature(cfg: dict[str, Any], feature: str) -> list[dict[str, Any]]:
    """Instances a given tab may offer. Order is config order."""
    return [i for i in load(cfg) if i["enabled"] and feature in i["features"]]


# Ports a ComfyUI is commonly found on, in the order we try them.
PROBE_PORTS = (8188, 7821, 7822, 7823, 7801, 8189, 8000)


def normalize_url(raw: str) -> str:
    """Accept a bare host, an IP, host:port, or a full URL.

    "box2" -> "http://box2", "100.64.0.2:7821" -> "http://100.64.0.2:7821".
    A scheme is added when missing; nothing else is invented here.
    """
    t = (raw or "").strip().rstrip("/")
    if not t:
        return ""
    if "://" not in t:
        t = "http://" + t
    return t


def find_comfy(raw: str, api_key: str = "", timeout: float = 3.0) -> dict[str, Any]:
    """Work out the real ComfyUI URL from whatever the user typed.

    If they gave a port, that is tried alone. If they gave only a host or IP,
    the usual ComfyUI ports are probed and the first that answers wins.
    Returns the same shape as detect(), plus the resolved `url`.
    """
    from urllib.parse import urlparse

    base = normalize_url(raw)
    if not base:
        return {"ok": False, "error": "no address given", "url": "", "tried": []}

    u = urlparse(base)
    tried: list[str] = []
    if u.port:                                  # explicit port — respect it
        cands = [base]
    else:
        host = u.hostname or ""
        cands = [f"{u.scheme}://{host}:{p}" for p in PROBE_PORTS]
        cands.insert(0, base)                   # plain :80 first, in case

    for cand in cands:
        tried.append(cand)
        got = detect(cand, api_key, timeout=timeout)
        if got.get("ok"):
            got["url"] = cand
            got["tried"] = tried
            return got
    return {
        "ok": False, "url": "", "gpu": "", "vram_gb": 0.0, "arch": "", "tried": tried,
        "error": f"no ComfyUI answered on {len(tried)} address(es)",
    }


def detect(url: str, api_key: str = "", timeout: float = 8.0) -> dict[str, Any]:
    """Ask a ComfyUI box what it is.

    Returns {ok, gpu, vram_gb, arch, error}. vram_gb is what the box CLAIMS —
    on unified-memory hardware that is larger than what you can really use, so
    the UI must let the number be edited.
    """
    out: dict[str, Any] = {"ok": False, "gpu": "", "vram_gb": 0.0, "arch": "", "error": ""}
    base = (url or "").rstrip("/")
    if not base:
        out["error"] = "no url"
        return out
    req = urllib.request.Request(base + "/system_stats")
    if api_key:
        req.add_header("Authorization", "Bearer " + api_key)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode())
    except Exception as e:  # noqa: BLE001
        out["error"] = str(e)
        return out

    devs = data.get("devices") or []
    if not devs:
        out["error"] = "no devices reported"
        return out
    d = devs[0]
    name = str(d.get("name") or "")
    # ComfyUI reports "cuda:0 <GPU NAME> : native" — keep the human part.
    m = re.match(r"^\s*\w+:\d+\s+(.*?)\s*:\s*\w+\s*$", name)
    gpu = m.group(1) if m else name
    low = gpu.lower()
    arch = "cuda" if "nvidia" in low or "geforce" in low or "rtx" in low else (
        "rocm" if "amd" in low or "radeon" in low else str(d.get("type") or "")
    )
    out.update(
        ok=True,
        gpu=gpu,
        vram_gb=round((d.get("vram_total") or 0) / 1024**3, 1),
        arch=arch,
    )
    return out


def alive(inst: dict[str, Any], timeout: float = 4.0) -> bool:
    return bool(detect(inst.get("url", ""), inst.get("api_key", ""), timeout).get("ok"))


def save(cfg_path: Path, instances: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Write the list back to config.yaml, keeping a backup.

    Also mirrors the default instance's URL into `paths.comfy_url` so the 94
    legacy readers follow along instead of drifting.
    """
    import yaml

    cfg_path = Path(cfg_path)
    data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    # Dial-in boxes are live-only. Writing one into config.yaml would leave a
    # dead loopback URL behind the moment its agent disconnects.
    clean = [normalize(i) for i in instances if not (i or {}).get("agent")]
    seen: set[str] = set()
    for i in clean:  # ids must be unique — they key the saved UI state
        base, n = i["id"], 2
        while i["id"] in seen:
            i["id"] = f"{base}-{n}"
            n += 1
        seen.add(i["id"])

    for i in clean:                 # live-only flags have no place in config
        i.pop("agent", None)
        i.pop("agent_id", None)
    data["comfy_instances"] = clean
    free = [i for i in clean if not i.get("paid")]
    if free:
        data.setdefault("paths", {})["comfy_url"] = free[0]["url"]

    cfg_path.with_suffix(cfg_path.suffix + ".bak-instances").write_text(
        cfg_path.read_text(encoding="utf-8"), encoding="utf-8"
    )
    cfg_path.write_text(
        yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )
    return clean
