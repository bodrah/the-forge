"""Cancel must reach the board the RUN is watching.

The queue runs each job on its render box's own board (lane = the box's name). Cancel used to flag only the default
board, so the run never stopped: the engine killed the image in flight and the next image of the job started."""
from __future__ import annotations

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient       # noqa: E402

from prompt_factory import auth, shares, users   # noqa: E402
from prompt_factory import gen_progress          # noqa: E402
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
        f"  character_file: {(data / 'character.yaml').as_posix()}\n"
        "  comfy_url: http://127.0.0.1:9\n",
        encoding="utf-8",
    )
    # engines are never contacted from a test
    from prompt_factory.comfy import client as comfy_client
    monkeypatch.setattr(comfy_client.ComfyClient, "interrupt", lambda self, *a, **k: None, raising=False)
    c = TestClient(create_app(str(cfgfile)))
    assert c.post("/api/auth/setup", json={"username": "boss", "password": "owner-pass-123"}).status_code == 200
    c.post("/api/video/queue/pause", json={})
    gen_progress._BOARDS.pop("local", None)
    yield c
    gen_progress._BOARDS.pop("local", None)
    gen_progress.BOARD.clear_cancel()


def _start_run_on_box(lane: str):
    b = gen_progress.board_for(lane)
    b.clear_cancel()
    b.begin(total_images=4, rounds_total=1, run_id="r1", message="running")
    return b


def test_cancel_reaches_the_board_of_the_box_that_is_rendering(env):
    box = _start_run_on_box("local")
    assert not box.cancel_requested()
    assert env.post("/api/gen/cancel").status_code == 200
    assert box.cancel_requested()               # the run polls THIS board
    box.finish(status="cancelled")


def test_cancel_all_reaches_it_too(env):
    box = _start_run_on_box("local")
    assert env.post("/api/gen/cancel-all").status_code == 200
    assert box.cancel_requested()
    box.finish(status="cancelled")


def test_a_box_that_is_not_running_is_left_alone(env):
    idle = gen_progress.board_for("local")
    idle.clear_cancel()
    assert env.post("/api/gen/cancel").status_code == 200
    assert not idle.cancel_requested()
