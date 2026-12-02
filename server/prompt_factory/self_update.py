"""Update The Forge from GitHub, from inside The Forge (Settings > The Vault > Update).

  check()  asks GitHub what is new, compared with this copy.
  start()  runs the update in the background; status() reports progress.

How it updates:
  * a git copy (the installer uses git when it can): ``git pull --ff-only``;
  * a ZIP copy: downloads the branch ZIP and copies the new files over the
    old ones. config.yaml, data/, outputs/, models, the venv and ComfyUI are
    never touched;
  * requirements.txt changed: installs the new packages into this venv;
  * desktop-app/ present: fetches the newest desktop app from the latest release.

Afterwards The Forge must restart (the page offers the button) so the new code runs.
Owner only (access.py: a route that is on no list is owner-only).
"""
from __future__ import annotations

import hashlib
import io
import os
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path
from typing import Any

SERVER_DIR = Path(__file__).resolve().parents[1]      # .../server
REPO_ROOT = SERVER_DIR.parent                         # the folder the installer made
DEFAULT_REPO = "bodrah/the-forge"
DEFAULT_BRANCH = "main"
STAMP = SERVER_DIR / "data" / "installed_commit.txt"   # ZIP copies remember their commit here

# Never overwritten by a ZIP update (paths relative to REPO_ROOT, "/" separators).
KEEP = ("server/config.yaml", "server/data/", "server/outputs/", "server/models/", "server/.venv/",
        "ComfyUI/", "desktop-app/", ".cache/", ".git/")

DESKTOP_ASSET = "ForgeDesk-windows.exe" if os.name == "nt" else "ForgeDesk-linux.x86_64"
DESKTOP_FILE = "ForgeDesk.exe" if os.name == "nt" else "ForgeDesk.x86_64"

_lock = threading.Lock()
_status: dict[str, Any] = {"running": False, "done": False, "ok": False, "log": [], "restart_needed": False}


# ── small helpers ─────────────────────────────────────────────────────────
def _repo(cfg: dict | None) -> tuple[str, str]:
    up = ((cfg or {}).get("updates") or {})
    return str(up.get("repo") or DEFAULT_REPO), str(up.get("branch") or DEFAULT_BRANCH)


def _git_ok() -> bool:
    return (REPO_ROOT / ".git").is_dir() and shutil.which("git") is not None


def _git(*args: str, timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(REPO_ROOT), *args], capture_output=True, text=True, timeout=timeout)


def _http():
    import requests  # noqa: PLC0415 - in requirements.txt

    s = requests.Session()
    s.headers.update({"User-Agent": "the-forge-updater", "Accept": "application/vnd.github+json"})
    return s


def local_commit() -> str:
    if _git_ok():
        r = _git("rev-parse", "HEAD", timeout=20)
        if r.returncode == 0:
            return r.stdout.strip()
    try:
        return STAMP.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _file_hash(p: Path) -> str:
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError:
        return ""


def _say(msg: str) -> None:
    with _lock:
        _status["log"].append(msg)
        _status["step"] = msg


# ── what is new ───────────────────────────────────────────────────────────
def check(cfg: dict | None = None) -> dict[str, Any]:
    repo, branch = _repo(cfg)
    local = local_commit()
    out: dict[str, Any] = {"repo": repo, "branch": branch, "local": local, "method": "git" if _git_ok() else "zip",
                           "desktop_app": (REPO_ROOT / "desktop-app").is_dir()}
    s = _http()
    r = s.get(f"https://api.github.com/repos/{repo}/commits/{branch}", timeout=20)
    if r.status_code != 200:
        out.update(ok=False, error=f"GitHub did not answer ({r.status_code}). Try again later.")
        return out
    head = r.json()
    remote = head.get("sha", "")
    out.update(ok=True, remote=remote, remote_date=(head.get("commit") or {}).get("committer", {}).get("date", ""),
               up_to_date=bool(local) and local == remote, changes=[])
    if local and local != remote:
        c = s.get(f"https://api.github.com/repos/{repo}/compare/{local}...{remote}", timeout=20)
        if c.status_code == 200:
            data = c.json()
            out["behind_by"] = data.get("ahead_by", 0)
            out["changes"] = [((x.get("commit") or {}).get("message") or "").split("\n")[0]
                              for x in (data.get("commits") or [])][-15:][::-1]
    return out


# ── the update itself ─────────────────────────────────────────────────────
def start(cfg: dict | None = None) -> dict[str, Any]:
    with _lock:
        if _status.get("running"):
            return {"started": False, "error": "an update is already running"}
        _status.clear()
        _status.update(running=True, done=False, ok=False, log=[], restart_needed=False, started=time.time())
    threading.Thread(target=_run, args=(cfg,), daemon=True, name="forge-self-update").start()
    return {"started": True}


def status() -> dict[str, Any]:
    with _lock:
        return {**_status, "log": list(_status.get("log", []))}


def _run(cfg: dict | None) -> None:
    repo, branch = _repo(cfg)
    req = SERVER_DIR / "requirements.txt"
    before_req = _file_hash(req)
    before = local_commit()
    changed = False
    try:
        if _git_ok():
            _say("Getting the new files with git...")
            r = _git("pull", "--ff-only", "origin", branch)
            text = (r.stdout + r.stderr).strip()
            if r.returncode != 0 and ("local changes" in text or "would be overwritten" in text):
                kept = _set_aside_local_changes()
                if kept:
                    _say(f"Your own changes to {len(kept[1])} file(s) were saved in {kept[0]} - getting the new version.")
                    r = _git("pull", "--ff-only", "origin", branch)
                    text = (r.stdout + r.stderr).strip()
            if r.returncode != 0:
                raise RuntimeError("git could not update this copy:\n" + text[-1500:] +
                                   "\n\nIf you changed files of The Forge yourself, git refuses to overwrite them.")
            _say(text.splitlines()[-1] if text else "git: done")
            changed = local_commit() != before
        else:
            changed = _zip_update(repo, branch)

        if _file_hash(req) != before_req:
            _say("New packages are needed - installing them (a few minutes)...")
            r = subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "-r", str(req)],
                               capture_output=True, text=True, timeout=3600)
            if r.returncode != 0:
                raise RuntimeError("Installing the new packages failed:\n" + (r.stdout + r.stderr)[-1500:])
            _say("Packages installed.")

        if (REPO_ROOT / "desktop-app").is_dir():
            _desktop_update(repo)

        with _lock:
            _status.update(ok=True, restart_needed=changed,
                           step="The Forge is up to date." if not changed else "Updated. Restart The Forge to use the new version.")
            _status["log"].append(_status["step"])
    except Exception as e:  # noqa: BLE001 - shown to the owner as text
        with _lock:
            _status.update(ok=False, error=str(e), step="The update stopped.")
            _status["log"].append("The update stopped: " + str(e))
    finally:
        with _lock:
            _status.update(running=False, done=True)


def _set_aside_local_changes() -> tuple[str, list[str]] | None:
    """Files of The Forge that were edited by hand block a git update. Copy them
    to server/data/local-changes-<time>/ (nothing is lost), then reset them."""
    r = _git("diff", "--name-only", timeout=30)
    files = [f.strip() for f in r.stdout.splitlines() if f.strip()]
    if not files:
        return None
    dest = SERVER_DIR / "data" / f"local-changes-{time.strftime('%Y%m%d-%H%M%S')}"
    for f in files:
        src = REPO_ROOT / f
        if src.is_file():
            out = dest / f
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, out)
    _git("checkout", "--", *files, timeout=60)
    return str(dest.relative_to(REPO_ROOT)), files


def _zip_update(repo: str, branch: str) -> bool:
    s = _http()
    head = s.get(f"https://api.github.com/repos/{repo}/commits/{branch}", timeout=20)
    remote = head.json().get("sha", "") if head.status_code == 200 else ""
    if remote and remote == local_commit():
        _say("Already the newest version.")
        return False
    _say("Downloading the newest version (ZIP)...")
    r = s.get(f"https://codeload.github.com/{repo}/zip/refs/heads/{branch}", timeout=300)
    r.raise_for_status()
    z = zipfile.ZipFile(io.BytesIO(r.content))
    n = 0
    for info in z.infolist():
        if info.is_dir():
            continue
        parts = info.filename.split("/", 1)          # "the-forge-main/<path>"
        if len(parts) < 2 or not parts[1]:
            continue
        rel = parts[1]
        if any(rel == k or rel.startswith(k) for k in KEEP) or ".." in rel.split("/"):
            continue
        dest = REPO_ROOT / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = z.read(info)
        if dest.is_file() and dest.read_bytes() == data:
            continue
        dest.write_bytes(data)
        n += 1
    _say(f"{n} file(s) updated.")
    if remote:
        STAMP.parent.mkdir(parents=True, exist_ok=True)
        STAMP.write_text(remote + "\n", encoding="utf-8")
    return n > 0


def _desktop_update(repo: str) -> None:
    s = _http()
    r = s.get(f"https://api.github.com/repos/{repo}/releases/latest", timeout=20)
    if r.status_code != 200:
        _say("No desktop app release found - skipped.")
        return
    asset = next((a for a in r.json().get("assets", []) if a.get("name") == DESKTOP_ASSET), None)
    if not asset:
        _say("The latest release has no desktop app for this system - skipped.")
        return
    dest = REPO_ROOT / "desktop-app" / DESKTOP_FILE
    if dest.is_file() and dest.stat().st_size == int(asset.get("size") or -1):
        _say("Desktop app: already the newest.")
        fix_windows_icons(dest)
        return
    _say("Downloading the newest desktop app...")
    part = dest.with_name(dest.name + ".part")
    with s.get(asset["browser_download_url"], stream=True, timeout=600) as d:
        d.raise_for_status()
        with open(part, "wb") as fh:
            for chunk in d.iter_content(1 << 20):
                fh.write(chunk)
    if dest.exists():
        old = dest.with_name(dest.name + ".old")
        try:
            old.unlink(missing_ok=True)
        except OSError:
            pass
        dest.rename(old)          # a running .exe can be renamed, not overwritten
    part.rename(dest)
    if os.name != "nt":
        dest.chmod(0o755)
    _say("Desktop app updated (it is used the next time it opens).")
    fix_windows_icons(dest)


def fix_windows_icons(app: Path, folders: list[str] | None = None) -> list[str]:
    """An install whose app download failed got a "The Forge" icon that opens the
    browser (PowerShell + Start-TheForge.ps1). Now that the app is here, point
    that icon at the app. Only those fallback icons are changed; folders = the
    shortcut folders to look in (default: Desktop and Start menu)."""
    if os.name != "nt" or not Path(app).is_file():
        return []
    q = str(app).replace("'", "''")
    if folders is None:
        where = ('"$([Environment]::GetFolderPath(\'Desktop\'))\\The Forge.lnk", '
                 '"$([Environment]::GetFolderPath(\'Programs\'))\\The Forge\\The Forge.lnk"')
    else:
        where = ", ".join("'" + (str(Path(f) / "The Forge.lnk")).replace("'", "''") + "'" for f in folders)
    ps = (
        f"$app = '{q}'; $sh = New-Object -ComObject WScript.Shell; "
        f"foreach ($p in {where}) {{ if (Test-Path -LiteralPath $p) {{ $lk = $sh.CreateShortcut($p); "
        "if ($lk.Arguments -like '*Start-TheForge.ps1*') { $lk.TargetPath = $app; $lk.Arguments = ''; "
        "$lk.WorkingDirectory = (Split-Path $app); $lk.Save(); 'fixed ' + $p } } }"
    )
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                           capture_output=True, text=True, timeout=60, creationflags=0x08000000)
    except Exception:  # noqa: BLE001 - an icon is not worth failing the update for
        return []
    fixed = [ln[6:] for ln in (r.stdout or "").splitlines() if ln.startswith("fixed ")]
    if fixed:
        _say("The Forge icon now opens the desktop app.")
    return fixed
