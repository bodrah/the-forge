"""A cancelled job is kept in a dated folder and can be put back in the line.

The regression: the line only remembers its last 20 finished entries, so a
cancelled job simply disappeared and its settings were gone for good."""
from __future__ import annotations

import time

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient       # noqa: E402

from prompt_factory import auth, shares, users   # noqa: E402
from prompt_factory.web.app import create_app    # noqa: E402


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
        f"  character_file: {(data / 'character.yaml').as_posix()}\n",
        encoding="utf-8",
    )
    c = TestClient(create_app(str(cfgfile)))
    assert c.post("/api/auth/setup", json={"username": "boss", "password": "owner-pass-123"}).status_code == 200
    c.post("/api/video/queue/pause", json={})                    # nothing may start rendering
    return c, tmp_path


def _queue(c, n=1, **extra):
    ids = []
    for i in range(n):
        r = c.post("/api/quickgen", json={"positive": f"cancel test {i}", "lora_names": ["x.safetensors::0.8"], **extra})
        assert r.status_code == 200, r.text
        ids.append(r.json()["job_id"])
    return ids


def _by_id(c):
    return {j["id"]: j for j in c.get("/api/video/queue").json()["jobs"]}


def test_a_cancelled_job_is_saved_in_a_folder_for_that_day(env):
    c, tmp = env
    (jid,) = _queue(c)
    assert c.post(f"/api/video/queue/{jid}/remove").status_code == 200
    today = time.strftime("%Y-%m-%d")
    f = tmp / "cancelled_jobs" / today / f"{jid}.json"
    assert f.is_file()
    text = f.read_text(encoding="utf-8")
    assert "cancel test 0" in text                    # the prompt is in the record
    assert "x.safetensors" in text                     # and so are its settings


def test_listing_shows_it_by_date(env):
    c, _ = env
    (jid,) = _queue(c)
    c.post(f"/api/video/queue/{jid}/remove")
    out = c.get("/api/video/queue/cancelled").json()
    assert out["dates"][0]["date"] == time.strftime("%Y-%m-%d")
    row = out["dates"][0]["items"][0]
    assert row["id"] == jid and row["prompt"].startswith("cancel test 0")
    assert row["loras"] == ["x.safetensors::0.8"] and row["restorable"] and not row["requeued_as"]


def test_putting_it_back_makes_a_new_waiting_job_with_the_same_settings(env):
    c, _ = env
    (jid,) = _queue(c)
    c.post(f"/api/video/queue/{jid}/remove")
    r = c.post("/api/video/queue/cancelled/requeue", json={"ids": [jid]}).json()
    assert len(r["requeued"]) == 1 and not r["skipped"]
    new = _by_id(c)[r["requeued"][0]]
    assert new["status"] == "queued"                   # waiting, NOT started (the line is paused)
    assert c.get("/api/video/queue").json()["meta"]["paused"] is True
    row = c.get("/api/video/queue/cancelled").json()["dates"][0]["items"][0]
    assert row["requeued_as"] == new["id"]
    again = c.post("/api/video/queue/cancelled/requeue", json={"ids": [jid]}).json()
    assert again["requeued"] == [] and "already" in again["skipped"][0]["why"]


def test_requeue_a_whole_day_keeps_the_old_order(env):
    c, _ = env
    ids = _queue(c, 3)
    for j in ids:
        c.post(f"/api/video/queue/{j}/remove")
    r = c.post("/api/video/queue/cancelled/requeue", json={"date": time.strftime("%Y-%m-%d")}).json()
    assert len(r["requeued"]) == 3
    order = [j["id"] for j in c.get("/api/video/queue").json()["jobs"] if j["status"] == "queued"]
    assert order == r["requeued"]


def test_cancel_everything_saves_the_waiting_jobs_too(env):
    c, tmp = env
    ids = _queue(c, 3)
    assert c.post("/api/quickgen/cancel-all").status_code == 200
    saved = {p.stem for p in (tmp / "cancelled_jobs").rglob("vj*.json")}
    assert set(ids) <= saved


def test_the_prompt_comes_back_even_if_its_folder_was_deleted(env):
    c, tmp = env
    (jid,) = _queue(c)
    c.post(f"/api/video/queue/{jid}/remove")
    for p in (tmp / "quickgen").glob("qg_*"):
        for f in p.iterdir():
            f.unlink()
        p.rmdir()
    r = c.post("/api/video/queue/cancelled/requeue", json={"ids": [jid]}).json()
    assert len(r["requeued"]) == 1
    assert list((tmp / "quickgen").glob("qg_*/jobs.yaml"))


def test_signed_out_gets_nothing(env):
    c, _ = env
    assert TestClient(c.app).get("/api/video/queue/cancelled").status_code == 401
