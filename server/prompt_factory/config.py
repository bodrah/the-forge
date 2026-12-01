"""Load and validate factory config."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config.yaml"
EXAMPLE_CONFIG = ROOT / "config.example.yaml"


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    cfg_path = Path(path) if path else DEFAULT_CONFIG
    if not cfg_path.is_file():
        if EXAMPLE_CONFIG.is_file() and not path:
            cfg_path = EXAMPLE_CONFIG
        else:
            raise FileNotFoundError(
                f"Config not found: {cfg_path}. Copy config.example.yaml to config.yaml."
            )
    with cfg_path.open(encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    data["_config_path"] = str(cfg_path.resolve())
    data["_root"] = str(ROOT)
    # Defaults
    data.setdefault("ai_limits", {})
    data["ai_limits"].setdefault("max_loras", 2)
    data["ai_limits"].setdefault("max_embeddings", 1)
    data.setdefault("batch", {})
    data["batch"].setdefault("jobs_per_round", 10)
    data["batch"].setdefault("images_per_job", 4)
    data.setdefault("output", {})
    data["output"].setdefault("format", "webp")
    data["output"].setdefault("webp", {"lossless": True, "quality": 100, "method": 6})
    return data


def models_root(cfg: dict[str, Any]) -> Path:
    """Shared models folder (portable install uses paths.models_root)."""
    paths = cfg.get("paths") or {}
    if paths.get("models_root"):
        return Path(paths["models_root"])
    if paths.get("comfy_models"):
        return Path(paths["comfy_models"])
    roots = paths.get("model_roots") or []
    if roots:
        return Path(roots[0])
    return Path(cfg.get("_root") or ROOT) / "models"


def db_path(cfg: dict[str, Any]) -> Path:
    p = Path(cfg["paths"]["db"])
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def outputs_dir(cfg: dict[str, Any]) -> Path:
    p = Path(cfg["paths"]["outputs"])
    p.mkdir(parents=True, exist_ok=True)
    return p
