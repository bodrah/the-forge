"""Put a model on a dial-in box, without SSH.

The old way of getting a model onto another render box was: ssh in, run curl,
poll the file size. That needs an SSH server, a key on the box, and a Unix
shell - three things a box behind someone else's router usually cannot offer,
and none of which a Windows box has by default.

A dial-in box already has something better: an authenticated, encrypted link
it opened itself. So the Forge just asks the agent to fetch the file, and the
agent does the work with its own resume, its own retries and its own disk
check. Same guarantees as the SSH path:

  * resumes instead of restarting when a transfer breaks
  * a .part name, so a truncated file is never mistaken for a model
  * the size the source promised must match what landed
  * the SHA-256 is recorded
  * the token travels inside the encrypted link and is never written to the
    box's disk, its shell history or its process list

The API is the same shape as prompt_factory.remote.download.download, so the
downloads manager does not care which kind of box it is talking to.
"""
from __future__ import annotations

import time
from typing import Any, Callable

import requests

Log = Callable[[str], None]

POLL_SECONDS = 2.0
# A box that says nothing at all for this long is treated as gone. The agent
# answers a status call in milliseconds even mid-download, so silence here
# means the link died, not that the file is big.
SILENCE_LIMIT = 180.0


def _base(inst: dict[str, Any]) -> str:
    url = str(inst.get("url") or "").rstrip("/")
    if not url:
        raise RuntimeError(f"box '{inst.get('id')}' has no address")
    return url + "/__agent__"


def info(inst: dict[str, Any], timeout: float = 20.0) -> dict[str, Any]:
    """What the box says about its own models folder and free space."""
    r = requests.get(_base(inst) + "/info", timeout=timeout)
    r.raise_for_status()
    return r.json()


def download(
    inst: dict[str, Any],
    *,
    url: str,
    subdir: str,
    filename: str,
    bearer: str | None = None,
    expected_bytes: int = 0,
    log: Log = lambda _m: None,
    progress: Callable[[int, int], None] = lambda _d, _t: None,
    cancelled: Callable[[], bool] = lambda: False,
) -> dict[str, Any]:
    """Ask the box to fetch this file. Blocks until it is done or failed."""
    base = _base(inst)
    box = inst.get("id") or "box"

    start = requests.post(base + "/download", timeout=60, json={
        "url": url,
        "subdir": subdir,
        "filename": filename,
        "bearer": bearer or "",
        "expected_bytes": int(expected_bytes or 0),
    })
    if start.status_code != 200:
        raise RuntimeError(_why(start, box))
    job = start.json()

    if job.get("skipped"):
        log(f"already on {box}: {job.get('dest')}")
        return {"ok": True, "dest": job.get("dest"), "bytes": job.get("bytes_done") or 0,
                "skipped": True}

    job_id = job.get("job_id")
    if not job_id:
        raise RuntimeError(f"{box} did not start the download: {job}")
    log(f"fetching on {box} -> {job.get('dest')}")

    last_heard = time.time()
    while True:
        if cancelled():
            try:
                requests.post(f"{base}/download/{job_id}/cancel", timeout=20)
            except requests.RequestException:
                pass
            raise RuntimeError("cancelled")

        time.sleep(POLL_SECONDS)
        try:
            r = requests.get(f"{base}/download/{job_id}", timeout=30)
            r.raise_for_status()
            state = r.json()
            last_heard = time.time()
        except requests.RequestException as e:
            # A box that reconnects gets a NEW link, and the job keeps running
            # on it; only give up once the silence is long enough to mean the
            # box itself is gone.
            if time.time() - last_heard > SILENCE_LIMIT:
                raise RuntimeError(f"{box} stopped answering: {e}") from e
            continue

        progress(int(state.get("bytes_done") or 0), int(state.get("bytes_total") or 0))
        status = state.get("status")
        if status == "done":
            size = int(state.get("bytes_done") or 0)
            log(f"done: {state.get('dest')} ({size / 1024 ** 3:.2f} GB)")
            return {"ok": True, "dest": state.get("dest"), "bytes": size,
                    "sha256": state.get("sha256") or ""}
        if status == "error":
            raise RuntimeError(state.get("error") or f"{box} could not fetch the file")
        if status == "cancelled":
            raise RuntimeError("cancelled")


def _why(resp: Any, box: str) -> str:
    try:
        body = resp.json()
        detail = body.get("error") or body.get("detail") or ""
    except Exception:                                   # noqa: BLE001
        detail = (resp.text or "")[:200]
    if resp.status_code == 503:
        return f"{box} is not connected right now"
    return f"{box} refused the download ({resp.status_code}): {detail}"
