"""Discover any ComfyUI install before falling back to portable download.

Looks for (not running required unless noted):
  - Env: COMFYUI_PATH, COMFY_PATH, COMFYUI_ROOT
  - PF-local portable / source trees
  - ComfyUI Desktop (Electron) under LocalAppData / Programs
  - Running python/main.py or ComfyUI Desktop processes
  - Listening API on common ports (optional live probe)
  - WSL distros (\\\\wsl$\\… and wsl.exe find)
  - Docker containers (name/image/port) + host bind mounts when present
  - Common home/Documents/dev clone locations

Prefer an existing writeable install for extra_model_paths + custom_nodes.
Never assume “no Comfy” until this scan is empty.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable
from urllib.error import URLError
from urllib.request import urlopen


@dataclass
class ComfyInstall:
    root: Path
    kind: str  # portable | desktop | source | wsl | docker | env | running | unknown
    main_py: Path | None = None
    custom_nodes: Path | None = None
    writeable: bool = False
    comfy_url: str | None = None
    label: str = ""
    notes: list[str] = field(default_factory=list)
    score: int = 0

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["root"] = str(self.root)
        d["main_py"] = str(self.main_py) if self.main_py else None
        d["custom_nodes"] = str(self.custom_nodes) if self.custom_nodes else None
        return d


def _is_writeable_dir(p: Path) -> bool:
    try:
        p.mkdir(parents=True, exist_ok=True)
        test = p / ".pf_write_test"
        test.write_text("ok", encoding="utf-8")
        test.unlink(missing_ok=True)
        return True
    except Exception:
        return False


def _looks_like_comfy_root(p: Path) -> Path | None:
    """Return normalized root if this path (or child ComfyUI/) is a Comfy tree."""
    if not p:
        return None
    try:
        p = Path(p)
    except Exception:
        return None
    if not p.exists():
        return None
    # Direct main.py
    if (p / "main.py").is_file():
        return p
    # Nested ComfyUI/
    if (p / "ComfyUI" / "main.py").is_file():
        return p / "ComfyUI"
    # Portable wrapper: run_*.bat + ComfyUI subfolder
    if any(p.glob("run_*.bat")) and (p / "ComfyUI" / "main.py").is_file():
        return p / "ComfyUI"
    if any(p.glob("run_*.bat")):
        return p
    # Desktop sometimes has resources/ComfyUI or similar
    for sub in (
        p / "resources" / "ComfyUI",
        p / "resources" / "app" / "ComfyUI",
        p / "app" / "ComfyUI",
    ):
        if (sub / "main.py").is_file():
            return sub
    return None


def _resolve_custom_nodes(root: Path) -> Path | None:
    for c in (
        root / "custom_nodes",
        root / "ComfyUI" / "custom_nodes",
    ):
        if c.is_dir():
            return c
    # Desktop user data (models + custom_nodes often here)
    return None


def _desktop_user_data_candidates() -> list[Path]:
    home = Path.home()
    local = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
    roaming = Path(os.environ.get("APPDATA") or (home / "AppData" / "Roaming"))
    out: list[Path] = []
    for base in (local, roaming, home):
        if not base.is_dir():
            continue
        for name in (
            "ComfyUI",
            "comfyui-electron",
            "@comfyorgcomfyui-electron",
            "ComfyUI-Desktop",
            "comfyui_desktop",
        ):
            out.append(base / name)
            out.append(base / "Programs" / name)
    # Electron apps under Local\\Programs
    programs = local / "Programs"
    if programs.is_dir():
        try:
            for child in programs.iterdir():
                if "comfy" in child.name.lower():
                    out.append(child)
        except Exception:
            pass
    return out


def _probe_api(url: str, timeout: float = 1.5) -> bool:
    try:
        with urlopen(url.rstrip("/") + "/system_stats", timeout=timeout) as r:
            return int(getattr(r, "status", 200) or 200) < 500
    except Exception:
        return False


def _score_install(kind: str, writeable: bool, has_main: bool, live: bool) -> int:
    score = 0
    kind_scores = {
        "env": 100,
        "running": 90,
        "portable": 70,
        "source": 75,
        "desktop": 80,
        "wsl": 55,
        "docker": 50,
        "unknown": 20,
    }
    score += kind_scores.get(kind, 20)
    if writeable:
        score += 40
    if has_main:
        score += 25
    if live:
        score += 30
    return score


def _make_install(
    root: Path,
    kind: str,
    *,
    comfy_url: str | None = None,
    notes: list[str] | None = None,
) -> ComfyInstall | None:
    resolved = _looks_like_comfy_root(root)
    # Desktop user-data may not have main.py but has custom_nodes + models
    if not resolved:
        cn = root / "custom_nodes"
        if cn.is_dir() and (
            (root / "models").is_dir()
            or any(cn.iterdir()) if cn.is_dir() else False
        ):
            writeable = _is_writeable_dir(root)
            live = bool(comfy_url and _probe_api(comfy_url))
            return ComfyInstall(
                root=root,
                kind=kind if kind != "unknown" else "desktop",
                main_py=None,
                custom_nodes=cn if cn.is_dir() else None,
                writeable=writeable,
                comfy_url=comfy_url,
                label=f"{kind}: {root} (user data)",
                notes=(notes or []) + ["user-data style (no main.py)"],
                score=_score_install(kind, writeable, False, live),
            )
        return None

    main_py = resolved / "main.py" if (resolved / "main.py").is_file() else None
    # Prefer root that contains main for writes
    write_root = resolved if main_py else root
    cn = _resolve_custom_nodes(resolved) or _resolve_custom_nodes(root)
    if cn is None and main_py:
        cn = resolved / "custom_nodes"
    writeable = _is_writeable_dir(write_root if cn is None else (cn.parent if cn else write_root))
    live = bool(comfy_url and _probe_api(comfy_url))
    return ComfyInstall(
        root=resolved if main_py else root,
        kind=kind,
        main_py=main_py,
        custom_nodes=cn,
        writeable=writeable,
        comfy_url=comfy_url,
        label=f"{kind}: {resolved if main_py else root}",
        notes=list(notes or []),
        score=_score_install(kind, writeable, main_py is not None, live),
    )


def _from_env() -> list[ComfyInstall]:
    out: list[ComfyInstall] = []
    for key in ("COMFYUI_PATH", "COMFY_PATH", "COMFYUI_ROOT", "COMFY_ROOT"):
        val = os.environ.get(key)
        if not val:
            continue
        inst = _make_install(Path(val), "env", notes=[f"from ${key}"])
        if inst:
            out.append(inst)
    # URL override does not give a path
    return out


def _from_pf_and_home(pf_root: Path) -> list[ComfyInstall]:
    home = Path.home()
    candidates = [
        (pf_root / "ComfyUI_windows_portable", "portable"),
        (pf_root / "ComfyUI", "source"),
        (pf_root / "ComfyUI_linux", "source"),
        (pf_root.parent / "App" / "ComfyUI", "source"),
        (Path("C:/ComfyUI"), "source"),
        (home / "ComfyUI", "source"),
        (home / "comfy" / "ComfyUI", "source"),
        (home / "Documents" / "ComfyUI", "source"),
        (home / "source" / "ComfyUI", "source"),
        (home / "src" / "ComfyUI", "source"),
        (home / "dev" / "ComfyUI", "source"),
        (home / "git" / "ComfyUI", "source"),
        (Path("/opt/ComfyUI"), "source"),
        (Path("/workspace/ComfyUI"), "source"),
    ]
    out: list[ComfyInstall] = []
    for path, kind in candidates:
        inst = _make_install(path, kind)
        if inst:
            out.append(inst)
    return out


def _from_desktop() -> list[ComfyInstall]:
    out: list[ComfyInstall] = []
    for path in _desktop_user_data_candidates():
        # Install dir (app) vs user data
        inst = _make_install(path, "desktop")
        if inst:
            out.append(inst)
        # nested user data
        for sub in ("user", "User Data", "resources", "ComfyUI"):
            inst2 = _make_install(path / sub, "desktop")
            if inst2:
                out.append(inst2)
    # Scan LocalAppData one level for *comfy*
    local = Path(os.environ.get("LOCALAPPDATA") or "")
    if local.is_dir():
        try:
            for child in local.iterdir():
                if "comfy" in child.name.lower() and child.is_dir():
                    inst = _make_install(child, "desktop")
                    if inst:
                        out.append(inst)
                    # Desktop often: Local\\ComfyUI\\...
                    for sub in child.rglob("main.py"):
                        if sub.parent.name.lower() in ("comfyui", "comfy"):
                            inst = _make_install(sub.parent, "desktop")
                            if inst:
                                out.append(inst)
                            break
        except Exception:
            pass
    return out


def _from_running_processes() -> list[ComfyInstall]:
    out: list[ComfyInstall] = []
    if sys.platform == "win32":
        try:
            r = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "Get-CimInstance Win32_Process | "
                    "Where-Object { $_.CommandLine -match 'ComfyUI|comfyui|main\\.py' } | "
                    "Select-Object -ExpandProperty CommandLine",
                ],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            for line in (r.stdout or "").splitlines():
                line = line.strip()
                if not line:
                    continue
                # extract paths ending in main.py or ComfyUI folders
                for m in re.finditer(r'([A-Za-z]:\\[^"\']+?ComfyUI[^"\']*)', line, re.I):
                    raw = m.group(1)
                    # trim at main.py
                    if "main.py" in raw.lower():
                        raw = re.split(r"(?i)main\.py", raw)[0].rstrip("\\/")
                    inst = _make_install(Path(raw), "running", notes=["from process cmdline"])
                    if inst:
                        out.append(inst)
                for m in re.finditer(r'([A-Za-z]:\\[^"\']+main\.py)', line, re.I):
                    inst = _make_install(Path(m.group(1)).parent, "running", notes=["from main.py cmdline"])
                    if inst:
                        out.append(inst)
        except Exception:
            pass
    else:
        try:
            r = subprocess.run(
                ["ps", "aux"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            for line in (r.stdout or "").splitlines():
                if "ComfyUI" not in line and "main.py" not in line:
                    continue
                for m in re.finditer(r"(/[^\s]+ComfyUI[^\s]*)", line):
                    inst = _make_install(Path(m.group(1)), "running")
                    if inst:
                        out.append(inst)
        except Exception:
            pass
    return out


def _from_live_ports(ports: Iterable[int] = (8188, 8000, 8189, 3000)) -> list[str]:
    urls: list[str] = []
    for port in ports:
        for host in ("127.0.0.1", "localhost"):
            url = f"http://{host}:{port}"
            if _probe_api(url):
                urls.append(url)
    return urls


def _from_wsl() -> list[ComfyInstall]:
    out: list[ComfyInstall] = []
    if sys.platform != "win32" or not shutil.which("wsl"):
        return out
    # List distros
    try:
        r = subprocess.run(
            ["wsl", "-l", "-q"],
            capture_output=True,
            timeout=10,
            check=False,
        )
        # wsl -l outputs UTF-16 often
        raw = r.stdout
        text = ""
        for enc in ("utf-16-le", "utf-8", "utf-16"):
            try:
                text = raw.decode(enc)
                break
            except Exception:
                continue
        distros = [d.strip().strip("\x00") for d in text.splitlines() if d.strip().strip("\x00")]
    except Exception:
        distros = []

    # Keep WSL scan cheap (build UX) — shallow known paths only
    search_cmd = (
        "for d in $HOME/ComfyUI $HOME/comfy/ComfyUI $HOME/ComfyUI_linux "
        "$HOME/ComfyUI_windows_portable/ComfyUI /opt/ComfyUI /workspace/ComfyUI "
        "/comfyui /app /opt/comfyui; do "
        "[ -f \"$d/main.py\" ] && echo \"$d\"; done"
    )
    for distro in distros or [""]:
        try:
            cmd = ["wsl"]
            if distro:
                cmd += ["-d", distro]
            cmd += ["-e", "bash", "-lc", search_cmd]
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
            paths = [ln.strip() for ln in (r.stdout or "").splitlines() if ln.strip().startswith("/")]
        except Exception:
            paths = []
        for lp in paths:
            # Map to \\wsl$\Distro\path
            if distro:
                win = Path(f"\\\\wsl$\\{distro}") / lp.lstrip("/").replace("/", "\\")
            else:
                win = Path(r"\\wsl$") / "localhost" / lp.lstrip("/").replace("/", "\\")
            # Also try wslpath -w
            try:
                cmd2 = ["wsl"]
                if distro:
                    cmd2 += ["-d", distro]
                cmd2 += ["-e", "wslpath", "-w", lp]
                r2 = subprocess.run(cmd2, capture_output=True, text=True, timeout=10, check=False)
                if r2.returncode == 0 and r2.stdout.strip():
                    win = Path(r2.stdout.strip())
            except Exception:
                pass
            inst = _make_install(
                win,
                "wsl",
                notes=[f"WSL distro={distro or 'default'} linux_path={lp}"],
            )
            if inst:
                out.append(inst)
            # Even if Windows path not accessible, record linux path in notes-only install
            elif lp:
                out.append(
                    ComfyInstall(
                        root=Path(lp),
                        kind="wsl",
                        main_py=Path(lp) / "main.py",
                        custom_nodes=Path(lp) / "custom_nodes",
                        writeable=False,
                        label=f"wsl:{distro or 'default'}:{lp}",
                        notes=[
                            f"Linux path only (open via wsl): {lp}",
                            "Set COMFYUI_PATH via \\\\wsl$\\… for Windows-side writes",
                        ],
                        score=40,
                    )
                )
    return out


def _from_docker() -> list[ComfyInstall]:
    out: list[ComfyInstall] = []
    if not shutil.which("docker"):
        return out
    try:
        r = subprocess.run(
            [
                "docker",
                "ps",
                "-a",
                "--format",
                "{{.ID}}\t{{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if r.returncode != 0:
            return out
    except Exception:
        return out

    for line in (r.stdout or "").splitlines():
        parts = line.split("\t")
        if len(parts) < 5:
            continue
        cid, name, image, status, ports = parts[0], parts[1], parts[2], parts[3], parts[4]
        blob = f"{name} {image}".lower()
        if not any(x in blob for x in ("comfy", "comfyui")):
            continue
        # Parse host port
        url = None
        m = re.search(r"0\.0\.0\.0:(\d+)->8188", ports) or re.search(
            r"127\.0\.0\.1:(\d+)->8188", ports
        ) or re.search(r":(\d+)->8188", ports)
        if m:
            url = f"http://127.0.0.1:{m.group(1)}"
        elif "8188/tcp" in ports:
            url = "http://127.0.0.1:8188"

        # Inspect mounts for host binds we can write
        host_paths: list[Path] = []
        try:
            r2 = subprocess.run(
                ["docker", "inspect", cid],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if r2.returncode == 0:
                data = json.loads(r2.stdout)
                mounts = (data[0] or {}).get("Mounts") or []
                for mnt in mounts:
                    src = mnt.get("Source") or ""
                    dest = (mnt.get("Destination") or "").lower()
                    if not src:
                        continue
                    if any(
                        x in dest
                        for x in (
                            "comfy",
                            "custom_nodes",
                            "models",
                            "app",
                            "workspace",
                        )
                    ):
                        host_paths.append(Path(src))
        except Exception:
            pass

        notes = [
            f"docker name={name} image={image}",
            f"status={status}",
            f"ports={ports}",
        ]
        found_any = False
        for hp in host_paths:
            inst = _make_install(hp, "docker", comfy_url=url, notes=notes)
            if inst:
                out.append(inst)
                found_any = True
            elif hp.is_dir():
                # bind mount root
                cn = hp / "custom_nodes"
                out.append(
                    ComfyInstall(
                        root=hp,
                        kind="docker",
                        main_py=None,
                        custom_nodes=cn if cn.is_dir() else None,
                        writeable=_is_writeable_dir(hp),
                        comfy_url=url,
                        label=f"docker-mount:{hp}",
                        notes=notes + [f"host mount {hp}"],
                        score=_score_install("docker", _is_writeable_dir(hp), False, bool(url)),
                    )
                )
                found_any = True
        if not found_any:
            out.append(
                ComfyInstall(
                    root=Path(f"/docker/{name}"),
                    kind="docker",
                    writeable=False,
                    comfy_url=url,
                    label=f"docker:{name}",
                    notes=notes
                    + [
                        "No host bind mounts detected — PF can use API URL only; "
                        "mount models/custom_nodes for write access",
                    ],
                    score=_score_install("docker", False, False, bool(url and _probe_api(url))),
                )
            )
    return out


def discover_comfy_installs(pf_root: Path | None = None) -> list[ComfyInstall]:
    """Full scan; de-dupe by resolved root; highest score first."""
    pf_root = Path(pf_root or Path.cwd())
    found: list[ComfyInstall] = []
    found.extend(_from_env())
    found.extend(_from_pf_and_home(pf_root))
    if sys.platform == "win32":
        found.extend(_from_desktop())
        found.extend(_from_wsl())
    found.extend(_from_running_processes())
    found.extend(_from_docker())

    # Attach live URLs to best matching installs
    live_urls = _from_live_ports()
    if live_urls:
        for inst in found:
            if not inst.comfy_url:
                inst.comfy_url = live_urls[0]
                inst.score = _score_install(
                    inst.kind,
                    inst.writeable,
                    inst.main_py is not None,
                    True,
                )
        # synthetic API-only entry if nothing else
        if not found:
            for url in live_urls:
                found.append(
                    ComfyInstall(
                        root=Path("."),
                        kind="running",
                        writeable=False,
                        comfy_url=url,
                        label=f"api-only:{url}",
                        notes=[
                            "Comfy API is up but install path unknown",
                            "Set COMFYUI_PATH so PF can install nodes / extra_model_paths",
                        ],
                        score=60,
                    )
                )

    # De-dupe
    by_key: dict[str, ComfyInstall] = {}
    for inst in found:
        try:
            key = str(inst.root.resolve()).lower()
        except Exception:
            key = str(inst.root).lower()
        # docker synthetic paths
        if inst.kind == "docker" and str(inst.root).startswith("/docker/"):
            key = inst.label.lower()
        prev = by_key.get(key)
        if not prev or inst.score > prev.score:
            by_key[key] = inst

    ranked = sorted(by_key.values(), key=lambda x: x.score, reverse=True)
    return ranked


def pick_primary_comfy(pf_root: Path | None = None) -> ComfyInstall | None:
    installs = discover_comfy_installs(pf_root)
    if not installs:
        return None
    # Prefer writeable with main.py, then writeable custom_nodes, then any live API
    def key(i: ComfyInstall) -> tuple:
        return (
            1 if i.writeable and i.main_py else 0,
            1 if i.writeable and i.custom_nodes else 0,
            1 if i.writeable else 0,
            1 if i.main_py else 0,
            1 if i.comfy_url else 0,
            i.score,
        )

    return sorted(installs, key=key, reverse=True)[0]


def apply_extra_model_paths(
    models_root: Path,
    installs: list[ComfyInstall],
    *,
    local_copy: Path | None = None,
) -> list[Path]:
    """Write extra_model_paths.yaml into every writeable install we can."""
    content = f"""# Auto-generated by Prompt Factory — shared models root
promptfactory:
    base_path: {models_root.as_posix()}/
    checkpoints: checkpoints/
    loras: loras/
    embeddings: embeddings/
    diffusion_models: diffusion_models/
    text_encoders: text_encoders/
    vae: vae/
    ultralytics: ultralytics/
"""
    written: list[Path] = []
    if local_copy:
        try:
            local_copy.write_text(content, encoding="utf-8")
            written.append(local_copy)
        except Exception:
            pass

    for inst in installs:
        if not inst.writeable:
            continue
        targets = []
        root = inst.root
        targets.append(root / "extra_model_paths.yaml")
        if (root / "ComfyUI").is_dir():
            targets.append(root / "ComfyUI" / "extra_model_paths.yaml")
        # Desktop user data: put next to custom_nodes parent
        if inst.custom_nodes:
            targets.append(inst.custom_nodes.parent / "extra_model_paths.yaml")
        for dest in targets:
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(content, encoding="utf-8")
                written.append(dest)
            except Exception:
                continue
    return written
