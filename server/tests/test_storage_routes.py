"""The storage routes through a real app: who may call them, the pause-everything
rule while files move, and a full move done over HTTP."""
from __future__ import annotations

import io
import json
import threading
import time

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient       # noqa: E402

from prompt_factory import auth, shares, storage as S, users   # noqa: E402
from prompt_factory.vram import engine_mode                      # noqa: E402
from prompt_factory.web.app import create_app                   # noqa: E402

WEBP = b"RIFF\x04\x00\x00\x00WEBP" + b"\x00" * 8
PW = "owner-pass-123"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(auth, "AUTH_PATH", data / "auth.json")
    monkeypatch.setattr(users, "USERS_PATH", data / "users.json")
    monkeypatch.setattr(shares, "SHARES_PATH", data / "shares.json")
    monkeypatch.setattr(S, "STATE_PATH", data / "storage_job.json")
    monkeypatch.setattr(S, "same_volume", lambda a, b: False)
    monkeypatch.setattr(S, "engine_stop", lambda: None)
    monkeypatch.setattr(S, "engine_start", lambda: None)
    monkeypatch.setattr(engine_mode, "_port_alive", lambda *_a, **_k: False)
    S.MAINTENANCE.clear()
    users._FAILS.clear()
    (data / "character.yaml").write_text("display_name: Test\n", encoding="utf-8")
    (tmp_path / "outputs").mkdir()
    cfgfile = tmp_path / "config.yaml"
    cfgfile.write_text(
        "paths:\n"
        f"  outputs: {(tmp_path / 'outputs').as_posix()}\n"
        f"  recycle: {(tmp_path / 'recycle').as_posix()}\n"
        f"  galleries: {(tmp_path / 'galleries').as_posix()}\n"
        f"  models_root: {(tmp_path / 'models').as_posix()}\n"
        f"  extra_model_paths: {(tmp_path / 'extra.yaml').as_posix()}\n"
        f"  character_file: {(data / 'character.yaml').as_posix()}\n",
        encoding="utf-8",
    )
    return create_app(str(cfgfile)), tmp_path


def owner_client(app):
    c = TestClient(app)
    assert c.post("/api/auth/setup", json={"username": "boss", "password": PW}).status_code == 200
    return c


def user_client(app, owner, name="alice"):
    assert owner.post("/api/people", json={"username": name, "password": "user-pass-123"}).status_code == 200
    c = TestClient(app)
    assert c.post("/api/auth/login", json={"username": name, "password": "user-pass-123"}).status_code == 200
    return c


def put_picture(c, name="a.webp"):
    r = c.post("/api/gallery/upload", files=[("files", (name, io.BytesIO(WEBP), "image/webp"))],
               data={"character": "", "day": "2026-10-20"})
    assert r.status_code == 200


def wait_done(c, seconds=30):
    end = time.time() + seconds
    while time.time() < end:
        st = c.get("/api/storage/status").json()
        if not st["active"]:
            time.sleep(0.3)                                  # let the worker thread finish its last save
            return st
        time.sleep(0.1)
    raise AssertionError("move never finished")


class TestWhoMayCall:
    OWNER_ONLY = [("GET", "/api/storage/targets"), ("POST", "/api/storage/preflight"),
                  ("POST", "/api/storage/start"), ("POST", "/api/storage/cancel"),
                  ("POST", "/api/storage/dismiss"), ("GET", "/api/storage/browse"),
                  ("POST", "/api/storage/mkdir")]

    def test_signed_out_gets_nothing(self, env):
        app, _ = env
        c = TestClient(app)
        assert c.get("/api/storage/status").status_code == 401

    def test_users_only_get_the_status(self, env):
        app, _ = env
        owner = owner_client(app)
        alice = user_client(app, owner)
        assert alice.get("/api/storage/status").status_code == 200
        for method, path in self.OWNER_ONLY:
            r = alice.request(method, path, json={} if method == "POST" else None)
            assert r.status_code == 403, (method, path, r.status_code)

    def test_a_person_sees_no_folder_names_in_the_status(self, env):
        app, tmp = env
        owner = owner_client(app)
        alice = user_client(app, owner)
        st = alice.get("/api/storage/status").json()
        assert set(st) >= {"active", "show", "title", "percent"} and "src" not in st and "dst" not in st


class TestFullMoveOverHttp:
    def test_targets_browse_mkdir_preflight_and_the_move(self, env):
        app, tmp = env
        owner = owner_client(app)
        put_picture(owner, "one.webp")
        put_picture(owner, "two.webp")
        t = owner.get("/api/storage/targets").json()["targets"]
        assert {x["key"] for x in t} == {"outputs", "models", "recycle", "galleries"}
        out = next(x for x in t if x["key"] == "outputs")
        assert out["path"].replace("\\", "/").lower().endswith("/outputs") and out["exists"]
        drives = owner.get("/api/storage/browse").json()["drives"]
        assert drives and all("path" in d for d in drives)
        made = owner.post("/api/storage/mkdir", json={"parent": str(tmp), "name": "Forge Pics"}).json()["path"]
        listing = owner.get("/api/storage/browse", params={"path": str(tmp)}).json()
        assert "Forge Pics" in [f["name"] for f in listing["folders"]]
        pf = owner.post("/api/storage/preflight", json={"target": "outputs", "dest": made}).json()
        assert pf["ok"] and pf["files"] >= 4
        r = owner.post("/api/storage/start", json={"target": "outputs", "dest": made,
                                                   "delete_old": True, "leave_link": True})
        assert r.status_code == 200, r.text
        st = wait_done(owner)
        assert st["phase"] == "done" and st["percent"] == 100.0
        # the gallery now reads the NEW place, and the link at the old place still works
        items = owner.get("/api/gallery").json()["items"]
        assert sorted(i["rel_path"] for i in items) == ["2026-10-20/one.webp", "2026-10-20/two.webp"]
        assert (tmp / "Forge Pics" / "2026-10-20" / "one.webp").is_file()
        assert S._is_link(tmp / "outputs")
        put_picture(owner, "three.webp")                          # new pictures land in the new place
        assert (tmp / "Forge Pics" / "2026-10-20" / "three.webp").is_file()

    def test_a_bad_request_is_a_clear_400(self, env):
        app, tmp = env
        owner = owner_client(app)
        for body in ({"target": "outputs", "dest": ""}, {"target": "nope", "dest": str(tmp / "x")},
                     {"target": "outputs", "dest": str(tmp / "outputs")}):
            r = owner.post("/api/storage/start", json=body)
            assert r.status_code == 400 and r.json()["detail"], body


class TestEverythingPausesWhileMoving:
    def test_writes_are_refused_reads_still_work_and_it_all_comes_back(self, env, monkeypatch):
        app, tmp = env
        owner = owner_client(app)
        alice = user_client(app, owner)
        put_picture(owner)
        gate = threading.Event()
        real_copy = S.Mover._copy

        def slow_copy(self, src, dst, resume):
            gate.wait(15)
            real_copy(self, src, dst, resume)

        monkeypatch.setattr(S.Mover, "_copy", slow_copy)
        assert owner.post("/api/storage/start", json={"target": "outputs", "dest": str(tmp / "new"),
                                                      "delete_old": True, "leave_link": True}).status_code == 200
        try:
            st = alice.get("/api/storage/status").json()                    # everyone sees the window
            assert st["active"] and st["show"]
            r = alice.post("/api/quickgen", json={"positive": "a cat"})
            assert r.status_code == 503 and r.json().get("storage_move") is True
            assert owner.post("/api/gallery/delete", json={"paths": ["2026-10-20/a.webp"]}).status_code == 503
            assert owner.post("/api/people", json={"username": "bob", "password": "user-pass-123"}).status_code == 503
            assert alice.get("/api/gallery").status_code == 200              # looking is fine
            assert owner.post("/api/storage/start", json={"target": "recycle", "dest": str(tmp / "r2")}).status_code == 400
        finally:
            gate.set()
        wait_done(owner)
        assert alice.get("/api/storage/status").json()["phase"] == "done"
        put_picture(owner, "after.webp")                                    # writing works again
        assert owner.post("/api/people", json={"username": "bob", "password": "user-pass-123"}).status_code == 200

    def test_the_queue_is_held_during_the_move_and_released_after(self, env, monkeypatch):
        app, tmp = env
        owner = owner_client(app)
        put_picture(owner)
        seen = {}
        gate = threading.Event()
        real_copy = S.Mover._copy

        def slow_copy(self, src, dst, resume):
            seen["paused_during"] = owner.get("/api/video/queue/state").json()["paused"]
            gate.wait(15)
            real_copy(self, src, dst, resume)

        monkeypatch.setattr(S.Mover, "_copy", slow_copy)
        assert owner.get("/api/video/queue/state").json()["paused"] is False
        owner.post("/api/storage/start", json={"target": "outputs", "dest": str(tmp / "new"), "delete_old": True})
        time.sleep(0.5)
        gate.set()
        wait_done(owner)
        assert seen["paused_during"] is True
        assert owner.get("/api/video/queue/state").json()["paused"] is False        # back to how it was
