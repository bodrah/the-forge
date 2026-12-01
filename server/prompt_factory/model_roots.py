"""Where model files might live on THIS machine.

The roots used to be a hard-coded list of one developer's folders —
``C:\\Users\\<name>\\ComfyUI\\models``, ``D:\\models`` and friends. That works on
exactly one computer: wrong for every other Windows user, and meaningless on
Linux, where there is no drive letter to hard-code.

Order of preference, most trustworthy first:

  1. ``paths.model_roots`` in config.yaml — an explicit list always wins
  2. ``extra_model_paths.yaml`` — ComfyUI's own answer to this question
  3. the project's own ``models/``
  4. the usual places a ComfyUI or SwarmUI install sits, relative to the
     user's home directory rather than a fixed username

Everything is de-duplicated and only existing directories are returned, so a
caller can iterate the result without checking.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]

# Folder names a ComfyUI/SwarmUI install commonly uses, checked under the
# user's home and under the drive/filesystem root.
_INSTALL_DIRS = ("ComfyUI", "comfyui", "SwarmUI", "swarmui", "StableSwarmUI")
_MODEL_SUBDIRS = (
    Path("models"),
    Path("SwarmUI") / "Models",
    Path("Models"),
    Path("dlbackend") / "ComfyUI" / "models",
)


def _candidate_bases() -> Iterable[Path]:
    """Plausible install locations, without naming a user or a drive."""
    home = Path.home()
    yield from (home / d for d in _INSTALL_DIRS)

    if sys.platform == "win32":
        # Every fixed drive on the box, rather than a guessed D:/F:/G:.
        for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
            drive = Path(f"{letter}:\\")
            try:
                if not drive.is_dir():
                    continue
            except OSError:
                continue
            yield from (drive / d for d in _INSTALL_DIRS)
            yield drive / "models"
    else:
        # Where a Linux install actually tends to be.
        for base in (Path("/opt"), Path("/srv"), Path("/usr/share"), Path("/mnt"), Path("/media")):
            yield from (base / d for d in _INSTALL_DIRS)
        yield home / ".local" / "share" / "ComfyUI"
        yield Path("/models")


def _from_extra_model_paths() -> list[Path]:
    """Read ComfyUI's own extra_model_paths.yaml when the project ships one."""
    out: list[Path] = []
    p = ROOT / "extra_model_paths.yaml"
    if not p.is_file():
        return out
    try:
        import yaml

        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except Exception:
        return out
    for section in data.values():
        if not isinstance(section, dict):
            continue
        base = str(section.get("base_path") or "").strip()
        if base:
            out.append(Path(base))
        for key, val in section.items():
            if key == "base_path" or not isinstance(val, str):
                continue
            for line in val.splitlines():
                line = line.strip()
                if not line:
                    continue
                q = Path(line)
                out.append(q if q.is_absolute() else (Path(base) / line if base else q))
    return out


def model_roots(cfg: dict[str, Any] | None = None, *, subdirs: Iterable[str] = ()) -> list[Path]:
    """Existing directories that may hold model files, best first.

    ``subdirs`` narrows the result, e.g. ``("checkpoints", "diffusion_models")``
    returns those folders inside each root when they exist.
    """
    seen: set[str] = set()
    roots: list[Path] = []

    def add(p: Path | str | None) -> None:
        if not p:
            return
        try:
            q = Path(p).expanduser()
        except (TypeError, ValueError):
            return
        key = os.path.normcase(str(q))
        if key in seen:
            return
        seen.add(key)
        try:
            if q.is_dir():
                roots.append(q)
        except OSError:
            pass

    # 1. an explicit list in config always wins
    for p in ((cfg or {}).get("paths") or {}).get("model_roots") or []:
        add(p)
    # 2. whatever ComfyUI itself was told
    for p in _from_extra_model_paths():
        add(p)
    # 3. the project's own models folder
    add(ROOT / "models")
    # 4. the usual install locations for this platform
    for base in _candidate_bases():
        for sub in _MODEL_SUBDIRS:
            add(base / sub)

    if not subdirs:
        return roots
    out: list[Path] = []
    for r in roots:
        for sub in subdirs:
            q = r / sub
            try:
                if q.is_dir():
                    out.append(q)
            except OSError:
                continue
    return out


def find_model_file(filename: str, cfg: dict[str, Any] | None = None,
                    *, min_bytes: int = 1000) -> Path | None:
    """Locate a model by basename under any known root."""
    base = Path(str(filename).replace("\\", "/")).name
    if not base:
        return None
    for root in model_roots(cfg):
        try:
            for p in root.rglob(base):
                if p.is_file() and p.stat().st_size > min_bytes:
                    return p
        except OSError:
            continue
    return None
