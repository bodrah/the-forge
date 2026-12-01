"""Move outputs/ from one-folder-per-run to day/character/json.

    outputs/run_20260818_150138/r00/j01/Foo_1_1_1.webp
    outputs/run_20260818_150138/r00/j01/Foo_1_1_1.json
        ->
    outputs/2026-08-18/MyCharacter/Foo_1_1_1.webp
    outputs/2026-08-18/MyCharacter/json/Foo_1_1_1.json

Dry run by default — prints what it WOULD do and changes nothing.
`--go` performs the move and writes a manifest so every step can be undone
with `--undo <manifest>`.

Working folders the app itself owns (_imports, upscales, storyboard …) are
left exactly where they are; moving those breaks running code.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from prompt_factory import layout  # noqa: E402

ROOT = Path(__file__).resolve().parents[1] / "outputs"

# Folders the application reads/writes by name. Never relocate these.
KEEP = {
    "_imports", "_facefix", "upscales", "storyboard", "ltxup",
    "ltx_smoketest", "rem", "facefix_832",
}

MEDIA_EXTS = {".webp", ".png", ".jpg", ".jpeg", ".mp4", ".webm", ".gif", ".txt"}


def known_characters() -> list[str]:
    """Every character name that appears in any sidecar, longest first.

    Used to rescue files whose own sidecar lost the field: the pretty
    filename starts with the character name, so a name we have actually seen
    elsewhere is evidence, not a guess.
    """
    names: set[str] = set()
    for j in ROOT.rglob("*.json"):
        try:
            d = json.loads(j.read_text(encoding="utf-8"))
        except Exception:
            continue
        for n in (d.get("character_name"),
                  (d.get("source_meta") or {}).get("character_name")):
            if n and str(n).strip():
                names.add(layout.safe_name(n))
    return sorted(names, key=len, reverse=True)


def character_of(media: Path, cache: dict) -> str:
    """Character name for a file, from its own sidecar or its run's sidecars."""
    side = layout.sidecar_for(media)
    if side:
        try:
            d = json.loads(side.read_text(encoding="utf-8"))
            n = (d.get("character_name")
                 or (d.get("source_meta") or {}).get("character_name"))
            if n:
                return layout.safe_name(n)
        except Exception:
            pass
    # fall back to whatever this run folder says elsewhere
    run = media
    while run.parent != ROOT and run.parent != run:
        run = run.parent
    key = str(run)
    if key not in cache:
        found = None
        for j in list(run.rglob("*.json"))[:25]:
            try:
                d = json.loads(j.read_text(encoding="utf-8"))
            except Exception:
                continue
            n = (d.get("character_name")
                 or (d.get("source_meta") or {}).get("character_name"))
            if n:
                found = layout.safe_name(n)
                break
        cache[key] = found or ""
    if cache[key]:
        return cache[key]
    # last resort: the pretty filename begins with the character name
    for n in cache.get("__known__", []):
        if media.name.lower().startswith(n.lower()):
            return n
    return ""          # unnamed: lives directly in the day folder


def plan() -> list[dict]:
    moves: list[dict] = []
    cache: dict = {"__known__": known_characters()}
    claimed: set = set()

    tops = [p for p in ROOT.iterdir() if p.is_dir() and p.name not in KEEP]
    # already-migrated day folders look like 2026-08-18 — leave them be
    tops = [p for p in tops if not layout.date_from_name(p.name) == p.name]

    for top in sorted(tops):
        if len(top.name) == 10 and top.name.count("-") == 2:
            continue                                  # already a day folder
        day = layout.date_from_name(top.name) or layout.date_for(top)
        for f in sorted(top.rglob("*")):
            if not f.is_file():
                continue
            if f.suffix.lower() == ".json":
                continue                              # follows its media file
            if f.suffix.lower() not in MEDIA_EXTS:
                continue
            who = character_of(f, cache)
            cdir = layout.character_dir(ROOT, day, who)
            dest = cdir / f.name
            # collisions resolved against BOTH disk and this plan
            n = 2
            while str(dest).lower() in claimed or dest.exists():
                dest = cdir / f"{f.stem}-{n}{f.suffix}"
                n += 1
            claimed.add(str(dest).lower())

            row = {"src": str(f), "dst": str(dest), "day": day, "who": who}
            side = layout.sidecar_for(f)
            if side:
                jdest = cdir / layout.JSON_DIRNAME / f"{dest.stem}.json"
                row["src_json"] = str(side)
                row["dst_json"] = str(jdest)
                claimed.add(str(side).lower())
            moves.append(row)

        # Whatever .json is left in this run folder is bookkeeping
        # (run_state.json and friends). Without collecting it, ~460 folders
        # survive holding one stray file each — exactly the clutter this
        # reorg exists to remove.
        for j in sorted(top.rglob("*.json")):
            if str(j).lower() in claimed or not j.is_file():
                continue
            who = cache.get(str(top)) or ""
            for n in cache.get("__known__", []):
                if j.name.lower().startswith(n.lower()):
                    who = n
                    break
            jdir = layout.json_dir(ROOT, day, who)
            dest = jdir / f"{top.name}__{j.name}"
            n2 = 2
            while str(dest).lower() in claimed or dest.exists():
                dest = jdir / f"{top.name}__{j.stem}-{n2}.json"
                n2 += 1
            claimed.add(str(dest).lower())
            moves.append({"src": str(j), "dst": str(dest),
                          "day": day, "who": who, "meta_only": True})
    return moves


def do_moves(moves: list[dict]) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    manifest = ROOT.parent / f"reorg_manifest_{stamp}.json"
    done: list[dict] = []
    for m in moves:
        src, dst = Path(m["src"]), Path(m["dst"])
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        rec = {"src": m["src"], "dst": m["dst"]}
        if m.get("src_json"):
            sj, dj = Path(m["src_json"]), Path(m["dst_json"])
            dj.parent.mkdir(parents=True, exist_ok=True)
            if sj.is_file():
                shutil.move(str(sj), str(dj))
                rec["src_json"] = m["src_json"]
                rec["dst_json"] = m["dst_json"]
        done.append(rec)
        if len(done) % 250 == 0:
            print(f"  moved {len(done)}…", flush=True)
    manifest.write_text(json.dumps(done, indent=1), encoding="utf-8")
    return manifest


def prune_empty() -> int:
    removed = 0
    for p in sorted(ROOT.rglob("*"), key=lambda x: len(str(x)), reverse=True):
        if p.is_dir() and p.name not in KEEP:
            try:
                next(p.iterdir())
            except StopIteration:
                try:
                    p.rmdir()
                    removed += 1
                except OSError:
                    pass
            except OSError:
                pass
    return removed


def undo(manifest: Path) -> None:
    rows = json.loads(Path(manifest).read_text(encoding="utf-8"))
    back = 0
    for r in reversed(rows):
        for a, b in (("dst", "src"), ("dst_json", "src_json")):
            if r.get(a) and r.get(b):
                s, d = Path(r[a]), Path(r[b])
                if s.is_file():
                    d.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(s), str(d))
                    back += 1
    print(f"restored {back} file(s)")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--go", action="store_true", help="actually move files")
    ap.add_argument("--undo", metavar="MANIFEST", help="put everything back")
    args = ap.parse_args()

    if args.undo:
        undo(Path(args.undo))
        return

    moves = plan()
    days = sorted({m["day"] for m in moves})
    chars = sorted({m["who"] for m in moves})
    withjson = sum(1 for m in moves if m.get("src_json"))
    print(f"files to move : {len(moves)}")
    print(f"with sidecar  : {withjson}")
    print(f"days          : {len(days)}  ({days[0]} … {days[-1]})" if days else "days: 0")
    print(f"characters    : {', '.join(chars)}")
    print("\nsample:")
    for m in moves[:5]:
        print(f"  {Path(m['src']).name}\n      -> {m['dst']}")
    if not args.go:
        print("\nDRY RUN — nothing changed. Re-run with --go to perform it.")
        return

    print("\nmoving…")
    manifest = do_moves(moves)
    gone = prune_empty()
    print(f"done. empty folders removed: {gone}")
    print(f"manifest: {manifest}")
    print(f"undo with:  python {Path(__file__).name} --undo \"{manifest}\"")


if __name__ == "__main__":
    main()
