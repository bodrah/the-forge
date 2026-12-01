"""Load / save job lists for a run."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from prompt_factory.stitch.stitcher import MutableFields


def load_jobs(path: str | Path) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(p)
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    if isinstance(data, list):
        jobs = data
    else:
        jobs = data.get("jobs") or []
    out = []
    for i, j in enumerate(jobs):
        j = dict(j)
        j.setdefault("id", f"j{i+1:02d}")
        j.setdefault("seed_base", 1000 + i * 10)
        mut = j.get("mutable") or {}
        j["mutable"] = MutableFields.from_dict(mut).as_dict()
        out.append(j)
    return out


def save_jobs(path: str | Path, jobs: list[dict[str, Any]]) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {"jobs": jobs}
    p.write_text(
        yaml.safe_dump(payload, allow_unicode=True, sort_keys=False, width=100),
        encoding="utf-8",
    )


def ensure_jobs_count(path: str | Path, n: int) -> list[dict[str, Any]]:
    """Ensure jobs.yaml has at least n jobs (pad from template).

    Does not delete extra jobs on disk (so raising the count later can restore
    previous j03+ prompts). Renormalizes ids to j01..jN for the prefix used.
    """
    n = max(1, min(int(n), 64))
    p = Path(path)
    try:
        jobs = load_jobs(p)
    except FileNotFoundError:
        jobs = []
    template = default_jobs_template()
    changed = False
    while len(jobs) < n:
        i = len(jobs)
        src = template[i % len(template)]
        jobs.append(
            {
                "id": f"j{i + 1:02d}",
                "seed_base": 1000 + i * 100,
                "mutable": dict(src.get("mutable") or {}),
                "ai_extras": [],
            }
        )
        changed = True
    # Stable j01.. ids for every slot (display + runner)
    for i, j in enumerate(jobs):
        want = f"j{i + 1:02d}"
        if j.get("id") != want:
            j["id"] = want
            changed = True
        j.setdefault("seed_base", 1000 + i * 100)
    if changed or not p.is_file():
        save_jobs(p, jobs)
    return jobs


def default_jobs_template() -> list[dict[str, Any]]:
    """Padding for new job slots: NEUTRAL, scene-free.

    The original version shipped 10 baked "office lady" scenes here, and every
    padded slot inherited one — those scenarios kept leaking into renders years
    after the rewrite (removed 2026-08-19). A new slot now starts empty: the
    character pack + master prompt drive the look, and Transmute writes the
    scene when asked.
    """
    return [
        {
            "id": "j01",
            "seed_base": 1000,
            "mutable": {
                "pose": "",
                "action": "",
                "outfit": "",
                "setting": "",
                "lighting": "",
                "camera": "",
                "nsfw_level": "sfw",
                "extra_tags": "",
            },
        }
    ]
