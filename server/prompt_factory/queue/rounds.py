"""Per-round job sets ("round tabs").

Round 0 lives in the classic data/jobs.yaml. Rounds 1..N-1 live in
data/rounds/round_XX.yaml. "Evolve all rounds" chains Qwen sequentially:
round 1 evolves from round 0's cards, round 2 from round 1's, … so every
round of a multi-round run has its own pre-written, user-editable prompts
and the run itself renders them frozen — no surprise live evolution.
"""
from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable

_LOCK = threading.Lock()
_state: dict[str, Any] = {
    "running": False,
    "current": 0,      # round currently being evolved
    "total": 0,
    "done": [],        # round indices finished this pass
    "error": None,
    "started": 0.0,
}


def rounds_dir(root: str | Path) -> Path:
    return Path(root) / "data" / "rounds"


def round_jobs_path(root: str | Path, round_index: int) -> Path:
    """Round 0 = the classic jobs.yaml; later rounds get their own file."""
    if round_index <= 0:
        return Path(root) / "data" / "jobs.yaml"
    return rounds_dir(root) / f"round_{round_index:02d}.yaml"


def existing_round_indices(root: str | Path, max_rounds: int = 64) -> list[int]:
    out = [0] if (Path(root) / "data" / "jobs.yaml").is_file() else []
    d = rounds_dir(root)
    if d.is_dir():
        for i in range(1, max_rounds):
            if (d / f"round_{i:02d}.yaml").is_file():
                out.append(i)
    return out


def status() -> dict[str, Any]:
    with _LOCK:
        s = dict(_state)
    s["done"] = list(s["done"])
    if s["running"] and s["started"]:
        s["elapsed"] = int(time.time() - s["started"])
    return s


def start_evolve_all(
    cfg: dict[str, Any],
    *,
    rounds: int,
    jobs_count: int,
    master_prompt: str | None,
    master_negative: str | None,
    extra: str | None,
    progress: Callable[[str], None] | None = None,
) -> bool:
    """Background chain: copy round i-1 → i, evolve i. Qwen loads once for
    the whole pass. Returns False if a pass is already running."""
    with _LOCK:
        if _state["running"]:
            return False
        _state.update(
            running=True, current=0, total=max(1, rounds),
            done=[], error=None, started=time.time(),
        )
    t = threading.Thread(
        target=_worker,
        args=(cfg, rounds, jobs_count, master_prompt, master_negative, extra, progress),
        daemon=True,
        name="pf-evolve-all",
    )
    t.start()
    return True


def _worker(
    cfg: dict[str, Any],
    rounds: int,
    jobs_count: int,
    master_prompt: str | None,
    master_negative: str | None,
    extra: str | None,
    progress: Callable[[str], None] | None,
) -> None:
    import yaml as _yaml

    from prompt_factory.queue.jobs import ensure_jobs_count
    from prompt_factory.queue.runner import evolve_jobs_with_llm

    log = progress or (lambda m: None)
    root = Path(cfg.get("_root") or ".")

    def _scenes_of(path: Path) -> list[str]:
        try:
            d = _yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            return [str(j.get("scene") or "").strip() for j in (d.get("jobs") or []) if j.get("scene")]
        except Exception:
            return []

    try:
        base = round_jobs_path(root, 0)
        ensure_jobs_count(base, jobs_count)
        rounds_dir(root).mkdir(parents=True, exist_ok=True)

        # Tab 1 gets transmuted too.
        #
        # It used to be left alone as the "source" the later tabs chained from.
        # That is not what the button says: you press Transmute with 20 cards
        # showing and 10 of them come back unchanged. It was also inconsistent
        # — a ONE round press evolves the visible tab in place, so the same
        # button did opposite things depending on the round count.
        #
        # The old cards are copied aside first, because this overwrites the
        # prompts on screen and there is no undo.
        backup = base.with_name(base.name + ".bak-transmute")
        try:
            shutil.copy2(base, backup)
            log(f"transmute-all: previous cards saved to {backup.name}")
        except Exception as e:      # noqa: BLE001
            log(f"transmute-all: could not back up the old cards ({e})")

        log(f"transmute-all: round 1/{rounds} (the cards on tab 1)…")
        evolve_jobs_with_llm(
            cfg,
            base,
            ensure_server=True,
            progress=progress,
            master_prompt=master_prompt,
            master_negative=master_negative,
            jobs_count=jobs_count,
            extra_instruction=extra,
            variety_salt=0,
        )
        with _LOCK:
            _state["done"].append(0)

        # every scene written so far (round 0 onward) — later rounds avoid them all
        seen_scenes: list[str] = _scenes_of(base)
        for i in range(1, max(1, rounds)):
            with _LOCK:
                _state["current"] = i
            src = round_jobs_path(root, i - 1)
            dst = round_jobs_path(root, i)
            shutil.copy2(src, dst)
            log(f"transmute-all: round {i + 1}/{rounds} (chained from round {i}, distinct)…")
            evolve_jobs_with_llm(
                cfg,
                dst,
                ensure_server=True,
                progress=progress,
                master_prompt=master_prompt,
                master_negative=master_negative,
                jobs_count=jobs_count,
                extra_instruction=extra,
                variety_salt=i,  # round number → different guidance seeds
                avoid_scenes_seed=seen_scenes,  # never repeat an earlier round
            )
            seen_scenes = (seen_scenes + _scenes_of(dst))[-40:]
            with _LOCK:
                _state["done"].append(i)
        log(f"transmute-all: done — {rounds} round tab(s) ready")
    except Exception as e:  # noqa: BLE001
        with _LOCK:
            _state["error"] = str(e)[:300]
        log(f"transmute-all FAILED: {e}")
    finally:
        with _LOCK:
            _state["running"] = False
