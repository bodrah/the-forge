# -*- coding: utf-8 -*-
"""Move outputs/<date>/<Character>/ to outputs/<Character>/<date>/.

    python tools\\migrate_char_first.py            # dry run, changes nothing
    python tools\\migrate_char_first.py --apply    # do it

Character names are matched case-insensitively, so "toM" and "TOM" collapse
into the one folder that already exists rather than becoming two.

Every move is written to a reorg_manifest_*.json beside the project — the same
file the gallery already reads to resolve a path that has since moved, so links
made before the migration keep working. That manifest is also the undo.

Safe to run twice: anything already in the new shape is skipped, so it can be
re-run after a batch of renders finishes in the old layout.
"""
from __future__ import annotations

import json
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUTS = ROOT / "outputs"
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# Working folders that sit beside characters but are not one.
NOT_A_CHARACTER = {
    "json", "detailed_tmp", "tmp", "temp", "upscaled",
    "upscales", "storyboard", "rem", "facefix_832", "facefix", "imports",
    "pre_face", "detailed", "ltx",
}


def is_character(name: str) -> bool:
    if name.casefold() in NOT_A_CHARACTER:
        return False
    if name.startswith((".", "_")):
        return False
    return not DAY_RE.match(name)


def existing_names() -> dict[str, str]:
    """casefolded name -> the spelling already on disk at the top level."""
    out: dict[str, str] = {}
    for d in OUTPUTS.iterdir():
        if d.is_dir() and is_character(d.name):
            out.setdefault(d.name.casefold(), d.name)
    return out


def plan() -> list[dict]:
    moves: list[dict] = []
    known = existing_names()
    for day in sorted(OUTPUTS.iterdir()):
        if not day.is_dir() or not DAY_RE.match(day.name):
            continue
        for char in sorted(day.iterdir()):
            if not char.is_dir() or not is_character(char.name):
                continue
            # Reuse the spelling already on disk; otherwise claim this one.
            who = known.setdefault(char.name.casefold(), char.name)
            dest = OUTPUTS / who / day.name
            for src in char.rglob("*"):
                if src.is_file():
                    moves.append({
                        "src": str(src),
                        "dst": str(dest / src.relative_to(char)),
                    })
    return moves


def unique(target: Path) -> Path:
    if not target.exists():
        return target
    n = 2
    while (target.parent / f"{target.stem}-{n}{target.suffix}").exists():
        n += 1
    return target.parent / f"{target.stem}-{n}{target.suffix}"


def main() -> int:
    if not OUTPUTS.is_dir():
        print("no outputs folder")
        return 1
    moves = plan()
    if not moves:
        print("nothing to migrate — already character-first")
        return 0

    chars = sorted({Path(m["dst"]).relative_to(OUTPUTS).parts[0] for m in moves})
    print(f"{len(moves)} file(s) across {len(chars)} character folder(s)")
    for c in chars:
        n = sum(1 for m in moves if Path(m["dst"]).relative_to(OUTPUTS).parts[0] == c)
        print(f"   {c:<24} {n:>6} files")
    print("\nexample:")
    for m in moves[:3]:
        print("   ", Path(m["src"]).relative_to(OUTPUTS).as_posix())
        print("    ->", Path(m["dst"]).relative_to(OUTPUTS).as_posix())

    if "--apply" not in sys.argv:
        print("\nDRY RUN — nothing moved. Add --apply to do it.")
        return 0

    done = []
    for m in moves:
        src, dst = Path(m["src"]), Path(m["dst"])
        if not src.is_file():
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        real = unique(dst)
        shutil.move(str(src), str(real))
        done.append({"src": m["src"], "dst": str(real)})
        if len(done) % 250 == 0:
            print(f"  moved {len(done)}…", flush=True)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    manifest = ROOT / f"reorg_manifest_{stamp}.json"
    manifest.write_text(json.dumps(done, indent=1), encoding="utf-8")
    print(f"moved {len(done)} file(s)")
    print(f"manifest (also the undo): {manifest}")

    # Tidy the day/character shells left behind, deepest first. Only empty
    # ones — a directory that still holds anything is left exactly as it is.
    removed = 0
    for d in sorted(OUTPUTS.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if d.is_dir():
            try:
                d.rmdir()
                removed += 1
            except OSError:
                pass
    print(f"removed {removed} empty folder(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
