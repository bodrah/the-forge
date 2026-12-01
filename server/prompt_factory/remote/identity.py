"""Which models on different boxes are the SAME MODEL — by name, best guess.

Folders and spelling never have to agree: anima/pearlySapphireThe_v10 on one
box IS Pearly_Sapphire_-the_flexible_one-_-_v1-0 on the other. Matching is
fuzzy, on the names each box's ENGINE reports (its object_info is the truth
of what it can load — no filesystem walking, no symlink surprises).

Every box keeps its own spelling; the dispatcher translates at render time
via the per_box map each match carries.
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

_ALIAS_PATH = Path(__file__).resolve().parents[2] / "data" / "model_aliases.json"
_LOCK = threading.Lock()

_STOP = {"the", "a", "of", "by", "for", "and", "no", "vae"}


def _tokens(name: str) -> tuple[set[str], set[str]]:
    """(word tokens, version tokens) for one model name.

    Handles what actually varies between boxes: folders, camelCase vs
    underscores, v10 vs v1-0 vs V1.0, decorative punctuation.
    """
    stem = name.replace("\\", "/").rsplit("/", 1)[-1]
    stem = re.sub(r"\.(safetensors|ckpt|pt|pth|gguf|bin|sft)$", "", stem, flags=re.I)
    stem = re.sub(r"([a-z])([A-Z])", r"\1 \2", stem)           # camelCase -> words
    stem = re.sub(r"[-_.+()\[\]{}&,!¬~']", " ", stem.lower())
    words: set[str] = set()
    versions: set[str] = set()
    for tok in stem.split():
        m = re.fullmatch(r"v?(\d+)[.\- ]?(\d*)", tok)
        if m:
            major = m.group(1).lstrip("0") or "0"
            minor = (m.group(2) or "0").rstrip("0") or "0"
            # v10 is far more often "version 1.0" than "version ten"
            if not m.group(2) and len(m.group(1)) == 2 and m.group(1)[1] == "0":
                major, minor = m.group(1)[0], "0"
            versions.add(f"{major}.{minor}")
        elif tok not in _STOP and not tok.isdigit():
            words.add(tok)
    return words, versions


def fuzzy_score(a: str, b: str) -> float:
    """0..1 — how likely two names are the same model."""
    wa, va = _tokens(a)
    wb, vb = _tokens(b)
    if not wa or not wb:
        return 0.0
    overlap = len(wa & wb) / min(len(wa), len(wb))     # containment, not jaccard:
    # "pearly sapphire v1.0" should match "pearly sapphire the flexible one v1.0"
    if va and vb and not (va & vb):
        overlap *= 0.4                                  # same words, DIFFERENT version
    return round(overlap, 3)


def _load_aliases() -> dict[str, dict[str, str]]:
    try:
        return json.loads(_ALIAS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_alias(key: str, per_box: dict[str, str]) -> None:
    """A manual pairing (or unpairing with an empty map) — trusted forever."""
    with _LOCK:
        data = _load_aliases()
        if per_box:
            data[key] = per_box
        else:
            data.pop(key, None)
        _ALIAS_PATH.parent.mkdir(parents=True, exist_ok=True)
        _ALIAS_PATH.write_text(json.dumps(data, indent=1, ensure_ascii=False),
                               encoding="utf-8")


def match_names(boxes: dict[str, list[str]], threshold: float = 0.6) -> dict[str, Any]:
    """Pair up the same model across boxes by best-guess name matching.

    boxes: {box_id: [names the engine reports]}. Two boxes supported (that is
    the fleet). Returns:
      matched — [{key, per_box, score, by}] sorted by display name;
                key is the LOCAL spelling when local participates
      only    — {box: [unmatched names]}
    """
    ids = list(boxes)
    aliases = _load_aliases()
    used: dict[str, set[str]] = {b: set() for b in ids}
    matched: list[dict[str, Any]] = []

    # user-confirmed aliases outrank every guess
    for key, per_box in aliases.items():
        if all(per_box.get(b) in (boxes.get(b) or []) for b in ids):
            matched.append({"key": key, "per_box": dict(per_box), "score": 1.0,
                            "by": "alias"})
            for b in ids:
                used[b].add(per_box[b])

    if len(ids) == 2:
        a, b = ids
        # exact basename (case/slash-blind) first — free and unambiguous
        base_b: dict[str, str] = {}
        for nb in boxes[b]:
            if nb not in used[b]:
                base_b.setdefault(nb.replace("\\", "/").rsplit("/", 1)[-1].lower(), nb)
        for na in boxes[a]:
            if na in used[a]:
                continue
            hit = base_b.get(na.replace("\\", "/").rsplit("/", 1)[-1].lower())
            if hit and hit not in used[b]:
                matched.append({"key": na, "per_box": {a: na, b: hit},
                                "score": 1.0, "by": "exact"})
                used[a].add(na)
                used[b].add(hit)

        # then best-guess pairs, highest score first so each name pairs once
        pairs: list[tuple[float, str, str]] = []
        for na in boxes[a]:
            if na in used[a]:
                continue
            for nb in boxes[b]:
                if nb in used[b]:
                    continue
                sc = fuzzy_score(na, nb)
                if sc >= threshold:
                    pairs.append((sc, na, nb))
        for sc, na, nb in sorted(pairs, reverse=True):
            if na in used[a] or nb in used[b]:
                continue
            matched.append({"key": na, "per_box": {a: na, b: nb},
                            "score": sc, "by": "fuzzy"})
            used[a].add(na)
            used[b].add(nb)

    only = {bx: sorted(n for n in boxes[bx] if n not in used[bx]) for bx in ids}
    matched.sort(key=lambda e: e["key"].lower())
    return {"matched": matched, "only": {k: v for k, v in only.items() if v}}


def translate(name: str, box_id: str, matched: list[dict[str, Any]]) -> str:
    """The spelling THIS box uses for a matched model. Falls back unchanged."""
    want = name.replace("\\", "/")
    for entry in matched:
        spellings = {v.replace("\\", "/") for v in entry["per_box"].values()}
        if want == entry["key"].replace("\\", "/") or want in spellings:
            return entry["per_box"].get(box_id, name)
    return name
