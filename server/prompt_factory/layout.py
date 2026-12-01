"""Where renders live on disk.

The old layout made one folder per run — hundreds of folders holding a single
image each, which is unmanageable. The layout is now day-first:

    outputs/
      2026-08-18/
        MyCharacter/
          MyCharacter_kitchen-01.webp
          MyCharacter_kitchen-02.webp
          json/
            MyCharacter_kitchen-01.json
            MyCharacter_kitchen-02.json
        some_unnamed_render.webp     <- no character: straight in the day
        json/
          some_unnamed_render.json

One folder per day; a character folder inside it only when the run HAS a
character; every sidecar tucked into that folder's single json/ folder.

Everything that reads a sidecar must go through `sidecar_for()`, because it
has to find BOTH the new location (json/ subfolder) and the old one (next to
the image) — old runs stay readable without being rewritten.
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

JSON_DIRNAME = "json"

# run_20260818_150138 / ltx_20260811_121019 / story_20260817_134353
_STAMP_RE = re.compile(r"(20\d{2})(\d{2})(\d{2})[_-]?(\d{2})?(\d{2})?(\d{2})?")
# A day folder, exactly: "2026-08-23". Not a run stamp.
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# Folders that live beside the characters but are not one. Offering these as
# name suggestions would invite renders into a working directory.
_NOT_A_CHARACTER = {
    JSON_DIRNAME, "detailed_tmp", "tmp", "temp", "upscaled",
    # Top-level working folders that sit beside the characters. Now that a
    # character IS a top-level folder, these would otherwise be offered as
    # names to file renders under.
    "upscales", "storyboard", "rem", "facefix_832", "facefix", "imports",
    "pre_face", "detailed", "ltx",
}


def date_from_name(name: str) -> str | None:
    """"run_20260818_150138" -> "2026-08-18". None when there is no stamp."""
    m = _STAMP_RE.search(str(name))
    if not m:
        return None
    y, mo, d = m.group(1), m.group(2), m.group(3)
    try:
        datetime(int(y), int(mo), int(d))
    except ValueError:
        return None
    return f"{y}-{mo}-{d}"


def date_for(path: Path, fallback_name: str = "") -> str:
    """The day a render belongs to: its name stamp first, file time second."""
    for candidate in (fallback_name or path.name, path.parent.name):
        got = date_from_name(candidate)
        if got:
            return got
    try:
        ts = path.stat().st_mtime
    except OSError:
        ts = 0
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d") if ts else "unknown-date"


def safe_name(name: str | None) -> str:
    """A character name that is safe as a folder name. "" when there is none."""
    n = re.sub(r'[<>:"/\\|?*]+', "_", str(name or "").strip())
    n = re.sub(r"\s+", " ", n).strip(" .")
    return n


def day_dir(outputs_root: Path, day: str) -> Path:
    return Path(outputs_root) / day


def character_dir(outputs_root: Path, day: str, character: str | None) -> Path:
    """Character first, then the day: outputs/<Character>/<YYYY-MM-DD>/.

    One folder per character holds that character's whole history, which is
    how people actually look for their work — you want everything of Michelle
    together, not one Michelle folder per day scattered down the tree.

    No name -> straight into outputs/<YYYY-MM-DD>/, same as before. So the top
    level holds character folders AND date folders, and the two are told apart
    by whether the name parses as a date.
    """
    who = safe_name(character)
    if not who:
        return day_dir(outputs_root, day)
    return Path(outputs_root) / who / day


# Is this filesystem case-insensitive? Windows and macOS usually are; Linux
# usually is not — but it is a property of the FILESYSTEM, not the OS, so it
# is measured rather than guessed. A network share mounted on Linux can be
# case-insensitive, and a case-sensitive volume on Windows exists too.
#
# It matters because on a case-sensitive box "Tom" and "toM" are two real,
# separate folders that must both be listed, while on Windows they are one
# folder with one spelling.
_CASE_CACHE: dict[str, bool] = {}


def fs_case_insensitive(path: Path) -> bool:
    key = str(path)
    hit = _CASE_CACHE.get(key)
    if hit is not None:
        return hit
    result = False
    try:
        probe = Path(path)
        if probe.is_dir():
            # Ask the filesystem directly: does the same directory answer to a
            # differently-cased name?
            swapped = probe.parent / probe.name.swapcase()
            if probe.name != probe.name.swapcase():
                result = swapped.is_dir() and swapped.resolve() == probe.resolve()
    except OSError:
        result = False
    _CASE_CACHE[key] = result
    return result


def existing_character_names(outputs_root: Path) -> list[str]:
    """Every character folder that already exists, across every day.

    Used for the name suggestions on Quick Conjure. Sorted, de-duplicated
    case-insensitively — the first spelling seen wins, because that is the
    folder new files would actually join.
    """
    seen: dict[str, str] = {}
    root = Path(outputs_root)
    fold = fs_case_insensitive(root)

    def _key(name: str) -> str:
        # On a case-sensitive filesystem "Tom" and "toM" are different
        # folders and both must be offered; folding them would hide one.
        return name.casefold() if fold else name

    def _consider(name: str) -> None:
        if name.casefold() in _NOT_A_CHARACTER:
            return
        if name.startswith((".", "_")):          # working folders
            return
        if _DAY_RE.match(name):                  # a date, i.e. unnamed work
            return
        if date_from_name(name):                 # legacy run_/ltx_ folders
            return
        seen.setdefault(_key(name), name)

    try:
        entries = [d for d in root.iterdir() if d.is_dir()]
    except OSError:
        return []

    # Current layout: a character is a top-level folder that is not a date.
    for d in entries:
        _consider(d.name)

    # Older layout, outputs/<date>/<Character>/, so names still resolve while
    # a library is part-migrated or never migrated at all.
    for d in entries:
        if not _DAY_RE.match(d.name):
            continue
        try:
            for sub in d.iterdir():
                if sub.is_dir():
                    _consider(sub.name)
        except OSError:
            continue

    return sorted(seen.values(), key=lambda s: s.casefold())


def resolve_character_name(outputs_root: Path, character: str | None) -> str:
    """Snap a typed name onto the folder that already exists, whatever its case.

    Type "Tom" when "toM" is on disk and you get "toM" back, so the pictures
    join the existing folder instead of starting a near-identical twin beside
    it. Windows would merge those two anyway; every other box would not, and
    a half-split character is a mess to undo.

    Returns "" for a blank name — that means the day folder itself.
    """
    who = safe_name(character)
    if not who:
        return ""
    names = existing_character_names(outputs_root)
    # An exact folder always wins. On a case-sensitive filesystem "Tom" must
    # go to "Tom" even when "toM" also exists — only fall back to a
    # case-insensitive match when nothing matches exactly.
    if who in names:
        return who
    want = who.casefold()
    for name in names:
        if name.casefold() == want:
            return name
    return who


def json_dir(outputs_root: Path, day: str, character: str | None) -> Path:
    return character_dir(outputs_root, day, character) / JSON_DIRNAME


def sidecar_for(media: Path) -> Path | None:
    """The .json describing one image/video, wherever it lives.

    Order matters: the new json/ folder is checked first so a migrated file
    resolves immediately, then the legacy beside-the-image spot so nothing
    from before the move goes blind.
    """
    media = Path(media)
    stem = media.stem
    candidates = (
        media.parent / JSON_DIRNAME / f"{stem}.json",   # new layout
        media.with_suffix(".json"),                     # legacy, same folder
        media.parent.parent / JSON_DIRNAME / f"{stem}.json",
    )
    for c in candidates:
        try:
            if c.is_file():
                return c
        except OSError:
            continue
    return None


def sidecar_target(media: Path) -> Path:
    """Where a NEW sidecar for this file should be written (json/ folder)."""
    media = Path(media)
    return media.parent / JSON_DIRNAME / f"{media.stem}.json"


def ensure_dirs(outputs_root: Path, day: str, character: str | None) -> tuple[Path, Path]:
    """(character folder, its json folder) — both created."""
    cdir = character_dir(outputs_root, day, character)
    jdir = cdir / JSON_DIRNAME
    jdir.mkdir(parents=True, exist_ok=True)
    return cdir, jdir


def unique_path(target: Path) -> Path:
    """A free filename at `target`, adding -2, -3 … only if needed.

    Day folders merge many runs together, so two files CAN arrive with the
    same name. Silently overwriting one would destroy a render.
    """
    target = Path(target)
    if not target.exists():
        return target
    stem, suf, parent = target.stem, target.suffix, target.parent
    n = 2
    while True:
        cand = parent / f"{stem}-{n}{suf}"
        if not cand.exists():
            return cand
        n += 1
