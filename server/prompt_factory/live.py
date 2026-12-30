"""The picture that is being made now: its half-done picture and an honest percent.

The queue worker calls start() when a picture job begins and stop() when it
ends. Between them every ComfyClient used by that worker's thread reports here
by itself (what is asked of ComfyUI, each sampler step, each half-done
picture), so the render code needs no changes.

ComfyUI sends half-done pictures only when a job asks for them
(extra_data.preview_method); its own start setting is "none".

The percent is time, not steps. A picture has three parts: load (until the first
step), steps, and finish (decode, save, face redraw). How long each part takes
is learned from the last pictures of the same box and model, in
data/live_times.json. It only moves forward and says 100 only when the picture
is ready.
"""
from __future__ import annotations

import json
import math
import statistics
import threading
import time
from pathlib import Path
from typing import Any

PATH = Path(__file__).resolve().parents[1] / "data" / "live_times.json"
KINDS = ("img", "edit", "merge")
PREVIEW = "latent2rgb"      # quick and needs no extra file
KEEP = 300                  # remembered pictures
# The guess before anything is learned.
LOAD_COLD, LOAD_WARM, STEP_PER_MP, FINISH = 300.0, 35.0, 8.0, 8.0

_lock = threading.RLock()
_local = threading.local()
_items: dict[str, "Live"] = {}
_last_model: dict[str, str] = {}        # box -> the model it used last
_rows: list[dict[str, Any]] | None = None


def _load() -> list[dict[str, Any]]:
    global _rows
    if _rows is None:
        try:
            d = json.loads(PATH.read_text(encoding="utf-8"))
            _rows = [r for r in d if isinstance(r, dict)] if isinstance(d, list) else []
        except (OSError, ValueError):
            _rows = []
    return _rows


def _remember(row: dict[str, Any]) -> None:
    with _lock:
        rows = _load()
        rows.append(row)
        del rows[:-KEEP]
        try:
            PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(rows), encoding="utf-8")
            tmp.replace(PATH)
        except OSError:
            pass


def _ease(x: float) -> float:
    """0..1 for a part that has taken x times its guess: straight on to 85 %, then slower and never full."""
    if x <= 0.85:
        return max(0.0, x)
    return 1.0 - 0.15 * math.exp(-(x - 0.85) / 0.15)


def _plan(workflow: dict[str, Any]) -> dict[str, Any]:
    """Size, model, steps and sampler nodes of a ComfyUI job."""
    out: dict[str, Any] = {"w": 0, "h": 0, "batch": 1, "model": "", "nodes": {}}
    for nid, node in (workflow or {}).items():
        if not isinstance(node, dict):
            continue
        kind, ins = str(node.get("class_type") or ""), node.get("inputs") or {}
        num = lambda k: ins[k] if isinstance(ins.get(k), (int, float)) and not isinstance(ins.get(k), bool) else 0  # noqa: E731,B023
        if "Latent" in kind and num("width") and num("height"):
            out.update(w=int(num("width")), h=int(num("height")), batch=max(1, int(num("batch_size") or 1)))
        if "Sampler" in kind and "Select" not in kind:
            out["nodes"][str(nid)] = int(num("steps"))
        for k in ("unet_name", "ckpt_name", "model_name"):
            if not out["model"] and isinstance(ins.get(k), str) and ("Loader" in kind or "GGUF" in kind) and "Upscale" not in kind:
                out["model"] = ins[k].replace("\\", "/").rsplit("/", 1)[-1]
    return out


class Live:
    """One running picture job."""

    def __init__(self, job_id: str, *, lane: str, box: str, kind: str, label: str, w: int, h: int, total: int) -> None:
        self.id, self.lane, self.box, self.kind, self.label = job_id, lane, box, kind, label
        self.w, self.h, self.total, self.index = int(w or 0), int(h or 0), max(1, int(total or 1)), 0
        self.frame: bytes | None = None
        self.mime, self.seq = "image/jpeg", 0
        self.open = True
        self._new(first=True)

    # ── one picture ─────────────────────────────────────────────────────
    def _new(self, first: bool = False) -> None:
        self.index += 1
        self.began = time.time()
        self.prompts = 0
        self.model, self.batch, self.cold, self.sure = "", 1, None, False
        self.nodes: dict[str, list[int]] = {}
        self.first_step = self.last_step = 0.0
        self.ready = False
        self.top = 0.0
        self.guess: dict[str, float] | None = None
        self.frame = None
        if not first:
            self.seq += 1

    def next_picture(self, index: int | None = None, total: int | None = None) -> None:
        with _lock:
            if self.prompts or self.ready:
                self._new()
            if index:
                self.index = int(index)
            if total:
                self.total = max(1, int(total))

    def prompt(self, workflow: dict[str, Any]) -> None:
        """A job goes to ComfyUI. The first one makes the picture, later ones only finish it (face redraw)."""
        with _lock:
            if self.kind != "img" and self.prompts:         # edits: each job is a new picture
                self.done()
                self._new()
            if self.ready:
                return
            self.prompts += 1
            if self.prompts > 1:
                return
            p = _plan(workflow)
            if p["w"] and p["h"]:
                self.w, self.h = p["w"], p["h"]
            self.model, self.batch = p["model"], p["batch"]
            self.nodes = {k: [0, v] for k, v in p["nodes"].items()}
            self.sure = self.box in _last_model             # after a Forge start nobody knows what is loaded
            self.cold = _last_model.get(self.box) != self.model
            _last_model[self.box] = self.model
            self.guess = None

    def step(self, value: int, maximum: int, node: str | None) -> None:
        with _lock:
            if self.prompts != 1 or self.ready or maximum <= 0:
                return
            if self.nodes and node is not None and str(node) not in self.nodes:
                return                                      # not a sampler: a decode or an upscale bar
            row = self.nodes.setdefault(str(node or ""), [0, maximum])
            if value > row[0] or not self.first_step:
                now = time.time()
                row[0], row[1] = max(row[0], min(value, maximum)), maximum
                self.first_step = self.first_step or now
                self.last_step = now

    def picture(self, blob: bytes, mime: str) -> None:
        with _lock:
            if blob and self.prompts <= 1 and not self.ready:   # a face redraw shows only a face
                self.frame, self.mime = bytes(blob), mime or "image/jpeg"
                self.seq += 1

    def done(self) -> None:
        """The picture is ready. Remember how long each part took."""
        with _lock:
            if self.ready or not self.prompts:
                return
            self.ready, self.top = True, 100.0
            n = self._steps()[0]
            if not self.first_step or n < 1:
                if self.box == "civitai" or not self.nodes:
                    _remember({"box": self.box, "model": self.model, "px": self._px(), "whole": round(time.time() - self.began, 2)})
                return
            _remember({"box": self.box, "model": self.model, "px": self._px(), "cold": bool(self.cold), "steps": n,
                       "load": round(self.first_step - self.began, 2) if self.sure else None,
                       "step": round((self.last_step - self.first_step) / (n - 1), 3) if n > 1 else None,
                       "finish": round(time.time() - self.last_step, 2)})

    # ── the percent ─────────────────────────────────────────────────────
    def _px(self) -> float:
        return round(max(0.05, (self.w or 1024) * (self.h or 1024) * self.batch / 1e6), 3)

    def _steps(self) -> tuple[int, int]:
        done = sum(v[0] for v in self.nodes.values())
        return done, max(done, sum(v[1] for v in self.nodes.values()))

    def _guess(self) -> dict[str, float]:
        """How long the parts take: the middle of the last pictures that are most like this one."""
        if self.guess is None:
            px, box = self._px(), [r for r in _load() if r.get("box") == self.box]
            same = [r for r in box if r.get("model") == self.model] if self.model else box

            def mid(key: str, scale: bool, default: float, *lists: list[dict[str, Any]]) -> float:
                for rows in lists:
                    v = [float(r[key]) * (px / float(r.get("px") or px) if scale else 1.0) for r in rows if r.get(key) is not None][-5:]
                    if v:
                        return max(0.1, statistics.median(v))
                return default

            cold = self.cold if self.cold is not None else self.box not in _last_model
            heat = [r for r in same if r.get("cold") == cold], [r for r in box if r.get("cold") == cold]
            self.guess = {
                "load": mid("load", False, LOAD_COLD if cold else LOAD_WARM, *heat),
                "step": mid("step", True, STEP_PER_MP * px, same, box),
                "finish": mid("finish", True, FINISH, same, box),
                "whole": mid("whole", False, 90.0, same, box),
            }
        return self.guess

    def percent(self) -> float:
        with _lock:
            if self.ready:
                return 100.0
            now, g = time.time(), self._guess()
            did, plan = self._steps()
            if self.box == "civitai" and not self.first_step:       # CivitAI does not tell its steps
                p = _ease((now - self.began) / g["whole"])
            else:
                plan = plan or 20
                step = g["step"]
                if did > 1 and self.last_step > self.first_step:
                    step = (self.last_step - self.first_step) / (did - 1)
                load, steps, finish = g["load"], step * max(0, plan - 1), g["finish"]
                if not self.first_step:
                    at = load * _ease((now - self.began) / load)
                elif did < plan:
                    at = load + step * (did - 1 + min(0.95, _ease((now - self.last_step) / max(step, 0.05))))
                else:
                    at = load + steps + finish * _ease((now - self.last_step) / finish)
                p = at / max(0.1, load + steps + finish)
            self.top = max(self.top, min(99.0, 100.0 * p))
            return self.top

    def row(self) -> dict[str, Any]:
        with _lock:
            return {"id": self.id, "box": self.box, "kind": self.kind, "label": self.label, "w": self.w, "h": self.h,
                    "pct": round(self.percent(), 1), "seq": self.seq if self.frame else 0,
                    "index": min(self.index, self.total), "total": self.total, "secs": round(time.time() - self.began, 1)}


# ── used by the queue worker, the ComfyUI client and the web routes ─────
def start(job_id: str, *, lane: str = "", kind: str = "img", label: str = "", w: int = 0, h: int = 0, total: int = 1) -> None:
    """A job begins in this thread. Other kinds of job (video) are not followed."""
    _local.live = None
    if kind not in KINDS:
        if lane:
            _last_model[str(lane).split("#", 1)[0]] = f"({kind})"      # it pushes the picture model out of memory
        return
    live = Live(str(job_id), lane=str(lane), box=str(lane).split("#", 1)[0], kind=kind, label=label, w=w, h=h, total=total)
    with _lock:
        _items[live.id] = live
    _local.live = live


def stop(ok: bool = True) -> None:
    live = current()
    _local.live = None
    if live is None:
        return
    if ok and live.kind != "img":
        live.done()
    live.open = False
    with _lock:
        if _items.get(live.id) is live:
            del _items[live.id]


def current() -> "Live | None":
    return getattr(_local, "live", None)


def rows() -> list[dict[str, Any]]:
    with _lock:
        return [x.row() for x in _items.values()]


def frame(job_id: str) -> tuple[bytes | None, str]:
    with _lock:
        x = _items.get(str(job_id))
        return (x.frame, x.mime) if x else (None, "")


def drawn() -> None:
    """ComfyUI is done with this thread's picture; only the save is left."""
    live = current()
    if live is not None:
        live.done()
        stop(True)


def percent_of(job_id: str) -> float | None:
    with _lock:
        x = _items.get(str(job_id))
        return x.percent() if x else None


def percent_for(lane: str | None) -> float | None:
    with _lock:
        for x in _items.values():
            if x.lane == (lane or ""):
                return round(x.percent(), 1)
    return None
