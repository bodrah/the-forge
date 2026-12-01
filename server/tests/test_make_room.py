"""make_room_for_llm: restart the image engine only when it is in the way."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from prompt_factory.llm import client  # noqa: E402


class _R:
    def __init__(self, data):
        self._d = data

    def json(self):
        return self._d


def _wire(monkeypatch, tmp_path, *, ps, queue, held_gb):
    calls = []

    def fake_get(url, timeout=0):
        if url.endswith("/api/ps"):
            return _R({"models": ps})
        if url.endswith("/queue"):
            return _R(queue)
        if url.endswith("/system_stats"):
            tot = 43 * 2**30
            return _R({"devices": [{"vram_total": tot, "vram_free": tot - held_gb * 2**30}]})
        raise AssertionError(url)

    class _P:
        returncode = 0

    def fake_run(args, **kw):
        calls.append(args)
        (tmp_path / "data").mkdir(exist_ok=True)
        (tmp_path / "data" / "comfy_restart.done").write_text("x")
        return _P()

    monkeypatch.setattr(client.requests, "get", fake_get)
    monkeypatch.setattr(client.os if hasattr(client, "os") else __import__("os"), "name", "nt", raising=False)
    import subprocess
    monkeypatch.setattr(subprocess, "run", fake_run)
    import prompt_factory.config as cfgmod
    monkeypatch.setattr(cfgmod, "load_config", lambda *a, **k: {
        "paths": {"comfy_url": "http://c"}, "_root": str(tmp_path), "llm": {}})
    monkeypatch.setattr(client, "_ROOM_LAST", 0.0)
    return calls


def test_restarts_an_idle_engine_that_holds_a_big_model(monkeypatch, tmp_path):
    calls = _wire(monkeypatch, tmp_path, ps=[], queue={"queue_running": [], "queue_pending": []}, held_gb=24)
    out = client.make_room_for_llm("http://x/v1")
    assert out["restarted"] is True and len(calls) == 1


def test_leaves_a_busy_engine_alone(monkeypatch, tmp_path):
    calls = _wire(monkeypatch, tmp_path, ps=[], queue={"queue_running": [1], "queue_pending": []}, held_gb=24)
    out = client.make_room_for_llm("http://x/v1")
    assert out["restarted"] is False and not calls


def test_skips_when_the_llm_is_already_loaded(monkeypatch, tmp_path):
    calls = _wire(monkeypatch, tmp_path, ps=[{"name": "q"}], queue={"queue_running": [], "queue_pending": []}, held_gb=24)
    assert client.make_room_for_llm("http://x/v1")["restarted"] is False and not calls


def test_skips_when_the_engine_holds_little(monkeypatch, tmp_path):
    calls = _wire(monkeypatch, tmp_path, ps=[], queue={"queue_running": [], "queue_pending": []}, held_gb=2)
    assert client.make_room_for_llm("http://x/v1")["restarted"] is False and not calls


def test_sleep_loop_restarts_after_idle(monkeypatch, tmp_path):
    calls = _wire(monkeypatch, tmp_path, ps=[], queue={"queue_running": [], "queue_pending": []}, held_gb=24)
    import prompt_factory.config as cfgmod
    monkeypatch.setattr(cfgmod, "load_config", lambda *a, **k: {
        "paths": {"comfy_url": "http://c"}, "_root": str(tmp_path),
        "llm": {"engine_sleep_after_min": 2, "base_url": "http://x/v1"}})
    n = {"i": 0, "t": 1000.0}

    def fake_sleep(sec):
        n["i"] += 1
        n["t"] += 30.0                  # a fake clock: each poll is 30 s later
        if n["i"] > 12:
            raise SystemExit
    monkeypatch.setattr("time.sleep", fake_sleep)
    monkeypatch.setattr("time.time", lambda: n["t"])
    try:
        client.engine_sleep_loop()
    except SystemExit:
        pass
    assert len(calls) >= 1
