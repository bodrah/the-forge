"""Is my model on CivitAI's computers? If not, ask them to load it.

CivitAI draws with the models that lie on its own disks right now. A model few
people use is not there, and a job for it fails at once with "No provider
supports this job". Loading is free and takes 10 to 20 minutes. So the box looks
at the waiting line, loads what is needed, and offers a model to the Forge only
when it is ready.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from prompt_factory.civitai_box.api import Civitai, No

ROOT = Path(__file__).resolve().parents[2]
GOOD_FOR = 600          # seconds a "ready" answer is believed
LOOK_AGAIN = 10         # seconds between two looks at a model that is loading
ASK_AGAIN = 300         # seconds until I ask for the same model again
SAYS = "CivitAI loads the model"


class Loading(RuntimeError):
    """The model is not ready yet."""


class Loader:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self.lock = threading.Lock()

    def ready(self, api: Civitai, air: str) -> bool:
        """Asks CivitAI, and starts the loading when nobody did. Free."""
        with self.lock:
            row = self.rows.setdefault(air, {"ok": False, "at": 0.0, "asked": 0.0, "part": 0.0})
            now = time.time()
            if now - row["at"] < (GOOD_FOR if row["ok"] else LOOK_AGAIN):
                return row["ok"]
            got = api.where(air)
            status = str(got.get("status") or "")
            if status == "unsupported":
                raise No("CivitAI cannot run this model")
            if status == "unavailable" and now - row["asked"] > ASK_AGAIN:
                api.load(air)
                row["asked"] = now
            # no status at all: CivitAI does not tell. Then just try the job.
            row.update(ok=status not in ("unavailable", "queued", "loading"), at=time.time(),
                       part=float(got.get("progress") or 0))
            return row["ok"]

    def forget(self, air: str) -> None:
        """A job just failed because the model is gone: look again now."""
        with self.lock:
            self.rows.pop(air, None)

    def loading(self, air: str) -> bool:
        row = self.rows.get(air)
        return bool(row and row["at"] and not row["ok"])

    def text(self) -> str:
        parts = [r["part"] for r in list(self.rows.values()) if r["at"] and not r["ok"]]
        return f"{SAYS}: {int(min(parts) * 100)}%" if parts else ""


def waiting_models(box_id: str) -> list[str]:
    """The model files of the waiting jobs this box may get, most used first. Reads only."""
    env = os.environ.get("FORGE_QUEUE_FILE")
    db = (Path(env) if env else ROOT / "data" / "video_queue.json").with_suffix(".db")
    if not db.is_file():
        return []
    con = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True, timeout=10)
    try:
        rows = con.execute(
            "SELECT json_extract(row,'$.params.body.checkpoint'), count(*) FROM jobs"
            " WHERE json_extract(row,'$.status')='queued' AND json_extract(row,'$.kind')='img'"
            " AND json_extract(row,'$.instance') IN ('auto', ?)"
            " AND instr(coalesce(json_extract(row,'$.not_on'),''), ?)=0"
            " GROUP BY 1 ORDER BY 2 DESC", (box_id, json.dumps(box_id))).fetchall()
    finally:
        con.close()
    return [str(r[0]) for r in rows if r[0]]
