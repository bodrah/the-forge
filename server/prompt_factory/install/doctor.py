"""Environment health checks (doctor)."""
from __future__ import annotations

import json
import shutil
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class Check:
    id: str
    status: str  # pass | fail | warn | skip
    message: str
    fix: str = ""


@dataclass
class DoctorReport:
    checks: list[Check] = field(default_factory=list)
    ok: bool = True

    def add(self, check: Check) -> None:
        self.checks.append(check)
        if check.status == "fail":
            self.ok = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "checks": [asdict(c) for c in self.checks],
        }

    def summary_text(self) -> str:
        lines = ["Prompt Factory doctor", "=" * 40]
        for c in self.checks:
            mark = {"pass": "OK  ", "fail": "FAIL", "warn": "WARN", "skip": "SKIP"}.get(
                c.status, c.status
            )
            lines.append(f"[{mark}] {c.id}: {c.message}")
            if c.fix and c.status in ("fail", "warn"):
                lines.append(f"       fix: {c.fix}")
        lines.append("=" * 40)
        lines.append("OVERALL: " + ("PASS" if self.ok else "FAIL"))
        return "\n".join(lines)


def _models_root(cfg: dict) -> Path:
    paths = cfg.get("paths") or {}
    if paths.get("models_root"):
        return Path(paths["models_root"])
    roots = paths.get("model_roots") or []
    if roots:
        return Path(roots[0])
    return Path(paths.get("comfy_models") or "models")


def run_doctor(cfg: dict | None = None, *, root: Path | None = None) -> DoctorReport:
    from prompt_factory.config import load_config

    report = DoctorReport()
    root = root or Path(__file__).resolve().parents[2]

    # Python
    py_ok = sys.version_info >= (3, 11)
    report.add(
        Check(
            "python",
            "pass" if py_ok else "fail",
            f"{sys.version.split()[0]} ({sys.executable})",
            "Install official CPython 3.11–3.13 (not Conda)",
        )
    )
    if "conda" in sys.version.lower() or "conda" in sys.executable.lower():
        report.add(
            Check(
                "conda",
                "warn",
                "Conda-like environment detected",
                "Prefer official CPython for this project",
            )
        )

    # ffmpeg
    ff = shutil.which("ffmpeg")
    report.add(
        Check(
            "ffmpeg",
            "pass" if ff else "warn",
            ff or "not on PATH",
            "Install ffmpeg for LTX WebP conversion",
        )
    )

    # config
    try:
        c = cfg or load_config()
        report.add(Check("config", "pass", f"loaded {_safe(c.get('_config_path'))}"))
    except Exception as e:
        report.add(
            Check(
                "config",
                "fail",
                str(e),
                "Run build.bat or copy config.example.yaml → config.yaml",
            )
        )
        return report

    # models root
    mroot = _models_root(c)
    report.add(
        Check(
            "models_root",
            "pass" if mroot.is_dir() else "warn",
            str(mroot),
            "Create models/ via build or set paths.models_root",
        )
    )

    # essential folders
    for sub, label in (
        ("checkpoints", "checkpoints"),
        ("loras", "loras"),
        ("embeddings", "embeddings"),
    ):
        p = mroot / sub
        n = len(list(p.rglob("*.safetensors"))) if p.is_dir() else 0
        report.add(
            Check(
                f"models_{sub}",
                "pass" if n > 0 else "warn",
                f"{n} .safetensors under {sub}/",
                f"Download Essential pack or place files in {p}",
            )
        )

    # LTX optional
    ltx_unet = mroot / "diffusion_models"
    ltx_n = len(list(ltx_unet.rglob("*.gguf"))) + len(list(ltx_unet.rglob("*.safetensors"))) if ltx_unet.is_dir() else 0
    report.add(
        Check(
            "models_ltx",
            "pass" if ltx_n > 0 else "skip",
            f"{ltx_n} diffusion files (GGUF/safetensors)" if ltx_n else "no LTX weights (OK if Essential-only)",
            "Choose Full LTX in build or download LTX core into models/diffusion_models",
        )
    )

    # DB
    db = Path((c.get("paths") or {}).get("db") or root / "data" / "factory.db")
    report.add(
        Check(
            "database",
            "pass" if db.is_file() else "warn",
            str(db),
            "python -m prompt_factory scan  (after models present)",
        )
    )

    # tags
    tags = Path((c.get("paths") or {}).get("tag_lists_dir") or root / "data" / "tag_lists")
    csvs = list(tags.glob("*.csv")) if tags.is_dir() else []
    report.add(
        Check(
            "tag_csv",
            "pass" if csvs else "warn",
            f"{len(csvs)} csv in tag_lists",
            "Keep data/tag_lists/*.csv and run tag import / scan",
        )
    )

    # Comfy
    url = (c.get("paths") or {}).get("comfy_url") or "http://127.0.0.1:8188"
    try:
        from prompt_factory.comfy.client import ComfyClient

        client = ComfyClient(url)
        alive = client.alive()
        report.add(
            Check(
                "comfy",
                "pass" if alive else "warn",
                f"{'online' if alive else 'offline'} @ {url}",
                "Start portable ComfyUI or set paths.comfy_url",
            )
        )
        if alive:
            needed = [
                "CheckpointLoaderSimple",
                "LoraLoader",
                "UnetLoaderGGUF",
                "LTXVImgToVideo",
                "VHS_VideoCombine",
            ]
            missing = [n for n in needed if not client.has_node(n)]
            # stills can work without LTX nodes
            ltx_missing = [n for n in ("UnetLoaderGGUF", "LTXVImgToVideo", "VHS_VideoCombine") if n in missing]
            core_missing = [n for n in missing if n not in ltx_missing]
            if core_missing:
                report.add(
                    Check(
                        "comfy_nodes_core",
                        "fail",
                        f"missing: {', '.join(core_missing)}",
                        "Update Comfy / install custom nodes",
                    )
                )
            else:
                report.add(Check("comfy_nodes_core", "pass", "CheckpointLoader + LoraLoader OK"))
            if ltx_missing:
                report.add(
                    Check(
                        "comfy_nodes_ltx",
                        "warn",
                        f"LTX-related missing: {', '.join(ltx_missing)}",
                        "Install ComfyUI-GGUF, ComfyUI-LTXVideo, VideoHelperSuite for Full LTX",
                    )
                )
            else:
                report.add(Check("comfy_nodes_ltx", "pass", "LTX / GGUF / VHS nodes present"))
    except Exception as e:
        report.add(Check("comfy", "warn", f"check error: {e}", "Start ComfyUI"))

    # torch
    try:
        import torch

        cuda = torch.cuda.is_available()
        dev = torch.cuda.get_device_name(0) if cuda else "cpu"
        report.add(
            Check(
                "torch",
                "pass",
                f"{torch.__version__} device={dev} cuda={cuda}",
            )
        )
    except ImportError:
        report.add(
            Check(
                "torch",
                "warn",
                "torch not installed in this Python",
                "build installs torch for PF tools; Comfy portable has its own",
            )
        )

    # ultralytics (Detail tab) — essential
    try:
        import ultralytics

        report.add(
            Check(
                "ultralytics",
                "pass",
                f"ultralytics {getattr(ultralytics, '__version__', '?')}",
            )
        )
    except ImportError:
        report.add(
            Check(
                "ultralytics",
                "fail",
                "ultralytics not installed (required for Detail tab)",
                "pip install ultralytics  OR  re-run build.bat",
            )
        )

    # detailer weights present?
    try:
        ultra_root = _models_root(c) / "ultralytics"
        bbox = ultra_root / "bbox"
        segm = ultra_root / "segm"
        n_bbox = len(list(bbox.glob("*.pt"))) if bbox.is_dir() else 0
        n_segm = len(list(segm.glob("*.pt"))) if segm.is_dir() else 0
        if n_bbox + n_segm > 0:
            report.add(
                Check(
                    "detailer_weights",
                    "pass",
                    f"{n_bbox} bbox + {n_segm} segm under {ultra_root}",
                )
            )
        else:
            report.add(
                Check(
                    "detailer_weights",
                    "warn",
                    f"no .pt detailers under {ultra_root}",
                    "build --tier essential downloads ultralytics_detailers pack",
                )
            )
    except Exception as e:
        report.add(Check("detailer_weights", "warn", str(e)))

    # llama-server binary — essential (evolve + vision captions)
    try:
        from prompt_factory.llm.server import resolve_llama_server_exe

        exe = resolve_llama_server_exe(c)
        if exe and Path(exe).is_file():
            report.add(
                Check(
                    "llama_server",
                    "pass",
                    str(exe),
                )
            )
        else:
            win = sys.platform == "win32"
            default_bin = root / "bin" / ("llama-server.exe" if win else "llama-server")
            report.add(
                Check(
                    "llama_server",
                    "fail",
                    "llama-server binary not found (required for evolve / vision)",
                    f"python scripts/install_llama_server.py  OR  re-run build.bat "
                    f"(expects {default_bin})",
                )
            )
    except Exception as e:
        report.add(
            Check(
                "llama_server",
                "fail",
                f"check error: {e}",
                "python scripts/install_llama_server.py",
            )
        )

    # Vision GGUF + mmproj — essential; paths from config or models_root/llm_gguf
    try:
        llm = c.get("llm") or {}
        gguf = Path(llm.get("gguf_path") or "")
        mmproj = Path(llm.get("mmproj_path") or "")
        llm_dir = mroot / "llm_gguf"
        ggufs = list(llm_dir.glob("*.gguf")) if llm_dir.is_dir() else []
        model_ggufs = [p for p in ggufs if "mmproj" not in p.name.lower()]
        mmproj_ggufs = [p for p in ggufs if "mmproj" in p.name.lower()]

        if gguf.is_file():
            report.add(Check("vision_gguf", "pass", str(gguf)))
        elif model_ggufs:
            report.add(
                Check(
                    "vision_gguf",
                    "pass",
                    f"{len(model_ggufs)} model GGUF under {llm_dir} "
                    f"(config llm.gguf_path missing/empty — using folder scan)",
                )
            )
        else:
            report.add(
                Check(
                    "vision_gguf",
                    "fail",
                    "no vision model GGUF (required on essential/full_ltx)",
                    "build --tier essential picks best ≤4B quant for your VRAM/RAM "
                    "into models/llm_gguf/",
                )
            )

        if mmproj.is_file():
            report.add(Check("vision_mmproj", "pass", str(mmproj)))
        elif mmproj_ggufs:
            report.add(
                Check(
                    "vision_mmproj",
                    "pass",
                    f"{len(mmproj_ggufs)} mmproj under {llm_dir}",
                )
            )
        else:
            report.add(
                Check(
                    "vision_mmproj",
                    "fail",
                    "no vision mmproj GGUF (required for image vision with llama-server)",
                    "build downloads matching mmproj next to the HW-picked vision model",
                )
            )
    except Exception as e:
        report.add(Check("vision_gguf", "warn", str(e)))

    return report


def _safe(x: Any) -> str:
    return str(x or "")
