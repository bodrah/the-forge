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


def _base(name: str) -> str:
    return name.replace("\\", "/").rsplit("/", 1)[-1].lower()


def match_names(boxes: dict[str, list[str]], threshold: float = 0.6,
                exact_only: tuple[str, ...] | set[str] = ()) -> dict[str, Any]:
    """Pair up the same model across ANY NUMBER of boxes, best guess on the names.

    boxes: {box_id: [names the engine reports]}. The boxes join one after the
    other: the first box's names start the groups, and each next box puts its
    names into the groups that fit (same file name first, then the best guess).
    exact_only: boxes where a guess is not good enough (a wrong guess there
    costs money). Returns:
      matched — [{key, per_box, score, by}] sorted by display name, for every
                model that at least TWO boxes have. per_box names only the boxes
                that have it; key is the first box's spelling.
      only    — {box: [names no other box has]}
    """
    ids = list(boxes)
    used: dict[str, set[str]] = {b: set() for b in ids}
    groups: list[dict[str, Any]] = []

    # user-confirmed aliases outrank every guess
    for key, per_box in _load_aliases().items():
        have = {b: per_box[b] for b in ids if per_box.get(b) in (boxes.get(b) or [])}
        if len(have) >= 2 or (have and len(ids) == 1):
            groups.append({"key": key, "per_box": have, "score": 1.0, "by": "alias"})
            for b, n in have.items():
                used[b].add(n)

    for b in ids:
        # exact file name (case/slash-blind) first — free and unambiguous
        by_base: dict[str, dict[str, Any]] = {}
        for g in groups:
            if b not in g["per_box"]:
                for n in g["per_box"].values():
                    by_base.setdefault(_base(n), g)
        for n in boxes[b]:
            g = by_base.get(_base(n))
            if n not in used[b] and g is not None and b not in g["per_box"]:
                g["per_box"][b] = n
                used[b].add(n)
                if g["by"] == "":
                    g["by"] = "exact"

        # then best-guess pairs, highest score first so each name pairs once
        if b not in exact_only:
            pairs: list[tuple[float, str, str, int]] = []
            for k, g in enumerate(groups):
                if b in g["per_box"] or set(g["per_box"]) <= set(exact_only):
                    continue
                for nb in boxes[b]:
                    if nb in used[b]:
                        continue
                    best = max((fuzzy_score(na, nb), na) for bx, na in g["per_box"].items()
                               if bx not in exact_only)
                    if best[0] >= threshold:
                        pairs.append((best[0], best[1], nb, k))
            for sc, _na, nb, k in sorted(pairs, reverse=True):
                g = groups[k]
                if b in g["per_box"] or nb in used[b]:
                    continue
                g["per_box"][b] = nb
                g["score"], g["by"] = min(g["score"], sc), "fuzzy"
                used[b].add(nb)

        for n in boxes[b]:                       # what fits nowhere starts its own group
            if n not in used[b]:
                groups.append({"key": n, "per_box": {b: n}, "score": 1.0, "by": ""})
                used[b].add(n)

    need = min(2, len(ids))                      # one box alone: it has "all" of its models
    matched = [g for g in groups if len(g["per_box"]) >= need]
    for g in matched:
        g["by"] = g["by"] or "exact"
    only: dict[str, list[str]] = {b: [] for b in ids}
    for g in groups:
        if len(g["per_box"]) < need:
            for b, n in g["per_box"].items():
                only[b].append(n)
    matched.sort(key=lambda e: e["key"].lower())
    return {"matched": matched, "only": {k: sorted(v) for k, v in only.items() if v}}


def translate(name: str, box_id: str, matched: list[dict[str, Any]]) -> str:
    """The spelling THIS box uses for a matched model. Falls back unchanged."""
    want = name.replace("\\", "/")
    for entry in matched:
        spellings = {v.replace("\\", "/") for v in entry["per_box"].values()}
        if want == entry["key"].replace("\\", "/") or want in spellings:
            return entry["per_box"].get(box_id, name)
    return name
