"""Manage local llama-server for Gemma E4B (evolve between rounds)."""
from __future__ import annotations

import os
import signal
import subprocess
import time
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BIN = ROOT / "bin" / "llama-server.exe"
PID_FILE = ROOT / "data" / "llama-server.pid"
LOG_FILE = ROOT / "data" / "llama-server.log"


def llm_config(cfg: dict) -> dict:
    return cfg.get("llm") or {}


def base_url(cfg: dict) -> str:
    return (llm_config(cfg).get("base_url") or "http://127.0.0.1:8088/v1").rstrip("/")


def health_url(cfg: dict) -> str:
    # OpenAI-compatible models list or root health
    bu = base_url(cfg)
    if bu.endswith("/v1"):
        return bu[: -3] + "/health"
    return bu + "/health"


def is_alive(cfg: dict, timeout: float = 2.0) -> bool:
    try:
        # try /health then /v1/models
        for url in (health_url(cfg), base_url(cfg) + "/models"):
            try:
                r = requests.get(url, timeout=timeout)
                if r.status_code < 500:
                    return True
            except requests.RequestException:
                continue
        return False
    except Exception:
        return False


def resolve_llama_server_exe(cfg: dict) -> Path | None:
    llm = llm_config(cfg)
    if llm.get("server_exe"):
        p = Path(llm["server_exe"])
        if p.is_file():
            return p
    if DEFAULT_BIN.is_file():
        return DEFAULT_BIN
    # PATH
    import shutil

    which = shutil.which("llama-server")
    if which:
        return Path(which)
    return None


def start_server(cfg: dict, *, force_restart: bool = False) -> dict[str, Any]:
    """
    Start llama-server with Gemma GGUF if not already healthy.
    Returns status dict.
    """
    if is_alive(cfg) and not force_restart:
        return {"ok": True, "status": "already_running", "url": base_url(cfg)}

    if force_restart:
        stop_server()

    exe = resolve_llama_server_exe(cfg)
    if not exe:
        return {
            "ok": False,
            "status": "missing_binary",
            "hint": "Run: python scripts/install_llama_server.py",
        }

    llm = llm_config(cfg)
    gguf = Path(llm.get("gguf_path") or "")
    if not gguf.is_file():
        return {"ok": False, "status": "missing_gguf", "path": str(gguf)}

    # port from base_url
    port = 8088
    try:
        from urllib.parse import urlparse

        raw = llm.get("base_url", "http://127.0.0.1:8088/v1")
        # strip /v1 for parse
        if raw.rstrip("/").endswith("/v1"):
            raw = raw.rstrip("/")[:-3]
        hostport = urlparse(raw if "://" in raw else "http://" + raw)
        if hostport.port:
            port = hostport.port
    except Exception:
        pass

    ngl = int(llm.get("n_gpu_layers", 99))
    ctx = int(llm.get("ctx_size", 8192))
    host = llm.get("server_host", "127.0.0.1")

    cmd = [
        str(exe),
        "-m",
        str(gguf),
        "--port",
        str(port),
        "--host",
        host,
        "-ngl",
        str(ngl),
        "-c",
        str(ctx),
        "-fa",
        "on",
    ]
    mmproj = llm.get("mmproj_path")
    if mmproj and Path(mmproj).is_file() and llm.get("enable_mmproj"):
        cmd.extend(["--mmproj", str(mmproj)])

    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    log_f = LOG_FILE.open("a", encoding="utf-8")
    log_f.write(f"\n--- start {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
    log_f.write(" ".join(cmd) + "\n")
    log_f.flush()

    creation = 0
    if os.name == "nt":
        creation = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS  # type: ignore[attr-defined]

    proc = subprocess.Popen(
        cmd,
        stdout=log_f,
        stderr=subprocess.STDOUT,
        cwd=str(exe.parent),
        creationflags=creation if os.name == "nt" else 0,
    )
    PID_FILE.write_text(str(proc.pid), encoding="ascii")

    # wait for health
    deadline = time.time() + float(llm.get("start_timeout", 120))
    while time.time() < deadline:
        if is_alive(cfg):
            return {
                "ok": True,
                "status": "started",
                "pid": proc.pid,
                "url": base_url(cfg),
                "log": str(LOG_FILE),
            }
        if proc.poll() is not None:
            return {
                "ok": False,
                "status": "exited",
                "code": proc.returncode,
                "log": str(LOG_FILE),
            }
        time.sleep(1.0)

    return {
        "ok": False,
        "status": "timeout_waiting_health",
        "pid": proc.pid,
        "log": str(LOG_FILE),
    }


def _port_from_cfg(cfg: dict | None) -> int:
    try:
        raw = llm_config(cfg or {}).get("base_url", "http://127.0.0.1:8088/v1")
        return int(raw.split("//", 1)[-1].split("/", 1)[0].rsplit(":", 1)[-1])
    except Exception:
        return 8088


def _pids_listening_on(port: int) -> list[int]:
    """Windows: PIDs LISTENING on the port (llama-server holds its port)."""
    pids: set[int] = set()
    try:
        out = subprocess.run(
            ["netstat", "-ano"], capture_output=True, text=True, timeout=10
        ).stdout
        for line in out.splitlines():
            if f":{port}" in line and "LISTENING" in line.upper():
                tail = line.split()
                if tail and tail[-1].isdigit():
                    pids.add(int(tail[-1]))
    except Exception:
        pass
    return sorted(pids)


def stop_server(cfg: dict | None = None) -> dict[str, Any]:
    """Kill the vision/evolve llama-server and VERIFY it is gone.

    The old pid-file-only version silently no-opped whenever the pid file was
    stale or missing (e.g. after a PF restart) while gemma kept hogging VRAM.
    Now we also kill whatever is actually LISTENING on the LLM port.
    """
    port = _port_from_cfg(cfg)
    killed: list[int] = []

    if PID_FILE.is_file():
        try:
            pid = int(PID_FILE.read_text(encoding="ascii").strip())
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/F", "/T"],
                    capture_output=True, text=True,
                )
            else:
                os.kill(pid, signal.SIGTERM)
            killed.append(pid)
        except Exception:
            pass
        PID_FILE.unlink(missing_ok=True)

    # Port-based fallback — catches stale/missing pid file.
    for pid in _pids_listening_on(port):
        if pid in killed or pid <= 4:
            continue
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/F", "/T"],
                    capture_output=True, text=True,
                )
            else:
                os.kill(pid, signal.SIGTERM)
            killed.append(pid)
        except Exception:
            pass

    # Verify: give the OS a moment, then confirm nothing still holds the port.
    import time as _time

    gone = False
    for _ in range(10):
        if not _pids_listening_on(port):
            gone = True
            break
        _time.sleep(0.5)
    return {
        "ok": gone,
        "status": "stopped" if killed else "not_running",
        "killed_pids": killed,
        "port": port,
        "port_free": gone,
    }


def ensure_up(cfg: dict) -> bool:
    """Start the local llama-server when a feature needs the AI and it is not
    running (Transmute, Storyboard). It is stopped again to free the graphics
    memory by the usual stop paths. An AI run another way (Ollama) is left alone."""
    if is_alive(cfg, timeout=1.0):
        return True
    llm = llm_config(cfg)
    if str(llm.get("provider") or "llama_server") != "llama_server" or resolve_llama_server_exe(cfg) is None:
        return False
    return bool(start_server(cfg).get("ok"))
