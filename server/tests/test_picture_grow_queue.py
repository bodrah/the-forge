"""Growing a still picture (2x / 4x) goes in the ONE shared queue.

The regression: right-click > Upscale ran at once, beside whatever was
rendering, so a grow and a render could fight over the GPU."""
from __future__ import annotations

import pytest

pytest.importorskip("fastapi")
PIL = pytest.importorskip("PIL.Image")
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
    c.post("/api/video/queue/pause", json={})                    # nothing may start
    pic = tmp_path / "outputs" / "run1" / "a.png"
    pic.parent.mkdir(parents=True)
    PIL.new("RGB", (64, 96), "red").save(pic)
    return c, pic


def _jobs(c):
    return c.get("/api/video/queue").json()["jobs"]


def test_a_picture_grow_waits_in_the_shared_queue(env):
    c, pic = env
    r = c.post("/api/upscale/image/add", json={"scale": 4, "items": [{"path": str(pic), "run_id": "run1"}]})
    assert r.status_code == 200 and len(r.json()["added"]) == 1, r.text
    (job,) = [j for j in _jobs(c) if j["kind"] == "pgrow"]
    assert job["status"] == "queued"                       # paused line: waiting, not running
    assert c.get("/api/video/queue").json()["meta"]["paused"] is True


def test_it_shows_in_the_monster_lab_list_with_before_and_after_size(env):
    c, pic = env
    c.post("/api/upscale/image/add", json={"scale": 2, "items": [{"path": str(pic)}]})
    row = c.get("/api/upscale/video/queue").json()["jobs"][0]
    assert row["kind"] == "pgrow" and row["from"] == "64x96" and row["to"] == "128x192"


def test_only_2_or_4_and_only_pictures(env):
    c, pic = env
    assert c.post("/api/upscale/image/add", json={"scale": 3, "items": [{"path": str(pic)}]}).status_code == 400
    txt = pic.with_suffix(".txt")
    txt.write_text("x")
    out = c.post("/api/upscale/image/add", json={"scale": 2, "items": [{"path": str(txt)}, {"path": "nope.png"}]}).json()
    assert out["added"] == [] and len(out["errors"]) == 2


def test_clear_finished_keeps_waiting_picture_jobs(env):
    c, pic = env
    c.post("/api/upscale/image/add", json={"scale": 2, "items": [{"path": str(pic)}]})
    c.post("/api/upscale/video/clear", json={})
    assert [j for j in _jobs(c) if j["kind"] == "pgrow"]


def test_signed_out_gets_nothing(env):
    c, pic = env
    assert TestClient(c.app).post("/api/upscale/image/add", json={"scale": 2, "items": []}).status_code == 401


def test_a_finished_upscale_is_a_webp_so_the_gallery_can_see_it(tmp_path):
    """The Gallery walks .webp only. A .png result was invisible there."""
    from prompt_factory.detail.service import _png_to_gallery_webp

    src = tmp_path / "src.webp"
    PIL.new("RGB", (8, 8), "blue").save(src, "WEBP")
    png = tmp_path / "big_x2.png"
    PIL.new("RGB", (16, 16), "red").save(png)
    out = _png_to_gallery_webp(png, src, 2.0)
    assert out.suffix == ".webp" and out.is_file() and not png.exists()
    assert (tmp_path / "json" / "big_x2.json").is_file()      # recipe carried over (even if empty)
    # a broken file is left alone rather than lost
    bad = tmp_path / "bad_x2.png"
    bad.write_bytes(b"not a picture")
    assert _png_to_gallery_webp(bad, src, 2.0) == bad and bad.is_file()
