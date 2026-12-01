#!/usr/bin/env python3
"""Write prompt_factory/web/static/updates/manifest.json for Settings > Update.

Run this whenever you change the Android app files (static/apk) or the render-box
agent (agent/). It lists what a device can download, with a version for each, and
copies the agent's install scripts next to the manifest so the browser can fetch
them. forge_agent.py itself is NOT copied: the Forge already serves the live file
at /api/agent/app.

    python scripts/build_update_manifest.py
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "prompt_factory" / "web" / "static"
APK = STATIC / "apk"
AGENT = ROOT / "agent"
OUT = STATIC / "updates"


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def file_entry(name: str, url: str, p: Path, note: str = "") -> dict:
    return {"name": name, "url": url, "size": p.stat().st_size, "sha256": sha256(p), "note": note}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)

    # ---- Android app (version comes from the file the app's own updater reads)
    ver = json.loads((APK / "version.json").read_text(encoding="utf-8"))
    android_files = []
    for key, note in (("url", "your Forge (default address built in)"), ("setup_url", "for other people: asks for the address")):
        rel = ver.get(key)
        if not rel:
            continue
        p = STATIC / rel.replace("/static/", "", 1).lstrip("/")
        if p.is_file():
            android_files.append(file_entry(p.name, rel, p, note))
    android = {
        "version": str(ver.get("versionName", "?")),
        "code": ver.get("versionCode"),
        "notes": ver.get("notes", ""),
        "files": android_files,
    }

    # ---- render-box agent
    src = (AGENT / "forge_agent.py").read_text(encoding="utf-8")
    m = re.search(r'^VERSION\s*=\s*"([^"]+)"', src, re.M)
    agent_version = m.group(1) if m else "?"
    parts = [AGENT / "forge_agent.py", AGENT / "install-windows.ps1", AGENT / "install-linux.sh"]
    rev = hashlib.sha256(b"".join(p.read_bytes() for p in parts if p.is_file())).hexdigest()[:10]
    for n in ("install-windows.ps1", "install-linux.sh"):
        shutil.copy2(AGENT / n, OUT / n)
    agent_py = file_entry("forge_agent.py", "/api/agent/app", AGENT / "forge_agent.py", "the agent itself")
    agent = {
        "version": agent_version,
        "rev": rev,
        "notes": "Render-box agent: lets a machine with ComfyUI dial in to the Forge.",
        "windows": [agent_py, file_entry("install-windows.ps1", "/static/updates/install-windows.ps1", OUT / "install-windows.ps1", "sets it up as a service")],
        "linux": [agent_py, file_entry("install-linux.sh", "/static/updates/install-linux.sh", OUT / "install-linux.sh", "sets it up as a service")],
    }

    manifest = {
        "generated": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "android": android,
        "agent": agent,
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("wrote", OUT / "manifest.json")
    print("  android:", android["version"], f"(code {android['code']})", [f["name"] for f in android_files])
    print("  agent:  ", agent["version"], "rev", rev)


if __name__ == "__main__":
    main()
