"""Download llama-server Windows build into prompt_factory/bin."""
from __future__ import annotations

import json
import shutil
import urllib.request
import zipfile
from pathlib import Path

BIN = Path(__file__).resolve().parents[1] / "bin"
EXE = BIN / "llama-server.exe"


def main() -> int:
    BIN.mkdir(parents=True, exist_ok=True)
    if EXE.is_file() and EXE.stat().st_size > 1_000_000:
        print("exists", EXE)
        return 0

    api = "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest"
    req = urllib.request.Request(api, headers={"User-Agent": "prompt-factory"})
    with urllib.request.urlopen(req, timeout=60) as r:
        data = json.load(r)
    print("release", data.get("tag_name"))
    assets = data.get("assets") or []
    chosen = None
    # Prefer full binary packs: llama-*-bin-win-cuda-*.zip (NOT cudart-only)
    for a in assets:
        n = a["name"].lower()
        if n.startswith("llama-") and "bin-win-cuda-12.4" in n and n.endswith(".zip"):
            chosen = a
            break
    if not chosen:
        for a in assets:
            n = a["name"].lower()
            if n.startswith("llama-") and "bin-win-cuda" in n and n.endswith(".zip"):
                chosen = a
                break
    if not chosen:
        for a in assets:
            n = a["name"].lower()
            if n.startswith("llama-") and "bin-win-cpu-x64" in n and n.endswith(".zip"):
                chosen = a
                print("CPU fallback", a["name"])
                break
    if not chosen:
        print("No Windows zip in release. Assets:")
        for a in assets[:25]:
            print(" ", a["name"])
        return 1

    print("downloading", chosen["name"], chosen.get("size"))
    zip_path = BIN / chosen["name"]
    urllib.request.urlretrieve(chosen["browser_download_url"], zip_path)
    extract = BIN / "_extract"
    if extract.exists():
        shutil.rmtree(extract, ignore_errors=True)
    extract.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as z:
        z.extractall(extract)
    found = list(extract.rglob("llama-server.exe"))
    if not found:
        print("llama-server.exe not found in archive")
        return 2
    src = found[0]
    shutil.copy2(src, EXE)
    for dll in src.parent.glob("*.dll"):
        shutil.copy2(dll, BIN / dll.name)
    print("installed", EXE, EXE.stat().st_size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
