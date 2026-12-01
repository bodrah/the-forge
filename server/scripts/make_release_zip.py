#!/usr/bin/env python3
"""
Build a shareable Prompt Factory zip for testers (no personal paths / DBs / outputs).

  python scripts/make_release_zip.py
  python scripts/make_release_zip.py --out dist/PromptFactory-tester.zip

Contents: app code, manifests, build/run scripts, examples, tag CSV.
Excludes: config.yaml, factory.db, outputs, large caches, your local models.
Testers run build.bat / build.sh to download essentials + wire Comfy.
"""
from __future__ import annotations

import argparse
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

INCLUDE_TOP = [
    "build.bat",
    "build.ps1",
    "build.sh",
    "run.bat",
    "run.sh",
    "start.bat",
    "start_ui.ps1",
    "requirements.txt",
    "README.md",
    "QUICKSTART.md",
    "CHANGELOG.md",
    "LICENSE",
    "VERSION",
    "config.example.yaml",
    "config.portable.example.yaml",
]

INCLUDE_DIRS = [
    "prompt_factory",
    "scripts",
    "manifests",
    "docs",
]

# data: examples + tag lists only
INCLUDE_DATA_GLOBS = [
    "data/character.example.yaml",
    "data/jobs.example.yaml",
    "data/scene_taxonomy.yaml",
    "data/scene_guidance.yaml",
    "data/tag_lists/**",
]

EXCLUDE_DIR_NAMES = {
    "__pycache__",
    ".git",
    ".venv",
    "venv",
    "outputs",
    "models",
    "ComfyUI",
    "ComfyUI_windows_portable",
    "ComfyUI_linux",
    "dist",
    ".pytest_cache",
    ".mypy_cache",
    "node_modules",
}

EXCLUDE_FILE_SUFFIXES = {".pyc", ".pyo", ".partial", ".log", ".pid"}
EXCLUDE_FILE_NAMES = {
    "config.yaml",
    "factory.db",
    "install_state.json",
    "llama-server.log",
    "llama-server.pid",
    "jobs.yaml.bak",
}


def should_skip_dir(name: str) -> bool:
    return name in EXCLUDE_DIR_NAMES or name.startswith(".")


def iter_files() -> list[Path]:
    files: list[Path] = []
    for name in INCLUDE_TOP:
        p = ROOT / name
        if p.is_file():
            files.append(p)

    for dname in INCLUDE_DIRS:
        d = ROOT / dname
        if not d.is_dir():
            continue
        for p in d.rglob("*"):
            if not p.is_file():
                continue
            rel_parts = p.relative_to(ROOT).parts
            if any(should_skip_dir(part) for part in rel_parts[:-1]):
                continue
            if p.suffix in EXCLUDE_FILE_SUFFIXES:
                continue
            if p.name in EXCLUDE_FILE_NAMES:
                continue
            # skip temp scripts
            if p.name.startswith("_tmp") or p.name.startswith("_patch"):
                continue
            files.append(p)

    # data selectively
    data = ROOT / "data"
    if data.is_dir():
        for pattern in INCLUDE_DATA_GLOBS:
            for p in ROOT.glob(pattern):
                if p.is_file() and p.name not in EXCLUDE_FILE_NAMES:
                    files.append(p)

    # unique
    seen = set()
    out = []
    for p in files:
        rp = p.resolve()
        if rp not in seen:
            seen.add(rp)
            out.append(p)
    return sorted(out, key=lambda x: str(x).lower())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--out",
        default=None,
        help="Output zip path (default dist/PromptFactory-<version>-tester.zip)",
    )
    args = ap.parse_args()

    ver = "0.0.0"
    vp = ROOT / "VERSION"
    if vp.is_file():
        ver = re.sub(r"[^\w.\-]+", "", vp.read_text(encoding="utf-8").strip()) or ver

    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    suffix = "" if "tester" in ver.lower() or "install" in ver.lower() else "-tester"
    out = Path(args.out) if args.out else dist / f"PromptFactory-{ver}{suffix}.zip"
    out.parent.mkdir(parents=True, exist_ok=True)

    files = iter_files()
    # Zip root folder name
    prefix = f"PromptFactory-{ver}"

    readme_extra = f"""# Prompt Factory — tester package

Built: {datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}
Version: {ver}

## Quick start (Windows)

1. Unzip this folder anywhere (SSD recommended).
2. Install **Python 3.11–3.13** from python.org (64-bit, not Conda).
3. Double-click **build.bat** (or `build.bat --tier essential --yes`).
4. When asked, pick a pack:
   - **essential** — stills only (~21–23 GiB downloads)
   - **full_ltx** — stills + LTX video (~54–56 GiB downloads)
   - **demo** — UI only, no big models
5. Start **ComfyUI** (build installs portable on Windows if missing).
6. Double-click **run.bat** → open http://127.0.0.1:7860
7. Character tab → edit → **Lock** → Generate (dry-run first).

## Quick start (Linux)

```bash
chmod +x build.sh run.sh
./build.sh --tier essential --yes
# start ComfyUI (comfy launch or python main.py)
./run.sh
```

See QUICKSTART.md and docs/BUILD_SH_LINUX_GUIDE.md.

## Notes

- Models download into `./models/` (or path you choose at build).
- Optional LoRAs: WebUI **Extras / Downloads** tab (not required for first run).
- This zip does **not** include models, ComfyUI, or your personal config.
"""

    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for p in files:
            arc = f"{prefix}/{p.relative_to(ROOT).as_posix()}"
            zf.write(p, arcname=arc)
        zf.writestr(f"{prefix}/TESTER_README.md", readme_extra)
        # Ensure empty dirs exist
        zf.writestr(f"{prefix}/outputs/.gitkeep", "")
        zf.writestr(f"{prefix}/models/.gitkeep", "")
        zf.writestr(f"{prefix}/data/.gitkeep", "")

    size_mb = out.stat().st_size / (1024 * 1024)
    print(f"Wrote {out}")
    print(f"  files: {len(files)}")
    print(f"  zip size: {size_mb:.1f} MB (source only — models download at build)")
    print("  Testers: unzip → build.bat / build.sh → run.bat / run.sh")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
