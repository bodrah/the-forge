"""API key resolution for Downloads tab.

Priority (CivitAI):
  1. env CIVITAI_API_KEY / CIVITAI_TOKEN
  2. config.yaml → downloads.civitai_api_key
  3. data/download_keys.json (local, gitignored)
  4. DonutNodes config.yaml on this machine (optional discovery)

Priority (HF):
  1. env HF_TOKEN / HUGGING_FACE_HUB_TOKEN
  2. config.yaml → downloads.hf_token
  3. data/download_keys.json
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
KEYS_PATH = ROOT / "data" / "download_keys.json"

# Local Comfy DonutNodes config (machine-local guide; never committed)
_DONUT_CONFIG_CANDIDATES = [
    Path(os.environ.get("COMFYUI_PATH", "")) / "custom_nodes" / "ComfyUI-DonutNodes" / "config.yaml",
    Path.home() / "ComfyUI" / "custom_nodes" / "ComfyUI-DonutNodes" / "config.yaml",
]

# ComfyUI-LoRA-Manager settings (often has civitai_api_key)
_LORA_MANAGER_SETTINGS = [
    Path(os.environ.get("LOCALAPPDATA", "")) / "ComfyUI-LoRA-Manager" / "settings.json",
    Path(os.environ.get("APPDATA", "")) / "ComfyUI-LoRA-Manager" / "settings.json",
    Path.home() / "ComfyUI" / "custom_nodes" / "ComfyUI-Lora-Manager" / "settings.json",
]

_HF_TOKEN_FILES = [
    Path.home() / ".cache" / "huggingface" / "token",
    Path.home() / ".huggingface" / "token",
    Path(os.environ.get("HF_HOME", "")) / "token",
]


@dataclass
class KeysStatus:
    civitai_set: bool
    hf_set: bool
    civitai_source: str | None = None
    hf_source: str | None = None
    tab_unlocked: bool = False
    # never include raw secrets in API responses
    civitai_hint: str = ""
    hf_hint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "civitai_set": self.civitai_set,
            "hf_set": self.hf_set,
            "civitai_source": self.civitai_source,
            "hf_source": self.hf_source,
            "tab_unlocked": self.tab_unlocked,
            "civitai_hint": self.civitai_hint,
            "hf_hint": self.hf_hint,
            "message": (
                "The Summoning Circle is open."
                if self.civitai_set and self.hf_set
                else "Missing: "
                + " + ".join(
                    n
                    for n, ok in (("CivitAI key", self.civitai_set), ("HF token", self.hf_set))
                    if not ok
                )
                + " — those downloads will error until sealed."
            ),
        }


def _mask(key: str | None) -> str:
    if not key:
        return ""
    k = key.strip()
    if len(k) <= 8:
        return "••••"
    return k[:4] + "…" + k[-4:]


def _read_json_keys() -> dict[str, str]:
    if not KEYS_PATH.is_file():
        return {}
    try:
        data = json.loads(KEYS_PATH.read_text(encoding="utf-8"))
        return {
            "civitai_api_key": (data.get("civitai_api_key") or "").strip(),
            "hf_token": (data.get("hf_token") or "").strip(),
        }
    except Exception:
        return {}


def _read_donut_civitai_key() -> str | None:
    for p in _DONUT_CONFIG_CANDIDATES:
        if not p or not str(p) or not p.is_file():
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
            # simple yaml: api_key: value under civitai:
            in_civit = False
            for line in text.splitlines():
                s = line.strip()
                if s.startswith("civitai:"):
                    in_civit = True
                    continue
                if in_civit and s and not s.startswith("#") and not line.startswith(" ") and not line.startswith("\t"):
                    # left the block
                    if ":" in s and not s.startswith("api_key"):
                        in_civit = False
                if in_civit and "api_key" in s:
                    # api_key: xxx
                    parts = s.split(":", 1)
                    if len(parts) == 2:
                        val = parts[1].strip().strip("\"'")
                        if val and val.lower() not in ("null", "none", ""):
                            return val
        except Exception:
            continue
    return None


def _read_lora_manager_civitai_key() -> str | None:
    for p in _LORA_MANAGER_SETTINGS:
        if not p or not str(p).strip("\\") or not p.is_file():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            k = (data.get("civitai_api_key") or data.get("civitaiApiKey") or "").strip()
            if k:
                return k
        except Exception:
            continue
    return None


def _read_hf_token_file() -> str | None:
    for p in _HF_TOKEN_FILES:
        if not p or not str(p).strip("\\") or not p.is_file():
            continue
        try:
            t = p.read_text(encoding="utf-8", errors="ignore").strip()
            if t and not t.startswith("#"):
                return t.splitlines()[0].strip()
        except Exception:
            continue
    return None


def get_civitai_key(cfg: dict[str, Any] | None = None) -> tuple[str | None, str | None]:
    """Return (key, source_label). Searches env, config, local files, LoRA Manager, DonutNodes."""
    env = (os.environ.get("CIVITAI_API_KEY") or os.environ.get("CIVITAI_TOKEN") or "").strip()
    if env:
        return env, "env"
    if cfg:
        dl = cfg.get("downloads") or {}
        k = (dl.get("civitai_api_key") or dl.get("civitai_token") or "").strip()
        if k:
            return k, "config.yaml"
    file_k = _read_json_keys().get("civitai_api_key") or ""
    if file_k:
        return file_k, "data/download_keys.json"
    lm = _read_lora_manager_civitai_key()
    if lm:
        return lm, "ComfyUI-LoRA-Manager settings"
    donut = _read_donut_civitai_key()
    if donut:
        return donut, "donut_nodes"
    return None, None


def get_hf_token(cfg: dict[str, Any] | None = None) -> tuple[str | None, str | None]:
    env = (
        os.environ.get("HF_TOKEN")
        or os.environ.get("HUGGING_FACE_HUB_TOKEN")
        or os.environ.get("HUGGINGFACE_HUB_TOKEN")
        or ""
    ).strip()
    if env:
        return env, "env"
    if cfg:
        dl = cfg.get("downloads") or {}
        k = (dl.get("hf_token") or dl.get("huggingface_token") or "").strip()
        if k:
            return k, "config.yaml"
    file_k = _read_json_keys().get("hf_token") or ""
    if file_k:
        return file_k, "data/download_keys.json"
    tok = _read_hf_token_file()
    if tok:
        return tok, "huggingface token file"
    return None, None


def load_download_keys(cfg: dict[str, Any] | None = None) -> KeysStatus:
    civ, civ_src = get_civitai_key(cfg)
    hf, hf_src = get_hf_token(cfg)
    # The circle is never locked — missing keys error at download time instead
    unlocked = True
    return KeysStatus(
        civitai_set=bool(civ),
        hf_set=bool(hf),
        civitai_source=civ_src,
        hf_source=hf_src,
        tab_unlocked=unlocked,
        civitai_hint=_mask(civ),
        hf_hint=_mask(hf),
    )


def save_download_keys(
    *,
    civitai_api_key: str | None = None,
    hf_token: str | None = None,
) -> KeysStatus:
    """Persist keys to data/download_keys.json (never logs raw values)."""
    existing = _read_json_keys()
    if civitai_api_key is not None:
        existing["civitai_api_key"] = civitai_api_key.strip()
    if hf_token is not None:
        existing["hf_token"] = hf_token.strip()
    KEYS_PATH.parent.mkdir(parents=True, exist_ok=True)
    KEYS_PATH.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")
    return load_download_keys()
