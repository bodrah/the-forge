"""In-process generation progress for the Web UI (near real-time).

Browser no longer waits on a multi-hour HTTP POST — run happens in a
background thread while the UI polls/SSE this state.
"""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

from prompt_factory import live as _live


@dataclass
class GenState:
    token: str = ""
    status: str = "idle"  # idle | running | done | failed | cancelled
    phase: str = ""  # setup | generate | evolve | comfy | save | done | error
    message: str = ""
    run_id: str | None = None
    round_num: int = 0
    rounds_total: int = 1
    round_index: int = 0  # 0-based within multi-round
    # Batch image counters (still gen)
    total_images: int = 0
    completed_images: int = 0  # success
    failed_images: int = 0
    skipped_images: int = 0
    current_index: int = 0  # 1..total overall image being worked
    current_job_id: str = ""
    current_seed_index: int = 0
    # Current Comfy prompt
    comfy_prompt_id: str | None = None
    current_step: int = 0
    current_step_max: int = 0
    # Live latent preview from Comfy WebSocket
    # preview_data_url kept for debug; UI uses /api/gen/preview?seq=N (smaller polls)
    preview_data_url: str | None = None
    preview_updated_at: float | None = None
    preview_seq: int = 0
    preview_mime: str = "image/jpeg"
    # Finished stills this run (for scrollable right pane)
    # each: {rel_path, job_id, seed_index, label, path?}
    finished_images: list[dict[str, Any]] = field(default_factory=list)
    last_error: str | None = None
    errors: list[str] = field(default_factory=list)
    log_lines: list[str] = field(default_factory=list)
    started_at: float | None = None
    # When the image now in flight began (the Queue tab's "Current image" timer).
    current_started_at: float | None = None
    finished_at: float | None = None
    summary: str | None = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        # Do NOT ship multi‑MB base64 previews in every poll — UI uses preview_seq URL
        d.pop("preview_data_url", None)
        # derived for UI bars
        done = self.completed_images + self.failed_images + self.skipped_images
        d["processed_images"] = done
        d["overall_pct"] = (
            round(100.0 * done / self.total_images, 1) if self.total_images else 0.0
        )
        # Job bar is always indeterminate while a single image is in flight.
        # Comfy step ticks jump to max too early (sampler only), then VAE/save
        # sit at 100% with no motion — worse than a continuous moving bar.
        if self.status == "running":
            d["job_pct"] = None  # indeterminate (UI animates)
        elif self.status in ("done", "failed", "cancelled"):
            d["job_pct"] = 100.0 if self.status == "done" else 0.0
        else:
            d["job_pct"] = 0.0
        d["ok"] = self.status != "failed"
        d["is_running"] = self.status == "running"
        d["is_failed"] = self.status == "failed"
        d["is_done"] = self.status == "done"
        d["has_preview"] = bool(self.preview_seq > 0)
        d["preview_seq"] = int(self.preview_seq or 0)
        d["preview_mime"] = self.preview_mime or "image/jpeg"
        d["finished_count"] = len(self.finished_images or [])
        d["now"] = time.time()  # lets a browser with a skewed clock time the run correctly
        return d


class GenProgress:
    """Thread-safe singleton progress board."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._state = GenState()
        self._cancel = threading.Event()
        self._worker: threading.Thread | None = None
        # Latest latent preview JPEG/PNG bytes (not in asdict — served via /api/gen/preview)
        self._preview_bytes: bytes | None = None

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self._state.to_dict()

    def is_running(self) -> bool:
        with self._lock:
            return self._state.status == "running"

    def cancel_requested(self) -> bool:
        return self._cancel.is_set()

    def clear_cancel(self) -> None:
        """Reset a leftover cancel flag (normally cleared only by begin())."""
        self._cancel.clear()

    def request_cancel(self) -> None:
        self._cancel.set()
        with self._lock:
            if self._state.status == "running":
                self._state.message = "Cancel requested…"
                self._append_log("cancel requested by user")

    def _append_log(self, msg: str, *, limit: int = 200) -> None:
        line = f"{time.strftime('%H:%M:%S')} {msg}"
        self._state.log_lines.append(line)
        if len(self._state.log_lines) > limit:
            self._state.log_lines = self._state.log_lines[-limit:]

    def log(self, msg: str) -> None:
        with self._lock:
            self._append_log(msg)
            self._state.message = msg

    def begin(
        self,
        *,
        total_images: int,
        rounds_total: int = 1,
        run_id: str | None = None,
        message: str = "Starting…",
        wait_secs: float = 0.0,
    ) -> str:
        """Claim the live progress board for a run.

        ``wait_secs`` lets a caller queue behind an active run instead of
        failing. Render boxes have their own lanes now, so two image jobs can
        genuinely overlap; a queued job must never be REJECTED for that - the
        queue exists precisely so the user never has to care.
        """
        if wait_secs > 0:
            # Only reached if a single board is genuinely reused. Waits without
            # a deadline cap by design: a 12-hour queue must never fail just
            # because it is long.
            while True:
                with self._lock:
                    if self._state.status != "running":
                        break
                time.sleep(0.5)
        with self._lock:
            if self._state.status == "running":
                raise RuntimeError("A generation is already running")
            self._cancel.clear()
            token = uuid.uuid4().hex[:12]
            # Finished-pane history survives across runs — hitting Run must
            # NOT clear it; only the explicit remove/clear actions do.
            prev_finished = list(self._state.finished_images or [])
            self._state = GenState(
                token=token,
                status="running",
                phase="setup",
                message=message,
                run_id=run_id,
                total_images=max(0, int(total_images)),
                rounds_total=max(1, int(rounds_total)),
                started_at=time.time(),
            )
            self._state.finished_images = prev_finished[-80:]
            self._preview_bytes = None
            self._append_log(message)
            return token

    def set_run_id(self, run_id: str) -> None:
        with self._lock:
            self._state.run_id = run_id

    def set_round(self, round_num: int, round_index: int = 0) -> None:
        with self._lock:
            self._state.round_num = round_num
            self._state.round_index = round_index
            self._state.phase = "generate"
            self._append_log(f"round {round_num}")

    def set_phase(self, phase: str, message: str | None = None) -> None:
        """UI phase label (setup | generate | evolve | comfy | save | …)."""
        with self._lock:
            self._state.phase = str(phase or "")
            if message is not None:
                self._state.message = message
                self._append_log(message)

    def set_current(
        self,
        *,
        job_id: str,
        seed_index: int,
        index: int,
        phase: str = "generate",
    ) -> None:
        with self._lock:
            self._state.current_job_id = job_id
            self._state.current_seed_index = seed_index
            self._state.current_index = index
            self._state.current_started_at = time.time()
            self._state.phase = phase
            self._state.current_step = 0
            self._state.current_step_max = 0
            self._state.comfy_prompt_id = None
            self._state.preview_data_url = None
            self._state.preview_updated_at = None
            # preview_seq must never RESET (restarting at 0 per image made the
            # pane keep showing the previous frame) — but it must still ADVANCE
            # here. The UI repaints only when the number changes, so dropping
            # the bytes without bumping it left the last frame of the PREVIOUS
            # image on screen until this one produced its first preview.
            self._preview_bytes = None
            self._state.preview_seq = int(self._state.preview_seq or 0) + 1
            self._state.message = f"Image {index}/{self._state.total_images} · {job_id}/{seed_index:02d}"
            self._append_log(self._state.message)
            total = self._state.total_images
        live = _live.current()
        if live is not None:
            live.next_picture(index, total)

    def set_preview(self, data_url: str) -> None:
        """Store latest Comfy latent preview from a data URL (legacy path)."""
        if not data_url or not data_url.startswith("data:"):
            return
        try:
            header, b64 = data_url.split(",", 1)
            mime = "image/jpeg"
            if "image/png" in header:
                mime = "image/png"
            import base64

            blob = base64.b64decode(b64)
            self.set_preview_bytes(blob, mime)
        except Exception:
            with self._lock:
                self._state.preview_data_url = data_url
                self._state.preview_updated_at = time.time()
                self._state.preview_seq = int(self._state.preview_seq or 0) + 1

    def set_preview_bytes(self, data: bytes, mime: str = "image/jpeg") -> None:
        """Store raw preview image bytes — preferred for real-time UI."""
        if not data:
            return
        with self._lock:
            self._preview_bytes = bytes(data)
            self._state.preview_mime = mime or "image/jpeg"
            self._state.preview_updated_at = time.time()
            self._state.preview_seq = int(self._state.preview_seq or 0) + 1
            # Keep a tiny debug data-url optional; skip to save RAM on large runs
            self._state.preview_data_url = None

    def get_preview_bytes(self) -> tuple[bytes | None, str]:
        with self._lock:
            return self._preview_bytes, (self._state.preview_mime or "image/jpeg")

    def remove_finished(
        self,
        *,
        rel_path: str | None = None,
        path: str | None = None,
        index: int | None = None,
    ) -> bool:
        """Remove one finished thumb from the live pane (does not delete the file)."""
        with self._lock:
            items = list(self._state.finished_images or [])
            if not items:
                return False
            removed = False
            if index is not None and 0 <= int(index) < len(items):
                items.pop(int(index))
                removed = True
            else:
                key = (rel_path or path or "").replace("\\", "/").strip().lower()
                if not key:
                    return False
                new_items = []
                for it in items:
                    k = str(it.get("rel_path") or it.get("path") or "").replace(
                        "\\", "/"
                    ).strip().lower()
                    if k == key or k.endswith("/" + key) or key.endswith("/" + k):
                        removed = True
                        continue
                    new_items.append(it)
                items = new_items
            if removed:
                self._state.finished_images = items
                self._append_log("removed from preview pane")
            return removed

    def clear_finished(self) -> int:
        """Clear finished thumbs from the live pane (does not delete files)."""
        with self._lock:
            n = len(self._state.finished_images or [])
            self._state.finished_images = []
            if n:
                self._append_log(f"cleared preview pane ({n})")
            return n

    def set_comfy_prompt(self, prompt_id: str) -> None:
        with self._lock:
            self._state.comfy_prompt_id = prompt_id
            self._state.phase = "comfy"
            self._state.current_step = 0
            self._state.current_step_max = 0
            job = self._state.current_job_id or "?"
            seed = self._state.current_seed_index
            self._state.message = (
                f"Processing on Comfy… · {job}/{seed:02d}"
            )
            self._append_log(f"comfy prompt {prompt_id}")

    def set_steps(self, value: int, maximum: int) -> None:
        """Deprecated for UI: step ticks only cover the sampler, not VAE/save.

        Kept for callers/logs; does not drive the job bar (always indeterminate
        while running). Optionally records last values for debugging.
        """
        with self._lock:
            self._state.current_step = int(value)
            self._state.current_step_max = int(maximum)
            # Do not overwrite message with "Sampling N/M" — bar is indeterminate.

    def image_ok(
        self,
        *,
        path: str | None = None,
        rel_path: str | None = None,
        job_id: str | None = None,
        seed_index: int | None = None,
        label: str | None = None,
        face_redraw: bool = False,
        version: str | int | None = None,
        late: bool = False,
    ) -> None:
        """Register a finished still for the preview pane.

        ``late``: the picture of the job BEFORE the one on this board (it was
        saved while ComfyUI already drew the next one, see queue/ahead.py).

        ``path`` should be the final file shown to the user: post face-redraw
        when redraw applied, otherwise the plain gen WebP.
        """
        live = _live.current()
        if live is not None:
            live.done()
        with self._lock:
            if not late:
                self._state.completed_images += 1
                self._state.current_step = self._state.current_step_max or self._state.current_step
            jid = job_id if job_id is not None else self._state.current_job_id
            seed = (
                int(seed_index)
                if seed_index is not None
                else int(self._state.current_seed_index or 0)
            )
            base_label = label or f"{jid or '?'}/{seed:02d}"
            if face_redraw and "face" not in base_label.lower():
                base_label = f"{base_label} · face"
            entry: dict[str, Any] = {
                "job_id": jid or "",
                "seed_index": seed,
                "label": base_label,
                "face_redraw": bool(face_redraw),
            }
            if rel_path:
                entry["rel_path"] = str(rel_path).replace("\\", "/")
            if path:
                entry["path"] = str(path)
            # Cache-bust so UI reloads when face redraw overwrites the same path
            if version is not None:
                entry["v"] = str(version)
            elif path:
                try:
                    from pathlib import Path as _P

                    entry["v"] = str(int(_P(path).stat().st_mtime_ns))
                except Exception:
                    entry["v"] = str(int(time.time() * 1000))
            if entry.get("rel_path") or entry.get("path"):
                self._state.finished_images.append(entry)
                # Cap list so progress JSON stays small
                if len(self._state.finished_images) > 80:
                    self._state.finished_images = self._state.finished_images[-80:]
            self._append_log(f"image ok {entry.get('label')}")
        # Tell open pages and the desktop app at once (GET /api/push/stream).
        try:
            from prompt_factory import push as _push

            _push.publish("picture")
        except Exception:  # noqa: BLE001
            pass

    def bump_finished_version(self, path) -> None:
        """Re-stamp an already-registered thumb after a deferred face redraw
        overwrote the file, so the UI reloads it instead of the cached copy."""
        from pathlib import Path as _P

        target = str(path).replace("\\", "/")
        with self._lock:
            for e in reversed(self._state.finished_images or []):
                cand = str(e.get("path") or e.get("rel_path") or "").replace("\\", "/")
                if cand and (cand == target or target.endswith(cand) or cand.endswith(target)):
                    try:
                        e["v"] = str(int(_P(path).stat().st_mtime_ns))
                    except Exception:
                        e["v"] = str(int(time.time() * 1000))
                    e["face_redraw"] = True
                    lbl = str(e.get("label") or "")
                    if "face" not in lbl.lower():
                        e["label"] = f"{lbl} · face"
                    break

    def image_fail(self, err: str) -> None:
        with self._lock:
            self._state.failed_images += 1
            self._state.last_error = err
            self._state.errors.append(err)
            if len(self._state.errors) > 50:
                self._state.errors = self._state.errors[-50:]
            self._append_log(f"FAIL {err}")

    def image_skip(self) -> None:
        with self._lock:
            self._state.skipped_images += 1
            self._append_log("image skipped")

    def set_phase(self, phase: str, message: str | None = None) -> None:
        with self._lock:
            self._state.phase = phase
            if message:
                self._state.message = message
                self._append_log(message)

    def finish(self, *, status: str, summary: str | None = None, error: str | None = None) -> None:
        with self._lock:
            self._state.status = status
            self._state.finished_at = time.time()
            self._state.phase = "done" if status == "done" else status
            if summary:
                self._state.summary = summary
                self._state.message = summary
                self._append_log(summary)
            if error:
                self._state.last_error = error
                self._state.message = error
                self._append_log(f"ERROR {error}")
            if status == "failed" and not self._state.last_error:
                self._state.last_error = summary or "Generation failed"

    def leave_early(self) -> None:
        """The picture is drawn and is saved in the background: the board is free
        for the next job (queue/ahead.py)."""
        with self._lock:
            self._state.completed_images += 1
            self.finish(status="done")

    def finish_if_free(self, **k: Any) -> None:
        with self._lock:
            if self._state.status != "running":
                self.finish(**k)

    def bind_worker(self, t: threading.Thread) -> None:
        self._worker = t


# Process-wide board
BOARD = GenProgress()

# One board per render box. The queues are already independent - a worker per
# box - but they all reported into this single display, so a second box's job
# was REJECTED with "a generation is already running". Each box now gets its
# own board and never blocks another.
_BOARDS: dict[str, GenProgress] = {}
_BOARDS_LOCK = threading.Lock()


def board_for(lane: str | None) -> GenProgress:
    """The progress board belonging to one render box.

    The default box keeps the original BOARD object, so every existing caller
    and the untagged /api/gen/progress keep working unchanged.
    """
    key = (lane or "").strip()
    if not key:
        return BOARD
    with _BOARDS_LOCK:
        b = _BOARDS.get(key)
        if b is None:
            b = GenProgress()
            _BOARDS[key] = b
        return b


def all_boards() -> dict[str, GenProgress]:
    """Every board, keyed by box. "" is the default box."""
    with _BOARDS_LOCK:
        out = {"": BOARD}
        out.update(_BOARDS)
        return out
