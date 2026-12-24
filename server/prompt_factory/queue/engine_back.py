"""Start ComfyUI again when it died while the line was waiting for it.

The regression (2026-12-24): ComfyUI crashed. The line only started a dead engine
after a job had FAILED on it, but jobs that any free box may take first ask the
box if it is awake. So none of them ever started, and the line stood still for
good, also after a click on Resume.

Only the ComfyUI that The Forge's installer made is started (comfy_autostart).
"""
from __future__ import annotations

import time
from typing import Callable

CONFIRM_SECS = 8.0      # look twice: something may be starting it right now
HUNG_SECS = 600.0       # it is there but gives no answer for this long
RETRY_SECS = 300.0      # never more often than this


class EngineBack:
    """`start()` starts the engine again; `note(message)` is told each time.
    `state()` = "dead" (no such program), "there" (it holds its port), "" (leave it alone)."""

    def __init__(self, start: Callable[[], object], note: Callable[[str], None],
                 state: Callable[[], str]) -> None:
        self._start, self._note, self._state = start, note, state
        self._silent = 0.0      # since when it gives no answer
        self._last = 0.0        # the last look without an answer
        self._tried = 0.0

    def answered(self) -> None:
        self._silent = 0.0

    def no_answer(self) -> bool:
        """The line has a job and the engine did not answer. True when it was started again."""
        now = time.monotonic()
        if not self._silent or now - self._last > 120:      # nobody looked for a while: count from now
            self._silent = now
        self._last = now
        if self._tried and now - self._tried < RETRY_SECS:
            return False
        state = self._state()
        if state == "dead":
            time.sleep(CONFIRM_SECS)
            if self._state() != "dead":
                return False
            why = "ComfyUI had stopped"
        elif state == "there" and now - self._silent >= HUNG_SECS:
            why = "ComfyUI gave no answer for 10 minutes"
        else:
            return False
        self._tried = time.monotonic()
        self._silent = 0.0
        self._note(f"{why} — starting it again, the line goes on by itself")
        self._start()
        return True
