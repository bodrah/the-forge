"""Moving where Forge keeps its things (owner only).

You pick a target (pictures, models, the recycle bin, people's galleries) and a
new folder. Forge then does the whole move itself, in steps that never destroy
anything until the new copy has been checked:

    prepare -> (stop ComfyUI, models only) -> copy -> verify -> switch config
            -> retire the old folder (link left behind / old copy deleted)
            -> (start ComfyUI) -> done

Safety rules this module keeps:
  * The OLD files are not touched until every file in the new place has been
    checked against its original (same size).
  * A copy that fails or is cancelled leaves the old place exactly as it was and
    the config unchanged.
  * Links (symlinks and junctions) are never followed, so `galleries/<owner>`
    (a link to all of outputs/) can never cause a second copy of your pictures.
  * Only one move runs at a time. While it runs the queue is held and every
    write request is refused (web layer), so nothing lands in the old place
    half way through.
  * The job state is written to data/storage_job.json. Every page asks the
    server for it, so the progress window comes back after F5 for everyone.

Nothing here imports FastAPI; web/storage_routes.py is the thin web layer.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

import yaml

ROOT = Path(__file__).resolve().parents[1]
STATE_PATH = ROOT / "data" / "storage_job.json"

CHUNK = 8 * 1024 * 1024
DONE_SHOW_SECONDS = 20          # how long everyone sees "Done" before the window goes
MAINTENANCE = threading.Event()  # set while a move is running (web layer reads it)


@dataclass(frozen=True)
class Target:
    key: str
    label: str
    blurb: str
    needs_engine: bool = False      # ComfyUI keeps these files open
    default_link: bool = True       # leave a link at the old place


TARGETS: dict[str, Target] = {
    "outputs": Target("outputs", "Pictures",
                      "Every picture Forge has made (the outputs folder).", False, True),
    "models": Target("models", "Models",
                     "Checkpoints, LoRAs, text encoders and the rest. ComfyUI is stopped "
                     "during the move and started again afterwards.", True, True),
    "recycle": Target("recycle", "Recycle bin",
                      "Pictures you deleted, kept for a while.", False, False),
    "galleries": Target("galleries", "People's galleries",
                        "One folder per person. Your own folder there is a link and is "
                        "re-made in the new place.", False, False),
}

_SYSTEM_DIRS = {"windows", "program files", "program files (x86)", "programdata",
                "$recycle.bin", "system volume information", "recovery"}


class MoveError(Exception):
    """A problem the owner can fix (bad folder, not enough space...)."""


class Cancelled(Exception):
    pass


# ── small path helpers ─────────────────────────────────────────────────
def _project_root(cfg: dict[str, Any]) -> Path:
    return Path(cfg.get("_root") or ROOT)


def _posix(p: Path | str) -> str:
    return str(p).replace("\\", "/")


def _norm(p: Path | str) -> str:
    return os.path.normcase(os.path.abspath(str(p)))


def _is_link(p: Path | str) -> bool:
    try:
        p = Path(p)
        if p.is_symlink():
            return True
        return bool(getattr(p, "is_junction", lambda: False)())
    except OSError:
        return False


def _under(child: Path | str, parent: Path | str) -> bool:
    c, p = _norm(child), _norm(parent)
    return c == p or c.startswith(p.rstrip("\\/") + os.sep)


def _existing_ancestor(p: Path) -> Path:
    p = Path(os.path.abspath(str(p)))
    while not p.exists():
        if p.parent == p:
            break
        p = p.parent
    return p


def make_link(link: Path, target: Path) -> str:
    """A directory link at `link` pointing to `target`. "symlink", "junction" or "failed"."""
    try:
        os.symlink(target, link, target_is_directory=True)
        return "symlink"
    except (OSError, NotImplementedError):
        pass
    if os.name == "nt":
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                           capture_output=True, text=True)
        if r.returncode == 0:
            return "junction"
    return "failed"


def _delete_tree_contents(root: Path) -> int:
    """Delete every file and folder under `root` (not `root` itself, never through a link).
    Returns how many files could not be deleted."""
    left = 0
    for d, dirs, files in os.walk(str(root), topdown=False, followlinks=False):
        for f in files:
            try:
                os.unlink(os.path.join(d, f))
            except OSError:
                left += 1
        if d != str(root):
            try:
                os.rmdir(d)
            except OSError:
                pass
    return left


def remove_links(root: Path) -> int:
    """Remove every link INSIDE `root` (never what it points at, never recursing
    through one). Done before deleting a folder so nothing can wander out of it."""
    n = 0
    stack = [str(root)]
    while stack:
        d = stack.pop()
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        for e in entries:
            try:
                if _is_link(e.path):
                    os.rmdir(e.path) if os.path.isdir(e.path) else os.unlink(e.path)
                    n += 1
                elif e.is_dir(follow_symlinks=False):
                    stack.append(e.path)
            except OSError:
                continue
    return n


# ── what is where ──────────────────────────────────────────────────────
def current_path(cfg: dict[str, Any], key: str) -> Path:
    paths = cfg.get("paths") or {}
    root = _project_root(cfg)
    if key == "outputs":
        from prompt_factory.gallery import service as gal

        return gal.outputs_root(cfg)
    if key == "models":
        p = paths.get("models_root") or paths.get("comfy_models") or "models"
        p = Path(p)
        return (p if p.is_absolute() else root / p)
    if key == "recycle":
        from prompt_factory import recycle as rec

        return rec.recycle_root(cfg)
    if key == "galleries":
        from prompt_factory import scope

        return scope.galleries_root(cfg)
    raise KeyError(key)


def drive_info(path: Path | str) -> dict[str, Any]:
    """Free / total space and kind of the drive a path is on. Network drives are
    reported as such and NOT probed (a dead share would hang the call)."""
    p = Path(os.path.abspath(str(path)))
    out: dict[str, Any] = {"drive": p.drive or str(p.anchor), "kind": "fixed",
                           "free": None, "total": None}
    if os.name == "nt" and p.drive:
        try:
            import ctypes

            t = ctypes.windll.kernel32.GetDriveTypeW(p.drive + "\\")
            out["kind"] = {2: "removable", 3: "fixed", 4: "network", 5: "cdrom",
                           6: "ramdisk"}.get(t, "unknown")
        except Exception:
            pass
        if str(p).startswith("\\\\"):
            out["kind"] = "network"
    if out["kind"] in ("network", "cdrom"):
        return out
    try:
        u = shutil.disk_usage(_existing_ancestor(p))
        out["free"], out["total"] = u.free, u.total
    except OSError:
        pass
    return out


def same_volume(a: Path, b: Path) -> bool:
    try:
        return os.stat(_existing_ancestor(a)).st_dev == os.stat(_existing_ancestor(b)).st_dev \
            and Path(os.path.abspath(str(a))).drive.lower() == Path(os.path.abspath(str(b))).drive.lower()
    except OSError:
        return False


# ── walking a tree (never through a link) ──────────────────────────────
def walk_tree(src: Path) -> tuple[list[str], list[tuple[str, int, int]], list[str]]:
    """(directories, files as (relative path, size, mtime_ns), links skipped)."""
    dirs: list[str] = []
    files: list[tuple[str, int, int]] = []
    links: list[str] = []
    base = str(src)
    stack = [base]
    while stack:
        d = stack.pop()
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            for e in it:
                rel = os.path.relpath(e.path, base)
                try:
                    if _is_link(e.path):
                        links.append(rel)
                    elif e.is_dir(follow_symlinks=False):
                        dirs.append(rel)
                        stack.append(e.path)
                    elif e.is_file(follow_symlinks=False):
                        st = e.stat(follow_symlinks=False)
                        files.append((rel, st.st_size, st.st_mtime_ns))
                except OSError:
                    continue
    return dirs, files, links


_MEASURE: dict[str, dict[str, Any]] = {}
_MEASURE_LOCK = threading.Lock()


def measure_async(key: str, path: Path) -> dict[str, Any] | None:
    """Folder size, worked out in the background (a big models folder takes a
    moment). Returns the last answer, or None while it is still being measured."""
    with _MEASURE_LOCK:
        hit = _MEASURE.get(key)
        fresh = hit and hit.get("path") == str(path) and time.time() - hit["t"] < 600
        if fresh or (hit and hit.get("running")):
            return hit if hit and not hit.get("running") else None
        _MEASURE[key] = {"running": True, "path": str(path), "t": time.time()}

    def work() -> None:
        try:
            _d, files, _l = walk_tree(path) if path.is_dir() else ([], [], [])
            res = {"running": False, "path": str(path), "t": time.time(),
                   "bytes": sum(f[1] for f in files), "files": len(files)}
        except Exception:
            res = {"running": False, "path": str(path), "t": time.time(), "bytes": None, "files": None}
        with _MEASURE_LOCK:
            _MEASURE[key] = res

    threading.Thread(target=work, daemon=True, name="pf-measure-" + key).start()
    return None


# ── folder browser (for the picker dialog) ─────────────────────────────
_HIDDEN_DIRS = {"$recycle.bin", "system volume information", "$windows.~bt", "config.msi"}


def browse(path: str = "") -> dict[str, Any]:
    """Drives (path blank) or the sub-folders of one folder. Folders only."""
    if not path:
        drives = []
        if os.name == "nt":
            for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
                root = f"{letter}:\\"
                if os.path.exists(root):
                    info = drive_info(root)
                    drives.append({"path": root, "name": root, "kind": info["kind"],
                                   "free": info["free"], "total": info["total"]})
        else:
            drives.append({"path": "/", "name": "/", "kind": "fixed", **{
                k: v for k, v in drive_info("/").items() if k in ("free", "total")}})
        return {"path": "", "parent": None, "drives": drives, "folders": []}
    p = Path(os.path.abspath(path))
    if not p.is_dir():
        raise MoveError("that folder does not exist")
    folders = []
    try:
        for e in sorted(os.scandir(p), key=lambda e: e.name.lower()):
            try:
                if e.is_dir(follow_symlinks=False) and e.name.lower() not in _HIDDEN_DIRS \
                        and not e.name.startswith("$"):
                    folders.append({"name": e.name, "path": e.path, "link": _is_link(e.path)})
            except OSError:
                continue
            if len(folders) >= 3000:
                break
    except PermissionError:
        raise MoveError("Windows will not let Forge open that folder")
    parent = str(p.parent) if p.parent != p else ""
    info = drive_info(p)
    return {"path": str(p), "parent": parent, "folders": folders, "drives": [],
            "free": info["free"], "total": info["total"], "kind": info["kind"]}


_BAD_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def make_folder(parent: str, name: str) -> str:
    name = (name or "").strip()
    if not name or name in (".", "..") or _BAD_NAME.search(name) or name.endswith("."):
        raise MoveError("that is not a usable folder name")
    p = Path(os.path.abspath(parent))
    if not p.is_dir():
        raise MoveError("the parent folder does not exist")
    new = p / name
    try:
        new.mkdir(exist_ok=True)
    except OSError as e:
        raise MoveError("could not create the folder: %s" % e) from e
    return str(new)


# ── config editing ─────────────────────────────────────────────────────
def _rewrite_prefix(value: Any, old: Path, new: Path) -> str | None:
    """`value` with the old folder replaced by the new one, or None if it is not under old."""
    if not isinstance(value, str) or not value:
        return None
    v = _posix(value)
    o = _posix(old).rstrip("/")
    if v.lower() == o.lower():
        return _posix(new)
    if v.lower().startswith(o.lower() + "/"):
        return _posix(new).rstrip("/") + v[len(o):]
    return None


def _backup_file(p: Path, tag: str) -> None:
    if p.is_file():
        shutil.copy2(p, p.with_name(p.name + ".bak-" + tag))


def apply_path(cfg: dict[str, Any], key: str, old: Path, new: Path) -> list[str]:
    """Write the new location into config.yaml (and ComfyUI's extra_model_paths.yaml
    for models). Returns notes. A backup of each file is kept beside it."""
    notes: list[str] = []
    cfg_path = Path(cfg.get("_config_path") or (_project_root(cfg) / "config.yaml"))
    stamp = time.strftime("storage-%Y%m%d-%H%M%S")
    data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    paths = data.setdefault("paths", {})
    if key == "outputs":
        paths["outputs"] = _posix(new)
    elif key == "models":
        for k in ("models_root", "comfy_models"):
            if k in paths or k == "models_root":
                paths[k] = _posix(new)
        roots = paths.get("model_roots")
        if isinstance(roots, list):
            paths["model_roots"] = [(_rewrite_prefix(r, old, new) or r) for r in roots]
        for k in ("llm_dir",):
            hit = _rewrite_prefix(paths.get(k), old, new)
            if hit:
                paths[k] = hit
        dl = data.get("downloads")
        if isinstance(dl, dict):
            hit = _rewrite_prefix(dl.get("models_root"), old, new)
            if hit:
                dl["models_root"] = hit
        extra = Path(paths.get("extra_model_paths") or (_project_root(cfg) / "extra_model_paths.yaml"))
        if extra.is_file():
            _backup_file(extra, stamp)
            lines = extra.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
            out = []
            for ln in lines:
                m = re.match(r"^(\s*base_path:\s*)(['\"]?)(.*?)(['\"]?)(\s*)$", ln.rstrip("\r\n"))
                if m:
                    hit = _rewrite_prefix(m.group(3).strip(), old, new)
                    if hit:
                        tail = "/" if m.group(3).strip().endswith("/") and not hit.endswith("/") else ""
                        ln = f"{m.group(1)}{m.group(2)}{hit}{tail}{m.group(4)}\n"
                out.append(ln)
            extra.write_text("".join(out), encoding="utf-8")
            notes.append("updated " + extra.name)
    elif key == "recycle":
        paths["recycle"] = _posix(new)
    elif key == "galleries":
        paths["galleries"] = _posix(new)
    else:
        raise KeyError(key)
    _backup_file(cfg_path, stamp)
    tmp = cfg_path.with_suffix(".yaml.tmp")
    tmp.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    tmp.replace(cfg_path)
    notes.append("updated " + cfg_path.name)
    return notes


def rewrite_recycle_paths(cfg: dict[str, Any], old: Path, new: Path, skip_under: list[Path] | None = None) -> int:
    """Deleted pictures remember the full path they came from. After pictures (or
    galleries) move, those paths are rewritten so Restore still puts them back."""
    from prompt_factory import recycle as rec

    root = rec.recycle_root(cfg)
    n = 0
    idx_files = [root / rec.INDEX_NAME]
    users = root / "users"
    if users.is_dir():
        idx_files += [d / rec.INDEX_NAME for d in users.iterdir() if d.is_dir()]
    for f in idx_files:
        if not f.is_file():
            continue
        try:
            rows = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        changed = False
        for r in rows if isinstance(rows, list) else []:
            for k in ("original_path", "sidecar_original"):
                if any(r.get(k) and _under(r[k], sk) for sk in (skip_under or [])):
                    continue                    # belongs to a folder that is not moving
                hit = _rewrite_prefix(r.get(k), old, new)
                if hit:
                    r[k] = hit.replace("/", os.sep) if os.name == "nt" else hit
                    changed = True
                    n += 1
        if changed:
            tmp = f.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(rows, indent=1), encoding="utf-8")
            tmp.replace(f)
    return n


def _same_file(t: Path, size: int, mtime_ns: int) -> bool:
    """Is `t` already the same file (same size, same time to within 2 s)?"""
    try:
        st = t.stat()
    except OSError:
        return False
    return t.is_file() and st.st_size == size and abs(st.st_mtime_ns - mtime_ns) < 2_000_000_000


def merge_check(files: list[tuple[str, int, int]], dst: Path) -> tuple[list[str], int, int]:
    """For a destination that already has things in it: (files that would be overwritten with
    DIFFERENT contents, how many are already there identically, their total bytes)."""
    conflicts: list[str] = []
    same = 0
    same_bytes = 0
    for rel, size, mtime_ns in files:
        t = dst / rel
        if not os.path.lexists(t):
            continue
        if _same_file(t, size, mtime_ns):
            same += 1
            same_bytes += size
        else:
            conflicts.append(rel)
    return conflicts, same, same_bytes


# ── moving a folder into a NEW folder inside itself ───────────────────
def _owner_home(cfg: dict[str, Any]) -> Path | None:
    """galleries/<owner name>: where the owner's own pictures live in the one-root layout."""
    try:
        from prompt_factory import scope, users

        owner = next((u for u in users._load()["users"] if u.get("role") == "owner"), None)
        if not owner:
            return None
        return scope.galleries_root(cfg) / (owner.get("folder") or owner["username"])
    except Exception:
        return None


def _nested_plan(cfg: dict[str, Any], key: str, src: Path, dst: Path) -> dict[str, Any]:
    """`dst` is inside `src` (for example D:/Forge -> D:/Forge/Galleries/boss). That is fine on one drive:
    the contents of src are moved (renamed) into dst, and anything else Forge manages that lives inside src
    (Models, Galleries ...) simply stays where it is."""
    errors: list[str] = []
    others = {}
    for k in TARGETS:
        if k != key:
            try:
                others[k] = current_path(cfg, k)
            except Exception:
                pass
    home = _owner_home(cfg)
    for k, p in others.items():
        if _under(dst, p) and not (k == "galleries" and home is not None and _norm(dst) == _norm(home)):
            errors.append("That folder is inside your %s folder (%s). Pick a place outside it." % (TARGETS[k].label.lower(), p))
    rel_parts = Path(os.path.relpath(dst, src)).parts
    branch = rel_parts[0] if rel_parts else ""
    stays = {branch.lower(): branch}                       # never move the folder that leads to dst into itself
    shown: dict[str, str] = {}                             # what to tell the owner stays put
    for k, p in others.items():
        if _under(p, src) and _norm(p) != _norm(src):
            top = Path(os.path.relpath(p, src)).parts[0]
            stays[top.lower()] = top
            shown[top.lower()] = top
    branch_path = src / branch
    managed_branch = any(_under(p, branch_path) or _norm(p) == _norm(branch_path) for p in others.values())
    if len(rel_parts) > 1 and branch_path.is_dir() and not managed_branch:
        try:
            nxt = rel_parts[1].lower()
            if any(e.name.lower() != nxt for e in os.scandir(branch_path)):
                errors.append("The folder \u201c%s\u201d already has files in it. Pick a new folder name." % branch)
        except OSError:
            pass
    if dst.exists():
        if _is_link(dst):
            pass                                            # the owner's link: replaced by the real folder
        elif not dst.is_dir():
            errors.append("That path is a file, not a folder.")
        elif any(dst.iterdir()):
            errors.append("That folder is not empty. Pick a new folder name.")
    move = []
    try:
        move = [e.name for e in os.scandir(src) if e.name.lower() not in stays]
    except OSError as e:
        errors.append("Cannot read the old folder: %s" % e)
    left = sorted(v for k, v in shown.items() if (src / v).exists())
    return {"errors": errors, "stays": left, "move": move, "keep": sorted(stays.values())}


# ── checking a request before anything happens ─────────────────────────
def preflight(cfg: dict[str, Any], key: str, dest: str, *, resume_ok: bool = False,
              hooks: "Hooks | None" = None) -> dict[str, Any]:
    if key not in TARGETS:
        raise MoveError("unknown thing to move")
    errors: list[str] = []
    warnings: list[str] = []
    src = current_path(cfg, key)
    if not (dest or "").strip():
        raise MoveError("pick a folder first")
    dst = Path(os.path.abspath(dest.strip()))
    redirected = False
    if key == "outputs":
        # Choosing the Galleries folder itself for the pictures means "put my pictures in there".
        # They go in the owner's OWN folder inside it, so they never mix with other people's folders.
        try:
            from prompt_factory import scope

            home, gal_root = _owner_home(cfg), scope.galleries_root(cfg)
        except Exception:
            home = gal_root = None
        if home is not None and gal_root is not None and _norm(dst) == _norm(gal_root):
            dst = home
            redirected = True
            warnings.append("Pictures go in your own folder inside Galleries (%s), so they do not mix with "
                            "other people's folders." % home)
    if str(dst).startswith("\\\\"):
        warnings.append("That is a network location. It will be much slower, and the move stops if the network drops.")
    whole_drive = dst.parent == dst
    if whole_drive:
        errors.append("That is a whole drive. Open a folder on it, or press \u201cNew folder\u201d to make one, "
                      "and pick that.")
    parts = [x.lower() for x in dst.parts[1:2]]
    if not whole_drive and parts and parts[0] in _SYSTEM_DIRS:
        errors.append("Windows needs that folder. Pick another one.")
    nested = (not whole_drive and _norm(dst) != _norm(src) and _under(dst, src) and src.is_dir())
    plan: dict[str, Any] = {"errors": [], "stays": [], "move": []}
    if nested:
        # A new folder INSIDE the old one (D:/Forge -> D:/Forge/Galleries/boss). Allowed on one drive.
        if not same_volume(src, dst):
            errors.append("Moving into a folder inside itself only works on one drive.")
        plan = _nested_plan(cfg, key, src, dst)
        errors.extend(plan["errors"])
    if not whole_drive and not nested:
        if _norm(dst) == _norm(src):
            errors.append("That is where it is already.")
        elif _under(src, dst):
            errors.append("The old folder is inside the new one. Pick a different folder.")
        # Never let one thing end up inside another (that is how Galleries and Models ended up inside
        # the pictures folder: the Gallery would then list other people's pictures and loop).
        for k in TARGETS:
            if k == key:
                continue
            try:
                p = current_path(cfg, k)
            except Exception:
                continue
            lbl = TARGETS[k].label.lower()
            if _under(dst, p):
                errors.append("That folder is inside your %s folder (%s). Pick a place outside it." % (lbl, p))
            elif _under(p, dst):
                errors.append("That folder would contain your %s folder (%s). Pick a different folder, "
                              "or move that one first." % (lbl, p))
            elif _under(p, src) and _norm(p) != _norm(src):
                errors.append("Your %s folder (%s) is inside the folder you are moving, so it would be "
                              "moved with it. Move it out first." % (lbl, p))
        if not src.is_dir():
            errors.append("The current folder does not exist, so there is nothing to move.")
        if dst.exists() and not dst.is_dir():
            errors.append("That path is a file, not a folder.")

    if nested:
        dirs, files, links = [], [], []
    else:
        dirs, files, links = walk_tree(src) if src.is_dir() else ([], [], [])
    total = sum(f[1] for f in files)
    same_vol = same_volume(src, dst) if not errors else False
    info = drive_info(dst)
    # A folder that already has things in it is fine: Forge adds to it. The one thing it must never do
    # is overwrite a file that has DIFFERENT contents, so those (if any) are listed and block the move.
    merge = bool(not nested and not whole_drive and dst.is_dir() and any(dst.iterdir()))
    ident = ident_bytes = 0
    if merge and not errors:
        conflicts, ident, ident_bytes = merge_check(files, dst)
        if conflicts:
            shown = ", ".join(conflicts[:4]) + (" and %d more" % (len(conflicts) - 4) if len(conflicts) > 4 else "")
            errors.append("%d file(s) already exist there with DIFFERENT contents, so they would be overwritten: %s. "
                          "Rename or move them first." % (len(conflicts), shown))
        else:
            warnings.append("That folder already has files in it. Forge adds yours and never overwrites anything%s."
                            % (" (%d are already there, identical, and are skipped)" % ident if ident else ""))
    will_copy = (not same_vol) or merge
    need = max(0, total - ident_bytes) if will_copy else 0
    if not errors and info["free"] is not None and will_copy:
        margin = max(1 << 30, int(need * 0.02))
        if info["free"] < need + margin:
            errors.append("Not enough room there: it needs %.1f GB and the drive has %.1f GB free."
                          % ((need + margin) / 1e9, info["free"] / 1e9))
    if nested:
        same_vol = same_volume(src, dst)
        need = 0
        if plan["stays"] and not errors:
            warnings.append("These stay where they are: %s." % ", ".join(plan["stays"]))
    if not errors and not nested:
        try:                                             # can we write there?
            dst.mkdir(parents=True, exist_ok=True)
            probe = dst / (".pf-write-test-" + uuid.uuid4().hex[:6])
            probe.write_bytes(b"ok")
            probe.unlink()
        except OSError as e:
            errors.append("Forge cannot write to that folder: %s" % e)
    if links:
        warnings.append("%d link(s) inside are left alone, not copied." % len(links))
    if info["kind"] == "removable":
        warnings.append("That is a removable/USB drive. If it is unplugged later, Forge cannot reach these files.")
    if TARGETS[key].needs_engine:
        warnings.append("ComfyUI will be stopped during the move and started again afterwards. No renders can run meanwhile.")
    reason = hooks.busy(key) if hooks else None
    if reason:
        errors.append(reason)
    return {"ok": not errors, "errors": errors, "warnings": warnings, "target": key,
            "label": TARGETS[key].label, "src": str(src), "dst": str(dst),
            "bytes": total, "files": len(files) if not nested else len(plan["move"]),
            "free": info["free"], "same_volume": same_vol,
            "needs_engine": TARGETS[key].needs_engine,
            "default_link": TARGETS[key].default_link and not nested,
            "drive_kind": info["kind"], "bytes_to_copy": need,
            "nested": nested, "stays": plan["stays"], "move": plan["move"],
            "merge": merge, "already_there": ident, "redirected": redirected}


# ── the things the web app provides (queue, ComfyUI) ───────────────────
class Hooks:
    """What a move needs from the running app. Tests replace these."""

    def busy(self, key: str) -> str | None:        # a reason the move cannot start now
        return None

    def begin(self) -> None:                        # hold the queue
        pass

    def end(self) -> None:                          # let the queue go again
        pass

    def engine_stop(self) -> None:
        pass

    def engine_start(self) -> None:
        pass

    def after_switch(self, cfg: dict[str, Any], key: str) -> None:
        pass


def engine_stop() -> None:
    """Stop ComfyUI hard (it always wedges on a polite stop) and wait for its port to clear."""
    from prompt_factory.vram.engine_mode import IMAGE_PORT, _port_alive, _ps

    _ps("$p = (sc.exe queryex ComfyDirect | Select-String 'PID').ToString().Split(':')[-1].Trim();"
        " if ($p -and $p -ne '0') { taskkill /F /PID $p /T };"
        " Get-CimInstance Win32_Process | Where-Object { $_.CommandLine"
        f" -match 'main[.]py.*--port {IMAGE_PORT}'" + " } | ForEach-Object {"
        " taskkill /F /PID $_.ProcessId /T }", elevated=True)
    for _ in range(25):
        if not _port_alive(IMAGE_PORT):
            return
        time.sleep(2)
    raise MoveError("ComfyUI would not stop, so the move was not started. Nothing was changed.")


def engine_start() -> None:
    from prompt_factory.vram.engine_mode import IMAGE_PORT, IMAGE_SERVICE, _port_alive, _ps

    _ps(f"sc.exe start {IMAGE_SERVICE}", elevated=True)
    for _ in range(36):
        time.sleep(5)
        if _port_alive(IMAGE_PORT):
            return


# ── the job ────────────────────────────────────────────────────────────
def _work(nbytes: float, nfiles: float) -> float:
    """How much 'work' a copy is, in rough seconds: bytes at ~100 MB/s plus ~15 ms per file.
    Thousands of tiny files cost far more than their bytes suggest, so progress and the time
    left are measured in this, not in bytes alone."""
    return float(nbytes) / 1e8 + float(nfiles) * 0.015


PHASES = ("preparing", "stopping_engine", "copying", "verifying", "switching",
          "cleaning", "starting_engine", "done")

_PHASE_TEXT = {
    "preparing": "Getting ready…",
    "stopping_engine": "Stopping ComfyUI…",
    "copying": "Copying your files…",
    "verifying": "Checking every file arrived…",
    "switching": "Pointing Forge at the new place…",
    "cleaning": "Tidying up the old place…",
    "starting_engine": "Starting ComfyUI again…",
    "done": "All done.",
}


def _blank_state() -> dict[str, Any]:
    return {"id": "", "active": False, "phase": "idle", "target": "", "label": "", "src": "", "dst": "",
            "bytes_total": 0, "bytes_done": 0, "files_total": 0, "files_done": 0, "current": "",
            "speed_bps": 0.0, "eta_s": None, "percent": 0.0, "started": None, "finished": None,
            "error": "", "message": "", "delete_old": False, "leave_link": False,
            "dismissed": False, "notes": [], "can_cancel": False}


class Mover:
    def __init__(self, hooks: Hooks | None = None):
        self.hooks = hooks or Hooks()
        self.lock = threading.RLock()
        self.cancel_flag = threading.Event()
        self.thread: threading.Thread | None = None
        # The file is fixed when the Mover is made, so a worker thread that finishes
        # late can never write into some other (or the real) data folder.
        self.state_path = STATE_PATH
        self.state = self._load()
        self._last_save = 0.0

    # persistence ------------------------------------------------------
    def _load(self) -> dict[str, Any]:
        st = _blank_state()
        try:
            saved = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                st.update(saved)
        except Exception:
            return st
        if st.get("active"):                      # Forge died in the middle of a move
            st.update(active=False, phase="interrupted", can_cancel=False,
                      message="A move was interrupted when Forge stopped. The old place is "
                              "untouched. You can run the same move again to carry on.",
                      finished=time.time(), error="interrupted")
        return st

    def _save(self, force: bool = False) -> None:
        now = time.time()
        if not force and now - self._last_save < 1.0:
            return
        self._last_save = now
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self.state, indent=1), encoding="utf-8")
            tmp.replace(self.state_path)
        except OSError:
            pass

    def _set(self, force_save: bool = False, **kw: Any) -> None:
        with self.lock:
            self.state.update(kw)
            self._recompute()
        self._save(force_save)

    def _recompute(self) -> None:
        s = self.state
        ph = s["phase"]
        total = max(1, int(s["bytes_total"] or 0))
        if ph == "preparing":
            pct = 1.0
        elif ph == "stopping_engine":
            pct = 2.0
        elif ph == "copying":
            w_total = max(1e-9, _work(s["bytes_total"] or 0, s["files_total"] or 0))
            w_done = _work(s["bytes_done"] or 0, s["files_done"] or 0)
            pct = 3.0 + 87.0 * min(1.0, w_done / w_total)
        elif ph == "verifying":
            pct = 90.0 + 6.0 * min(1.0, (s["files_done"] or 0) / max(1, int(s["files_total"] or 0)))
        elif ph == "switching":
            pct = 97.0
        elif ph == "cleaning":
            pct = 98.0
        elif ph == "starting_engine":
            pct = 99.0
        elif ph == "done":
            pct = 100.0
        else:
            pct = s.get("percent", 0.0)
        s["percent"] = round(pct, 1)

    # what the pages see ----------------------------------------------
    @property
    def active(self) -> bool:
        return bool(self.state.get("active"))

    def status(self, owner: bool) -> dict[str, Any]:
        with self.lock:
            s = dict(self.state)
        now = time.time()
        finished = s.get("finished")
        show = bool(s["active"])
        if not show and finished and s["phase"] in ("done", "error", "cancelled", "interrupted"):
            if owner:
                show = not s.get("dismissed")
            else:
                show = s["phase"] == "done" and now - finished < DONE_SHOW_SECONDS
        out = {"active": s["active"], "show": show, "phase": s["phase"], "label": s["label"],
               "percent": s["percent"], "bytes_done": s["bytes_done"], "bytes_total": s["bytes_total"],
               "files_done": s["files_done"], "files_total": s["files_total"],
               "speed_bps": s["speed_bps"], "eta_s": s["eta_s"], "message": s["message"],
               "title": _PHASE_TEXT.get(s["phase"], s["message"] or ""), "id": s["id"],
               "failed": s["phase"] in ("error", "interrupted"), "cancelled": s["phase"] == "cancelled",
               "owner": owner}
        if owner:
            out.update(src=s["src"], dst=s["dst"], current=s["current"], error=s["error"],
                       notes=s["notes"], can_cancel=s["can_cancel"], target=s["target"],
                       delete_old=s["delete_old"], leave_link=s["leave_link"])
        else:
            out["error"] = "" if not s["error"] else "The move did not finish. Please wait for the owner."
        return out

    def dismiss(self) -> None:
        with self.lock:
            if not self.state["active"]:
                self.state["dismissed"] = True
        self._save(True)

    def cancel(self) -> bool:
        with self.lock:
            if not (self.state["active"] and self.state["can_cancel"]):
                return False
        self.cancel_flag.set()
        return True

    # starting ----------------------------------------------------------
    def start(self, cfg: dict[str, Any], key: str, dest: str, *, delete_old: bool,
              leave_link: bool) -> dict[str, Any]:
        with self.lock:
            if self.state["active"]:
                raise MoveError("A move is already running.")
            resume_ok = (self.state.get("phase") in ("interrupted", "error", "cancelled")
                         and _norm(self.state.get("src") or "") == _norm(current_path(cfg, key))
                         and _norm(self.state.get("dst") or "") == _norm(dest or ""))
            self.state["active"] = True            # claim it: a second start is refused while we check
            self.state["phase"] = "preparing"
        try:
            pf = preflight(cfg, key, dest, resume_ok=resume_ok, hooks=self.hooks)
            if not pf["ok"]:
                raise MoveError(" ".join(pf["errors"]))
        except BaseException:
            with self.lock:
                self.state["active"] = False
                self.state["phase"] = "idle"
            raise
        with self.lock:
            self.cancel_flag.clear()
            self.state = _blank_state()
            self.state.update(id=uuid.uuid4().hex[:10], active=True, phase="preparing", target=key,
                              label=TARGETS[key].label, src=pf["src"], dst=pf["dst"],
                              bytes_total=pf["bytes"], files_total=pf["files"],
                              started=time.time(), delete_old=bool(delete_old),
                              leave_link=bool(leave_link), can_cancel=False,
                              message=_PHASE_TEXT["preparing"])
            MAINTENANCE.set()
            self._recompute()
            self._save(True)
        self.thread = threading.Thread(target=self._run, args=(cfg, key, pf, resume_ok),
                                       daemon=True, name="pf-storage-move")
        self.thread.start()
        return {"ok": True, "id": self.state["id"], "preflight": pf}

    # the worker --------------------------------------------------------
    def _run(self, cfg: dict[str, Any], key: str, pf: dict[str, Any], resume: bool) -> None:
        src, dst = Path(pf["src"]), Path(pf["dst"])
        t = TARGETS[key]
        engine_down = False
        began = False
        renamed = False
        switched = False
        nested = bool(pf.get("nested"))
        undo_nested = None
        try:
            self.hooks.begin()
            began = True
            if t.needs_engine:
                self._set(phase="stopping_engine", message=_PHASE_TEXT["stopping_engine"])
                self.hooks.engine_stop()
                engine_down = True
            moved_by_rename = False
            if nested:
                undo_nested = self._relocate_inside(src, dst, pf["move"])
                moved_by_rename = True
            elif pf["same_volume"] and not (dst.exists() and any(dst.iterdir())):
                self._set(phase="copying", message="Same drive: moving instantly…", can_cancel=False)
                try:
                    if dst.exists():
                        dst.rmdir()
                    os.replace(src, dst)
                    moved_by_rename = True
                    renamed = True
                    self._set(bytes_done=self.state["bytes_total"], files_done=self.state["files_total"])
                except OSError:
                    dst.mkdir(parents=True, exist_ok=True)      # fall back to copying
            if not moved_by_rename:
                self._copy(src, dst, resume)
                self._verify(src, dst)
            self._set(phase="switching", message=_PHASE_TEXT["switching"], can_cancel=False, force_save=True)
            notes = apply_path(cfg, key, src, dst)
            switched = True
            if key in ("outputs", "galleries"):
                stay_paths = [src / n for n in pf.get("stays", [])] if nested else []
                n = rewrite_recycle_paths(cfg, src, dst, skip_under=stay_paths)
                if n:
                    notes.append("fixed %d recycle-bin path(s)" % n)
            try:
                from prompt_factory.config import load_config

                new_cfg = load_config(cfg.get("_config_path"))
            except Exception:
                new_cfg = cfg
            self._set(notes=notes)
            self._set(phase="cleaning", message=_PHASE_TEXT["cleaning"])
            if not moved_by_rename:
                notes += self._retire_old(src, dst, self.state["delete_old"], self.state["leave_link"])
            elif self.state["leave_link"] and not nested:
                kind = make_link(src, dst)
                notes.append("left a %s at the old place" % kind if kind != "failed"
                             else "could not leave a link at the old place")
            if nested:
                notes.append("moved into the new folder; %s stay where they are" % (", ".join(pf.get("stays") or ["nothing else"])))
            self._set(notes=notes)
            try:
                self.hooks.after_switch(new_cfg, key)        # caches, owner link ...
            except Exception as e:                           # noqa: BLE001
                notes.append("note: %s" % e)
                self._set(notes=notes)
            if engine_down:
                self._set(phase="starting_engine", message=_PHASE_TEXT["starting_engine"])
                self.hooks.engine_start()
                engine_down = False
            self._set(phase="done", active=False, finished=time.time(), message=_PHASE_TEXT["done"],
                      percent=100.0, current="", eta_s=0, can_cancel=False, force_save=True)
        except Cancelled:
            if undo_nested is not None and not switched:
                undo_nested()
            if renamed and not switched:
                try:
                    os.replace(dst, src)
                except OSError:
                    pass
            self._set(phase="cancelled", active=False, finished=time.time(), can_cancel=False,
                      message="Cancelled. Nothing was changed; the old place is untouched.",
                      force_save=True)
        except Exception as e:                              # noqa: BLE001
            if undo_nested is not None and not switched:     # put a nested move back, entry by entry
                try:
                    undo_nested()
                except Exception:                           # noqa: BLE001
                    pass
            if renamed and not switched:                    # put an instant move back
                try:
                    os.replace(dst, src)
                except OSError:
                    pass
            self._set(phase="error", active=False, finished=time.time(), can_cancel=False,
                      error=str(e) or e.__class__.__name__,
                      message="The move stopped. The old place is untouched (nothing was deleted).",
                      force_save=True)
        finally:
            if engine_down:
                try:
                    self.hooks.engine_start()
                except Exception:                           # noqa: BLE001
                    pass
            if began:
                try:
                    self.hooks.end()
                except Exception:                           # noqa: BLE001
                    pass
            MAINTENANCE.clear()
            self._save(True)

    def _relocate_inside(self, src: Path, dst: Path, names: list[str]):
        """Move the named top-level entries of `src` into `dst` (a new folder inside src), by renaming.
        Returns a function that puts everything back. On any failure the entries already moved are
        moved back before the error is raised, so a half-done move is never left behind."""
        self._set(phase="copying", message="Moving into the new folder (instant)…", can_cancel=True,
                  files_total=len(names), files_done=0, bytes_total=0, bytes_done=0)
        link_target = None
        if dst.exists() and _is_link(dst):
            link_target = os.readlink(dst)
            try:
                os.rmdir(dst)
            except OSError:
                os.unlink(dst)
        created: list[Path] = []
        probe = dst
        while not probe.exists() and probe != src and probe.parent != probe:
            created.append(probe)
            probe = probe.parent
        dst.mkdir(parents=True, exist_ok=True)
        moved: list[str] = []

        def undo() -> None:
            for name in reversed(moved):
                try:
                    os.replace(dst / name, src / name)
                except OSError:
                    pass
            moved.clear()
            for d in created:                                   # deepest first (created is leaf -> root)
                try:
                    d.rmdir()
                except OSError:
                    pass
            if link_target is not None and not dst.exists():
                make_link(dst, Path(link_target))

        try:
            for i, name in enumerate(names, 1):
                self._check_cancel()
                os.replace(src / name, dst / name)
                moved.append(name)
                self._set(files_done=i, current=name)
        except BaseException:
            undo()
            raise
        return undo

    def _check_cancel(self) -> None:
        if self.cancel_flag.is_set():
            raise Cancelled()

    def _copy(self, src: Path, dst: Path, resume: bool) -> None:
        dirs, files, _links = walk_tree(src)
        total = sum(f[1] for f in files)
        self._set(phase="copying", message=_PHASE_TEXT["copying"], bytes_total=total,
                  files_total=len(files), bytes_done=0, files_done=0, can_cancel=True)
        dst.mkdir(parents=True, exist_ok=True)
        for d in dirs:
            (dst / d).mkdir(parents=True, exist_ok=True)
        done = 0
        fdone = 0
        window: list[tuple[float, int, int]] = [(time.time(), 0, 0)]
        for rel, size, mtime_ns in files:
            self._check_cancel()
            s, t = src / rel, dst / rel
            self._set(current=rel)
            if os.path.lexists(t):
                if _same_file(t, size, mtime_ns):             # already there (an earlier run, or the same file)
                    done += size
                    fdone += 1
                    self._progress(done, fdone, window)
                    continue
                raise MoveError("%s already exists there with different contents, so it was NOT overwritten. "
                                "Nothing was changed." % rel)
            t.parent.mkdir(parents=True, exist_ok=True)
            part = t.with_name(t.name + ".pfpart")
            try:
                with open(s, "rb") as fi, open(part, "wb") as fo:
                    while True:
                        self._check_cancel()
                        buf = fi.read(CHUNK)
                        if not buf:
                            break
                        fo.write(buf)
                        done += len(buf)
                        self._progress(done, fdone, window)
                    fo.flush()
                    os.fsync(fo.fileno())
                os.replace(part, t)
                os.utime(t, ns=(time.time_ns(), mtime_ns))
            except Cancelled:
                try:
                    part.unlink()
                except OSError:
                    pass
                raise
            except OSError as e:
                try:
                    part.unlink()
                except OSError:
                    pass
                raise MoveError("Could not copy %s: %s" % (rel, e)) from e
            fdone += 1
            self._progress(done, fdone, window, force=True)

    def _progress(self, done: int, fdone: int, window: list, force: bool = False) -> None:
        now = time.time()
        if not force and now - window[-1][0] < 0.4:
            return
        window.append((now, done, fdone))
        while len(window) > 2 and now - window[0][0] > 8:
            window.pop(0)
        dt = window[-1][0] - window[0][0]
        speed = (window[-1][1] - window[0][1]) / dt if dt > 0.5 else self.state.get("speed_bps", 0.0)
        eta = None
        if dt > 1.0:
            rate = (_work(done, fdone) - _work(window[0][1], window[0][2])) / dt      # work per second
            left = _work(self.state["bytes_total"], self.state["files_total"]) - _work(done, fdone)
            if rate > 1e-6:
                eta = int(max(0.0, left) / rate)
        self._set(bytes_done=done, files_done=fdone, speed_bps=speed, eta_s=eta)

    def _verify(self, src: Path, dst: Path) -> None:
        _d, files, _l = walk_tree(src)
        self._set(phase="verifying", message=_PHASE_TEXT["verifying"], files_done=0,
                  files_total=len(files), speed_bps=0.0, eta_s=None, can_cancel=True, current="")
        bad = []
        for i, (rel, size, _m) in enumerate(files, 1):
            self._check_cancel()
            try:
                if (dst / rel).stat().st_size != size:
                    bad.append(rel)
            except OSError:
                bad.append(rel)
            if i % 200 == 0:
                self._set(files_done=i)
            if len(bad) >= 5:
                break
        self._set(files_done=len(files))
        if bad:
            raise MoveError("The copy does not match the original (%s…). Nothing was changed."
                            % ", ".join(bad[:3]))

    def _retire_old(self, src: Path, dst: Path, delete_old: bool, leave_link: bool) -> list[str]:
        notes: list[str] = []
        aside = src.with_name("%s.moved-%s" % (src.name, time.strftime("%Y%m%d-%H%M%S")))
        try:
            os.rename(src, aside)
        except OSError as e:
            if not delete_old:
                notes.append("The old folder is in use, so it was left where it is (%s). "
                             "It is safe to delete by hand." % e)
                return notes
            # Windows refuses to rename a folder something has open. The new copy has been
            # checked, and you asked for the old one to go: delete its files one by one.
            remove_links(src)
            left = _delete_tree_contents(src)
            if left:
                notes.append("%d old file(s) are in use and were left in %s. They are safe to delete by hand." % (left, src))
                return notes
            try:
                src.rmdir()
            except OSError:
                notes.append("the old files were deleted; an empty folder is left at %s" % src)
                return notes
            notes.append("the old folder could not be renamed (in use), so its files were deleted one by one")
            if leave_link:
                kind = make_link(src, dst)
                notes.append("left a %s at the old place" % kind if kind != "failed"
                             else "could not leave a link at the old place")
            return notes
        if leave_link:
            kind = make_link(src, dst)
            notes.append("left a %s at the old place" % kind if kind != "failed"
                         else "could not leave a link at the old place")
        if delete_old:
            remove_links(aside)
            errors: list[str] = []

            def on_err(_f, p, _e):                           # noqa: ANN001
                errors.append(str(p))

            shutil.rmtree(aside, onerror=on_err)
            if aside.exists():
                notes.append("some old files could not be deleted and were left in %s" % aside.name)
            else:
                notes.append("the old copy was deleted")
        else:
            notes.append("the old copy was kept as %s" % aside.name)
        return notes

