"""Incremental scan of Comfy models across multiple roots (F:/ D:/ G:/)."""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Sequence

from prompt_factory.db.assets import upsert_scanned_asset

LORA_EXTS = {".safetensors", ".pt"}
EMB_EXTS = {".safetensors", ".pt", ".bin"}

CATEGORY_HINTS: list[tuple[re.Pattern[str], list[str]]] = [
    (re.compile(r"detailer|eye_?focus|eyes?", re.I), ["detailer", "eyes"]),
    (re.compile(r"hyperreal|realistic|style", re.I), ["style", "quality"]),
    (re.compile(r"cloth|outfit|dress|uniform|armor|lingerie", re.I), ["clothing", "outfit"]),
    (re.compile(r"pose|standing|sitting|lying", re.I), ["pose"]),
    (re.compile(r"nsfw|explicit|nude|sex", re.I), ["nsfw"]),
    (re.compile(r"lighting|light|shadow", re.I), ["lighting"]),
    (re.compile(r"character|person|girl|boy", re.I), ["character"]),
    (re.compile(r"concept|effect", re.I), ["concept"]),
    (re.compile(r"hair", re.I), ["hair"]),
    (re.compile(r"body|breast|hip|waist", re.I), ["body"]),
]


@dataclass
class ScanReport:
    scanned: int = 0
    new: int = 0
    updated: int = 0
    skipped: int = 0
    deactivated: int = 0
    roots: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def summary(self) -> str:
        roots = ", ".join(self.roots) if self.roots else "(none)"
        return (
            f"Roots: {roots}\n"
            f"Scanned {self.scanned} files · {self.new} new · "
            f"{self.updated} updated · {self.skipped} unchanged · "
            f"{self.deactivated} deactivated"
        )


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def infer_base_model(rel_path: str, hints: dict[str, str] | None) -> str:
    low = rel_path.lower().replace("/", "\\")
    if "ltx-2.3" in low or "ltx2.3" in low or "\\ltx\\" in low or low.startswith("ltx"):
        if "ltxv" in low and "ltx-2.3" not in low:
            return "ltxv"
        return "ltx"
    if hints:
        for seg, label in hints.items():
            if seg.lower() in low:
                return label
    for key in ("illustrious", "anima", "sdxl", "pony", "flux", "qwen"):
        if key in low:
            return key
    return "unknown"


def infer_categories(rel_path: str, name: str) -> list[str]:
    blob = f"{rel_path} {name}"
    found: list[str] = []
    for pat, cats in CATEGORY_HINTS:
        if pat.search(blob):
            found.extend(cats)
    if not found:
        found.append("other")
    out: list[str] = []
    for c in found:
        if c not in out:
            out.append(c)
    return out


def _read_sidecar(path: Path) -> tuple[str, str, list[str]]:
    triggers, example, cats = "", "", []
    for side in (path.with_suffix(".json"), path.with_name(path.stem + ".json")):
        if side.is_file():
            try:
                data = json.loads(side.read_text(encoding="utf-8"))
            except Exception:
                break
            if isinstance(data, dict):
                triggers = str(
                    data.get("triggers")
                    or data.get("activation text")
                    or data.get("trigger")
                    or ""
                )
                example = str(
                    data.get("example_prompt")
                    or data.get("example")
                    or data.get("prompt")
                    or ""
                )
                # also pull from civitai-style metadata
                if not triggers and "ss_tag_frequency" in data:
                    pass
                raw_cats = data.get("categories") or data.get("tags") or []
                if isinstance(raw_cats, str):
                    cats = [c.strip() for c in raw_cats.split(",") if c.strip()]
                elif isinstance(raw_cats, list):
                    cats = [str(c).strip() for c in raw_cats if str(c).strip()]
            break
    # civitai.info / metadata.json often next to file
    for side_name in (path.stem + ".metadata.json", path.stem + ".civitai.info"):
        side = path.with_name(side_name)
        if not side.is_file():
            continue
        try:
            data = json.loads(side.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        if not example:
            example = str(
                data.get("example_prompt")
                or data.get("prompt")
                or (data.get("trainedWords") and ", ".join(data.get("trainedWords") or []))
                or ""
            )
        if not triggers:
            tw = data.get("trainedWords") or data.get("trigger") or []
            if isinstance(tw, list):
                triggers = ", ".join(str(x) for x in tw)
            elif tw:
                triggers = str(tw)
        break
    txt = path.with_suffix(".txt")
    if txt.is_file() and not triggers:
        try:
            line = txt.read_text(encoding="utf-8", errors="replace").strip().splitlines()
            triggers = line[0] if line else ""
        except Exception:
            pass
    return triggers, example, cats


def _iter_files(root: Path, exts: set[str]) -> Iterable[Path]:
    if not root.is_dir():
        return []
    out = []
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        if p.suffix.lower() not in exts:
            continue
        name = p.name.lower()
        if name.startswith("put_"):
            continue
        # skip non-weight junk
        if name.endswith((".jpeg", ".jpg", ".png", ".webp", ".mp4", ".hash", ".sha256")):
            continue
        out.append(p)
    return out


def resolve_model_roots(cfg: dict) -> list[Path]:
    """Collect F:/ D:/ G:/ model roots from config."""
    paths = cfg.get("paths") or {}
    roots: list[Path] = []
    multi = paths.get("model_roots") or []
    for r in multi:
        p = Path(r)
        if p.is_dir():
            roots.append(p.resolve())
    # legacy single key
    single = paths.get("comfy_models")
    if single:
        p = Path(single)
        if p.is_dir() and p.resolve() not in roots:
            roots.append(p.resolve())
    return roots


def scan_models(
    conn: sqlite3.Connection,
    models_root: str | Path | Sequence[str | Path] | None = None,
    *,
    watch_dirs: Sequence[str] | None = None,
    base_model_hints: dict[str, str] | None = None,
    mark_missing: bool = True,
    cfg: dict | None = None,
) -> ScanReport:
    report = ScanReport()
    now = _now()
    watch = list(watch_dirs) if watch_dirs else ["loras", "embeddings"]

    if models_root is None and cfg is not None:
        roots = resolve_model_roots(cfg)
    elif models_root is None:
        roots = []
    elif isinstance(models_root, (str, Path)):
        roots = [Path(models_root)]
    else:
        roots = [Path(r) for r in models_root]

    roots = [r.resolve() for r in roots if Path(r).is_dir()]
    report.roots = [str(r) for r in roots]
    seen: dict[str, set[str]] = {"lora": set(), "embedding": set()}

    kind_map = {
        "loras": ("lora", LORA_EXTS),
        "embeddings": ("embedding", EMB_EXTS),
    }

    for models_root in roots:
        for watch_name in watch:
            key = watch_name.lower().rstrip("/\\")
            if key in kind_map:
                folder = models_root / watch_name
                kind, exts = kind_map[key]
            else:
                folder = models_root / watch_name
                kind, exts = "lora", LORA_EXTS
                if "embed" in key:
                    kind, exts = "embedding", EMB_EXTS

            if not folder.is_dir():
                continue

            for path in _iter_files(folder, exts):
                report.scanned += 1
                try:
                    rel = str(path.relative_to(models_root)).replace("/", "\\")
                    st = path.stat()
                    mtime_ns = getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9))
                    size = int(st.st_size)
                    name = path.stem
                    base = infer_base_model(rel, base_model_hints)
                    side_tr, side_ex, side_cats = _read_sidecar(path)
                    cats = side_cats or infer_categories(rel, name)
                    action, _aid = upsert_scanned_asset(
                        conn,
                        kind=kind,
                        name=name,
                        root_path=str(models_root),
                        rel_path=rel,
                        abs_path=str(path.resolve()),
                        base_model=base,
                        file_size=size,
                        mtime_ns=int(mtime_ns),
                        sha256=None,
                        now=now,
                        inferred_categories=cats,
                        triggers=side_tr or None,
                        example_prompt=side_ex or None,
                    )
                    seen[kind].add(str(path.resolve()))
                    if action == "new":
                        report.new += 1
                    elif action == "updated":
                        report.updated += 1
                    else:
                        report.skipped += 1
                except Exception as exc:  # noqa: BLE001
                    report.errors.append(f"{path}: {exc}")

    if mark_missing:
        # deactivate assets whose abs_path no longer seen this scan (for scanned kinds)
        for kind, paths in seen.items():
            rows = conn.execute(
                "SELECT id, abs_path FROM assets WHERE kind = ? AND active = 1",
                (kind,),
            ).fetchall()
            for r in rows:
                if r["abs_path"] not in paths:
                    # only deactivate if under one of our roots
                    ap = r["abs_path"] or ""
                    if any(ap.startswith(str(root)) for root in roots):
                        conn.execute("UPDATE assets SET active = 0 WHERE id = ?", (r["id"],))
                        report.deactivated += 1

    conn.commit()
    return report
