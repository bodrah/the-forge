"""Native-binary dependency audit — the SAC-safety gate.

Windows Smart App Control blocks unsigned native binaries (.pyd/.dll) that
lack reputation. Mainstream packages (torch from pytorch.org, numpy, pillow…)
are effectively always allowed; niche or freshly-compiled wheels (mypyc
builds of small libraries, private ROCm wheels) are the ones that get blocked
— which kills the app on end-user machines with no explanation.

Policy: everything the installer puts on ANOTHER person's PC must ship native
code only from the allowlist below. This script scans a venv and reports any
package outside it that contains native binaries. Run it against a venv:

    python scripts/audit_native_deps.py <path-to-venv>

Exit code 1 when violations are found, so a build/release step can fail hard.
This is a BUILDER-side gate: end users never see it and are never given
security advice — the point is that nothing blockable ships in the first
place.
"""
from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

# Packages allowed to ship native binaries: mainstream, massive install base,
# effectively always accepted by reputation-based policies. Keep SHORT — every
# addition should be a deliberate decision, not a convenience.
ALLOWED = {
    # the ML stack, official wheels
    "torch", "torchvision", "torchaudio", "torch_directml",
    "numpy", "scipy", "cv2", "opencv_python", "opencv_python_headless",
    # imaging
    "pil", "pillow",
    # web/server stack (fastapi/uvicorn/requests chains)
    "pydantic_core", "uvloop", "httptools", "watchfiles", "websockets",
    "charset_normalizer", "yaml", "_yaml", "pyyaml",
    "multidict", "yarl", "frozenlist", "aiohttp", "propcache",
    # common science/utility compiled deps
    "psutil", "regex", "markupsafe", "cffi", "_cffi_backend", "cryptography",
    "sqlalchemy", "greenlet", "zstandard", "lxml", "orjson",
    "sentencepiece", "tokenizers", "safetensors", "kornia",
    "matplotlib", "kiwisolver", "contourpy", "pandas", "pyarrow",
}

# Name fragments that are ALWAYS a violation, allowlist or not — these are
# the exact classes of binary that triggered real SAC blocks.
HARD_BANS = ("__mypyc", "rocm_sdk", "_rocm_sdk")


def owner_package(p: Path, site: Path) -> str:
    rel = p.relative_to(site)
    return rel.parts[0].lower().replace("-", "_")


def audit(venv: Path) -> int:
    site = venv / "Lib" / "site-packages"
    if not site.is_dir():
        print(f"no site-packages under {venv}")
        return 2
    hits: dict[str, list[str]] = defaultdict(list)
    bans: list[str] = []
    for p in site.rglob("*"):
        if p.suffix.lower() not in (".pyd", ".dll", ".so"):
            continue
        low = p.name.lower()
        pkg = owner_package(p, site)
        if any(b in low or b in pkg for b in HARD_BANS):
            bans.append(str(p.relative_to(site)))
            continue
        base = pkg.split(".")[0]
        if base not in ALLOWED and base.rstrip("0123456789") not in ALLOWED:
            hits[base].append(p.name)

    print(f"audit of {site}")
    if bans:
        print(f"\nHARD-BANNED binaries ({len(bans)}) — never ship these:")
        for b in bans[:20]:
            print(f"  !! {b}")
    if hits:
        print(f"\npackages with native code OUTSIDE the allowlist ({len(hits)}):")
        for pkg, files in sorted(hits.items()):
            print(f"  ?? {pkg}  ({len(files)} binaries, e.g. {files[0]})")
    if not bans and not hits:
        print("CLEAN — every native binary comes from an allowlisted package.")
        return 0
    return 1


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".venv")
    sys.exit(audit(target.resolve()))
