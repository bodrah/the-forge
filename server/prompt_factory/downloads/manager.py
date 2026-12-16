"""Download manager with resume (outline §4).

- CivitAI: HTTP Range / .partial files + Bearer auth (Civicomfy-style)
- HuggingFace: huggingface_hub.hf_hub_download when available, else Range GET
- Routes into models_root subdirs; optional post-download PF scan + Comfy refresh
"""
from __future__ import annotations

import json
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote, urlparse

import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
STATE_PATH = ROOT / "data" / "download_jobs.json"
MAX_CONCURRENT = 2


@dataclass
class DownloadJob:
    id: str
    source: str  # civitai | huggingface | url
    url: str
    dest: str
    filename: str
    subdir: str
    # Which render box receives the file. "" = this machine, as always.
    # A named box downloads ON that box over SSH — the file never lands here.
    box: str = ""
    status: str = "queued"  # queued|running|done|error|cancelled
    bytes_done: int = 0
    bytes_total: int = 0
    error: str | None = None
    family: str | None = None
    model_type: str | None = None
    created_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_lock = threading.Lock()
_jobs: dict[str, DownloadJob] = {}
_queue: list[str] = []
_active = 0
_workers_started = False


def _load_state() -> None:
    global _jobs
    if not STATE_PATH.is_file():
        return
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        for row in data.get("jobs") or []:
            j = DownloadJob(**{k: row[k] for k in DownloadJob.__dataclass_fields__ if k in row})
            # Old test runs wrote their fake jobs here. Drop them on load.
            if j.box == "pytest-box" or any(t in (j.dest or "") for t in ("forge-agent-models-", "forge-local-models-")):
                continue
            if j.status == "running":
                j.status = "queued"  # resume-able after restart
            _jobs[j.id] = j
            if j.status == "queued":
                _queue.append(j.id)
    except Exception:
        pass


def _save_state() -> None:
    try:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        jobs = [j.to_dict() for j in sorted(_jobs.values(), key=lambda x: x.created_at, reverse=True)[:100]]
        STATE_PATH.write_text(json.dumps({"jobs": jobs}, indent=2) + "\n", encoding="utf-8")
    except Exception:
        pass


def models_root_from_cfg(cfg: dict[str, Any] | None) -> Path:
    if cfg:
        dl = cfg.get("downloads") or {}
        if dl.get("models_root"):
            return Path(dl["models_root"])
        roots = (cfg.get("paths") or {}).get("model_roots") or []
        if roots:
            return Path(roots[0])
    # No drive is assumed: fall back to the models folder next to the server.
    return Path(__file__).resolve().parents[2] / "models"


def resolve_dest(
    *,
    models_root: Path,
    subdir: str,
    filename: str,
) -> Path:
    safe_name = re.sub(r'[<>:"|?*]', "_", filename).strip() or "download.bin"
    dest = models_root / subdir.replace("\\", "/").lstrip("/") / safe_name
    dest.parent.mkdir(parents=True, exist_ok=True)
    return dest


def list_jobs() -> list[dict[str, Any]]:
    with _lock:
        return [j.to_dict() for j in sorted(_jobs.values(), key=lambda x: x.created_at, reverse=True)]


def get_job(job_id: str) -> dict[str, Any] | None:
    with _lock:
        j = _jobs.get(job_id)
        return j.to_dict() if j else None


def enqueue(
    *,
    url: str,
    filename: str,
    subdir: str,
    models_root: Path,
    source: str = "url",
    api_key: str | None = None,
    hf_token: str | None = None,
    family: str | None = None,
    model_type: str | None = None,
    repo_id: str | None = None,
    repo_file: str | None = None,
    force: bool = False,
    meta: dict[str, Any] | None = None,
    box: str = "",
) -> DownloadJob:
    if box:
        # Remote target: the box computes its own destination; the local
        # "already exists" shortcut below is about THIS disk and cannot apply.
        return _enqueue_remote(
            url=url, filename=filename, subdir=subdir, source=source,
            api_key=api_key, hf_token=hf_token, family=family,
            model_type=model_type, meta=meta, box=box)
    dest = resolve_dest(models_root=models_root, subdir=subdir, filename=filename)
    if dest.is_file() and not force and dest.stat().st_size > 0:
        jid = str(uuid.uuid4())[:12]
        job = DownloadJob(
            id=jid,
            source=source,
            url=url,
            dest=str(dest),
            filename=dest.name,
            subdir=subdir,
            status="done",
            bytes_done=dest.stat().st_size,
            bytes_total=dest.stat().st_size,
            family=family,
            model_type=model_type,
            finished_at=time.time(),
            meta={"skipped_existing": True, **(meta or {})},
        )
        with _lock:
            _jobs[jid] = job
            _save_state()
        return job

    jid = str(uuid.uuid4())[:12]
    job = DownloadJob(
        id=jid,
        source=source,
        url=url,
        dest=str(dest),
        filename=dest.name,
        subdir=subdir,
        family=family,
        model_type=model_type,
        meta={
            "api_key": bool(api_key),
            "hf_token": bool(hf_token),
            "repo_id": repo_id,
            "repo_file": repo_file,
            "_api_key": api_key or "",
            "_hf_token": hf_token or "",
            **(meta or {}),
        },
    )
    with _lock:
        _jobs[jid] = job
        _queue.append(jid)
        _save_state()
        _ensure_workers()
    return job


def delivery_problem(cfg: dict[str, Any], inst: dict[str, Any]) -> str:
    """Why this box cannot be sent a model right now, or "" when it can.

    Two very different kinds of box, one answer. A dial-in box needs its link
    up and a models folder set on the box itself; a configured box needs SSH
    and a models_root in The Outposts.
    """
    if inst.get("agent"):
        try:
            from prompt_factory.agents.hub import HUB
        except Exception as e:                          # noqa: BLE001
            return f"agent support is unavailable ({e})"
        link = HUB.get(inst.get("agent_id") or inst.get("id") or "")
        if link is None or not link.alive:
            return "is not connected right now"
        if not str(link.info.get("models_root") or "").strip():
            return ("has no models folder set — pair it again with "
                    "--models /path/to/ComfyUI/models")
        return ""

    if not str(inst.get("models_root") or "").strip():
        return "has no models folder configured — set models_root in The Outposts"
    from prompt_factory.remote import ssh as _ssh

    live = _ssh.test(_ssh.host_of(inst))
    if not live.get("ok"):
        return f"cannot be reached over SSH: {live.get('why')}"
    return ""


def delivery_targets(cfg: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Every OTHER box a model can be sent to, and the ones that are out.

    "This PC" is not in the list: it is always the first job of a send-to-all
    and is handled by the ordinary local path.
    """
    from prompt_factory import instances as _inst

    local_id = _inst.default_instance(cfg).get("id")
    ready: list[dict[str, Any]] = []
    blocked: list[dict[str, str]] = []
    for inst in _inst.load(cfg):
        if inst["id"] == local_id or not inst.get("enabled") or inst.get("paid"):
            continue
        why = delivery_problem(cfg, inst)
        if why:
            blocked.append({"box": inst["id"], "name": inst["name"], "why": why})
        else:
            ready.append(inst)
    return ready, blocked


def enqueue_everywhere(*, cfg: dict[str, Any], **kw: Any) -> dict[str, Any]:
    """Send one model to this PC AND every other box that can take it.

    The local copy already being here must NOT end the story — that is the
    whole point of "all boxes". `enqueue` returns a finished, skipped job for
    this PC and the other boxes are queued anyway; each box then skips on its
    own if it already has the file.
    """
    kw.pop("box", None)
    jobs = [enqueue(**kw).to_dict()]
    ready, blocked = delivery_targets(cfg)
    for inst in ready:
        jobs.append(enqueue(**kw, box=inst["id"]).to_dict())
    return {"jobs": jobs, "skipped": blocked, "boxes": len(jobs)}


def _ensure_workers() -> None:
    global _workers_started
    if _workers_started:
        return
    _workers_started = True
    for _ in range(MAX_CONCURRENT):
        t = threading.Thread(target=_worker_loop, daemon=True)
        t.start()


def _worker_loop() -> None:
    global _active
    while True:
        job_id = None
        with _lock:
            if _queue and _active < MAX_CONCURRENT:
                job_id = _queue.pop(0)
                _active += 1
                job = _jobs.get(job_id)
                if job:
                    job.status = "running"
                    _save_state()
        if not job_id:
            time.sleep(0.25)
            continue
        try:
            _run_job(job_id)
        finally:
            with _lock:
                _active = max(0, _active - 1)
                _save_state()


def _enqueue_remote(
    *,
    url: str,
    filename: str,
    subdir: str,
    source: str,
    api_key: str | None,
    hf_token: str | None,
    family: str | None,
    model_type: str | None,
    meta: dict[str, Any] | None,
    box: str,
) -> DownloadJob:
    """Queue a download that runs ON another box. Same queue, same UI."""
    jid = str(uuid.uuid4())[:12]
    job = DownloadJob(
        id=jid,
        source=source,
        url=url,
        dest=f"[{box}] {subdir}/{filename}",   # display; the real path is decided on the box
        filename=filename,
        subdir=subdir,
        box=box,
        family=family,
        model_type=model_type,
        meta={**(meta or {}), "_api_key": api_key or "", "_hf_token": hf_token or ""},
    )
    with _lock:
        _jobs[jid] = job
        _queue.append(jid)
        _save_state()
    _ensure_workers()
    return job


def _run_remote_job(job_id: str) -> None:
    """Drive prompt_factory.remote.download for one queued remote job."""
    import yaml as _yaml

    from prompt_factory import instances as _inst
    from prompt_factory.remote import download as _rdl

    with _lock:
        job = _jobs.get(job_id)
        if not job or job.status == "cancelled":
            return
        box, url = job.box, job.url
        bearer = (job.meta or {}).get("_api_key") or (job.meta or {}).get("_hf_token") or None
        subdir, filename = job.subdir, job.filename

    cfg_path = Path(__file__).resolve().parents[2] / "config.yaml"
    cfg = _yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    inst = _inst.by_id(cfg, box)
    if not inst:
        raise RuntimeError(f"no such box: {box}")

    def _progress(done: int, total: int) -> None:
        with _lock:
            j = _jobs.get(job_id)
            if j:
                j.bytes_done = done
                if total:
                    j.bytes_total = total
                _save_state()

    def _cancelled() -> bool:
        with _lock:
            j = _jobs.get(job_id)
            return bool(j and j.status == "cancelled")

    res = _rdl.download(
        inst, url=url, subdir=subdir, filename=filename, bearer=bearer,
        expected_bytes=int((job.meta or {}).get("expected_bytes") or 0),
        progress=_progress, cancelled=_cancelled,
    )
    with _lock:
        j = _jobs.get(job_id)
        if j:
            j.dest = res.get("dest") or j.dest
            j.bytes_done = j.bytes_total = int(res.get("bytes") or 0)
            j.meta["sha256"] = res.get("sha256") or ""
    # Prove the box's engine can actually see it now — a download the engine
    # cannot find is a failure, not a success with a footnote.
    mtype = {"checkpoints": "checkpoints", "loras": "loras", "vae": "vae",
             "clip": "clip", "upscale_models": "upscale_models"}.get(
                 subdir.split("/", 1)[0].split("\\", 1)[0])
    if mtype and inst.get("url"):
        if not _rdl.verify_visible(inst["url"], mtype, filename):
            where = ("the agent's models_root on that box (forge-agent.json)"
                     if inst.get("agent") else
                     "the box's models_root / model_subdirs in The Outposts")
            raise RuntimeError(
                f"downloaded, but {box}'s engine does not list it — its model "
                f"paths do not cover {subdir}. Check {where}.")


def _run_job(job_id: str) -> None:
    with _lock:
        job = _jobs.get(job_id)
        if not job or job.status == "cancelled":
            return
        dest = Path(job.dest)
        url = job.url
        source = job.source
        api_key = (job.meta or {}).get("_api_key") or ""
        hf_token = (job.meta or {}).get("_hf_token") or ""
        repo_id = (job.meta or {}).get("repo_id")
        repo_file = (job.meta or {}).get("repo_file")

    try:
        if job.box:
            _run_remote_job(job_id)
        elif source == "huggingface" and repo_id and repo_file:
            _download_hf(job_id, repo_id, repo_file, dest, hf_token)
        elif source == "local":
            _move_local(job_id, Path(url), dest)
        else:
            _download_range(job_id, url, dest, bearer=api_key or hf_token or None)
        with _lock:
            job = _jobs[job_id]
            if job.status not in ("cancelled", "paused"):
                job.status = "done"
                job.finished_at = time.time()
                # strip secrets from persisted meta
                if job.meta:
                    job.meta.pop("_api_key", None)
                    job.meta.pop("_hf_token", None)
        # Safety net: a Krea 2 model that still ended up in checkpoints/ is invisible
        # to ComfyUI. Read its header and move it to diffusion_models/.
        if not job.box:
            try:
                from prompt_factory.downloads import krea2 as _krea2

                moved = _krea2.reroute_after_download(dest)
                if moved is not None:
                    with _lock:
                        job = _jobs[job_id]
                        job.dest = str(moved)
                        job.subdir = _krea2.KREA2_SUBDIR
                        job.meta = {**(job.meta or {}),
                                    "rerouted": "Krea 2 model moved from checkpoints/ to diffusion_models/"}
                        _save_state()
            except Exception:
                pass
            from prompt_factory.civitai_box import keeper as _civitai

            _civitai.look_again()       # the CivitAI box finds the new file now, without a restart
        # Best-effort auto-refresh (outline §4) — load local config if present
        try:
            from prompt_factory.config import load_config

            cfg = load_config()
            post_download_refresh(cfg)
        except Exception:
            pass
        # A new model family member (Anima): check what it still needs and offer it.
        try:
            from prompt_factory.config import load_config
            from prompt_factory.requirement_offers import note_download

            if not job.box:
                note_download(load_config(), job)
        except Exception:
            pass
    except Exception as e:
        with _lock:
            job = _jobs[job_id]
            # pause/cancel raise out of the transfer loop — keep their status,
            # don't overwrite with "error"
            if job.status not in ("cancelled", "paused"):
                job.status = "error"
                job.error = str(e)[:500]
                job.finished_at = time.time()
            if job.meta:
                job.meta.pop("_api_key", None)
                job.meta.pop("_hf_token", None)


def _move_local(job_id: str, src: Path, dest: Path) -> None:
    """Summon from this PC: MOVE a model file the user downloaded into the models
    folder. Same drive: one rename, instant. Another drive: copied in pieces with
    progress (cancel works), checked, and only then the original is deleted."""
    import os
    import shutil

    if not src.is_file():
        raise RuntimeError(f"the file is gone: {src}")
    size = src.stat().st_size
    _update_progress(job_id, 0, size)
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        same_drive = os.stat(src).st_dev == os.stat(dest.parent).st_dev
    except OSError:
        same_drive = False
    if same_drive:
        os.replace(src, dest)
        _update_progress(job_id, size, size)
        return
    partial = dest.with_suffix(dest.suffix + ".partial")
    done = 0
    try:
        with src.open("rb") as fin, partial.open("wb") as fout:
            while True:
                with _lock:
                    st = _jobs[job_id].status if _jobs.get(job_id) else None
                    if st in ("cancelled", "paused"):
                        raise RuntimeError("cancelled")
                buf = fin.read(8 * 1024 * 1024)
                if not buf:
                    break
                fout.write(buf)
                done += len(buf)
                _update_progress(job_id, done, size)
            fout.flush()
            os.fsync(fout.fileno())
    except BaseException:
        partial.unlink(missing_ok=True)       # the original is untouched
        raise
    if partial.stat().st_size != size:
        partial.unlink(missing_ok=True)
        raise RuntimeError("the copy is not complete; the original was left in place")
    partial.replace(dest)
    try:
        shutil.copystat(src, dest)
    except OSError:
        pass
    try:
        src.unlink()
    except OSError as e:
        with _lock:
            job = _jobs.get(job_id)
            if job:
                job.meta = {**(job.meta or {}), "note": f"copied; the original could not be deleted ({e})"}
    _update_progress(job_id, size, size)


def _update_progress(job_id: str, done: int, total: int) -> None:
    with _lock:
        job = _jobs.get(job_id)
        if not job:
            return
        job.bytes_done = done
        job.bytes_total = total


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Surface 3xx as HTTPError so we can re-request without the auth header."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: N802
        return None


def _open_no_auth_leak(url: str, headers: dict, *, bearer: str | None, timeout: int):
    """GET with manual redirect handling.

    CivitAI answers the keyed request with a redirect to S3/R2 presigned
    storage. urllib would forward the ``Authorization: Bearer`` header to the
    storage host, which rejects it ("Missing x-amz-content-sha256"). So: send
    the bearer ONLY on the first hop, follow redirects ourselves without it.
    Range headers stay on every hop (storage supports resume).
    """
    opener = urllib.request.build_opener(_NoRedirect)
    cur = url
    send_auth = bool(bearer)
    for _ in range(8):
        h = dict(headers)
        if send_auth:
            h["Authorization"] = f"Bearer {bearer}"
        req = urllib.request.Request(cur, headers=h, method="GET")
        try:
            return opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 307, 308):
                loc = e.headers.get("Location")
                if not loc:
                    raise
                from urllib.parse import urljoin

                cur = urljoin(cur, loc)
                send_auth = False  # presigned URL — never leak the key onward
                continue
            raise
    raise RuntimeError("too many redirects")


def _download_range(
    job_id: str,
    url: str,
    dest: Path,
    *,
    bearer: str | None = None,
    chunk: int = 1024 * 1024,
) -> None:
    """HTTP download with Range resume into dest.partial → dest."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_suffix(dest.suffix + ".partial")
    existing = partial.stat().st_size if partial.is_file() else 0

    headers = {"User-Agent": "PromptFactory/0.4"}
    if existing > 0:
        headers["Range"] = f"bytes={existing}-"

    try:
        resp = _open_no_auth_leak(url, headers, bearer=bearer, timeout=120)
    except urllib.error.HTTPError as e:
        if e.code == 416 and existing > 0:
            # already complete
            if partial.is_file():
                partial.replace(dest)
            return
        raise RuntimeError(f"HTTP {e.code}: {e.read()[:200]}") from e

    # Content-Range: bytes start-end/total
    total = existing
    cr = resp.headers.get("Content-Range")
    cl = resp.headers.get("Content-Length")
    if cr and "/" in cr:
        try:
            total = int(cr.rsplit("/", 1)[-1])
        except Exception:
            total = existing + int(cl or 0)
    elif cl:
        total = existing + int(cl) if existing and resp.status == 206 else int(cl)

    mode = "ab" if existing and resp.status == 206 else "wb"
    if mode == "wb":
        existing = 0
        total = int(cl or 0)

    done = existing
    with open(partial, mode) as f:
        while True:
            with _lock:
                st = _jobs[job_id].status if _jobs.get(job_id) else None
                if st in ("cancelled", "paused"):
                    raise RuntimeError(st)
            buf = resp.read(chunk)
            if not buf:
                break
            f.write(buf)
            done += len(buf)
            _update_progress(job_id, done, total or done)

    if total and done < total * 0.99:
        raise RuntimeError(f"incomplete download {done}/{total}")
    partial.replace(dest)
    _update_progress(job_id, done, done)


def _download_hf(job_id: str, repo_id: str, repo_file: str, dest: Path, token: str | None) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        from huggingface_hub import hf_hub_download  # type: ignore

        path = hf_hub_download(
            repo_id=repo_id,
            filename=repo_file,
            token=token or None,
            local_dir=str(dest.parent),
            local_dir_use_symlinks=False,
            resume_download=True,
        )
        p = Path(path)
        if p.resolve() != dest.resolve():
            # move/rename into exact dest name if needed
            if p.is_file():
                if dest.exists():
                    dest.unlink()
                p.replace(dest)
        size = dest.stat().st_size if dest.is_file() else 0
        _update_progress(job_id, size, size)
        return
    except ImportError:
        pass
    # Fallback: construct resolve URL
    url = f"https://huggingface.co/{repo_id}/resolve/main/{repo_file}"
    _download_range(job_id, url, dest, bearer=token)


def cancel_job(job_id: str) -> bool:
    with _lock:
        job = _jobs.get(job_id)
        if not job:
            return False
        if job.status in ("done", "error"):
            return False
        job.status = "cancelled"
        job.finished_at = time.time()
        if job_id in _queue:
            _queue.remove(job_id)
        _save_state()
        return True


def pause_job(job_id: str) -> bool:
    """Stop the transfer but keep the .partial file — resume continues via Range."""
    with _lock:
        job = _jobs.get(job_id)
        if not job or job.status not in ("queued", "running"):
            return False
        job.status = "paused"
        if job_id in _queue:
            _queue.remove(job_id)
        _save_state()
        return True


def resume_job(
    job_id: str,
    *,
    api_key: str | None = None,
    hf_token: str | None = None,
) -> bool:
    """Re-queue a paused/cancelled/errored job. Secrets are stripped when a job
    stops, so the endpoint passes fresh keys back in."""
    with _lock:
        job = _jobs.get(job_id)
        if not job or job.status not in ("paused", "cancelled", "error"):
            return False
        job.status = "queued"
        job.error = None
        job.finished_at = None
        job.meta = dict(job.meta or {})
        if api_key:
            job.meta["_api_key"] = api_key
        if hf_token:
            job.meta["_hf_token"] = hf_token
        if job_id not in _queue:
            _queue.append(job_id)
        _save_state()
        _ensure_workers()
        return True


def guess_filename_from_url(url: str) -> str:
    path = unquote(urlparse(url).path)
    name = Path(path).name
    if name and "." in name:
        return name
    return "download.bin"


def record_external(*, source: str, filename: str, subdir: str, dest: str, size: int, status: str = "done",
                    family: str | None = None, error: str | None = None) -> DownloadJob:
    """Add a finished (or failed) item that did not come through the queue, e.g. an upload, to the history."""
    jid = str(uuid.uuid4())[:12]
    job = DownloadJob(
        id=jid, source=source, url="", dest=str(dest), filename=filename, subdir=subdir, status=status,
        bytes_done=size if status == "done" else 0, bytes_total=size, error=error, family=family,
        finished_at=time.time(), meta={"external": True})
    with _lock:
        _jobs[jid] = job
        _save_state()
    return job


def post_download_refresh(
    cfg: dict[str, Any],
    *,
    scan_pf: bool = True,
    refresh_comfy: bool = True,
) -> dict[str, Any]:
    """Auto-refresh PF SQLite scan + best-effort Comfy object_info cache bust."""
    out: dict[str, Any] = {}
    if scan_pf:
        try:
            from prompt_factory.config import db_path
            from prompt_factory.db.connection import ensure_db
            from prompt_factory.scan.models_scanner import scan_models

            conn = ensure_db(db_path(cfg), cfg.get("asset_categories"))
            report = scan_models(
                conn,
                cfg=cfg,
                watch_dirs=(cfg.get("scan") or {}).get("watch_dirs"),
                base_model_hints=(cfg.get("scan") or {}).get("base_model_hints"),
            )
            conn.close()
            out["scan"] = report.summary() if hasattr(report, "summary") else str(report)
        except Exception as e:
            out["scan_error"] = str(e)
    if refresh_comfy:
        try:
            from prompt_factory.comfy.client import ComfyClient

            url = (cfg.get("paths") or {}).get("comfy_url", "http://127.0.0.1:8188")
            c = ComfyClient(url)
            if c.alive():
                # object_info forces model list rebuild on many builds
                requests_get = __import__("requests").get
                r = requests_get(f"{c.base_url}/object_info", timeout=10)
                out["comfy_object_info"] = r.status_code
                # free memory optional
                try:
                    requests_get(f"{c.base_url}/free", timeout=5)
                except Exception:
                    pass
            else:
                out["comfy"] = "offline"
        except Exception as e:
            out["comfy_error"] = str(e)
    return out


# Load persisted queue on import
_load_state()
