"""The Queue tab's live picture and percent, with a stand-in ComfyUI (no GPU).

The stand-in behaves like the real one: it makes half-done pictures only when
the job itself asks for them (extra_data.preview_method)."""
from __future__ import annotations

import asyncio
import io
import json
import struct
import threading
import time

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("websocket")
import uvicorn                                                   # noqa: E402
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect   # noqa: E402
from fastapi.responses import Response                           # noqa: E402
from PIL import Image                                            # noqa: E402

from prompt_factory import live                                  # noqa: E402
from prompt_factory.comfy.client import ComfyClient              # noqa: E402

STEPS = 5
GRAPH = {
    "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "krea2/x.safetensors"}},
    "2": {"class_type": "EmptySD3LatentImage", "inputs": {"width": 896, "height": 1152, "batch_size": 1}},
    "3": {"class_type": "KSampler", "inputs": {"steps": STEPS, "latent_image": ["2", 0]}},
    "4": {"class_type": "SaveImage", "inputs": {}},
}


def _png(color, size=(112, 144)) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "PNG")
    return b.getvalue()


class Rig:
    def __init__(self) -> None:
        self.app, self.socks, self.asked, self.done = FastAPI(), {}, [], {}
        self.drop_line_once = False
        app = self.app

        @app.websocket("/ws")
        async def ws(s: WebSocket):
            await s.accept()
            self.socks[s.query_params.get("clientId")] = s
            try:
                while True:
                    await s.receive_text()
            except (WebSocketDisconnect, RuntimeError):
                pass

        @app.post("/prompt")
        async def prompt(r: Request):
            d = await r.json()
            self.asked.append(d)
            pid = f"p{len(self.asked)}"
            asyncio.get_running_loop().create_task(self.render(pid, d))
            return {"prompt_id": pid}

        @app.get("/history/{pid}")
        def history(pid: str):
            return {pid: self.done[pid]} if pid in self.done else {}

        @app.get("/system_stats")
        def stats():
            return {"system": {}}

        @app.get("/view")
        def view(filename: str):
            return Response(_png((9, 9, 9), (896, 1152)), media_type="image/png")

    async def render(self, pid: str, d: dict) -> None:
        await asyncio.sleep(0.4)
        for i in range(1, STEPS + 1):
            await asyncio.sleep(0.25)
            s = self.socks.get(d["client_id"])
            if s is None:
                continue
            try:
                if self.drop_line_once and i == 1:
                    self.drop_line_once = False
                    del self.socks[d["client_id"]]
                    await s.close()
                    await asyncio.sleep(2.6)
                    continue
                await s.send_text(json.dumps({"type": "progress", "data": {"value": i, "max": STEPS, "prompt_id": pid, "node": "3"}}))
                if (d.get("extra_data") or {}).get("preview_method") not in (None, "none"):
                    await s.send_bytes(struct.pack(">II", 1, 2) + _png((i * 40, 0, 0)))
            except Exception:  # noqa: BLE001
                pass
        await asyncio.sleep(0.3)
        self.done[pid] = {"outputs": {"4": {"images": [{"filename": "a.png", "subfolder": "", "type": "output"}]}}}


@pytest.fixture()
def rig(tmp_path, monkeypatch):
    monkeypatch.setattr(live, "PATH", tmp_path / "live_times.json")
    monkeypatch.setattr(live, "_rows", None)
    live._items.clear()
    live._last_model.clear()
    r = Rig()
    srv = uvicorn.Server(uvicorn.Config(r.app, host="127.0.0.1", port=0, log_level="error"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    while not srv.started:
        time.sleep(0.02)
    r.url = f"http://127.0.0.1:{srv.servers[0].sockets[0].getsockname()[1]}"
    yield r
    live.stop()
    srv.should_exit = True
    t.join(5)


def _run(rig, job="j1", **kw):
    """One picture job in this thread; returns every row a page would have seen."""
    seen, end = [], threading.Event()

    def look():
        while not end.is_set():
            for row in live.rows():
                seen.append({**row, "pic": live.frame(row["id"])[0]})
            time.sleep(0.05)

    t = threading.Thread(target=look)
    live.start(job, lane="local", label="a cat", w=896, h=1152, **kw)
    t.start()
    try:
        c = ComfyClient(rig.url)
        c.wait_history(c.queue_prompt(GRAPH), poll=0.05, timeout=20)
        live.current().done()
        time.sleep(0.12)
    finally:
        end.set()
        t.join()
        live.stop()
    return seen


def test_asks_for_pictures_and_gets_them_in_the_right_shape(rig):
    seen = _run(rig)
    assert rig.asked[0]["extra_data"]["preview_method"] == "latent2rgb"
    pics = [r["pic"] for r in seen if r["pic"]]
    assert len(set(pics)) >= 4                                  # it changes while it is made
    assert (seen[-1]["w"], seen[-1]["h"]) == (896, 1152)
    w, h = Image.open(io.BytesIO(pics[0])).size
    assert abs(w / h - 896 / 1152) < 0.01
    assert live.rows() == []                                    # nothing left behind


def test_percent_starts_at_zero_goes_only_up_and_ends_at_100(rig):
    p = [r["pct"] for r in _run(rig)]
    assert p[0] < 2 and p[-1] == 100.0
    assert p == sorted(p)
    assert max(x for x in p if x < 100) <= 99


def test_percent_learns(rig):
    for k in range(3):
        _run(rig, f"j{k}")
    seen = _run(rig, "j9")
    whole = seen[-1]["secs"]
    off = [abs(r["pct"] - 100 * r["secs"] / whole) for r in seen if r["pct"] < 100]
    assert max(off) < 20, off                                   # close to the real share of the time


def test_broken_line_is_opened_again(rig):
    rig.drop_line_once = True
    assert any(r["pic"] for r in _run(rig))


def test_other_jobs_are_left_alone(rig):
    """A video or a call outside the queue: no live picture is asked for."""
    live.start("v1", lane="local", kind="i2v")
    c = ComfyClient(rig.url)
    c.wait_history(c.queue_prompt(GRAPH), poll=0.05, timeout=20)
    assert "extra_data" not in rig.asked[0]
    assert live.rows() == []


def test_two_boxes_two_cards():
    live._items.clear()
    go, out = threading.Event(), []

    def work(job, lane, w, h):
        live.start(job, lane=lane, w=w, h=h)
        go.wait(5)
        live.stop()

    ts = [threading.Thread(target=work, args=a) for a in (("a", "local", 896, 1152), ("b", "civitai#2", 1216, 832))]
    [t.start() for t in ts]
    time.sleep(0.2)
    out = live.rows()
    go.set()
    [t.join() for t in ts]
    assert {(r["id"], r["box"], r["w"], r["h"]) for r in out} == {("a", "local", 896, 1152), ("b", "civitai", 1216, 832)}
    assert live.rows() == []


def test_a_job_through_the_queue(rig, tmp_path, monkeypatch):
    """The whole way: Quick Conjure -> queue -> runner -> the two web routes."""
    from fastapi.testclient import TestClient

    from prompt_factory import auth, shares, users
    from prompt_factory.queue import runner
    from prompt_factory.web.app import create_app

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
        f"  comfy_url: {rig.url}\n", encoding="utf-8")
    app = create_app(str(cfgfile))

    def rounds(*_a, **_k):                 # the render itself, without models and prompts
        c = ComfyClient(rig.url)
        c.wait_history(c.queue_prompt(GRAPH), poll=0.05, timeout=20)
        raise RuntimeError("stop here")

    monkeypatch.setattr(runner, "run_rounds", rounds)
    c = TestClient(app)
    assert c.get("/api/gen/live").status_code in (401, 403)      # not without a login
    assert c.post("/api/auth/setup", json={"username": "boss", "password": "owner-pass-123"}).status_code == 200
    assert c.get("/api/gen/live").json() == {"items": []}
    jid = c.post("/api/quickgen", json={"positive": "a cat", "width": 896, "height": 1152}).json()["job_id"]
    try:
        row, end = None, time.time() + 25
        while time.time() < end and not (row and row["seq"]):
            row = next((x for x in c.get("/api/gen/live").json()["items"] if x["id"] == jid), None)
            time.sleep(0.1)
        assert row and row["seq"], row
        assert (row["w"], row["h"]) == (896, 1152) and 0 < row["pct"] < 100
        pic = c.get(f"/api/gen/live/picture?id={jid}&seq={row['seq']}")
        assert pic.status_code == 200 and pic.headers["content-type"] == "image/png"
        assert c.get("/api/gen/live/picture?id=nope").status_code == 404
        while time.time() < end and c.get("/api/gen/live").json()["items"]:
            time.sleep(0.1)
        assert c.get("/api/gen/live").json() == {"items": []}
    finally:
        c.post("/api/video/queue/pause", json={})
        c.post(f"/api/video/queue/{jid}/remove")
