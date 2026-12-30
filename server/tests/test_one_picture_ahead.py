"""ComfyUI does not wait for The Forge (queue/ahead.py), with a stand-in ComfyUI.

Measured on 2026-12-30: ComfyUI drew for 76 s and then had no work for 35 s,
because The Forge saved the picture (22 s) and did its checks (12 s) first.

Nothing here may reach the real engine: every request that does not go to the
stand-in fails the test, and the steps that touch this PC are replaced."""
from __future__ import annotations

import io
import json
import socket
import threading
import time

import pytest

pytest.importorskip("fastapi")
import requests                                                         # noqa: E402
import uvicorn                                                          # noqa: E402
from fastapi import FastAPI, Request                                    # noqa: E402
from fastapi.responses import JSONResponse, Response                    # noqa: E402
from fastapi.testclient import TestClient                               # noqa: E402
from PIL import Image                                                   # noqa: E402

from prompt_factory import auth, gen_progress, live, shares, users      # noqa: E402
from prompt_factory.queue import ahead, runner                          # noqa: E402
from prompt_factory.web.app import create_app                           # noqa: E402

MODEL, OTHER = "krea2_test_fp8.safetensors", "krea2_other_fp8.safetensors"
CHECK, DRAW, SAVE = 0.6, 2.5, 1.5           # seconds


# ── the small parts ──────────────────────────────────────────────────

def test_the_gate_lets_one_in():
    g, seen = ahead.Gate(), []
    g.take("a")
    g.take("a")                                     # its own gate: no wait
    t = threading.Thread(target=lambda: (g.take("b"), seen.append("b")), daemon=True)
    t.start()
    time.sleep(0.1)
    g.give("b")                                     # not b's to give
    assert seen == []
    g.give("a")
    t.join(3)
    assert seen == ["b"]


def test_a_job_that_is_not_next_any_more_leaves_the_gate_open():
    g = ahead.Gate()
    t = ahead.Turn(g, {"id": "x"}, one=True, claim=lambda _t: False)
    with pytest.raises(ahead.NotNow):
        t.start()
    assert not isinstance(ahead.NotNow("x"), Exception)     # the runner must not note it as a failed picture
    g.take("next")                                  # does not hang


def test_two_jobs_never_write_on_the_same_board():
    real = gen_progress.GenProgress()
    a = ahead.Seat(real, lambda: real.begin(total_images=1, message="a"))
    b = ahead.Seat(real, lambda: real.begin(total_images=1, message="b"))
    b.set_run_id("run_b")
    b.log("b looks around")
    assert real.snapshot()["run_id"] is None
    a.sit()
    a.leave()
    b.sit()
    assert real.snapshot()["run_id"] == "run_b" and real.is_running()
    real.request_cancel()
    assert b.cancel_requested() and not a.cancel_requested()        # the Cancel is for b
    a.set_phase("save", "a saves")
    a.image_ok(path="a.webp", job_id="a", seed_index=0)
    a.finish(status="done", summary="a is done")
    s = real.snapshot()
    assert s["status"] == "running" and s["completed_images"] == 0 and s["message"] != "a is done"
    assert [x["path"] for x in s["finished_images"]] == ["a.webp"]  # but the page shows it


def test_only_a_plain_picture_with_the_same_model_may_follow():
    def job(kind="img", **k):
        return {"kind": kind, "params": {"body": {"checkpoint": MODEL, "image_profile": "krea2", **k}}}

    assert ahead.may_follow(job(), job())
    for bad in (job("edit"), job("vprompt"), job(checkpoint=OTHER), job(image_profile="anima"), job(dry_run=True),
                job(run_id="r"), job(multi_gen=True)):
        assert not ahead.may_follow(bad, job())
    assert not ahead.may_follow(job(), job("model3d"))


# ── the line, with a stand-in ComfyUI ────────────────────────────────

class Engine:
    """Draws one picture at a time and writes down when."""

    def __init__(self) -> None:
        self.rows: list[dict] = []              # text, asked, done
        self.together = self.most = 0
        self.fail: list[str] = []               # what goes wrong with the next pictures ("" = nothing)
        self.deaf = False                       # does not say that it is awake
        self.stop = threading.Event()
        self.hist: dict[str, dict] = {}
        self.app = app = FastAPI()

        @app.get("/system_stats")
        def stats():
            if self.deaf and self.together:
                return JSONResponse({}, 500)
            return {"system": {}, "devices": [{"name": "Fake", "type": "cuda", "vram_total": 48 << 30}]}

        @app.get("/queue")
        def queue():
            return {"queue_running": [1] * self.together, "queue_pending": []}

        @app.get("/object_info/{node}")
        def info(node: str):
            field = {"UNETLoader": "unet_name", "CheckpointLoaderSimple": "ckpt_name", "LoraLoader": "lora_name"}.get(node, "x")
            return {node: {"input": {"required": {field: [[MODEL, OTHER] if node == "UNETLoader" else []]}}}}

        @app.post("/prompt")
        async def prompt(r: Request):
            d = await r.json()
            pid = f"p{len(self.rows) + 1}"
            texts = [v for n in d["prompt"].values() for v in (n.get("inputs") or {}).values() if isinstance(v, str)]
            row = {"id": pid, "text": next((t for t in texts if t.startswith("picture ")), "?"), "asked": time.time(), "done": 0.0}
            self.rows.append(row)
            self.together += 1
            self.most = max(self.most, self.together)
            self.stop.clear()
            threading.Thread(target=self._draw, args=(row, self.fail.pop(0) if self.fail else ""), daemon=True).start()
            return {"prompt_id": pid}

        @app.post("/interrupt")
        def interrupt():
            self.stop.set()
            return {}

        @app.get("/history/{pid}")
        def history(pid: str):
            return {pid: self.hist[pid]} if pid in self.hist else {}

        @app.get("/view")
        def view(filename: str):
            b = io.BytesIO()
            Image.new("RGB", (64, 64), (9, 9, 9)).save(b, "PNG")
            return Response(b.getvalue(), media_type="image/png")

    def _draw(self, row: dict, wrong: str) -> None:
        stopped = self.stop.wait(0.3 if wrong else DRAW)
        self.together -= 1
        row["done"] = time.time()
        self.hist[row["id"]] = (
            {"status": {"status_str": "error", "messages": wrong or "interrupted"}} if wrong or stopped else
            {"outputs": {"9": {"images": [{"filename": row["id"] + ".png", "subfolder": "", "type": "output"}]}}})

    def drawn(self) -> list[str]:
        return [r["text"] for r in self.rows]

    def waits(self) -> list[float]:
        """How long ComfyUI had no work between two pictures."""
        return [round(b["asked"] - a["done"], 2) for a, b in zip(self.rows, self.rows[1:])]


@pytest.fixture()
def rig(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (tmp_path / "outputs").mkdir()
    monkeypatch.setattr(auth, "AUTH_PATH", data / "auth.json")
    monkeypatch.setattr(users, "USERS_PATH", data / "users.json")
    monkeypatch.setattr(shares, "SHARES_PATH", data / "shares.json")
    monkeypatch.setenv("FORGE_BOX_STATE", str(tmp_path / "box_state.json"))
    users._FAILS.clear()
    live._items.clear()
    gen_progress._BOARDS.clear()
    gen_progress.BOARD.clear_cancel()
    monkeypatch.setattr(ahead, "OFF", data / "one_at_a_time.txt")
    monkeypatch.setattr(ahead, "READY_AT", 0.0)             # the percent has nothing learned here

    roots = tmp_path / "models"
    for rel in (f"diffusion_models/{MODEL}", f"diffusion_models/{OTHER}"):
        (roots / rel).parent.mkdir(parents=True, exist_ok=True)
        (roots / rel).write_bytes(b"x")
    from prompt_factory import model_roots as mr
    monkeypatch.setattr(mr, "model_roots", lambda *a, **k: [roots])

    eng = Engine()
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    url = f"http://127.0.0.1:{s.getsockname()[1]}"
    srv = uvicorn.Server(uvicorn.Config(eng.app, log_level="error"))
    threading.Thread(target=srv.run, args=([s],), daemon=True).start()
    while not srv.started:
        time.sleep(0.02)

    # The steps that touch this PC: only their time is kept.
    from prompt_factory.comfy import discover
    from prompt_factory.llm import client as llm_client
    from prompt_factory import resources
    from prompt_factory.vram import efficiency, engine_mode

    # The real one reads the real config and looks for a ComfyUI on this PC.
    eng.vram = 48.0
    monkeypatch.setattr(resources, "sample_resources", lambda: resources.ResourcesSnapshot(vram_total_gb=eng.vram))
    eng.checks, eng.saves, eng.restarts, eng.bad_saves = [], [], [], 0

    def check(*a, **k):
        eng.checks.append(time.time())
        time.sleep(CHECK)

    real_save = runner.webp_from_cfg

    def save(*a, **k):
        at = time.time()
        time.sleep(SAVE)
        if eng.bad_saves:
            eng.bad_saves -= 1
            raise RuntimeError("the picture could not be packed")
        out = real_save(*a, **k)
        eng.saves.append((at, time.time()))
        return out

    monkeypatch.setattr(efficiency, "free_prompt_llms", check)
    monkeypatch.setattr(engine_mode, "ensure_for_profile", lambda *a, **k: True)
    monkeypatch.setattr(runner, "webp_from_cfg", save)
    monkeypatch.setattr(discover, "ensure_comfy_url", lambda *a, **k: {})
    monkeypatch.setattr(llm_client, "_restart_engine", lambda *a, **k: eng.restarts.append(1) or (True, ""))
    real_req = requests.sessions.Session.request

    base = url

    def only_the_stand_in(self, method, url, *a, **k):
        assert url.startswith(base), f"left the test: {url}"
        return real_req(self, method, url, *a, **k)

    monkeypatch.setattr(requests.sessions.Session, "request", only_the_stand_in)

    (data / "character.yaml").write_text("display_name: Test\nstatus: locked\nstate: locked\n", encoding="utf-8")
    cfgfile = tmp_path / "config.yaml"
    cfgfile.write_text(json.dumps({
        "paths": {"outputs": str(tmp_path / "outputs"), "recycle": str(tmp_path / "recycle"),
                  "galleries": str(tmp_path / "galleries"), "character_file": str(data / "character.yaml"),
                  "models_root": str(roots), "model_roots": [str(roots)], "db": str(data / "f.db"), "comfy_url": url},
        "generation": {"image_profile": "krea2", "checkpoint": MODEL, "steps": 4, "cfg": 1.0,
                       "sampler_name": "euler", "scheduler": "simple", "width": 256, "height": 256},
        "batch": {"jobs_per_round": 1, "images_per_job": 1, "multi_gen": False},
        "output": {"format": "webp", "webp": {"lossless": False, "quality": 60, "method": 0}},
        "comfy_instances": [{"id": "local", "name": "this PC", "url": url, "features": ["images"]}],
    }), encoding="utf-8")
    c = TestClient(create_app(str(cfgfile)))
    assert c.post("/api/auth/setup", json={"username": "boss", "password": "owner-pass-123"}).status_code == 200
    c.post("/api/video/queue/pause", json={"reason": "test"})
    eng.c, eng.tmp = c, tmp_path

    def put(*names, **kw):
        ids = []
        for n in names:
            r = c.post("/api/quickgen", json={
                "positive": f"picture {n}", "checkpoint": MODEL, "image_profile": "krea2", "width": 256, "height": 256,
                "steps": 4, "cfg": 1.0, "count": 1, "face_redraw": False, "seed": 5, **kw})
            assert r.status_code == 200, r.text
            ids += r.json().get("job_ids") or [r.json()["job_id"]]
        return ids

    eng.put = put
    eng.go = lambda: c.post("/api/video/queue/resume")
    eng.jobs = lambda: {j["id"]: j for j in c.get("/api/video/queue").json()["jobs"]}
    yield eng
    c.post("/api/video/queue/pause", json={})
    for j in eng.jobs().values():
        c.post(f"/api/video/queue/{j['id']}/remove")
    eng.stop.set()
    until(lambda: not any(j["status"] == "running" for j in eng.jobs().values()), 15, must=False)
    srv.should_exit = True


def until(what, secs=30.0, must=True):
    end = time.time() + secs
    while time.time() < end:
        if what():
            return True
        time.sleep(0.25)
    assert not must, "it took too long"
    return False


def all_are(rig, ids, status="done"):
    return lambda: all((rig.jobs().get(i) or {}).get("status") == status for i in ids)


def files(rig):
    return sorted(p.name for p in (rig.tmp / "outputs").rglob("*.webp"))


def test_comfyui_gets_the_next_picture_at_once(rig):
    ids = rig.put("one", "two", "three", "four")
    rig.go()
    until(all_are(rig, ids), 45)
    assert rig.drawn() == ["picture one", "picture two", "picture three", "picture four"]
    assert rig.most == 1                                            # never two on the graphics card
    assert max(rig.waits()) < 0.9, rig.waits()                      # was CHECK + SAVE + the loop's own second
    for (_a, end), nxt in zip(rig.saves, rig.rows[1:]):
        assert nxt["asked"] < end                                   # it drew while the one before was saved
    assert len(files(rig)) == 4
    assert all(rig.jobs()[i]["result"]["generated"] == 1 for i in ids)
    p = rig.c.get("/api/gen/progress").json()
    shown = [x["path"] for x in rig.c.get("/api/gen/progress", params={"instance": "local"}).json()["finished_images"]]
    assert len(shown) == len(set(shown)) == 4 and not p["is_running"]


def test_the_queue_says_saving_and_not_rendering(rig):
    a, b = rig.put("one", "two")
    rig.go()
    seen = {a: [], b: []}

    def look():
        for i, j in rig.jobs().items():
            now = "saving" if j["status"] == "running" and j.get("saving") else j["status"]
            if i in seen and (not seen[i] or seen[i][-1] != now):
                seen[i].append(now)
        page = rig.c.get("/api/video/queue/page").json()["jobs"]           # what the desktop app asks for
        seen.setdefault("page", []).append([(j["id"], bool(j.get("saving"))) for j in page if j["status"] == "running"])
        return all_are(rig, [a, b])()

    until(look, 30)
    assert seen[a] == seen[b] == ["queued", "running", "saving", "done"], seen
    assert [(a, True), (b, False)] in seen["page"]
    time.sleep(2)
    assert not any("saving" in j for j in rig.jobs().values())


def test_the_off_switch_brings_the_old_way_back(rig):
    ahead.OFF.write_text("", encoding="utf-8")
    ids = rig.put("one", "two", "three")
    rig.go()
    until(all_are(rig, ids), 45)
    assert rig.drawn() == ["picture one", "picture two", "picture three"] and rig.most == 1
    assert min(rig.waits()) > CHECK + SAVE - 0.1, rig.waits()       # one after the other, as before
    assert len(files(rig)) == 3


def test_the_shared_line_works_the_same(rig):
    ids = rig.put("one", "two", "three", instance="auto")
    assert {rig.jobs()[i]["instance"] for i in ids} == {"auto"}
    rig.go()
    until(all_are(rig, ids), 45)
    assert rig.drawn() == ["picture one", "picture two", "picture three"] and rig.most == 1
    assert max(rig.waits()) < 0.9, rig.waits()
    assert {rig.jobs()[i]["instance"] for i in ids} == {"local"}


def test_pause_gives_no_extra_picture(rig):
    a, b, c = rig.put("one", "two", "three")
    rig.go()
    until(lambda: len(rig.checks) == 2 and rig.together)            # "two" is made ready now
    rig.c.post("/api/video/queue/pause", json={"reason": "stop"})
    until(all_are(rig, [a]))
    time.sleep(2.5)
    assert rig.drawn() == ["picture one"]
    assert rig.jobs()[b]["status"] == rig.jobs()[c]["status"] == "queued" and not rig.jobs()[b].get("started")
    rig.go()
    until(all_are(rig, [a, b, c]))
    assert rig.drawn() == ["picture one", "picture two", "picture three"] and len(files(rig)) == 3


def test_a_rushed_job_goes_before_the_one_that_is_ready(rig):
    a, b = rig.put("one", "two")
    rig.go()
    until(lambda: len(rig.checks) == 2 and rig.together)
    r = rig.put("rush", front=True)
    until(all_are(rig, [a, b, *r]))
    assert rig.drawn() == ["picture one", "picture rush", "picture two"] and rig.most == 1


def test_a_removed_job_is_not_drawn(rig):
    a, b, c = rig.put("one", "two", "three")
    rig.go()
    until(lambda: len(rig.checks) == 2 and rig.together)
    assert rig.c.post(f"/api/video/queue/{b}/remove").status_code == 200
    until(all_are(rig, [a, c]))
    assert rig.drawn() == ["picture one", "picture three"] and rig.jobs()[b]["status"] == "cancelled"


def test_cancel_stops_the_picture_that_is_drawn_and_not_the_one_that_is_saved(rig):
    a, b, c = rig.put("one", "two", "three")
    rig.go()
    until(lambda: len(rig.rows) == 2 and not rig.saves)             # "one" is saved, "two" is drawn
    assert rig.c.post("/api/gen/cancel", json={}).status_code == 200
    until(all_are(rig, [a, b, c]))
    j = rig.jobs()
    assert j[a]["result"]["generated"] == 1 and not j[b]["result"]["generated"]
    assert j[c]["result"]["generated"] == 1
    assert rig.drawn() == ["picture one", "picture two", "picture three"]


def test_a_save_that_fails_makes_the_picture_again(rig):
    rig.bad_saves = 1
    ids = rig.put("one", "two", "three")
    rig.go()
    until(all_are(rig, ids), 60)
    assert sorted(rig.drawn()) == ["picture one", "picture one", "picture three", "picture two"]
    assert rig.most == 1 and all(rig.jobs()[i]["result"]["generated"] == 1 for i in ids)


def test_a_small_card_is_emptied_before_the_next_picture(rig, monkeypatch):
    from prompt_factory import vram

    emptied = []
    monkeypatch.setattr(vram, "comfy_free_memory", lambda *a, **k: emptied.append((time.time(), rig.together)))
    rig.vram = 8.0
    ids = rig.put("one", "two", "three")
    rig.go()
    until(all_are(rig, ids), 45)
    assert rig.most == 1 and rig.drawn() == ["picture one", "picture two", "picture three"]
    assert not any(n for _t, n in emptied)                          # never while a picture is drawn
    for before, nxt in zip(rig.rows, rig.rows[1:]):
        assert any(before["done"] <= at <= nxt["asked"] for at, _n in emptied)


def test_the_second_worker_leaves_an_idle_box_alone(rig, monkeypatch):
    """2026-12-30: both workers asked a dead ComfyUI, and both started it again."""
    from prompt_factory import instances

    asked = []
    monkeypatch.setattr(instances, "alive", lambda *a, **k: asked.append(threading.current_thread().name) or False)
    rig.put("one", instance="auto")
    rig.go()
    until(lambda: asked)
    time.sleep(3)
    assert set(asked) == {"pf-vidq-local"} and not rig.rows


def test_another_model_waits_until_all_is_done(rig):
    a = rig.put("one")
    b = rig.put("two", checkpoint=OTHER)
    rig.go()
    until(all_are(rig, a + b))
    assert rig.checks[1] >= rig.saves[0][1]                         # nothing was made ready
    assert rig.drawn() == ["picture one", "picture two"]


def test_a_deaf_comfyui_is_not_started_again_while_it_draws(rig):
    rig.deaf = True                                                 # it draws, but does not say that it is awake
    ids = rig.put("one", "two", "three")
    rig.go()
    until(all_are(rig, ids), 60)
    assert rig.restarts == [] and rig.most == 1
    assert rig.drawn() == ["picture one", "picture two", "picture three"]
    assert not any(rig.jobs()[i].get("error") for i in ids)
