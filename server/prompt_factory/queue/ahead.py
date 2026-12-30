"""ComfyUI does not wait for The Forge.

One picture used to go from start to end alone: checks (about 12 s), ComfyUI
(about 76 s), save (about 22 s). ComfyUI had no work for 35 s of each picture.
Now this PC's box has two workers and one Gate. Only the job that holds the Gate
may use ComfyUI:

* while ComfyUI draws picture A, the other worker makes picture B ready;
* when A is drawn, A gives the Gate away and is saved while ComfyUI draws B.

B stays "queued", and nothing in the line changes, until the moment it gets the
Gate. Then the line is asked again if B is still the next job. If not (paused,
cancelled, changed, or a rushed job came in front), B is dropped with NotNow and
nothing has happened. So Pause, Cancel and Rush work as before.

OFF SWITCH, looked at for each picture (no restart): make the file
data/one_at_a_time.txt, and the line works the old way.
"""
from __future__ import annotations

import hashlib
import threading
from pathlib import Path
from typing import Any, Callable

from prompt_factory.gen_progress import GenProgress

OFF = Path(__file__).resolve().parents[2] / "data" / "one_at_a_time.txt"
READY_AT = 50.0         # percent of picture A at which B is made ready


def is_on() -> bool:
    return not OFF.exists()


class NotNow(BaseException):
    """The job that was made ready must not start. Not an Exception: the runner
    notes those as a failed picture, and this is no failure."""


class Gate:
    """Who may use ComfyUI now. One for each box."""

    def __init__(self) -> None:
        self._c = threading.Condition()
        self._who: Any = None

    def take(self, who: Any) -> None:
        with self._c:
            while self._who is not None and self._who is not who:
                self._c.wait(1.0)
            self._who = who

    def give(self, who: Any) -> None:
        with self._c:
            if self._who is who:
                self._who = None
                self._c.notify_all()


class Seat:
    """The progress board of one job. It is the box's own board only while the
    job uses ComfyUI. Before and after that it is a private one, so two jobs
    never write on the same board."""

    def __init__(self, real: GenProgress, begin: Callable[[], None]) -> None:
        self._real, self._begin = real, begin
        self._b, self._on, self._left = GenProgress(), False, False
        self._said: list[tuple[str, tuple]] = []

    def sit(self) -> None:
        self._begin()
        self._b, self._on = self._real, True
        for name, args in self._said:
            getattr(self._real, name)(*args)

    def leave(self) -> None:
        if self._on:
            self._real.leave_early()
            self._b, self._on, self._left = GenProgress(), False, True

    def finish(self, **k: Any) -> None:
        self._b.finish(**k)
        if self._left and not self._on:
            self._real.finish_if_free(**k)      # the last picture of the line: its own words stay

    def set_run_id(self, *a: Any) -> None:
        self._said.append(("set_run_id", a))
        self._b.set_run_id(*a)

    def set_round(self, *a: Any) -> None:
        self._said.append(("set_round", a))
        self._b.set_round(*a)

    def cancel_requested(self) -> bool:
        return self._on and self._real.cancel_requested()    # else it is meant for the other job

    def image_ok(self, **k: Any) -> None:
        self._real.image_ok(**k, late=not self._on)          # the pages show the box's board

    def __getattr__(self, name: str) -> Any:
        return getattr(self._b, name)

    def __deepcopy__(self, memo: dict) -> "Seat":
        return self


class Turn:
    """One job and its way through the Gate: waiting -> on -> drawn.

    claim = None: the job is claimed already (nothing else runs on this box).
    Else the job is only made ready, and claim() takes it from the line."""

    def __init__(self, gate: Gate, job: dict, *, one: bool = False,
                 claim: Callable[["Turn"], bool] | None = None, drawn: Callable[[], None] = lambda: None) -> None:
        self._gate, self._claim, self._when_drawn = gate, claim, drawn
        self.job, self.one = job, one            # one = the job makes one picture
        self.state = "waiting" if claim else "new"
        self.seat: Seat | None = None

    @property
    def waiting(self) -> bool:
        return self.state == "waiting"

    def start(self) -> None:
        """Right before ComfyUI gets work. Waits for the Gate."""
        if self.state == "on":
            return
        self._gate.take(self)
        if self.state == "waiting":
            try:
                ok = bool(self._claim and self._claim(self))
            except Exception:  # noqa: BLE001
                ok = False
            if not ok:
                self._gate.give(self)
                raise NotNow(str(self.job.get("id")))
        self.state = "on"
        if self.seat is not None:
            self.seat.sit()

    def sit_on(self, real: GenProgress, begin: Callable[[], None]) -> Seat:
        """The board for this job. It has the Gate already: it sits down at once."""
        self.seat = Seat(real, begin)
        if self.state == "on":
            self.seat.sit()
        return self.seat

    def drawn(self) -> None:
        """ComfyUI is done with this job for good: the next one may start."""
        if self.state != "on" or not self.one:
            return
        self.state = "drawn"
        try:
            if self.seat is not None:
                self.seat.leave()
            self._when_drawn()
        finally:
            self._gate.give(self)

    def end(self) -> None:
        self._gate.give(self)

    def __deepcopy__(self, memo: dict) -> "Turn":
        return self


def signature(job: dict) -> str:
    """Changes when somebody edits the job while it waits."""
    p = job.get("params") or {}
    h = hashlib.sha256(repr(p).encode("utf-8", "replace"))
    if p.get("jobs_path"):
        try:
            h.update(Path(p["jobs_path"]).read_bytes())
        except OSError:
            pass
    return h.hexdigest()


def _get(body: Any, name: str) -> Any:
    return body.get(name) if isinstance(body, dict) else getattr(body, name, None)


def may_follow(job: dict, before: dict) -> bool:
    """Can `job` be made ready while `before` is drawn? Only a plain picture with
    the same model: another model may need ComfyUI in another memory mode."""
    a, b = (job.get("params") or {}).get("body"), (before.get("params") or {}).get("body")
    if job.get("kind") != "img" or before.get("kind") != "img" or a is None or b is None:
        return False
    if any(_get(a, k) for k in ("dry_run", "run_id", "multi_gen", "persist_settings")):
        return False
    return all((_get(a, k) or "") == (_get(b, k) or "") for k in ("checkpoint", "image_profile"))
