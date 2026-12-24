"""A crashed ComfyUI must come back by itself while the line waits for it.

The regression (2026-12-24): D: dropped off USB, ComfyUI crashed, and all
"auto" jobs waited for good: they only asked "are you awake?", again and again."""
from __future__ import annotations

import time

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient       # noqa: E402

from prompt_factory import comfy_autostart, instances   # noqa: E402
from prompt_factory.queue import engine_back     # noqa: E402
from prompt_factory.queue import runner          # noqa: E402
from test_queue_engine_down import env           # noqa: E402,F401


@pytest.fixture()
def clock(monkeypatch):
    t = {"now": 1000.0}
    monkeypatch.setattr(engine_back.time, "monotonic", lambda: t["now"])
    monkeypatch.setattr(engine_back.time, "sleep", lambda s: t.__setitem__("now", t["now"] + s))
    return t


def _watch(states):
    log = []
    it = iter(states)
    last = {"s": ""}

    def state():
        last["s"] = next(it, last["s"])
        return last["s"]

    return engine_back.EngineBack(lambda: log.append("start"), log.append, state), log


def test_a_dead_engine_is_started(clock):
    w, log = _watch(["dead"])
    assert w.no_answer()
    assert log[-1] == "start" and "stopped" in log[0]


def test_not_when_the_service_starts_it_itself(clock):
    w, log = _watch(["dead", "there"])
    assert not w.no_answer() and not log


def test_a_stopped_engine_is_left_alone(clock):
    w, log = _watch([""])
    for _ in range(50):
        assert not w.no_answer()
        clock["now"] += 30
    assert not log


def test_a_slow_start_is_left_alone_and_a_hung_engine_is_not(clock):
    w, log = _watch(["there"])
    for _ in range(20):                     # 0 to 570 s
        assert not w.no_answer()
        clock["now"] += 30
    assert w.no_answer() and "10 minutes" in log[0]


def test_an_answer_or_a_pause_starts_the_count_again(clock):
    w, log = _watch(["there"])
    w.no_answer()
    clock["now"] += 110
    w.answered()
    assert not w.no_answer()
    clock["now"] += 4000                    # the line was paused all that time
    assert not w.no_answer() and not log


def test_not_more_often_than_every_5_minutes(clock):
    w, log = _watch(["dead"])
    assert w.no_answer()
    clock["now"] += 200
    assert not w.no_answer()
    clock["now"] += 200
    assert w.no_answer() and log.count("start") == 2


def _line(env, monkeypatch, state):
    """One "auto" job in a line that you resume while the engine does not answer."""
    app, _tmp = env
    started, ran = [], []
    up = {"on": False}

    def start(cfg=None):
        started.append(cfg)
        up["on"] = True
        return "starting"

    monkeypatch.setattr(comfy_autostart, "restart", start)
    monkeypatch.setattr(comfy_autostart, "state", lambda _url: state)
    monkeypatch.setattr(engine_back, "CONFIRM_SECS", 0.0)
    monkeypatch.setattr(instances, "alive", lambda *_a, **_k: up["on"])
    from prompt_factory.remote import parity

    monkeypatch.setattr(parity, "box_models", lambda *_a, **_k: {"checkpoints": [], "loras": []})
    monkeypatch.setattr(runner, "run_rounds", lambda *_a, **_k: ran.append(1) or [])
    c = TestClient(app)
    assert c.post("/api/auth/setup", json={"username": "boss", "password": "owner-pass-123"}).status_code == 200
    c.post("/api/video/queue/pause", json={})
    r = c.post("/api/quickgen", json={"positive": "a woman standing in a kitchen", "instance": "auto"})
    assert r.status_code == 200, r.text
    row = next(j for j in c.get("/api/video/queue").json()["jobs"] if j["id"] == r.json()["job_id"])
    assert row["instance"] == "auto", row
    time.sleep(2.5)
    assert not started, "a paused line may not start the engine"
    c.post("/api/video/queue/resume", json={})
    end = time.time() + 12
    while time.time() < end and not ran:
        time.sleep(0.1)
    c.post("/api/video/queue/pause", json={})
    return started, ran


def test_resume_starts_a_crashed_engine_and_the_job_runs(env, monkeypatch):    # noqa: F811
    started, ran = _line(env, monkeypatch, "dead")
    assert len(started) == 1, "the line did not start the engine"
    assert ran, "the engine is back, but the job did not start"


def test_resume_leaves_a_stopped_engine_alone(env, monkeypatch):    # noqa: F811
    started, ran = _line(env, monkeypatch, "")
    assert not started and not ran


def test_only_the_comfyui_of_the_installer_is_ours(tmp_path, monkeypatch):
    import json

    url = "http://127.0.0.1:39877"                        # nothing listens there
    assert comfy_autostart.state(url) == ""                # not made by the installer
    folder = tmp_path / "ComfyUI"
    folder.mkdir()
    (folder / "start.bat").write_text("", encoding="utf-8")
    comfy_autostart.LAUNCH.write_text(json.dumps({"comfy_url": url, "comfy_start": str(folder / "start.bat")}), encoding="utf-8")
    assert comfy_autostart.state(url) == "dead"
    assert comfy_autostart.state("http://127.0.0.1:39878") == ""       # another ComfyUI
    comfy_autostart.MARK.write_text(str(time.time()), encoding="utf-8")
    assert comfy_autostart.state(url) == ""                # it was started a moment ago
    comfy_autostart.MARK.write_text(str(time.time() - 500), encoding="utf-8")
    assert comfy_autostart.state(url) == "dead"
    monkeypatch.setenv("FORGE_NO_COMFY_AUTOSTART", "1")
    assert comfy_autostart.state(url) == ""
