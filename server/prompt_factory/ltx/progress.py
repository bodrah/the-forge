"""Segmented live progress for LTX video gens (i2v + t2v) — one shared board.

Feed it websocket progress events from ComfyClient.start_progress_listen and it
turns them into a time-weighted segment model the UI can draw:

  engine → load → sample → decode → save

- "sample" fills from REAL step events (value/max from the ws).
- The tiled VAE decode emits its own progress series — detected when the
  value resets / max changes — so "decode" also fills from real events.
- Silent phases (engine start, model load, save) creep on a time estimate and
  cap at 95% so the bar never lies about being done.

Weights are the share of wall-clock each phase typically takes on this box
(6s @ 384x576, warm engine). They only shape the bar, not correctness.
"""
from __future__ import annotations

import threading
import time
from typing import Any

_LOCK = threading.Lock()

SEGMENTS = [
    ("engine", "Summon engine", 0.06, 60.0),   # autostart (skipped when warm)
    ("load", "Load model", 0.16, 75.0),        # queue→first step event
    ("sample", "Sample", 0.50, None),          # real step progress
    ("decode", "Weave frames", 0.22, None),    # real tiled-decode progress
    ("save", "Save", 0.06, 25.0),              # history wait + file mux
]

_state: dict[str, Any] = {
    "active": False,
    "kind": None,          # "t2v" | "i2v"
    "prompt_id": None,
    "label": "",
    "segment": "engine",
    "started": 0.0,
    "seg_started": 0.0,
    "value": 0,
    "max": 0,
    "series": 0,
    "last_value": -1,
    "last_max": -1,
    "done": False,
    "error": None,
}


def begin(kind: str, label: str = "") -> None:
    with _LOCK:
        now = time.time()
        _state.update(
            active=True, kind=kind, prompt_id=None, label=label[:120],
            segment="load", started=now, seg_started=now,
            value=0, max=0, series=0, last_value=-1, last_max=-1,
            done=False, error=None,
        )


def set_segment(seg: str) -> None:
    with _LOCK:
        if _state["segment"] != seg:
            _state["segment"] = seg
            _state["seg_started"] = time.time()


def set_prompt_id(pid: str) -> None:
    with _LOCK:
        _state["prompt_id"] = str(pid)


def event(value: int, maximum: int) -> None:
    """Websocket progress event. Detects the sampling→decode series switch."""
    with _LOCK:
        # Monotonic: once we're in "save", later event series (RIFE frame
        # interpolation, audio, mux) belong to finishing — never bounce the
        # bar back to "decode".
        if _state["segment"] == "save":
            _state["last_value"] = value
            _state["last_max"] = maximum
            _state["value"] = value
            _state["max"] = maximum
            return
        new_series = (
            _state["series"] == 0
            or maximum != _state["last_max"]
            or value < _state["last_value"]
        )
        if new_series:
            _state["series"] += 1
            _state["seg_started"] = time.time()
        _state["last_value"] = value
        _state["last_max"] = maximum
        _state["value"] = value
        _state["max"] = maximum
        # series 1 = sampling; anything after = tiled VAE decode
        _state["segment"] = "sample" if _state["series"] <= 1 else "decode"
        if _state["segment"] == "decode" and value >= maximum > 0:
            _state["segment"] = "save"
            _state["seg_started"] = time.time()


def finish(error: str | None = None) -> None:
    with _LOCK:
        _state["active"] = False
        _state["done"] = error is None
        _state["error"] = error


def snapshot() -> dict[str, Any]:
    """Computed view for the UI: per-segment state + overall percent."""
    with _LOCK:
        s = dict(_state)
    now = time.time()
    keys = [k for k, *_ in SEGMENTS]
    cur_i = keys.index(s["segment"]) if s["segment"] in keys else 0
    out_segs = []
    overall = 0.0
    for i, (key, lbl, weight, est) in enumerate(SEGMENTS):
        if not s["active"] and s["done"]:
            frac, state = 1.0, "done"
        elif i < cur_i:
            frac, state = 1.0, "done"
        elif i > cur_i:
            frac, state = 0.0, "pending"
        else:
            state = "active"
            if key in ("sample", "decode") and s["max"] > 0:
                frac = max(0.0, min(1.0, s["value"] / s["max"]))
            else:
                # silent phase: creep toward 95% on the time estimate
                el = now - (s["seg_started"] or now)
                frac = min(0.95, el / (est or 60.0))
        out_segs.append({"key": key, "label": lbl, "weight": weight, "frac": round(frac, 4), "state": state})
        overall += weight * frac
    return {
        "active": s["active"],
        "kind": s["kind"],
        "label": s["label"],
        "segment": s["segment"],
        "prompt_id": s["prompt_id"],
        "elapsed": int(now - s["started"]) if s["started"] else 0,
        "value": s["value"],
        "max": s["max"],
        "segments": out_segs,
        "overall_pct": round(100 * overall, 1),
        "done": s["done"],
        "error": s["error"],
    }
