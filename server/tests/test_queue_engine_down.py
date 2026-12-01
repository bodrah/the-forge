"""A downed engine must not eat the queue.

The regression (2026-11-09): ComfyUI crashed, and every waiting job failed in
about 10 seconds each — 117 jobs in 20 minutes — and the list then forgot them.
Now a job that hits "ComfyUI not reachable" stays in line, the queue tries to
start the engine, and nothing is marked failed."""
from __future__ import annotations

import time

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient       # noqa: E402

from prompt_factory import auth, shares, users   # noqa: E402
from prompt_factory.comfy.client import ComfyError   # noqa: E402
from prompt_factory.llm import client as llm_client   # noqa: E402
from prompt_factory.queue import runner              # noqa: E402
from prompt_factory.web.app import create_app        # noqa: E402


@pytest.fixture()
def env(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (tmp_path / "outputs").mkdir()
    monkeypatch.setattr(auth, "AUTH_PATH", data / "auth.json")
    monkeypatch.setattr(users, "USERS_PATH", data / "users.json")
    monkeypatch.setattr(shares, "SHARES_PATH", data / "shares.json")
    users._FAILS.clear()
    (data / "character.yaml").write_text("display_name: Test\n", encoding="utf-8")
    cfgfile = tmp_path / "config.yaml"
    cfgfile.write_text(
        "paths:\n"
        f"  outputs: {(tmp_path / 'outputs').as_posix()}\n"
        f"  recycle: {(tmp_path / 'recycle').as_posix()}\n"
        f"  galleries: {(tmp_path / 'galleries').as_posix()}\n"
        f"  character_file: {(data / 'character.yaml').as_posix()}\n"
        "  comfy_url: http://127.0.0.1:7823\n",
        encoding="utf-8",
    )
    return create_app(str(cfgfile)), tmp_path


def test_engine_down_keeps_the_job_and_tries_to_start_the_engine(env, monkeypatch):
    app, _tmp = env
    started = []
    monkeypatch.setattr(llm_client, "_restart_engine", lambda root: started.append(root) or (True, ""))

    def _down(*_a, **_k):
        raise ComfyError("ComfyUI not reachable at http://127.0.0.1:7823. Start Comfy first, or use --dry-run.")

    monkeypatch.setattr(runner, "run_rounds", _down)
    c = TestClient(app)
    assert c.post("/api/auth/setup", json={"username": "boss", "password": "owner-pass-123"}).status_code == 200
    r = c.post("/api/quickgen", json={"positive": "a woman standing in a kitchen"})
    assert r.status_code == 200, r.text
    jid = r.json()["job_id"]
    try:
        end = time.time() + 10
        while time.time() < end and not started:
            time.sleep(0.1)
        assert started, "the queue never tried to start the engine"
        job = next(j for j in c.get("/api/video/queue").json()["jobs"] if j["id"] == jid)
        assert job["status"] in ("queued", "running"), job          # NOT "error"
        assert not job.get("error")
        # …and the test wrote its batch folder and ledger into ITS OWN folder,
        # not into the live data/ (that is how real ledgers got deleted).
        assert list((_tmp / "quickgen").glob("qg_*"))
    finally:
        c.post("/api/video/queue/pause", json={})
        c.post(f"/api/video/queue/{jid}/remove")
