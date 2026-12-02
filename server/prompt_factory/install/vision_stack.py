"""Essential vision LLM stack (≤4B only). Hardware picks best quant; never exceeds E4B.

Required on **essential** and **full_ltx** (not optional). Used for evolve between
rounds, image caption assist, and LTX vision prompts.

Models (uncensored multimodal, HauhauCS):
  - Gemma-4-E2B  (~2B)  — low VRAM / low RAM
  - Gemma-4-E4B  (~4B)  — default max size (no larger models)

Quant ladder by VRAM/RAM via pick_vision_model(). Also installs llama-server
binary into bin/ when missing (ensure_llama_server — essential).
"""
from __future__ import annotations

import json
import platform
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

HF_E4B = "https://huggingface.co/HauhauCS/Gemma-4-E4B-Uncensored-HauhauCS-Aggressive/resolve/main"
HF_E2B = "https://huggingface.co/HauhauCS/Gemma-4-E2B-Uncensored-HauhauCS-Aggressive/resolve/main"

# Cap: never recommend anything larger than E4B (4B class)
MAX_PARAMS_B = 4.0


@dataclass
class VisionPick:
    id: str
    family: str  # e2b | e4b
    params_b: float
    quant: str
    model_filename: str
    mmproj_filename: str
    model_url: str
    mmproj_url: str
    model_size_gb: float
    mmproj_size_gb: float
    n_gpu_layers: int
    ctx_size: int
    reason: str

    @property
    def total_size_gb(self) -> float:
        return round(self.model_size_gb + self.mmproj_size_gb, 2)


def pick_vision_model(
    *,
    vram_gb: float = 0.0,
    ram_gb: float | None = None,
    vendor: str = "unknown",
) -> VisionPick:
    """
    Choose ≤4B vision GGUF from hardware.

    Rough guide (model + mmproj + OS/Comfy headroom):
      < 6 GB VRAM or < 12 GB RAM → E2B Q4_K_P
      6–10 GB VRAM              → E4B Q4_K_M
      10–16 GB VRAM             → E4B Q4_K_P
      ≥ 16 GB VRAM              → E4B Q5_K_P  (best quality under 4B cap)
    """
    vram = float(vram_gb or 0.0)
    ram = float(ram_gb or 0.0)

    # Always ≤ 4B
    if vram > 0 and vram < 6.0:
        return _e2b_q4(f"VRAM {vram} GB < 6 → E2B Q4 (≤4B cap)")
    if ram and ram < 12 and (vram <= 0 or vram < 8):
        return _e2b_q4(f"RAM {ram} GB low → E2B Q4 (≤4B cap)")

    if vram >= 16:
        return _e4b(
            "Q5_K_P",
            "Gemma-4-E4B-Uncensored-HauhauCS-Aggressive-Q5_K_P.gguf",
            5.4,
            f"VRAM {vram} GB ≥ 16 → E4B Q5_K_P (max quality under 4B)",
        )
    if vram >= 10:
        return _e4b(
            "Q4_K_P",
            "Gemma-4-E4B-Uncensored-HauhauCS-Aggressive-Q4_K_P.gguf",
            5.0,
            f"VRAM {vram} GB ≥ 10 → E4B Q4_K_P",
        )
    # 6–10 or unknown with decent RAM
    return _e4b(
        "Q4_K_M",
        "Gemma-4-E4B-Uncensored-HauhauCS-Aggressive-Q4_K_M.gguf",
        5.0,
        f"VRAM {vram or '?'} GB → E4B Q4_K_M (default ≤4B)",
    )


def _e2b_q4(reason: str) -> VisionPick:
    fn = "Gemma-4-E2B-Uncensored-HauhauCS-Aggressive-Q4_K_P.gguf"
    mm = "mmproj-Gemma-4-E2B-Uncensored-HauhauCS-Aggressive-f16.gguf"
    return VisionPick(
        id="vision_e2b_q4",
        family="e2b",
        params_b=2.0,
        quant="Q4_K_P",
        model_filename=fn,
        mmproj_filename=mm,
        model_url=f"{HF_E2B}/{fn}",
        mmproj_url=f"{HF_E2B}/{mm}",
        model_size_gb=3.2,
        mmproj_size_gb=0.9,
        n_gpu_layers=99,
        ctx_size=4096,
        reason=reason,
    )


def _e4b(quant: str, fn: str, size_gb: float, reason: str) -> VisionPick:
    mm = "mmproj-Gemma-4-E4B-Uncensored-HauhauCS-Aggressive-f16.gguf"
    return VisionPick(
        id=f"vision_e4b_{quant.lower()}",
        family="e4b",
        params_b=4.0,
        quant=quant,
        model_filename=fn,
        mmproj_filename=mm,
        model_url=f"{HF_E4B}/{fn}",
        mmproj_url=f"{HF_E4B}/{mm}",
        model_size_gb=size_gb,
        mmproj_size_gb=0.9,
        n_gpu_layers=99,
        ctx_size=8192,
        reason=reason,
    )


def pick_to_manifest_items(pick: VisionPick, subdir: str = "llm_gguf") -> list[dict[str, Any]]:
    """Download items for pf_build process_downloads."""
    return [
        {
            "id": pick.id,
            "name": f"Vision GGUF {pick.family.upper()} {pick.quant}",
            "category": "llm_gguf",
            "subdir": subdir,
            "filename": pick.model_filename,
            "url": pick.model_url,
            "required": True,
            "essential": True,
            "size_gb": pick.model_size_gb,
            "notes": pick.reason,
            "params_b": pick.params_b,
        },
        {
            "id": f"{pick.id}_mmproj",
            "name": f"Vision mmproj {pick.family.upper()}",
            "category": "llm_gguf",
            "subdir": subdir,
            "filename": pick.mmproj_filename,
            "url": pick.mmproj_url,
            "required": True,
            "essential": True,
            "size_gb": pick.mmproj_size_gb,
            "notes": "Required for image vision with llama-server",
        },
    ]


def ensure_llama_server(root: Path, *, vendor: str = "nvidia") -> dict[str, Any]:
    """Download llama-server into <root>/bin if missing (Vulkan build, see features.py)."""
    from prompt_factory.features import install_llama_server

    return install_llama_server(root)


def _old_ensure_llama_server(root: Path, *, vendor: str = "nvidia") -> dict[str, Any]:
    """Old way (kept for reference): /releases/latest is an empty tag now."""
    bin_dir = root / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        exe = bin_dir / "llama-server.exe"
    else:
        exe = bin_dir / "llama-server"

    if exe.is_file() and exe.stat().st_size > 1_000_000:
        return {"ok": True, "path": str(exe), "message": f"exists {exe}"}

    print("\n[vision] Installing llama-server binary…")
    try:
        api = "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest"
        req = urllib.request.Request(api, headers={"User-Agent": "PromptFactory-Vision/1.0"})
        with urllib.request.urlopen(req, timeout=60) as r:
            data = json.load(r)
        assets = data.get("assets") or []
        chosen = None
        if sys.platform == "win32":
            prefs = [
                lambda n: n.startswith("llama-") and "bin-win-cuda-12.4" in n and n.endswith(".zip"),
                lambda n: n.startswith("llama-") and "bin-win-cuda" in n and n.endswith(".zip"),
                lambda n: n.startswith("llama-") and "bin-win-cpu-x64" in n and n.endswith(".zip"),
            ]
        else:
            # Linux
            prefs = [
                lambda n: "bin-ubuntu-x64" in n and n.endswith(".tar.gz"),
                lambda n: "bin-linux" in n and "x64" in n and n.endswith(".zip"),
            ]
        for pref in prefs:
            for a in assets:
                if pref(a["name"].lower()):
                    chosen = a
                    break
            if chosen:
                break
        if not chosen:
            return {
                "ok": False,
                "message": "No llama-server asset found for this OS — install llama.cpp manually",
            }

        print(f"  release {data.get('tag_name')} → {chosen['name']}")
        archive = bin_dir / chosen["name"]
        urllib.request.urlretrieve(chosen["browser_download_url"], archive)
        extract = bin_dir / "_extract_llama"
        if extract.exists():
            shutil.rmtree(extract, ignore_errors=True)
        extract.mkdir(parents=True, exist_ok=True)
        name_l = chosen["name"].lower()
        if name_l.endswith(".zip"):
            with zipfile.ZipFile(archive, "r") as z:
                z.extractall(extract)
        else:
            # tar.gz
            import tarfile

            with tarfile.open(archive, "r:gz") as t:
                t.extractall(extract)

        pattern = "llama-server.exe" if sys.platform == "win32" else "llama-server"
        found = list(extract.rglob(pattern))
        if not found:
            return {"ok": False, "message": f"{pattern} not in archive"}
        src = found[0]
        shutil.copy2(src, exe)
        if sys.platform != "win32":
            exe.chmod(exe.stat().st_mode | 0o111)
        for dll in src.parent.glob("*.dll"):
            shutil.copy2(dll, bin_dir / dll.name)
        for so in src.parent.glob("*.so*"):
            try:
                shutil.copy2(so, bin_dir / so.name)
            except Exception:
                pass
        print(f"  installed {exe}")
        return {"ok": True, "path": str(exe), "message": f"installed {exe}"}
    except Exception as e:
        return {"ok": False, "message": str(e)}


def llm_config_block(pick: VisionPick, models_root: Path, root: Path) -> str:
    """YAML fragment for portable config."""
    mr = models_root.as_posix()
    if sys.platform == "win32":
        server_exe = (root / "bin" / "llama-server.exe").as_posix()
    else:
        server_exe = (root / "bin" / "llama-server").as_posix()
    return f"""
llm:
  provider: llama_server
  base_url: http://127.0.0.1:8088/v1
  server_host: "127.0.0.1"
  server_exe: {server_exe}
  model: {pick.model_filename}
  gguf_path: {mr}/llm_gguf/{pick.model_filename}
  mmproj_path: {mr}/llm_gguf/{pick.mmproj_filename}
  enable_mmproj: true
  n_gpu_layers: {pick.n_gpu_layers}
  ctx_size: {pick.ctx_size}
  start_timeout: 180
  auto_evolve_between_rounds: true
  # Vision pick (≤4B): {pick.family} {pick.quant} — {pick.reason}
  sampling:
    temperature: 0.55
    top_k: 64
    top_p: 0.9
    min_p: 0.05
    repeat_penalty: 1.1
  max_tokens: 400
  max_category_changes: 3
"""
