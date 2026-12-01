#!/usr/bin/env python3
"""The Forge - render box agent.

Run this on a machine that has a ComfyUI and a GPU. It makes ONE outbound
connection to the Forge and holds it open. The Forge can then drive that
ComfyUI as if it were on the same LAN.

Outbound is the point. The box needs:
  * no open port
  * no port forwarding
  * no SSH
  * no fixed address

The connection is encrypted by whatever carries it. Dial an https:// address
and it is TLS with a real certificate. Dial a Tailscale address and it is
WireGuard. On top of that the agent proves who it is with a token it got once,
by redeeming a one-shot pairing code from the Forge's Vault.

Two commands:

    python forge_agent.py pair --server https://sf.example.com \
                              --code ABCD-EFGH-JKLM --name box2
    python forge_agent.py run

Needs: requests, websocket-client   (pip install requests websocket-client)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import queue
import random
import re
import shutil
import struct
import sys
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

try:
    import requests
except ImportError:                                     # pragma: no cover
    sys.exit("missing dependency: pip install requests")
try:
    import websocket                                    # websocket-client
except ImportError:                                     # pragma: no cover
    sys.exit("missing dependency: pip install websocket-client")

VERSION = "1.0.0"

# -- the wire protocol, identical to prompt_factory/agents/hub.py ------
REQ_HEAD, REQ_BODY, REQ_END = 0x01, 0x02, 0x03
RES_HEAD, RES_BODY, RES_END = 0x04, 0x05, 0x06
ERR, REQ_ABORT = 0x07, 0x08
WS_OPEN, WS_TEXT, WS_BIN, WS_CLOSE = 0x10, 0x11, 0x12, 0x13
HELLO, NOTE, PING, PONG = 0x40, 0x41, 0x50, 0x51

_HEADER = struct.Struct(">BI")

CHUNK = 256 * 1024
PING_EVERY = 25.0
# Headers that describe one hop and must not be copied to the next.
HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade", "host", "content-length",
}


def pack(kind: int, rid: int, payload: bytes = b"") -> bytes:
    return _HEADER.pack(kind, rid) + payload


def unpack(frame: bytes) -> tuple[int, int, bytes]:
    kind, rid = _HEADER.unpack_from(frame, 0)
    return kind, rid, frame[_HEADER.size:]


def log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


# -- config ----------------------------------------------------------
def config_path() -> Path:
    """Beside the script, unless FORGE_AGENT_CONFIG says otherwise.

    Beside the script is what a person expects when they copied one file onto
    a box; the env var is for service installs that keep code and state apart.
    """
    env = os.environ.get("FORGE_AGENT_CONFIG")
    if env:
        return Path(env).expanduser()
    return Path(__file__).resolve().parent / "forge-agent.json"


def load_config() -> dict[str, Any]:
    p = config_path()
    if not p.is_file():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:                              # noqa: BLE001
        sys.exit(f"config at {p} is not readable JSON: {e}")


def save_config(cfg: dict[str, Any]) -> None:
    p = config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(p, 0o600)      # the token lives here
    except Exception:           # noqa: BLE001
        pass                    # Windows: file ACLs already follow the user


def link_url(server: str, agent_id: str) -> str:
    u = urlparse(server.rstrip("/"))
    scheme = "wss" if u.scheme == "https" else "ws"
    return urlunparse((scheme, u.netloc, u.path.rstrip("/") + "/api/agent/link",
                       "", f"id={agent_id}", ""))


# -- what this box is ------------------------------------------------
def describe_box(comfy_url: str, timeout: float = 8.0) -> dict[str, Any]:
    """Ask the local ComfyUI what GPU it has. Best effort - never fatal."""
    out = {"gpu": "", "vram_gb": 0.0, "arch": ""}
    try:
        r = requests.get(comfy_url.rstrip("/") + "/system_stats", timeout=timeout)
        r.raise_for_status()
        devs = (r.json() or {}).get("devices") or []
        if not devs:
            return out
        d = devs[0]
        name = str(d.get("name") or "")
        # ComfyUI says "cuda:0 <GPU NAME> : native" - keep the human part.
        m = re.match(r"^\s*\w+:\d+\s+(.*?)\s*:\s*\w+\s*$", name)
        gpu = m.group(1) if m else name
        low = gpu.lower()
        arch = "cuda" if ("nvidia" in low or "geforce" in low or "rtx" in low) else (
            "rocm" if ("amd" in low or "radeon" in low) else str(d.get("type") or "")
        )
        out.update(gpu=gpu, vram_gb=round((d.get("vram_total") or 0) / 1024 ** 3, 1),
                   arch=arch)
    except Exception:                                   # noqa: BLE001
        pass
    return out


# -- fetching models onto this box -----------------------------------
# The Forge asks for these over the same link, on paths under /__agent__/.
# They never reach ComfyUI. This is what replaces "ssh in and run curl":
# no SSH server, no keys, no shell, and it works on Windows boxes too.
AGENT_PREFIX = "/__agent__/"

# Where a ComfyUI usually keeps its models, tried only when the box was set up
# without --models. A guess is offered, never forced: if none of these exist
# the agent says so instead of inventing a folder.
_MODEL_ROOT_GUESSES = (
    "~/ComfyUI/models", "~/comfy/ComfyUI/models", "/opt/ComfyUI/models",
    "C:/ComfyUI/models", "C:/ComfyUI_windows_portable/ComfyUI/models",
)

_DL_CHUNK = 1024 * 1024
_DL_ATTEMPTS = 6            # each attempt resumes where the last one stopped


def guess_models_root() -> str:
    for cand in _MODEL_ROOT_GUESSES:
        p = Path(cand).expanduser()
        if p.is_dir():
            return str(p)
    return ""


def safe_dest(root: str, subdir: str, filename: str,
              subdir_map: dict[str, str] | None = None) -> Path:
    """Work out where a file goes, and refuse anything that escapes the root.

    The Forge is trusted, but "trusted" is not a reason to let a path with
    .. in it write outside the models folder. One bad name should not be able
    to overwrite a system file on someone else's machine.
    """
    if not root:
        raise ValueError("this box has no models folder set - "
                         "run `pair --models /path/to/ComfyUI/models`")
    parts = [p for p in str(subdir or "").replace("\\", "/").split("/") if p]
    if parts and subdir_map:
        mapped = subdir_map.get(parts[0])
        if mapped:
            parts[0] = str(mapped).strip("/")
    name = re.sub(r'[<>:"|?*]', "_", str(filename or "")).strip()
    name = os.path.basename(name) or "download.bin"
    base = Path(root).expanduser().resolve()
    dest = (base.joinpath(*parts) / name).resolve()
    if base not in dest.parents:
        raise ValueError(f"refusing to write outside the models folder: {dest}")
    return dest


class Fetch:
    """One model download, running on this box."""

    def __init__(self, job_id: str, url: str, dest: Path, expected: int) -> None:
        self.id = job_id
        self.url = url
        self.dest = dest
        self.part = dest.with_name(dest.name + ".part")
        self.expected = int(expected or 0)
        self.total = int(expected or 0)
        self.done = 0
        self.status = "queued"          # queued | running | done | error | cancelled
        self.error = ""
        self.sha256 = ""
        self.cancel = threading.Event()

    def as_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.id, "status": self.status, "error": self.error,
            "bytes_done": self.done, "bytes_total": self.total,
            "dest": str(self.dest), "sha256": self.sha256,
        }


class Fetcher:
    """Downloads models straight onto this box, with resume."""

    def __init__(self, root: str, subdir_map: dict[str, str] | None = None) -> None:
        self.root = root
        self.subdir_map = subdir_map or {}
        self.jobs: dict[str, Fetch] = {}
        self.lock = threading.Lock()
        self._n = 0

    def info(self) -> dict[str, Any]:
        free = 0.0
        try:
            if self.root:
                free = shutil.disk_usage(str(Path(self.root).expanduser())).free / 1024 ** 3
        except Exception:                               # noqa: BLE001
            free = 0.0
        return {
            "models_root": self.root,
            "models_root_exists": bool(self.root) and Path(self.root).expanduser().is_dir(),
            "model_subdirs": self.subdir_map,
            "free_gb": round(free, 1),
            "os": "posix" if os.name == "posix" else "nt",
            "agent_version": VERSION,
        }

    def start(self, body: dict[str, Any]) -> dict[str, Any]:
        dest = safe_dest(self.root, body.get("subdir") or "",
                         body.get("filename") or "", self.subdir_map)
        expected = int(body.get("expected_bytes") or 0)

        # Already here and the right size? Then this is a no-op, not a
        # four-hour re-download.
        if dest.is_file() and (not expected or dest.stat().st_size == expected):
            f = Fetch("skip", str(body.get("url") or ""), dest, expected)
            f.status, f.done = "done", dest.stat().st_size
            f.total = f.done
            return {**f.as_dict(), "skipped": True}

        if expected:
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                free = shutil.disk_usage(str(dest.parent)).free
                have = self.part_size(dest)
                if free + have < expected + 1024 ** 3:      # 1 GB headroom
                    raise RuntimeError(
                        f"only {free / 1024 ** 3:.1f} GB free on this box, "
                        f"this needs about {expected / 1024 ** 3 + 1:.1f} GB")
            except OSError as e:
                raise RuntimeError(f"cannot use {dest.parent}: {e}") from e

        with self.lock:
            self._n += 1
            job_id = f"dl{self._n}-{int(time.time())}"
            job = Fetch(job_id, str(body.get("url") or ""), dest, expected)
            self.jobs[job_id] = job
        threading.Thread(target=self._run, args=(job, body.get("bearer") or ""),
                         daemon=True, name=f"fetch-{job_id}").start()
        return job.as_dict()

    @staticmethod
    def part_size(dest: Path) -> int:
        p = dest.with_name(dest.name + ".part")
        try:
            return p.stat().st_size
        except OSError:
            return 0

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self.lock:
            job = self.jobs.get(job_id)
        return job.as_dict() if job else None

    def stop(self, job_id: str) -> dict[str, Any] | None:
        with self.lock:
            job = self.jobs.get(job_id)
        if not job:
            return None
        job.cancel.set()
        return job.as_dict()

    def _run(self, job: Fetch, bearer: str) -> None:
        job.status = "running"
        headers_base = {"Authorization": f"Bearer {bearer}"} if bearer else {}
        try:
            job.dest.parent.mkdir(parents=True, exist_ok=True)
            for attempt in range(1, _DL_ATTEMPTS + 1):
                if job.cancel.is_set():
                    break
                try:
                    self._attempt(job, headers_base)
                    break
                except Exception as e:                  # noqa: BLE001
                    if job.cancel.is_set():
                        break
                    if attempt >= _DL_ATTEMPTS:
                        raise
                    # The .part stays, so the next attempt resumes instead of
                    # starting a multi-gigabyte file again from zero.
                    log(f"{job.id}: {e} - retrying ({attempt}/{_DL_ATTEMPTS})")
                    time.sleep(min(5 * attempt, 30))

            if job.cancel.is_set():
                job.status = "cancelled"
                job.part.unlink(missing_ok=True)
                return

            size = job.part.stat().st_size if job.part.is_file() else 0
            if size <= 0:
                raise RuntimeError("nothing was downloaded")
            if job.expected and size != job.expected:
                raise RuntimeError(
                    f"size mismatch: got {size} bytes, the source said "
                    f"{job.expected} - the part file is kept so a retry resumes")

            job.sha256 = self._sha256(job.part)
            job.part.replace(job.dest)                  # atomic on both OSes
            job.done = job.total = size
            job.status = "done"
            log(f"{job.id}: fetched {job.dest} ({size / 1024 ** 3:.2f} GB)")
        except Exception as e:                          # noqa: BLE001
            job.status = "error"
            job.error = str(e)
            log(f"{job.id}: FAILED {e}")

    def _attempt(self, job: Fetch, headers_base: dict[str, str]) -> None:
        pos = job.part.stat().st_size if job.part.is_file() else 0
        headers = dict(headers_base)
        if pos:
            headers["Range"] = f"bytes={pos}-"
        r = requests.get(job.url, headers=headers, stream=True,
                         timeout=(20, 120), allow_redirects=True)
        if pos and r.status_code == 200:
            pos = 0                     # the source ignored Range: start over
        elif r.status_code not in (200, 206):
            r.close()
            raise RuntimeError(f"source answered {r.status_code}")

        length = int(r.headers.get("content-length") or 0)
        if length:
            job.total = pos + length
        elif job.expected:
            job.total = job.expected

        job.done = pos
        mode = "ab" if pos else "wb"
        try:
            with job.part.open(mode) as fh:
                for chunk in r.iter_content(_DL_CHUNK):
                    if job.cancel.is_set():
                        return
                    if not chunk:
                        continue
                    fh.write(chunk)
                    job.done += len(chunk)
        finally:
            r.close()

        if job.total and job.done < job.total:
            raise RuntimeError(f"connection ended early at {job.done}/{job.total}")

    @staticmethod
    def _sha256(path: Path) -> str:
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for block in iter(lambda: fh.read(4 * 1024 * 1024), b""):
                h.update(block)
        return h.hexdigest()


# -- the agent -------------------------------------------------------
class Agent:
    def __init__(self, cfg: dict[str, Any]) -> None:
        self.cfg = cfg
        self.server = str(cfg.get("server") or "").rstrip("/")
        self.agent_id = str(cfg.get("agent_id") or "")
        self.token = str(cfg.get("token") or "")
        self.comfy = str(cfg.get("comfy_url") or "http://127.0.0.1:8188").rstrip("/")
        self.name = str(cfg.get("name") or self.agent_id)
        self.features = list(cfg.get("features") or [])
        self.verify_tls = bool(cfg.get("verify_tls", True))
        self.fetcher = Fetcher(str(cfg.get("models_root") or ""),
                               dict(cfg.get("model_subdirs") or {}))
        self.ws: Any = None
        self.out: queue.Queue = queue.Queue()
        self.stop = threading.Event()
        self.reqs: dict[int, dict[str, Any]] = {}
        self.req_lock = threading.Lock()
        self.sockets: dict[int, queue.Queue] = {}
        self.sock_lock = threading.Lock()

    # -- frame plumbing ----------------------------------------------
    def send(self, kind: int, rid: int, payload: bytes = b"") -> None:
        self.out.put(pack(kind, rid, payload))

    def send_json(self, kind: int, rid: int, obj: Any) -> None:
        self.send(kind, rid, json.dumps(obj).encode("utf-8"))

    def _sender(self) -> None:
        """One thread owns the socket for writing.

        websocket-client is not safe to write from two threads: interleaved
        frames arrive corrupt and the server drops the link.
        """
        while not self.stop.is_set():
            try:
                frame = self.out.get(timeout=0.5)
            except queue.Empty:
                continue
            if frame is None:
                return
            try:
                self.ws.send(frame, websocket.ABNF.OPCODE_BINARY)
            except Exception as e:                      # noqa: BLE001
                log(f"send failed: {e}")
                self.stop.set()
                return

    def _pinger(self) -> None:
        while not self.stop.wait(PING_EVERY):
            self.send(PING, 0)

    # -- HTTP requests coming from the Forge -------------------------
    def _on_req_head(self, rid: int, head: dict[str, Any]) -> None:
        with self.req_lock:
            self.reqs[rid] = {"head": head, "body": bytearray(), "abort": False}

    def _on_req_body(self, rid: int, chunk: bytes) -> None:
        with self.req_lock:
            st = self.reqs.get(rid)
        if st is not None:
            st["body"].extend(chunk)

    def _on_req_end(self, rid: int) -> None:
        with self.req_lock:
            st = self.reqs.get(rid)
        if st is None:
            return
        threading.Thread(target=self._do_request, args=(rid, st),
                         daemon=True, name=f"req-{rid}").start()

    def _do_request(self, rid: int, st: dict[str, Any]) -> None:
        head = st["head"]
        method = str(head.get("method") or "GET").upper()
        path = str(head.get("path") or "/")
        headers = {k: v for k, v in (head.get("headers") or {}).items()
                   if k.lower() not in HOP_BY_HOP}
        body = bytes(st["body"])

        # Things the agent does ITSELF - fetching models onto this box. They
        # never touch ComfyUI, which is why no SSH is needed to put a model
        # on a machine the Forge cannot reach.
        if path.startswith(AGENT_PREFIX):
            self._agent_command(rid, method, path, body)
            self._drop_req(rid)
            return

        url = self.comfy + path
        try:
            r = requests.request(
                method, url, headers=headers,
                data=body if body else None,
                stream=True, timeout=(10, 600), allow_redirects=False,
            )
        except Exception as e:                          # noqa: BLE001
            self.send_json(ERR, rid, {"error": f"local ComfyUI: {e}"})
            self._drop_req(rid)
            return

        try:
            out_headers = {k: v for k, v in r.headers.items()
                           if k.lower() not in HOP_BY_HOP}
            self.send_json(RES_HEAD, rid, {"status": r.status_code,
                                           "headers": out_headers})
            for chunk in r.iter_content(CHUNK):
                if st.get("abort") or self.stop.is_set():
                    break
                if chunk:
                    self.send(RES_BODY, rid, chunk)
            self.send(RES_END, rid)
        except Exception as e:                          # noqa: BLE001
            self.send_json(ERR, rid, {"error": f"reading from ComfyUI: {e}"})
        finally:
            try:
                r.close()
            except Exception:                           # noqa: BLE001
                pass
            self._drop_req(rid)

    def _drop_req(self, rid: int) -> None:
        with self.req_lock:
            self.reqs.pop(rid, None)

    def _reply_json(self, rid: int, status: int, obj: Any) -> None:
        blob = json.dumps(obj).encode("utf-8")
        self.send_json(RES_HEAD, rid, {
            "status": status,
            "headers": {"content-type": "application/json"},
        })
        self.send(RES_BODY, rid, blob)
        self.send(RES_END, rid)

    def _agent_command(self, rid: int, method: str, path: str, body: bytes) -> None:
        """The small command surface the Forge drives directly.

        Deliberately tiny and fixed: fetch a model, ask how it is going, stop
        it, and describe this box. There is no "run this command" verb, so a
        compromised Forge cannot turn a render box into a shell.
        """
        rest = path[len(AGENT_PREFIX):].split("?", 1)[0].strip("/")
        try:
            data = json.loads(body.decode("utf-8")) if body else {}
        except Exception:                               # noqa: BLE001
            data = {}

        try:
            if rest == "info":
                self._reply_json(rid, 200, self.fetcher.info())
            elif rest == "download" and method == "POST":
                self._reply_json(rid, 200, self.fetcher.start(data))
            elif rest.startswith("download/") and rest.endswith("/cancel"):
                job = self.fetcher.stop(rest.split("/")[1])
                self._reply_json(rid, 200 if job else 404, job or {"error": "no such job"})
            elif rest.startswith("download/"):
                job = self.fetcher.get(rest.split("/")[1])
                self._reply_json(rid, 200 if job else 404, job or {"error": "no such job"})
            else:
                self._reply_json(rid, 404, {"error": f"unknown agent command: {rest}"})
        except Exception as e:                          # noqa: BLE001
            self._reply_json(rid, 400, {"error": str(e)})

    # -- a WebSocket the Forge wants through this box ----------------
    def _on_ws_open(self, rid: int, path: str) -> None:
        inbox: queue.Queue = queue.Queue()
        with self.sock_lock:
            self.sockets[rid] = inbox
        threading.Thread(target=self._run_socket, args=(rid, path, inbox),
                         daemon=True, name=f"ws-{rid}").start()

    def _run_socket(self, rid: int, path: str, inbox: queue.Queue) -> None:
        u = urlparse(self.comfy)
        scheme = "wss" if u.scheme == "https" else "ws"
        url = f"{scheme}://{u.netloc}{path}"
        sock = None
        try:
            sock = websocket.WebSocket()
            sock.settimeout(0.25)
            sock.connect(url, timeout=10)
        except Exception as e:                          # noqa: BLE001
            self.send_json(ERR, rid, {"error": f"ComfyUI socket: {e}"})
            self._drop_socket(rid)
            return

        def pump_out() -> None:
            """Frames from the Forge -> the local ComfyUI socket."""
            while not self.stop.is_set():
                item = inbox.get()
                if item is None:
                    return
                kind, payload = item
                try:
                    if kind == WS_TEXT:
                        sock.send(payload.decode("utf-8", "replace"))
                    else:
                        sock.send(payload, websocket.ABNF.OPCODE_BINARY)
                except Exception:                       # noqa: BLE001
                    return

        threading.Thread(target=pump_out, daemon=True, name=f"ws-out-{rid}").start()
        try:
            while not self.stop.is_set():
                try:
                    raw = sock.recv()
                except websocket.WebSocketTimeoutException:
                    continue
                except Exception:                       # noqa: BLE001
                    break
                if raw is None or raw == "":
                    continue
                if isinstance(raw, (bytes, bytearray)):
                    self.send(WS_BIN, rid, bytes(raw))
                else:
                    self.send(WS_TEXT, rid, raw.encode("utf-8"))
        finally:
            inbox.put(None)
            try:
                sock.close()
            except Exception:                           # noqa: BLE001
                pass
            self.send(WS_CLOSE, rid)
            self._drop_socket(rid)

    def _drop_socket(self, rid: int) -> None:
        with self.sock_lock:
            self.sockets.pop(rid, None)

    # -- one connection ----------------------------------------------
    def session(self) -> str:
        """Connect, serve until the link dies, return why it ended."""
        url = link_url(self.server, self.agent_id)
        sslopt = None if self.verify_tls else {"cert_reqs": 0}
        self.ws = websocket.WebSocket(sslopt=sslopt)
        self.ws.connect(url, timeout=20,
                        header=[f"Authorization: Bearer {self.token}"])
        self.ws.settimeout(1.0)
        self.stop = threading.Event()
        self.out = queue.Queue()

        threading.Thread(target=self._sender, daemon=True, name="sender").start()
        threading.Thread(target=self._pinger, daemon=True, name="pinger").start()

        box = describe_box(self.comfy)
        self.send_json(HELLO, 0, {
            "name": self.name,
            "version": VERSION,
            "os": "posix" if os.name == "posix" else "nt",
            "comfy_url": self.comfy,
            "features": self.features,
            # The Vault shows this, so an unset models folder is visible
            # BEFORE someone queues a four-hour download that cannot land.
            **self.fetcher.info(),
            **box,
        })
        log(f"linked to {self.server} as '{self.name}' "
            f"({box.get('gpu') or 'GPU unknown'})")

        try:
            while not self.stop.is_set():
                try:
                    raw = self.ws.recv()
                except websocket.WebSocketTimeoutException:
                    continue
                if raw is None or raw == "":
                    continue
                if isinstance(raw, str):
                    raw = raw.encode("utf-8")
                if len(raw) < _HEADER.size:
                    continue
                kind, rid, payload = unpack(bytes(raw))
                self._dispatch(kind, rid, payload)
        except websocket.WebSocketConnectionClosedException:
            return "the Forge closed the link"
        except Exception as e:                          # noqa: BLE001
            return f"link error: {e}"
        finally:
            self.shutdown()
        return "stopped"

    def _dispatch(self, kind: int, rid: int, payload: bytes) -> None:
        if kind == REQ_HEAD:
            try:
                self._on_req_head(rid, json.loads(payload.decode("utf-8")))
            except Exception as e:                      # noqa: BLE001
                self.send_json(ERR, rid, {"error": f"bad request head: {e}"})
        elif kind == REQ_BODY:
            self._on_req_body(rid, payload)
        elif kind == REQ_END:
            self._on_req_end(rid)
        elif kind == REQ_ABORT:
            with self.req_lock:
                st = self.reqs.get(rid)
            if st is not None:
                st["abort"] = True
        elif kind == WS_OPEN:
            try:
                self._on_ws_open(rid, str(json.loads(payload.decode("utf-8")).get("path") or "/ws"))
            except Exception as e:                      # noqa: BLE001
                self.send_json(ERR, rid, {"error": f"bad socket open: {e}"})
        elif kind in (WS_TEXT, WS_BIN):
            with self.sock_lock:
                inbox = self.sockets.get(rid)
            if inbox is not None:
                inbox.put((kind, payload))
        elif kind == WS_CLOSE:
            with self.sock_lock:
                inbox = self.sockets.get(rid)
            if inbox is not None:
                inbox.put(None)
        elif kind == PING:
            self.send(PONG, rid)
        # PONG needs no action: receiving anything at all proves the link lives.

    def shutdown(self) -> None:
        self.stop.set()
        with self.sock_lock:
            for inbox in self.sockets.values():
                inbox.put(None)
            self.sockets.clear()
        with self.req_lock:
            self.reqs.clear()
        try:
            self.ws.close()
        except Exception:                               # noqa: BLE001
            pass

    def run_forever(self) -> None:
        """Reconnect for ever, except when the Forge says the token is dead."""
        delay = 2.0
        while True:
            try:
                why = self.session()
                log(f"link ended: {why}")
                delay = 2.0
            except websocket.WebSocketBadStatusException as e:
                log(f"the Forge refused the connection: {e}")
            except Exception as e:                      # noqa: BLE001
                text = str(e)
                if "4401" in text or "rejected" in text.lower():
                    sys.exit("this box is not paired any more - run `pair` again")
                log(f"cannot reach the Forge: {e}")
            # Jitter, so a Forge restart does not get every box at once.
            wait = min(delay, 60.0) * (0.8 + 0.4 * random.random())
            log(f"retrying in {wait:.0f}s")
            time.sleep(wait)
            delay = min(delay * 2, 60.0)


# -- commands --------------------------------------------------------
def cmd_pair(args: argparse.Namespace) -> None:
    server = args.server.rstrip("/")
    if "://" not in server:
        server = "https://" + server
    payload = {
        "code": args.code.strip().upper(),
        "name": args.name,
        "os": "posix" if os.name == "posix" else "nt",
        "note": args.note or "",
    }
    r = requests.post(server + "/api/agent/pair", json=payload,
                      timeout=30, verify=not args.insecure)
    if r.status_code != 200:
        detail = ""
        try:
            detail = r.json().get("detail") or r.text[:200]
        except Exception:                               # noqa: BLE001
            detail = r.text[:200]
        sys.exit(f"pairing failed ({r.status_code}): {detail}")
    got = r.json()

    cfg = load_config()
    models = (args.models or cfg.get("models_root") or "").strip()
    guessed = False
    if not models:
        models = guess_models_root()
        guessed = bool(models)
    cfg.update({
        "server": server,
        "agent_id": got["agent_id"],
        "token": got["token"],
        "name": args.name,
        "comfy_url": (args.comfy or cfg.get("comfy_url") or "http://127.0.0.1:8188").rstrip("/"),
        "features": args.features.split(",") if args.features else cfg.get("features") or [],
        "models_root": models,
        "verify_tls": not args.insecure,
    })
    save_config(cfg)
    print(f"paired as '{got['agent_id']}'. Config: {config_path()}")
    if models and guessed:
        print(f"models folder guessed as: {models}")
        print("  if that is wrong, edit models_root in the config file.")
    elif models:
        print(f"models folder: {models}")
    else:
        print("NOTE: no models folder found. The Forge can render on this box,")
        print("      but cannot send models to it until you set one:")
        print("      re-run pair with --models /path/to/ComfyUI/models")
    print("now run:  python forge_agent.py run")


def cmd_run(args: argparse.Namespace) -> None:
    cfg = load_config()
    if not cfg.get("token") or not cfg.get("agent_id"):
        sys.exit(f"not paired yet - no token in {config_path()}. Run `pair` first.")
    if args.comfy:
        cfg["comfy_url"] = args.comfy.rstrip("/")
    agent = Agent(cfg)
    log(f"ComfyUI: {agent.comfy}   Forge: {agent.server}")
    try:
        agent.run_forever()
    except KeyboardInterrupt:
        agent.shutdown()
        log("stopped")


def cmd_status(args: argparse.Namespace) -> None:
    cfg = load_config()
    if not cfg:
        sys.exit(f"no config at {config_path()}")
    box = describe_box(str(cfg.get("comfy_url") or ""))
    print(f"config     {config_path()}")
    print(f"forge      {cfg.get('server')}")
    print(f"box name   {cfg.get('name')}  (id {cfg.get('agent_id')})")
    print(f"comfy      {cfg.get('comfy_url')}")
    print(f"paired     {'yes' if cfg.get('token') else 'NO'}")
    root = str(cfg.get("models_root") or "")
    if root:
        here = Path(root).expanduser()
        free = ""
        try:
            free = f"  ({shutil.disk_usage(str(here)).free / 1024 ** 3:.0f} GB free)"
        except Exception:                               # noqa: BLE001
            pass
        print(f"models     {root}{'' if here.is_dir() else '  [MISSING]'}{free}")
    else:
        print("models     not set - the Forge cannot send models to this box")
    print(f"gpu        {box.get('gpu') or 'not answering'}  "
          f"{box.get('vram_gb') or 0} GB  {box.get('arch') or ''}")


def main() -> None:
    ap = argparse.ArgumentParser(description="The Forge render box agent")
    ap.add_argument("--version", action="version", version=VERSION)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("pair", help="redeem a pairing code from the Forge's Vault")
    p.add_argument("--server", required=True, help="https://sf.example.com")
    p.add_argument("--code", required=True, help="the code from the Vault")
    p.add_argument("--name", required=True, help="what to call this box")
    p.add_argument("--comfy", default="", help="local ComfyUI (default http://127.0.0.1:8188)")
    p.add_argument("--models", default="",
                   help="this box's ComfyUI models folder, so the Forge can send models to it")
    p.add_argument("--features", default="", help="images,video,faceredraw,upscale,vision")
    p.add_argument("--note", default="")
    p.add_argument("--insecure", action="store_true",
                   help="skip TLS checking (only for a self-signed test server)")
    p.set_defaults(func=cmd_pair)

    p = sub.add_parser("run", help="hold the link open and serve renders")
    p.add_argument("--comfy", default="", help="override the saved ComfyUI address")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("status", help="show what this box is set up to do")
    p.set_defaults(func=cmd_status)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
