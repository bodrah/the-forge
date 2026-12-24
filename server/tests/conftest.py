"""Shared fixtures.

Every test that touches disk gets its OWN temporary outputs tree. Nothing here
may read or write the real outputs folder, the real config, or the live queue —
a test suite that can damage a working install is worse than no test suite.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

# Import the package from the checkout rather than from site-packages.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture()
def outputs(tmp_path: Path) -> Path:
    """An empty outputs/ tree in a throwaway directory."""
    root = tmp_path / "outputs"
    root.mkdir()
    return root


@pytest.fixture()
def cfg(tmp_path: Path, outputs: Path) -> dict:
    """The smallest config the gallery service needs."""
    return {"paths": {"outputs": str(outputs)}, "_root": str(tmp_path)}


@pytest.fixture()
def make_image(outputs: Path):
    """Write a fake render, optionally with a sidecar.

    The bytes are a valid WebP header so `is_written()` accepts the file.
    """

    def _make(rel: str, *, created_at: str | None = None, meta: dict | None = None) -> Path:
        p = outputs / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"RIFF\x04\x00\x00\x00WEBP" + b"\x00" * 8)
        if created_at or meta:
            jdir = p.parent / "json"
            jdir.mkdir(exist_ok=True)
            body = dict(meta or {})
            if created_at:
                body["created_at"] = created_at
            (jdir / f"{p.stem}.json").write_text(json.dumps(body), encoding="utf-8")
        return p

    return _make


@pytest.fixture(autouse=True)
def _private_queue_file(tmp_path, monkeypatch):
    """No test may read or re-save the LIVE render queue (data/video_queue.json)."""
    monkeypatch.setenv("FORGE_QUEUE_FILE", str(tmp_path / "video_queue.json"))
    # Same for the Quick Conjure batch folders and the batch ledgers: a test that
    # queues a job wrote fake batches into the live data/ and deleted real ledgers.
    monkeypatch.setenv("FORGE_QUICKGEN_DIR", str(tmp_path / "quickgen"))
    monkeypatch.setenv("FORGE_BATCH_DIR", str(tmp_path / "batch_stats"))
    monkeypatch.setenv("FORGE_CANCELLED_DIR", str(tmp_path / "cancelled_jobs"))
    # LoRA upload sessions and the saved LoRA families must never touch the live data/ either.
    monkeypatch.setenv("FORGE_UPLOAD_STATE", str(tmp_path / "lora_uploads.json"))
    monkeypatch.setenv("FORGE_LORA_FAMILIES", str(tmp_path / "lora_families.json"))
    # The downloads history too: an upload test wrote 68 fake "Completed rituals" into the REAL data/download_jobs.json.
    try:
        from prompt_factory.downloads import manager as _dm

        monkeypatch.setattr(_dm, "STATE_PATH", tmp_path / "download_jobs.json")
        monkeypatch.setattr(_dm, "_jobs", {})
        monkeypatch.setattr(_dm, "_queue", [])
    except Exception:
        pass


@pytest.fixture(autouse=True)
def _never_touch_the_real_recycle_bin(monkeypatch):
    """A test that deletes a picture through the app without its own recycle folder would drop a fake entry
    into the owner's REAL Spawning Pool (it did: 16 broken "a.webp" entries). Make that an error instead."""
    from prompt_factory import recycle as R
    from prompt_factory.config import load_config

    real = R.recycle_root
    protected = [Path(R.__file__).resolve().parents[1] / "recycle"]
    try:
        protected.append(real(load_config(None)))              # wherever the owner's real bin is configured now
    except Exception:
        pass

    def guarded(cfg):
        p = real(cfg)
        for q in protected:
            if p == q or q in p.parents:
                raise AssertionError("this test is using the REAL recycle bin (%s). Give its config "
                                     "a paths.recycle inside tmp_path." % p)
        return p

    monkeypatch.setattr(R, "recycle_root", guarded)

@pytest.fixture(autouse=True)
def _old_two_step_writer_by_default(monkeypatch):
    """The older tests were written for the two-step Transmute writer. New one-pass tests pass one_pass=True."""
    try:
        from prompt_factory.llm import client

        monkeypatch.setattr(client, "ONE_PASS_DEFAULT", False)
    except Exception:
        pass


@pytest.fixture(autouse=True)
def _private_live_times(tmp_path, monkeypatch):
    """The percent learns from real pictures (data/live_times.json). Test pictures take 3 seconds: keep them out."""
    from prompt_factory import live

    monkeypatch.setattr(live, "PATH", tmp_path / "live_times.json")
    monkeypatch.setattr(live, "_rows", None)


@pytest.fixture(autouse=True)
def _never_start_the_real_comfyui(tmp_path, monkeypatch):
    """The line starts a dead ComfyUI by itself. No test may do that with the one on this PC."""
    from prompt_factory import comfy_autostart

    monkeypatch.setattr(comfy_autostart, "LAUNCH", tmp_path / "no-launch.json")
    monkeypatch.setattr(comfy_autostart, "MARK", tmp_path / "comfy_starting.txt")
