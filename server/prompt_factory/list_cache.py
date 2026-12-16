"""Saved copies of the model and LoRA lists, handed out at once and refreshed in the background.

Reading a render box's lists means asking its ComfyUI (object_info) and sniffing every model file.
For a remote box that goes through the agent proxy and can take minutes when anything is slow. This
keeps the last good answer on disk, so:

* the first request after a Forge restart is already instant (the copy survives restarts),
* a request never waits for the box once a copy exists,
* a copy older than ``max_age`` seconds is re-read in the background, and the new answer is saved
  for the next request,
* a failed or worse re-read (for example the LoRA fallback that scans the WRONG machine's disk)
  never replaces a good copy.

Only a list that was never saved has to wait, once.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable


class ListCache:
    def __init__(self, folder: Path | str, max_age: float = 30.0) -> None:
        self.dir = Path(folder)
        self.max_age = float(max_age)
        self._mem: dict[str, tuple[float, Any]] = {}
        self._busy: set[str] = set()
        self._lock = threading.Lock()

    # ---- storage -------------------------------------------------------
    def _file(self, key: str) -> Path:
        return self.dir / (hashlib.sha1(key.encode("utf-8")).hexdigest()[:20] + ".json")

    def _load(self, key: str) -> tuple[float, Any] | None:
        with self._lock:
            hit = self._mem.get(key)
        if hit is not None:
            return hit
        try:
            raw = json.loads(self._file(key).read_text(encoding="utf-8"))
            entry = (float(raw["t"]), raw["data"])
        except Exception:
            return None
        with self._lock:
            self._mem[key] = entry
        return entry

    def _store(self, key: str, data: Any, t: float | None = None) -> None:
        t = time.time() if t is None else t
        with self._lock:
            self._mem[key] = (t, data)
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            tmp = self._file(key).with_suffix(".tmp")
            tmp.write_text(json.dumps({"key": key, "t": t, "data": data}), encoding="utf-8")
            os.replace(tmp, self._file(key))
        except Exception:
            pass                                    # the memory copy still works

    # ---- use -----------------------------------------------------------
    def get(
        self,
        key: str,
        compute: Callable[[], Any],
        valid: Callable[[Any, Any], bool] | None = None,
        fresh: bool = False,
    ) -> Any:
        """The saved list now; a re-read behind it when it is old.

        ``valid(new, old)`` decides whether a new answer may replace the saved one (old is None when
        nothing was saved). ``fresh`` waits for a real re-read, but still falls back to the saved copy.
        """
        entry = self._load(key)
        if entry is None:
            data = compute()                        # never saved: one slow first read, errors surface
            if valid is None or valid(data, None):
                self._store(key, data)
            return data
        saved_t, saved = entry
        if fresh:
            try:
                data = compute()
                if valid is None or valid(data, saved):
                    self._store(key, data)
                    return data
            except Exception:
                pass
            return saved
        if time.time() - saved_t >= self.max_age:
            self._refresh_async(key, compute, valid)
        return saved

    def _refresh_async(self, key: str, compute: Callable[[], Any], valid: Callable[[Any, Any], bool] | None) -> None:
        with self._lock:
            if key in self._busy:
                return
            self._busy.add(key)

        def run() -> None:
            try:
                data = compute()
                with self._lock:
                    old = self._mem.get(key, (0.0, None))[1]
                if valid is None or valid(data, old):
                    self._store(key, data)
                else:
                    self._store(key, old, t=time.time())    # tried, kept the good copy: do not retry at once
            except Exception:
                pass                                # keep the saved copy, try again on a later request
            finally:
                with self._lock:
                    self._busy.discard(key)

        threading.Thread(target=run, name="list-cache-refresh", daemon=True).start()

    def drop(self, prefix: str = "") -> int:
        """Forget saved copies (memory and disk). The next request waits for a real read."""
        n = 0
        with self._lock:
            for k in [k for k in self._mem if k.startswith(prefix)]:
                del self._mem[k]
                n += 1
        try:
            for f in self.dir.glob("*.json"):
                try:
                    if str(json.loads(f.read_text(encoding="utf-8")).get("key", "")).startswith(prefix):
                        f.unlink()
                except Exception:
                    pass
        except Exception:
            pass
        return n

    def drop_where(self, which: Callable[[str], bool]) -> None:
        """Forget the saved copies whose key fits (memory and disk)."""
        with self._lock:
            for k in [k for k in self._mem if which(k)]:
                del self._mem[k]
        for f in self.dir.glob("*.json"):
            try:
                if which(str(json.loads(f.read_text(encoding="utf-8")).get("key", ""))):
                    f.unlink()
            except Exception:
                pass

    def stale(self, prefix: str = "") -> int:
        """Mark saved copies old (they still answer at once, and re-read on the next request)."""
        n = 0
        with self._lock:
            for k, (t, d) in list(self._mem.items()):
                if k.startswith(prefix):
                    self._mem[k] = (0.0, d)
                    n += 1
        return n
