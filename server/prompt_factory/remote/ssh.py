"""SSH access to the other render boxes — detect, set up, verify.

Three tiers, degrading gracefully:
  1. Access already works → nothing to do.
  2. PF can install its key itself (ssh already answers with agent/other key,
     or the user accepts the automatic route) → it does, then verifies.
  3. Otherwise → GUIDED mode: show the exact commands for that platform, the
     user pastes the output back, PF reads it AND re-runs its own live test.

Never touches passwords. The paste tells us WHY something failed; the live
test tells us WHETHER it is fixed. Neither alone is enough.
"""
from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path
from typing import Any

KEY_COMMENT = "the-forge"
_SSH_DIR = Path.home() / ".ssh"
KEY_PATH = _SSH_DIR / "forge_box_ed25519"


def _run(args: list[str], timeout: float = 30, stdin: str | None = None) -> tuple[int, str]:
    """Run a command, capture everything, never raise."""
    try:
        # stdin must be explicit. Under the schtasks-launched server, the
        # inherited stdin handle is invalid, and Windows ssh.exe HANGS on it
        # instead of failing — every call "timed out" while the same command
        # worked from any real shell. DEVNULL when there is nothing to send.
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                           input=stdin,
                           stdin=(subprocess.DEVNULL if stdin is None else None),
                           encoding="utf-8", errors="replace")
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except FileNotFoundError:
        return 127, f"{args[0]}: not installed"
    except subprocess.TimeoutExpired:
        return 124, "timed out"
    except Exception as e:  # noqa: BLE001
        return 1, str(e)


def host_of(inst: dict[str, Any]) -> str:
    """The SSH host for a box: its ssh_host field, else the IP from its url."""
    h = str(inst.get("ssh_host") or "").strip()
    if h:
        return h
    m = re.match(r"https?://([^:/]+)", str(inst.get("url") or ""))
    return m.group(1) if m else ""


def have_client() -> bool:
    code, _ = _run(["ssh", "-V"], timeout=10)
    return code != 127


def key_exists() -> bool:
    return KEY_PATH.is_file() and KEY_PATH.with_suffix(".pub").is_file()


def make_key() -> tuple[bool, str]:
    """Generate the Forge's own ed25519 key, no passphrase."""
    _SSH_DIR.mkdir(parents=True, exist_ok=True)
    if key_exists():
        return True, "key already exists"
    code, out = _run(["ssh-keygen", "-t", "ed25519", "-N", "", "-C", KEY_COMMENT,
                      "-f", str(KEY_PATH)], timeout=30)
    return code == 0, out.strip()[:400]


def public_key() -> str:
    try:
        return KEY_PATH.with_suffix(".pub").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _ssh_base(host: str, *, batch: bool = True, key: bool = True) -> list[str]:
    args = ["ssh", "-o", "ConnectTimeout=6", "-o", "StrictHostKeyChecking=accept-new"]
    if batch:
        args += ["-o", "BatchMode=yes"]      # never sit on a password prompt
    if key and key_exists():
        args += ["-i", str(KEY_PATH)]
    return args + [host]


def test(host: str) -> dict[str, Any]:
    """Can we run a command on the box right now, without a password?"""
    if not host:
        return {"ok": False, "why": "no host configured"}
    if not have_client():
        return {"ok": False, "why": "no ssh client installed on this machine"}
    code, out = _run(_ssh_base(host) + ["echo FORGE_OK && uname -s || ver"], timeout=20)
    if code == 0 and "FORGE_OK" in out:
        osname = "windows" if "Windows" in out else out.replace("FORGE_OK", "").strip().lower()
        return {"ok": True, "os": osname or "unknown"}
    why = out.strip()[:300]
    if "Permission denied" in out:
        why = "the box refused every key (Permission denied) — the public key is not installed yet"
    elif "Connection refused" in out:
        why = "nothing is listening on port 22 — sshd is not running on the box"
    elif "timed out" in out or code == 124:
        why = "no answer — box off, wrong address, or a firewall"
    return {"ok": False, "why": why, "raw": out.strip()[:500]}


def remote_os(host: str) -> str:
    code, out = _run(_ssh_base(host) + ["uname -s"], timeout=15)
    if code == 0 and out.strip():
        return out.strip().splitlines()[-1].lower()
    code, out = _run(_ssh_base(host) + ["ver"], timeout=15)
    return "windows" if "Windows" in out else "unknown"


def try_auto_install(host: str) -> dict[str, Any]:
    """Install our key using whatever access already works (agent, other key).

    Only possible when ssh already authenticates somehow. If nothing works,
    the caller falls back to guided mode — we never prompt for a password.
    """
    if not key_exists():
        ok, msg = make_key()
        if not ok:
            return {"ok": False, "why": f"could not create a key: {msg}"}
    pub = public_key()
    if not pub:
        return {"ok": False, "why": "no public key to install"}

    # Does ANY existing auth work (agent, default keys)? Batch mode means a
    # password prompt fails instead of hanging.
    code, _ = _run(_ssh_base(host, key=False) + ["true"], timeout=20)
    if code != 0:
        return {"ok": False, "why": "no existing passwordless access to piggyback on"}

    script = (
        "mkdir -p ~/.ssh && chmod 700 ~/.ssh && "
        f"grep -qxF '{pub}' ~/.ssh/authorized_keys 2>/dev/null || "
        f"printf '%s\\n' '{pub}' >> ~/.ssh/authorized_keys; "
        "chmod 600 ~/.ssh/authorized_keys && echo INSTALLED"
    )
    code, out = _run(_ssh_base(host, key=False) + [script], timeout=30)
    if code == 0 and "INSTALLED" in out:
        verify = test(host)
        return {"ok": verify["ok"],
                "why": "installed and verified" if verify["ok"]
                else f"installed but the test still fails: {verify.get('why')}"}
    return {"ok": False, "why": out.strip()[:300]}


def guided_commands(host: str) -> dict[str, Any]:
    """The exact copy/paste for each platform, with our real public key baked in."""
    if not key_exists():
        make_key()
    pub = public_key()
    return {
        "public_key": pub,
        "linux_mac": (
            "mkdir -p ~/.ssh && chmod 700 ~/.ssh && "
            f"echo '{pub}' >> ~/.ssh/authorized_keys && "
            "chmod 600 ~/.ssh/authorized_keys && "
            "echo KEY-INSTALLED && ls -la ~/.ssh/authorized_keys"
        ),
        "windows_user": (
            f"Add-Content -Path \"$env:USERPROFILE\\.ssh\\authorized_keys\" -Value '{pub}'; "
            "Write-Output KEY-INSTALLED; Get-Item \"$env:USERPROFILE\\.ssh\\authorized_keys\""
        ),
        "windows_admin": (
            f"Add-Content -Path 'C:\\ProgramData\\ssh\\administrators_authorized_keys' -Value '{pub}'; "
            "icacls 'C:\\ProgramData\\ssh\\administrators_authorized_keys' /inheritance:r "
            "/grant 'Administrators:F' /grant 'SYSTEM:F'; Write-Output KEY-INSTALLED"
        ),
        "note": ("Run the block that matches the box, in a shell ON that box "
                 "(or any session you already have to it). Then paste everything "
                 "it printed back into the panel."),
    }


def parse_paste(host: str, pasted: str) -> dict[str, Any]:
    """Read what the user pasted AND re-run the live test.

    The paste explains failures; only the live test proves success.
    """
    text = (pasted or "").strip()
    hints: list[str] = []
    if "KEY-INSTALLED" in text:
        hints.append("the install command ran to the end")
    if re.search(r"permission denied", text, re.I):
        hints.append("a permission problem on the box — the authorized_keys "
                      "file or ~/.ssh is not writable by that user")
    if re.search(r"no such file|cannot find path", text, re.I):
        hints.append("the .ssh folder does not exist yet on the box — create "
                      "it first (the Linux command does this itself)")
    if re.search(r"is not recognized|command not found", text, re.I):
        hints.append("that command was run in the wrong shell for the platform")
    if not text:
        hints.append("nothing pasted — run the command on the box first")

    live = test(host)
    if live["ok"]:
        verdict = "Connected. The key works — nothing more to do."
    elif "KEY-INSTALLED" in text:
        verdict = (f"The install looked right but the connection still fails: "
                   f"{live.get('why')}. Most often this is sshd not running, or "
                   f"the key going to the wrong user's file.")
    else:
        verdict = f"Not connected yet: {live.get('why')}"
    return {"ok": live["ok"], "verdict": verdict, "hints": hints, "live": live}


def run(host: str, command: str, timeout: float = 120) -> tuple[int, str]:
    """Run one command on the box. The caller owns quoting."""
    return _run(_ssh_base(host) + [command], timeout=timeout)
