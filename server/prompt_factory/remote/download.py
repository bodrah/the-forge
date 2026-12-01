"""Download a model ONTO another box, over SSH.

The file never touches this machine: the box's own curl fetches it straight
from the source, which halves the writes and uses the box's own connection.

Reliability, in order of what actually goes wrong:
  * the box reboots mid-transfer  → curl -C - resumes; the .part name means a
    truncated file is NEVER mistaken for a finished model
  * out of disk                   → checked before starting, refused early
  * silent corruption             → final size must match the server's, and
                                    the SHA-256 is recorded (verified when the
                                    source publishes one)
  * token hygiene                 → the auth header goes over stdin into a
                                    curl config, never onto a command line,
                                    so it cannot land in ps or shell history
"""
from __future__ import annotations

import json
import posixpath
import re
import shlex
import time
from typing import Any, Callable

from prompt_factory.remote import ssh

Log = Callable[[str], None]


def _q(s: str) -> str:
    return shlex.quote(s)


def remote_dest(inst: dict[str, Any], subdir: str, filename: str) -> str:
    """Where this file belongs ON the box, honouring its own layout.

    models_root is required. model_subdirs maps PF's folder names onto the
    box's (its engine's extra_model_paths decides those); an unmapped type
    keeps PF's name.
    """
    root = str(inst.get("models_root") or "").strip().rstrip("/")
    if not root:
        raise ValueError(f"box '{inst.get('id')}' has no models_root configured")
    subdir = subdir.replace("\\", "/").strip("/")
    parts = subdir.split("/", 1)
    mapped = (inst.get("model_subdirs") or {}).get(parts[0])
    if mapped:
        parts[0] = str(mapped).strip("/")
    safe = re.sub(r'[<>:"|?*]', "_", filename).strip() or "download.bin"
    return posixpath.join(root, *parts, safe)


def free_space_gb(host: str, path: str) -> float:
    """Free gigabytes on the filesystem that holds `path`."""
    code, out = ssh.run(host, f"df -Pk {_q(path)} | tail -1", timeout=30)
    if code != 0:
        return -1.0
    try:
        return int(out.split()[3]) / 1024 / 1024
    except (IndexError, ValueError):
        return -1.0


def remote_size(host: str, path: str) -> int:
    code, out = ssh.run(host, f"stat -c %s {_q(path)} 2>/dev/null || echo -1", timeout=30)
    try:
        return int(out.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return -1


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
    """Run the whole download on the box. Blocks until done or failed."""
    # A dial-in box has no SSH and needs none: it already holds an encrypted,
    # authenticated link open, and its agent fetches the file itself.
    if inst.get("agent"):
        from prompt_factory.agents import fetch as _agent_fetch

        return _agent_fetch.download(
            inst, url=url, subdir=subdir, filename=filename, bearer=bearer,
            expected_bytes=expected_bytes, log=log, progress=progress,
            cancelled=cancelled,
        )

    host = ssh.host_of(inst)
    live = ssh.test(host)
    if not live.get("ok"):
        raise RuntimeError(f"no SSH to {inst.get('id')}: {live.get('why')}")

    dest = remote_dest(inst, subdir, filename)
    part = dest + ".part"
    ddir = posixpath.dirname(dest)
    ssh.run(host, f"mkdir -p {_q(ddir)}", timeout=30)

    # Refuse before wasting hours: is there room? (expected + 1GB headroom)
    if expected_bytes > 0:
        free = free_space_gb(host, ddir)
        need = expected_bytes / 1024**3 + 1.0
        if 0 <= free < need:
            raise RuntimeError(
                f"{inst.get('id')} has {free:.1f} GB free but this needs ~{need:.1f} GB")

    done = remote_size(host, dest)
    if done > 0 and (not expected_bytes or done == expected_bytes):
        log(f"already on {inst.get('id')}: {dest}")
        return {"ok": True, "dest": dest, "bytes": done, "skipped": True}

    # Token into a private curl config via heredoc — never on a command line,
    # so it cannot appear in ps or shell history.
    cfg_path = f"/tmp/.pf_dl_{int(time.time())}.cfg"
    header_cfg = ""
    if bearer:
        hdr = f'header = "Authorization: Bearer {bearer}"\n'
        code, out = ssh.run(
            host,
            "umask 077 && cat > " + cfg_path + " << 'PFEOF'\n" + hdr + "PFEOF\necho CFG_OK",
            timeout=30,
        )
        if "CFG_OK" not in out:
            raise RuntimeError(f"could not stage auth on the box: {out[:200]}")
        header_cfg = f"-K {cfg_path} "

    # Fire the download in the background ON the box, nohup so OUR link
    # dropping does not kill it. Progress is polled by size.
    dl_log = dest + ".log"
    # </dev/null matters: without it the backgrounded curl keeps the SSH
    # channel open (its stdin IS the channel) and the launch command never
    # returns — it worked from a shell test and hung inside the server.
    cmd = (
        f"nohup curl -L --fail --retry 5 --retry-delay 5 -C - {header_cfg}"
        f"-o {_q(part)} {_q(url)} > {_q(dl_log)} 2>&1 < /dev/null & echo PID:$!"
    )
    code, out = ssh.run(host, cmd, timeout=30)
    m = re.search(r"PID:(\d+)", out)
    if code != 0 or not m:
        raise RuntimeError(f"could not start curl on the box: {out[:200]}")
    pid = int(m.group(1))
    log(f"downloading on {inst.get('id')} (pid {pid}) → {dest}")

    stall_at, stall_since = -1, time.time()
    while True:
        if cancelled():
            ssh.run(host, f"kill {pid} 2>/dev/null; rm -f {_q(part)} {cfg_path}", timeout=30)
            raise RuntimeError("cancelled")
        time.sleep(5)
        cur = remote_size(host, part)
        alive_code, alive_out = ssh.run(host, f"kill -0 {pid} 2>/dev/null && echo UP || echo DOWN", timeout=20)
        progress(max(0, cur), expected_bytes)
        if "DOWN" in alive_out:
            break
        if cur == stall_at:
            if time.time() - stall_since > 600:
                ssh.run(host, f"kill {pid} 2>/dev/null", timeout=20)
                raise RuntimeError("stalled for 10 minutes — killed; -C - will resume on retry")
        else:
            stall_at, stall_since = cur, time.time()

    if bearer:
        ssh.run(host, f"rm -f {cfg_path}", timeout=20)

    final = remote_size(host, part)
    if final <= 0:
        code, tail = ssh.run(host, f"tail -c 400 {_q(dl_log)} 2>/dev/null", timeout=20)
        raise RuntimeError(f"nothing downloaded — curl said: {tail.strip()[:300]}")
    if expected_bytes > 0 and final != expected_bytes:
        raise RuntimeError(
            f"size mismatch: got {final} bytes, the source said {expected_bytes} — "
            f"the .part is kept so a retry resumes instead of restarting")

    # Record the hash; verified upstream when the source publishes one.
    code, out = ssh.run(host, f"sha256sum {_q(part)} | cut -d' ' -f1", timeout=600)
    sha = out.strip().splitlines()[-1] if code == 0 else ""

    code, out = ssh.run(host, f"mv {_q(part)} {_q(dest)} && rm -f {_q(dl_log)} && echo MOVED", timeout=30)
    if "MOVED" not in out:
        raise RuntimeError(f"could not finalise: {out[:200]}")
    log(f"done: {dest} ({final/1024**3:.2f} GB)")
    return {"ok": True, "dest": dest, "bytes": final, "sha256": sha}


def verify_visible(url: str, mtype: str, name: str, timeout: float = 60) -> bool:
    """After a download, does the box's ENGINE actually list the model now?

    ComfyUI rescans folders by mtime on each object_info call, so this both
    forces the rescan and proves the result. If this returns False the file
    landed somewhere the engine does not look.
    """
    from prompt_factory.remote.parity import box_models

    names = box_models(url, timeout=timeout).get(mtype) or []
    want = name.replace("\\", "/").lower()
    return any(n.lower() == want or n.lower().endswith("/" + want) for n in names)
