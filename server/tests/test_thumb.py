"""Gallery thumbnails: /api/thumb makes one small webp per picture, tells the
browser to keep it, and never leaves a tile blank when it cannot shrink one."""
from __future__ import annotations

import io

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("PIL")
from fastapi.testclient import TestClient       # noqa: E402
from PIL import Image                            # noqa: E402

from prompt_factory import auth, shares, storage as S, users   # noqa: E402
from prompt_factory.vram import engine_mode                      # noqa: E402
from prompt_factory.web.app import create_app                   # noqa: E402

PW = "owner-pass-123"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(auth, "AUTH_PATH", data / "auth.json")
    monkeypatch.setattr(users, "USERS_PATH", data / "users.json")
    monkeypatch.setattr(shares, "SHARES_PATH", data / "shares.json")
    monkeypatch.setattr(S, "STATE_PATH", data / "storage_job.json")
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
        f"  thumbs: {(tmp_path / 'data' / 'thumbs').as_posix()}\n"
        f"  models_root: {(tmp_path / 'models').as_posix()}\n"
        f"  extra_model_paths: {(tmp_path / 'extra.yaml').as_posix()}\n"
        f"  character_file: {(data / 'character.yaml').as_posix()}\n",
        encoding="utf-8",
    )
    app = create_app(str(cfgfile))
    c = TestClient(app)
    assert c.post("/api/auth/setup", json={"username": "boss", "password": PW}).status_code == 200
    return c, tmp_path


def _big_png(path, size=(1200, 1800)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, (180, 40, 90)).save(path, "PNG")


def test_makes_a_small_webp(env):
    c, tmp = env
    _big_png(tmp / "outputs" / "a.png")
    r = c.get("/api/thumb", params={"path": "a.png"})
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/webp"
    im = Image.open(io.BytesIO(r.content))
    assert max(im.size) == 480
    assert im.size[0] < im.size[1]                      # keeps the shape
    assert len(r.content) < (tmp / "outputs" / "a.png").stat().st_size
    assert "max-age" in r.headers["cache-control"]


def test_second_ask_is_answered_from_the_saved_copy(env):
    c, tmp = env
    _big_png(tmp / "outputs" / "a.png")
    first = c.get("/api/thumb", params={"path": "a.png"})
    assert len(list((tmp / "data" / "thumbs").rglob("*.webp"))) == 1
    again = c.get("/api/thumb", params={"path": "a.png"})
    assert again.content == first.content
    assert len(list((tmp / "data" / "thumbs").rglob("*.webp"))) == 1


def test_browser_revalidation_gets_a_304(env):
    c, tmp = env
    _big_png(tmp / "outputs" / "a.png")
    etag = c.get("/api/thumb", params={"path": "a.png"}).headers["etag"]
    r = c.get("/api/thumb", params={"path": "a.png"}, headers={"If-None-Match": etag})
    assert r.status_code == 304


def test_a_changed_picture_gets_a_new_thumbnail(env):
    c, tmp = env
    p = tmp / "outputs" / "a.png"
    _big_png(p)
    e1 = c.get("/api/thumb", params={"path": "a.png"}).headers["etag"]
    _big_png(p, size=(800, 800))
    e2 = c.get("/api/thumb", params={"path": "a.png"}).headers["etag"]
    assert e1 != e2


def test_unreadable_picture_falls_back_to_the_original(env):
    c, tmp = env
    p = tmp / "outputs" / "broken.webp"
    p.write_bytes(b"RIFF\x04\x00\x00\x00WEBP" + b"\x00" * 8)
    r = c.get("/api/thumb", params={"path": "broken.webp"})
    assert r.status_code == 200
    assert r.content == p.read_bytes()


def test_video_is_served_as_is(env):
    c, tmp = env
    (tmp / "outputs" / "v.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
    r = c.get("/api/thumb", params={"path": "v.mp4"})
    assert r.status_code == 200
    assert r.headers["content-type"] == "video/mp4"


def test_missing_is_404_and_outside_outputs_is_refused(env):
    c, tmp = env
    assert c.get("/api/thumb", params={"path": "nope.png"}).status_code == 404
    (tmp / "secret.png").write_bytes(b"x")
    assert c.get("/api/thumb", params={"path": "../secret.png"}).status_code == 403


def test_full_picture_is_kept_by_the_browser_and_rechecked(env):
    """The expanded picture: downloaded once, then a 304 while unchanged."""
    c, tmp = env
    p = tmp / "outputs" / "a.png"
    _big_png(p, size=(300, 300))
    r = c.get("/api/file", params={"path": "a.png"})
    assert r.status_code == 200
    assert r.content == p.read_bytes()
    assert "no-cache" in r.headers["cache-control"]
    etag = r.headers["etag"]
    again = c.get("/api/file", params={"path": "a.png"}, headers={"If-None-Match": etag})
    assert again.status_code == 304
    assert again.content == b""


def test_full_picture_overwritten_in_place_is_not_served_stale(env):
    c, tmp = env
    p = tmp / "outputs" / "a.png"
    _big_png(p, size=(300, 300))
    etag = c.get("/api/file", params={"path": "a.png"}).headers["etag"]
    _big_png(p, size=(400, 400))                     # a face redraw writes over it
    r = c.get("/api/file", params={"path": "a.png"}, headers={"If-None-Match": etag})
    assert r.status_code == 200
    assert r.content == p.read_bytes()


def test_a_stamped_url_is_kept_for_good(env):
    """With the change stamp in the URL, full picture and thumbnail are cached for a year."""
    c, tmp = env
    _big_png(tmp / "outputs" / "a.png", size=(300, 300))
    full = c.get("/api/file", params={"path": "a.png", "v": "12345"})
    assert "immutable" in full.headers["cache-control"] and "max-age=31536000" in full.headers["cache-control"]
    thumb = c.get("/api/thumb", params={"path": "a.png", "v": "12345"})
    assert "immutable" in thumb.headers["cache-control"]
    plain = c.get("/api/thumb", params={"path": "a.png"})
    assert "immutable" not in plain.headers["cache-control"]        # unstamped: short, so a change shows up


def test_download_still_downloads(env):
    c, tmp = env
    _big_png(tmp / "outputs" / "a.png", size=(50, 50))
    r = c.get("/api/file", params={"path": "a.png", "download": "true"})
    assert r.status_code == 200
    assert "attachment" in r.headers["content-disposition"]


def test_signed_out_gets_nothing(env):
    _c, _tmp = env
    assert TestClient(_c.app).get("/api/thumb", params={"path": "a.png"}).status_code == 401
