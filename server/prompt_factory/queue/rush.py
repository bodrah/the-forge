"""Rush Conjuration: where a rushed job goes in the line.

A rushed job becomes the NEXT waiting job, behind whatever is rendering. A
rushed batch keeps its order: job 2 goes right behind job 1, job 3 behind
job 2, and so on. Before this, a client queued the jobs normally and then
moved them one call at a time (32 pictures = 32 slow calls at 18,000 jobs).

Pure function, so it can be tested without starting the app.
"""
from __future__ import annotations

from typing import Sequence


def rush_index(jobs: Sequence[dict], after: str | None = None, floor: int = 0) -> int:
    """Index in `jobs` (the queue list, in line order) to insert a rushed job at.

    after: id of the job rushed just before this one in the same batch. While it
           is still waiting, the new job goes right behind it.
    floor: lowest index allowed (a normal user's jobs stay behind the owner's).
    """
    idx = None
    if after:
        for k, x in enumerate(jobs):
            if x.get("id") == after and x.get("status") == "queued":
                idx = k + 1
                break
    if idx is None:
        # The front of the waiting line: where the first waiting job sits now.
        # Rows that are running or finished never count as "in the way".
        idx = next((k for k, x in enumerate(jobs) if x.get("status") == "queued"), len(jobs))
    return max(idx, int(floor or 0))
