"""The CivitAI box, from the queue to the gallery, against a FAKE CivitAI.

Nothing here may reach the real CivitAI (it would cost Buzz) or a real render
engine: every request that does not go to the fakes below fails the test."""
from __future__ import annotations

import hashlib
import io
import json
import os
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
from PIL import Image, ImageFilter                                      # noqa: E402

from prompt_factory import auth, box_state, shares, users               # noqa: E402
from prompt_factory.civitai_box import added, api, book, graph, marks, server      # noqa: E402
from prompt_factory.web.app import create_app                           # noqa: E402

MODEL = "example_krea2_fp8.safetensors"
ONLY_HERE = "krea2_only_here.safetensors"
AIR = "urn:air:krea2:unet:civitai:1234567@7654321"
AIR_LOAD = "urn:air:krea2:checkpoint:civitai:1234567@7654321"       # the name its computers load

# What the fake CivitAI says about models: model id -> type, name, {version id: (base, file name, trigger words)}
SHOP = {
    500: ("Checkpoint", "Pretty Pony", {5002: ("Pony", "pp_xl.safetensors", []),
                                        5001: ("Krea 2 Turbo", "prettyPony_v1.safetensors", [])}),
    600: ("LORA", "Big Hat", {6001: ("Krea 2", "hat_pony_v1.0.safetensors", ["big hat", "brim"])}),
    700: ("Checkpoint", "Other", {7001: ("Krea 2", MODEL, [])}),
    800: ("VAE", "Colours", {8001: ("Krea 2", "v.safetensors", [])}),
    900: ("Checkpoint", "Not For Use", {9001: ("Krea 2", "no.safetensors", [])}),
    1234567: ("Checkpoint", "Example", {7654321: ("Krea 2", MODEL, [])}),
}


def shop_version(vid):
    for mid, (kind, name, versions) in SHOP.items():
        if vid in versions:
            base, file, words = versions[vid]
            air = f"urn:air:krea2:{'lora' if kind == 'LORA' else 'checkpoint'}:civitai:{mid}@{vid}"
            return {"id": vid, "modelId": mid, "name": f"v{vid % 10}", "baseModel": base, "air": air,
                    "trainedWords": words, "model": {"name": name, "type": kind},
                    "files": [{"name": "vae.safetensors"}, {"name": file, "primary": True}]}


_HELD: dict[int, socket.socket] = {}


def port() -> int:
    """A free port, and it stays mine until the server takes it."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    _HELD[s.getsockname()[1]] = s
    return s.getsockname()[1]


def serve(app, p):
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=p, log_level="error"))
    mine = _HELD.pop(p, None)
    threading.Thread(target=srv.run, args=([mine] if mine else None,), daemon=True).start()
    end = time.time() + 10
    while not srv.started and time.time() < end:
        time.sleep(0.02)
    return srv


def noise(w, h, blur=0):
    img = Image.effect_noise((w, h), 60).convert("RGB")
    if blur:
        img = img.filter(ImageFilter.GaussianBlur(blur))
    b = io.BytesIO()
    img.save(b, "PNG")
    return b.getvalue()


class FakeCivitai:
    """Says what `self.say` tells it to say. Counts what was really ordered."""

    def __init__(self, p):
        self.url = f"http://127.0.0.1:{p}"
        self.say = "ok"
        self.orders: list[dict] = []
        self.flows: dict[str, dict] = {}
        self.slow = 0.0
        self.where = "available"        # is the model on CivitAI's computers?
        self.loads: list[str] = []      # models it was asked to load
        self.looks = 0                  # how often it was asked "is the model there?"
        self.load_secs = 0.0
        self.ready_at = 0.0
        self.together = self.most = 0
        self.silent = lambda step: True         # which jobs stop without a word
        self.app = app = FastAPI()

        @app.post("/v2/consumer/workflows")
        async def post(request: Request):
            body = await request.json()
            if request.headers.get("authorization") != "Bearer test-key":
                return JSONResponse({"detail": "bad key"}, 401)
            first = body["steps"][0]
            if first["$type"] == "prepareResource":
                if request.query_params.get("whatif") == "true":
                    return {"cost": {"total": 0}}
                self.loads.append(first["input"]["resource"])
                self.ready_at = time.time() + self.load_secs
                return {"id": "load", "status": "preparing"}
            if request.query_params.get("whatif") == "true":
                if "@9001" in json.dumps(first):
                    return JSONResponse({"detail": "Not For Use is not enabled for generation."}, 400)
                poor = self.say == "poor"
                return {"cost": {"total": 14}, "transactions": {"insufficientBuzz": poor}}
            if self.say == "402":
                return JSONResponse({"detail": "Insufficient Buzz"}, 402)
            if self.say == "500":
                return JSONResponse({"detail": "boom"}, 500)
            known = next((f for f in self.flows.values() if f["externalId"] == body["externalId"]), None)
            if known:
                return known
            self.orders.append({**body, "hide": request.query_params.get("hideMatureContent")})
            fid = f"flow{len(self.orders)}"
            self.flows[fid] = {"id": fid, "externalId": body["externalId"], "status": "processing",
                               "at": time.time(), "say": self.say, "in": body["steps"][0]["input"]}
            self.together += 1
            self.most = max(self.most, self.together)
            return JSONResponse(self.flows[fid], 202)

        @app.get("/v2/consumer/workflows/{fid}")
        def get(fid: str):
            f = self.flows[fid]
            if time.time() - f["at"] < self.slow:
                time.sleep(0.2)
                return JSONResponse({"id": fid, "status": "processing"}, 202)
            if f["status"] == "processing":
                f["status"] = "done"
                self.together -= 1
            if f["say"] == "no provider":          # word for word what CivitAI answers
                return {"id": fid, "status": "failed", "steps": [{"status": "failed", "output": {
                    "images": [{"id": f"{fid}.png", "available": False, "type": "image"}],
                    "errors": ["No provider supports this job: no worker can load one or more of its "
                               "resources or meet its requirements"]}}]}
            if f["say"] == "silent" and self.silent(f["in"]):      # no reason, and the Buzz is back
                return {"id": fid, "status": "failed", "cost": {"total": 0}, "steps": [{"status": "failed",
                        "output": {"images": [{"id": f"{fid}.png", "available": False}], "errors": []}}]}
            if f["say"] == "failed":
                return {"id": fid, "status": "failed", "steps": [{"status": "failed", "reason": "worker died"}]}
            img = {"id": f"{fid}.png", "available": True, "url": f"{self.url}/pic/{fid}.png"}
            if f["say"] == "hidden":
                img = {"id": f"{fid}.png", "available": False, "nsfwLevel": "r"}
            return {"id": fid, "status": "succeeded", "steps": [{"output": {"images": [img]}}]}

        @app.get("/v2/resources/{air:path}")
        def resource(air: str):
            self.looks += 1
            if self.where == "unavailable" and self.ready_at and time.time() > self.ready_at:
                self.where = "available"
            loading = self.where == "unavailable" and self.ready_at
            return {"availability": {"status": "loading", "progress": 0.27} if loading
                    else {"status": self.where}}

        @app.delete("/v2/consumer/workflows/{fid}")
        def delete(fid: str):
            self.flows[fid]["cancelled"] = True
            return {}

        @app.get("/pic/{name}")
        def pic(name: str):
            f = self.flows[name.split(".")[0]]
            size = f["in"]["width"], f["in"]["height"]
            return Response(noise(*size, blur=12 if f["say"] == "blurred" else 0), media_type="image/png")

        @app.get("/api/v1/models/{mid}")
        def model(mid: int):
            if mid not in SHOP:
                return JSONResponse({"error": "No model"}, 404)
            return {"id": mid, "name": SHOP[mid][1], "type": SHOP[mid][0],
                    "modelVersions": [{"id": v, "baseModel": r[0]} for v, r in SHOP[mid][2].items()]}

        @app.get("/api/v1/model-versions/{vid}")
        def version(vid: int):
            return shop_version(vid) or JSONResponse({"error": "Model not found"}, 404)

        @app.get("/api/trpc/buzz.getBuzzAccount")
        def buzz():
            return {"result": {"data": {"json": {"blue": 295, "green": 8535, "yellow": 10574}}}}


def fake_engine(models):
    """A render box that is awake and lists these models."""
    app = FastAPI()

    @app.get("/system_stats")
    def stats():
        return {"system": {}, "devices": [{"name": "Fake", "type": "cuda", "vram_total": 8 << 30}]}

    @app.get("/object_info/{node}")
    def info(node: str):
        field, kind = server.LISTS.get(node, ("x", ""))
        return {node: {"input": {"required": {field: [models if kind == "diffusion_models" else []]}}}}

    return app


@pytest.fixture()
def rig(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (tmp_path / "outputs").mkdir()
    monkeypatch.setattr(auth, "AUTH_PATH", data / "auth.json")
    monkeypatch.setattr(users, "USERS_PATH", data / "users.json")
    monkeypatch.setattr(shares, "SHARES_PATH", data / "shares.json")
    monkeypatch.setenv("FORGE_BOX_STATE", str(tmp_path / "box_state.json"))
    monkeypatch.setenv("CIVITAI_BOX_DIR", str(tmp_path / "box"))
    monkeypatch.setenv("CIVITAI_API_KEY", "test-key")
    users._FAILS.clear()

    # my models on this PC, and the name book that knows one of them
    roots = tmp_path / "models"
    for rel in (f"diffusion_models/{MODEL}", f"diffusion_models/{ONLY_HERE}",
                "text_encoders/qwen3vl_4b_fp8_scaled.safetensors", "vae/QwenImage/qwen_image_vae.safetensors"):
        f = roots / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(rel.encode())
    sha = hashlib.sha256(f"diffusion_models/{MODEL}".encode()).hexdigest()
    bad = hashlib.sha256(f"diffusion_models/{ONLY_HERE}".encode()).hexdigest()
    (data / "book.json").write_text(json.dumps({"files": {}, "air": {
        sha: {"air": AIR, "at": time.time()}, bad: {"air": "", "why": "no", "at": time.time()}}}))
    monkeypatch.setattr(book, "BOOK", data / "book.json")
    monkeypatch.setattr(book, "_data", None)
    monkeypatch.setattr(book, "_index", {})
    monkeypatch.setattr(added, "FILE", data / "added.json")
    from prompt_factory import model_roots as mr
    monkeypatch.setattr(mr, "model_roots", lambda *a, **k: [roots])

    p_civ, p_box, p_one, p_x = port(), port(), port(), port()
    civ = FakeCivitai(p_civ)
    monkeypatch.setattr(api, "BASE", civ.url)
    monkeypatch.setattr(api, "SITE", civ.url)
    from prompt_factory.downloads import civitai as shop_client
    monkeypatch.setattr(shop_client, "BASE", civ.url + "/api/v1")
    monkeypatch.setattr(api.time, "sleep", time.sleep)

    cfgfile = tmp_path / "config.yaml"
    (data / "character.yaml").write_text("display_name: Test\nstatus: locked\nstate: locked\n", encoding="utf-8")
    cfgfile.write_text(json.dumps({
        "paths": {"outputs": str(tmp_path / "outputs"), "recycle": str(tmp_path / "recycle"),
                  "galleries": str(tmp_path / "galleries"), "character_file": str(data / "character.yaml"),
                  "models_root": str(roots), "model_roots": [str(roots)], "db": str(data / "f.db"),
                  "comfy_url": f"http://127.0.0.1:{p_one}"},
        "generation": {"image_profile": "krea2", "checkpoint": MODEL, "steps": 8, "cfg": 1.0,
                       "sampler_name": "euler", "scheduler": "simple", "width": 256, "height": 256},
        "batch": {"jobs_per_round": 1, "images_per_job": 1, "multi_gen": False},
        "output": {"format": "webp", "webp": {"lossless": False, "quality": 60, "method": 0}},
        "comfy_instances": [
            {"id": "local", "name": "this_pc", "url": f"http://127.0.0.1:{p_one}", "features": ["images"]},
            {"id": "second", "name": "second", "url": f"http://127.0.0.1:{p_x}", "features": ["images"]},
            {"id": "civitai", "name": "CivitAI", "url": f"http://127.0.0.1:{p_box}/civitai",
             "features": ["images"], "paid": True}],
    }), encoding="utf-8")

    book.files({"paths": {"models_root": str(roots), "model_roots": [str(roots)]}}, fresh=True)
    for k, t in book.files().items():
        for f in t.values():
            assert str(f).startswith(str(tmp_path)), "the test sees my real models"
            book.sha_of(f)

    # Real picture runs for the CivitAI box only. The other boxes just note the job.
    from prompt_factory.comfy import discover
    from prompt_factory.llm import client as llm_client
    from prompt_factory.queue import runner
    from prompt_factory.vram import efficiency, engine_mode

    real, local_jobs = runner.run_rounds, []

    def rounds(c, **kw):
        if c["paths"]["comfy_url"].endswith("/civitai"):
            return real(c, **kw)
        local_jobs.append((c["paths"]["comfy_url"], kw.get("checkpoint")))
        return [runner.RoundReport(run_id="x", round_num=0, generated=1)]

    def never(*a, **k):
        raise AssertionError("a CivitAI job touched this PC's engine")

    monkeypatch.setattr(runner, "run_rounds", rounds)
    monkeypatch.setattr(discover, "ensure_comfy_url", lambda *a, **k: {})
    monkeypatch.setattr(llm_client, "_restart_engine", never)
    monkeypatch.setattr(engine_mode, "ensure_for_profile", never)
    monkeypatch.setattr(efficiency, "free_prompt_llms", never)
    real_req = requests.sessions.Session.request

    def only_fakes(self, method, url, *a, **k):
        assert any(f"127.0.0.1:{p}" in url for p in (p_civ, p_box, p_one, p_x)), f"left the test: {url}"
        return real_req(self, method, url, *a, **k)

    monkeypatch.setattr(requests.sessions.Session, "request", only_fakes)

    box_app = server.create_app(str(cfgfile), p_box)
    servers = [serve(civ.app, p_civ), serve(box_app, p_box),
               serve(fake_engine([MODEL, ONLY_HERE]), p_one), serve(fake_engine([]), p_x)]
    web = TestClient(create_app(str(cfgfile)))
    assert web.post("/api/auth/setup", json={"username": "boss", "password": "owner-pass-123"}).status_code == 200
    web.post("/api/video/queue/pause", json={})

    class Rig:
        pass

    r = Rig()
    r.web, r.civ, r.tmp, r.local, r.box_url = web, civ, tmp_path, local_jobs, f"http://127.0.0.1:{p_box}/civitai"
    r.url = {"local": f"http://127.0.0.1:{p_one}", "second": f"http://127.0.0.1:{p_x}"}

    def put(n=1, instance=None, checkpoint=MODEL, **kw):
        ids = []
        for i in range(n):
            res = web.post("/api/quickgen", json={
                "positive": f"a red apple on a table {i}", "checkpoint": checkpoint, "image_profile": "krea2",
                "width": 256, "height": 256, "steps": 8, "cfg": 1.0, "count": 1, "instance": instance,
                "face_redraw": False, "hold": True, "seed": 5 + i, **kw})
            assert res.status_code == 200, res.text
            ids += res.json().get("job_ids") or [res.json()["job_id"]]
        return ids

    def box(i, **kw):
        res = web.post(f"/api/instances/{i}/set", json=kw)
        assert res.status_code == 200, res.text
        return res.json()["box"]

    def jobs():
        return {j["id"]: j for j in web.get("/api/video/queue").json()["jobs"]}

    def state(i="civitai"):
        return next(b for b in web.get("/api/video/queue").json()["boxes"] if b["id"] == i)

    def wait(ok, secs=40):
        end = time.time() + secs
        while time.time() < end:
            if ok():
                return
            time.sleep(0.1)
        raise AssertionError(f"did not happen; jobs: "
                             f"{[(j['id'], j['status'], j.get('instance'), j.get('error')) for j in jobs().values()]} "
                             f"box: {state()}")

    r.put, r.box, r.jobs, r.state, r.wait = put, box, jobs, state, wait
    r.program = box_app.state.box
    r.go = lambda: web.post("/api/video/queue/resume", json={})
    r.pics = lambda: [p for p in (tmp_path / "outputs").rglob("*") if p.suffix in (".webp", ".png")]
    yield r
    web.post("/api/video/queue/pause", json={})
    for s in servers:
        s.should_exit = True


# ── the whole way ─────────────────────────────────────────────────────────
def test_picture_lands_in_the_gallery_and_pays_the_right_buzz(rig):
    rig.box("local", on=False)
    rig.box("civitai", on=True, mode="sfw")
    ids = rig.put(1, instance="auto", balance=True)
    rig.go()
    rig.wait(lambda: rig.jobs()[ids[0]]["status"] == "done")
    order, = rig.civ.orders
    step = order["steps"][0]["input"]
    assert order["currencies"] == ["blue", "green"] and order["allowMatureContent"] is False
    assert order["hide"] == "true" and order["upgradeMode"] == "manual"
    assert (step["diffusionModel"], step["model"], step["steps"], step["cfgScale"]) == (AIR, "raw", 8, 1.0)
    assert (step["width"], step["height"], step["sampler"], step["scheduler"]) == (256, 256, "euler", "simple")
    assert step["seed"] >= 0
    assert "red apple" in step["prompt"]
    assert len(rig.pics()) == 1 and not rig.local


def test_nsfw_pays_with_yellow_only(rig):
    rig.box("local", on=False)
    rig.box("civitai", on=True, mode="nsfw")
    ids = rig.put(1, instance="auto", balance=True)
    rig.go()
    rig.wait(lambda: rig.jobs()[ids[0]]["status"] == "done")
    assert rig.civ.orders[0]["currencies"] == ["yellow"] and rig.civ.orders[0]["allowMatureContent"] is True


def test_some_jobs_pay_with_yellow(rig, tmp_path):
    (tmp_path / "box").mkdir(exist_ok=True)
    rule = tmp_path / "box" / "yellow.txt"
    rule.write_text("Create an exceptionally detailed, semi-realistic\nred apple!\n", encoding="utf-8")
    rig.box("local", on=False)
    rig.box("civitai", on=True, mode="sfw", slots=1)
    ids = rig.put(1, instance="auto", balance=True)         # the test prompt has "red apple"
    rig.go()
    rig.wait(lambda: rig.jobs()[ids[0]]["status"] == "done")
    assert rig.civ.orders[-1]["currencies"] == ["yellow"] and rig.civ.orders[-1]["allowMatureContent"] is True
    rule.write_text("another sentence\n\n", encoding="utf-8")
    ids = rig.put(1, instance="auto", balance=True)
    rig.go()
    rig.wait(lambda: rig.jobs()[ids[0]]["status"] == "done")
    assert rig.civ.orders[-1]["currencies"] == ["blue", "green"]


def test_an_import_file_says_how_each_job_pays(rig, tmp_path):
    """"civitai": "nsfw" / "sfw" in the file beats the switch and yellow.txt."""
    (tmp_path / "box").mkdir(exist_ok=True)
    (tmp_path / "box" / "yellow.txt").write_text("blue plate\n", encoding="utf-8")
    base = {"checkpoint": MODEL, "size": "256x256", "steps": 8, "box": "civitai", "civitai": "nsfw"}
    file = {"defaults": base, "jobs": [
        {"prompt": "a green pear"}, {"prompt": "a blue plate", "civitai": "SFW"},
        {"prompt": "a small boat", "civitai": "what"}]}
    rows = rig.web.post("/api/quickgen/import?dry_run=1", json=file).json()["results"]
    assert [r.get("civitai") for r in rows] == ["nsfw", "sfw", "nsfw"]

    rig.box("local", on=False)
    rig.box("civitai", on=True, mode="sfw", slots=1)
    file["jobs"] = file["jobs"][:2] + [{"prompt": "a red chair"}]
    file["jobs"][2]["civitai"] = "blue"
    out = rig.web.post("/api/quickgen/import?hold=1", json=file).json()
    ids = [i for r in out["results"] for i in r["job_ids"]]
    assert out["queued"] == 3
    rig.go()
    rig.wait(lambda: all(rig.jobs()[i]["status"] == "done" for i in ids))
    paid = {o["steps"][0]["input"]["prompt"]: o["currencies"] for o in rig.civ.orders}
    got = [next(v for k, v in paid.items() if w in k) for w in ("pear", "plate", "chair")]
    assert got == [["yellow"], ["blue", "green"], ["blue", "green"]]
    assert not any("civitai" in k or "nsfw" in k for k in paid)      # the mark never reaches the prompt


def test_a_job_without_the_field_follows_the_switch(rig):
    rig.box("local", on=False)
    rig.box("civitai", on=True, mode="nsfw", slots=1)
    a, b = rig.put(1, instance="civitai")[0], rig.put(1, instance="civitai", civitai="sfw")[0]
    rig.go()
    rig.wait(lambda: all(rig.jobs()[i]["status"] == "done" for i in (a, b)))
    assert sorted(o["currencies"] for o in rig.civ.orders) == [["blue", "green"], ["yellow"]]


@pytest.mark.parametrize("say", ["poor", "402"])
def test_out_of_buzz_stops_the_box_and_the_job_is_first_in_line(rig, say):
    rig.civ.say = say
    rig.box("local", on=False)
    rig.box("civitai", on=True, slots=1)
    ids = rig.put(3, instance="auto", balance=True)
    rig.go()
    rig.wait(lambda: not rig.state()["on"])
    assert "Buzz" in rig.state()["why"]
    time.sleep(2.5)
    jobs = [j for j in rig.web.get("/api/video/queue").json()["jobs"] if j["status"] == "queued"]
    assert [j["id"] for j in jobs] == ids                       # same order, the failed one on top
    assert all(j["instance"] == "auto" for j in jobs)
    assert not rig.civ.orders and not rig.pics()
    # more Buzz: switch it on again and everything is made
    rig.civ.say = "ok"
    assert rig.box("civitai", on=True)["why"] == ""
    rig.wait(lambda: all(rig.jobs()[i]["status"] == "done" for i in ids))
    assert len(rig.pics()) == 3


@pytest.mark.parametrize("say", ["hidden", "blurred"])
def test_hidden_picture_is_made_on_this_pc(rig, say):
    rig.civ.say = say
    rig.box("local", on=False)
    rig.box("civitai", on=True, slots=1)
    ids = rig.put(1, instance="auto", balance=True)
    rig.go()
    rig.wait(lambda: rig.jobs()[ids[0]].get("instance") == "local")
    assert rig.jobs()[ids[0]]["status"] == "queued" and rig.state()["on"]
    assert not rig.pics() and not list((rig.tmp / "outputs").rglob("*.json"))      # nothing half-done is left
    # a Rebalance does not send it to CivitAI a second time
    assert rig.web.post("/api/video/queue/rebalance", json={}).status_code == 200
    time.sleep(4)
    assert len(rig.civ.orders) == 1
    rig.box("local", on=True)
    rig.wait(lambda: rig.jobs()[ids[0]]["status"] == "done")
    assert rig.local == [(rig.url["local"], MODEL)]


def test_five_hidden_pictures_in_a_row_switch_the_box_off(rig):
    rig.civ.say = "hidden"
    rig.box("local", on=False)
    rig.box("civitai", on=True, slots=1)
    rig.put(7, instance="auto", balance=True)
    rig.go()
    rig.wait(lambda: not rig.state()["on"])
    assert len(rig.civ.orders) == 5


def test_civitai_failure_tries_again_then_stops(rig):
    rig.civ.say = "failed"
    rig.box("local", on=False)
    rig.box("civitai", on=True, slots=1)
    ids = rig.put(1, instance="auto", balance=True)
    rig.go()
    rig.wait(lambda: not rig.state()["on"])
    assert len(rig.civ.orders) == 3 and rig.jobs()[ids[0]]["status"] == "queued"


def test_a_silent_failure_is_asked_in_the_next_way_and_the_good_way_is_kept(rig):
    rig.civ.say = "silent"
    rig.civ.silent = lambda step: ":unet:" in step["diffusionModel"]
    rig.box("local", on=False)
    rig.box("civitai", on=True, slots=1)
    ids = rig.put(2, instance="auto", balance=True)
    rig.go()
    rig.wait(lambda: all(rig.jobs()[i]["status"] == "done" for i in ids))
    sent = [o["steps"][0]["input"] for o in rig.civ.orders]
    names = [s["diffusionModel"].split(":")[3] for s in sent]
    assert names in (["unet", "unet", "diffusionmodel", "diffusionmodel"],      # big seed, small seed, other name
                     ["unet", "diffusionmodel", "diffusionmodel"])              # the seed was small already
    assert sent[-1]["seed"] < 2**32 and len({o["externalId"] for o in rig.civ.orders}) == len(sent)
    assert rig.state()["on"] and len(rig.pics()) == 2
    assert rig.civ.looks >= len(sent) - 1           # after each silent failure the model is looked up again


def test_silent_failures_in_every_way_stop_the_box(rig):
    rig.civ.say = "silent"
    rig.box("local", on=False)
    rig.box("civitai", on=True, slots=1)
    ids = rig.put(1, instance="auto", balance=True)
    rig.go()
    rig.wait(lambda: not rig.state()["on"])
    assert rig.jobs()[ids[0]]["status"] == "queued" and 6 <= len(rig.civ.orders) <= 9


def test_a_file_the_maker_took_away_gets_its_stand_in(tmp_path, monkeypatch):
    sha = "ab" * 32
    monkeypatch.setitem(book.STAND_IN, sha, ("urn:air:krea2:checkpoint:civitai:1@2", "stand-in"))
    f = tmp_path / "book.json"
    f.write_text(json.dumps({"files": {}, "air": {sha: {"air": "", "why": "CivitAI does not have this file"}}}))
    monkeypatch.setattr(book, "BOOK", f)
    monkeypatch.setattr(book, "_data", None)
    assert book._load()["air"][sha]["air"] == "urn:air:krea2:checkpoint:civitai:1@2"
    other = {"files": {}, "air": {"abc": {"air": "x"}}}         # the other program wrote the book
    f.write_text(json.dumps(other))
    os.utime(f, (time.time() + 5, time.time() + 5))
    assert book._load()["air"]["abc"]["air"] == "x" and book._load()["air"][sha]["air"]


def test_ways_to_ask():
    from prompt_factory.civitai_box.graph import ways

    step = {"seed": 2**40 + 7, "diffusionModel": AIR, "prompt": "x"}
    got = ways(step)
    assert list(got) == ["official", "small seed", "other name"] and got["official"] == step
    assert got["small seed"]["seed"] == 7 and got["small seed"]["diffusionModel"] == AIR
    assert ":diffusionmodel:" in got["other name"]["diffusionModel"]
    plain = {"seed": 7, "diffusionModel": AIR.replace("unet", "diffusionmodel"), "prompt": "x"}
    assert list(ways(plain)) == ["official"]


def test_no_computer_for_the_model_is_not_a_hidden_picture(rig):
    rig.civ.say = "no provider"
    rig.box("local", on=False)
    rig.box("civitai", on=True, slots=1)
    ids = rig.put(1, instance="auto", balance=True)
    rig.go()
    rig.wait(lambda: not rig.state()["on"])
    job = rig.jobs()[ids[0]]
    assert "No CivitAI computer can run this model" in rig.state()["why"]
    assert job["status"] == "queued" and job["instance"] == "auto" and not job.get("not_on")
    assert len(rig.civ.orders) == 6                 # each of the 3 tries asks twice


def test_a_model_that_is_not_there_is_loaded_first(rig, monkeypatch):
    from prompt_factory.civitai_box import loader

    monkeypatch.setattr(loader, "LOOK_AGAIN", 0.2)
    rig.civ.where, rig.civ.load_secs = "unavailable", 5
    rig.box("local", on=False)
    rig.box("civitai", on=True, slots=2)
    ids = rig.put(2, instance="auto", balance=True)
    rig.go()
    rig.wait(lambda: rig.civ.loads)
    time.sleep(1)
    assert not rig.civ.orders                       # no Buzz before the model is there
    rig.wait(lambda: all(rig.jobs()[i]["status"] == "done" for i in ids))
    assert rig.civ.loads == [AIR_LOAD] and len(rig.civ.orders) == 2 and rig.state()["on"]


def test_the_line_tells_which_model_to_load_before_a_job_is_given_out(rig, monkeypatch):
    from prompt_factory.civitai_box import loader

    monkeypatch.setattr(loader, "LOOK_AGAIN", 0.2)
    rig.civ.where, rig.civ.load_secs = "unavailable", 3

    def offered():
        r = requests.get(f"{rig.box_url}/object_info/UNETLoader").json()
        return r["UNETLoader"]["input"]["required"]["unet_name"][0]

    rig.put(1, instance="auto", balance=True)
    rig.program.load_ahead()
    assert not rig.civ.loads                        # the box is off: it does nothing
    rig.box("civitai", on=True)
    assert MODEL in offered()
    rig.program.load_ahead()
    time.sleep(0.3)
    rig.program.load_ahead()
    assert rig.civ.loads == [AIR_LOAD] and MODEL not in offered()
    assert rig.state()["on"] and rig.state()["why"] == "CivitAI loads the model: 27%"
    time.sleep(3)
    rig.program.load_ahead()
    assert MODEL in offered() and rig.state()["why"] == ""


def test_switching_off_lets_go_of_jobs_that_wait_for_a_model(rig, monkeypatch):
    from prompt_factory.civitai_box import loader

    monkeypatch.setattr(loader, "LOOK_AGAIN", 0.2)
    rig.civ.where, rig.civ.load_secs = "unavailable", 600
    rig.box("local", on=False)
    rig.box("civitai", on=True, slots=1)
    ids = rig.put(1, instance="auto", balance=True)
    rig.go()
    rig.wait(lambda: rig.jobs()[ids[0]]["status"] == "running" and rig.civ.loads)
    rig.box("civitai", on=False)
    rig.wait(lambda: rig.jobs()[ids[0]]["status"] == "queued")
    assert not rig.civ.orders


def test_several_at_once(rig):
    rig.civ.slow = 2.0
    rig.box("local", on=False)
    rig.box("civitai", on=True, slots=4)
    ids = rig.put(8, instance="auto", balance=True)
    rig.go()
    rig.wait(lambda: all(rig.jobs()[i]["status"] == "done" for i in ids))
    assert rig.civ.most == 4 and len(rig.civ.orders) == 8 and len(rig.pics()) == 8


def test_cancel_all_stops_the_paid_jobs(rig):
    rig.civ.slow = 30
    rig.box("local", on=False)
    rig.box("civitai", on=True, slots=2)
    ids = rig.put(3, instance="auto", balance=True)
    rig.go()
    rig.wait(lambda: len(rig.civ.orders) == 2)
    assert rig.web.post("/api/quickgen/cancel-all", json={}).status_code == 200
    rig.wait(lambda: all(f.get("cancelled") for f in rig.civ.flows.values()))
    rig.wait(lambda: not any(rig.jobs().get(i, {}).get("status") in ("queued", "running") for i in ids), 8)
    time.sleep(3)
    assert not any(rig.jobs().get(i, {}).get("status") in ("queued", "running") for i in ids)
    assert len(rig.civ.orders) == 2 and rig.state()["on"]


# ── which box takes what ──────────────────────────────────────────────────
def test_switched_off_boxes_take_nothing(rig):
    for b in ("local", "second", "civitai"):
        rig.box(b, on=False)
    rig.put(2, instance="auto", balance=True)
    rig.put(1, instance="local")
    rig.go()
    time.sleep(5)
    assert not rig.local and not rig.civ.orders
    assert all(j["status"] == "queued" for j in rig.jobs().values())


def test_model_that_is_only_here_stays_here(rig):
    rig.box("civitai", on=True)
    ids = rig.put(3, instance="auto", balance=True, checkpoint=ONLY_HERE)
    rig.go()
    rig.wait(lambda: all(rig.jobs()[i]["status"] == "done" for i in ids))
    assert not rig.civ.orders and len(rig.local) == 3


def test_jobs_pinned_to_this_pc_never_cost_buzz(rig):
    rig.box("civitai", on=True)
    ids = rig.put(2, instance="local")
    rig.go()
    rig.wait(lambda: all(rig.jobs()[i]["status"] == "done" for i in ids))
    assert not rig.civ.orders and len(rig.local) == 2


def test_the_box_is_off_until_it_is_ticked_and_is_never_the_default(rig):
    from prompt_factory import instances
    from prompt_factory.config import load_config

    c = load_config(str(rig.tmp / "config.yaml"))
    assert rig.state()["on"] is False and rig.state("local")["on"] is True
    assert instances.default_instance(c)["id"] == "local"
    assert instances.by_id(c, "civitai#3")["id"] == "civitai"
    rows = instances.save(rig.tmp / "config.yaml", list(reversed(instances.load(c))))
    assert rows[0]["id"] == "civitai" and rows[0]["paid"] is True
    c = load_config(str(rig.tmp / "config.yaml"))
    assert not c["paths"]["comfy_url"].endswith("/civitai")


# ── models added with a link ──────────────────────────────────────────────
PONY = "prettyPony_v1.safetensors"
HAT = "hat_pony_v1.0.safetensors"


def add(rig, link, code=200):
    r = rig.web.post("/api/civitai/models", json={"link": link})
    assert r.status_code == code, r.text
    return r.json() if code == 200 else r.json()["detail"]


@pytest.mark.parametrize("text, ids", [
    ("https://civitai.com/models/500", (500, None)),
    ("  https://civitai.com/models/500/pretty-pony?modelVersionId=5001 ", (500, 5001)),
    ("civitai.red/models/500?foo=1&modelVersionId=5001#x", (500, 5001)),
    ("https://www.civitai.com/models/500", (500, None)),
    ("https://civitai.com/api/download/models/5001?type=Model&format=SafeTensor", (None, 5001)),
    ("https://civitai.com/api/v1/model-versions/5001", (None, 5001)),
    ("urn:air:krea2:checkpoint:civitai:500@5001", (500, 5001)), ("500@5001", (500, 5001)), ("500", (500, None)),
    ("https://example.com/models/500", (None, None)), ("https://notcivitai.com/models/500", (None, None)),
    ("a nice model", (None, None)), ("", (None, None)), (None, (None, None)),
])
def test_links(text, ids):
    assert added.parse(text) == ids


def test_a_model_added_by_link_makes_a_picture(rig):
    out = add(rig, "https://civitai.com/models/500/pretty-pony")        # its newest version is not Krea 2
    assert out["old"] is False and not rig.civ.orders and not rig.civ.loads
    m = out["model"]
    assert (m["kind"], m["name"], m["title"], m["buzz"]) == ("diffusion_models", PONY, "Pretty Pony v1", 14)
    assert m["page"] == "https://civitai.com/models/500?modelVersionId=5001"
    lst = rig.web.get("/api/generation?filter=all&instance=civitai").json()
    assert set(lst["checkpoints"]) == {MODEL, PONY}
    assert lst["arch_by_name"][PONY] == "krea2" and lst["friendly_names"][PONY] == "Pretty Pony v1"
    assert PONY not in rig.web.get("/api/generation?filter=all&instance=local").json()["checkpoints"]

    lora = add(rig, "urn:air:krea2:lora:civitai:600@6001")["model"]
    assert (lora["kind"], lora["name"], lora["words"]) == ("loras", HAT, ["big hat", "brim"])
    got = rig.web.get("/api/loras/local?profile=krea2&instance=civitai").json()["compatible"]
    assert [(x["comfy_ref"], x["family"], x["triggers"]) for x in got] == [(HAT, "krea2", "big hat, brim")]

    rig.box("civitai", on=True, mode="sfw")
    ids = rig.put(1, instance="civitai", checkpoint=PONY, image_profile=None,
                  lora_names=["hat_pony_v1.0::0.7"])             # the page sends the name without ".safetensors"
    rig.go()
    rig.wait(lambda: rig.jobs()[ids[0]]["status"] == "done")
    step = rig.civ.orders[0]["steps"][0]["input"]
    assert step["diffusionModel"] == "urn:air:krea2:checkpoint:civitai:500@5001"
    assert step["loras"] == {"urn:air:krea2:lora:civitai:600@6001": 0.7}
    assert len(rig.pics()) == 1 and not rig.local


def test_the_same_model_is_not_added_twice(rig):
    assert add(rig, "500@5001")["old"] is False
    again = add(rig, "https://civitai.com/api/download/models/5001")
    assert again["old"] is True and len(again["models"]) == 1
    mine = add(rig, "https://civitai.com/models/1234567")               # this one is a file on this PC
    assert mine["old"] is True and mine["model"]["name"] == MODEL and len(mine["models"]) == 1


def test_a_file_name_that_is_taken_gets_a_new_name(rig):
    m = add(rig, "https://civitai.com/models/700")["model"]
    assert m["name"] == MODEL.replace(".safetensors", "_7001.safetensors")
    names = rig.web.get("/api/generation?filter=krea2&instance=civitai").json()["checkpoints"]
    assert sorted(names) == sorted([MODEL, m["name"]])


@pytest.mark.parametrize("link, says", [
    ("hello", "not a link"), ("https://civitai.com/models/12345", "does not have this model"),
    ("500@5002", "for Pony"), ("https://civitai.com/models/800", "not a model or a LoRA"),
    ("https://civitai.com/models/900", "not enabled for generation")])
def test_what_cannot_be_added_says_why(rig, link, says):
    assert says in add(rig, link, 400)
    assert rig.web.get("/api/civitai/models").json() == {"models": []} and not rig.civ.orders


def test_only_civitai_gets_a_job_with_an_added_model(rig):
    """No other box has the file: the job waits, also while the CivitAI box is off."""
    add(rig, "500@5001")
    add(rig, "600@6001")
    ids = rig.put(1, instance="auto", balance=True, checkpoint=PONY)
    ids += rig.put(1, instance="auto", balance=True, lora_names=["hat_pony_v1.0::1"])
    rig.go()
    time.sleep(6)
    assert not rig.local and all(rig.jobs()[i]["status"] == "queued" for i in ids)
    r = rig.web.post("/api/civitai/models/remove", json={"kind": "loras", "name": HAT})
    assert r.status_code == 409 and "1 waiting" in r.json()["detail"]
    rig.box("civitai", on=True)
    rig.wait(lambda: all(rig.jobs()[i]["status"] == "done" for i in ids))
    assert len(rig.civ.orders) == 2 and not rig.local
    assert rig.web.post("/api/civitai/models/remove", json={"kind": "loras", "name": HAT}).status_code == 200
    assert [m["name"] for m in rig.web.get("/api/civitai/models").json()["models"]] == [PONY]
    assert not rig.web.get("/api/loras/local?profile=krea2&instance=civitai").json()["compatible"]


def test_a_hidden_picture_of_an_added_model_is_an_error(rig):
    """This PC cannot make it either, so it must not wait here for ever."""
    rig.civ.say = "hidden"
    add(rig, "500@5001")
    rig.box("civitai", on=True, slots=1)
    ids = rig.put(1, instance="auto", balance=True, checkpoint=PONY)
    rig.go()
    rig.wait(lambda: rig.jobs()[ids[0]]["status"] == "error")
    assert "does not have the model" in rig.jobs()[ids[0]]["error"]
    time.sleep(3)
    assert len(rig.civ.orders) == 1 and not rig.local and rig.state()["on"]


def test_an_import_file_can_use_an_added_model(rig):
    add(rig, "500@5001")
    add(rig, "600@6001")
    rig.box("civitai", on=True)
    job = {"prompt": "a green pear", "checkpoint": PONY, "size": "256x256", "steps": 8, "box": "civitai",
           "loras": [{"name": HAT, "weight": 0.5}]}
    out = rig.web.post("/api/quickgen/import?hold=1", json=[job]).json()
    rig.go()
    rig.wait(lambda: rig.jobs()[out["results"][0]["job_ids"][0]]["status"] == "done")
    step = rig.civ.orders[0]["steps"][0]["input"]
    assert step["diffusionModel"].endswith("@5001") and list(step["loras"].values()) == [0.5]


def test_a_new_file_shows_up_without_a_restart(rig, monkeypatch):
    asked = []

    def ask(sha):
        asked.append(sha)
        return {"air": "urn:air:krea2:checkpoint:civitai:1@2", "name": "", "base": "", "why": "", "at": time.time()}

    monkeypatch.setattr(book, "ask", ask)
    roots = rig.tmp / "models"
    cfg = {"paths": {"models_root": str(roots), "model_roots": [str(roots)]}}
    old = (time.time() - 60,) * 2
    for f in roots.rglob("*.safetensors"):
        os.utime(f, old)
    book.learn(cfg)
    asked.clear()
    new = roots / "diffusion_models" / "krea2_brand_new.safetensors"
    new.write_bytes(b"new")
    assert book.learn(cfg)["later"] == 1 and not asked                  # it may still be copied
    os.utime(new, old)
    assert book.learn(cfg)["found"] == 1 and len(asked) == 1
    assert new.name in book.names("diffusion_models", cfg)
    at = book.BOOK.stat().st_mtime_ns
    assert book.learn(cfg)["found"] == 0 and len(asked) == 1 and book.BOOK.stat().st_mtime_ns == at

    # the other program (the Forge) sees it as soon as the box program saved it
    two = roots / "diffusion_models" / "krea2_second.safetensors"
    two.write_bytes(b"two")
    sha = hashlib.sha256(b"two").hexdigest()
    d = json.loads(book.BOOK.read_text(encoding="utf-8"))
    d["files"][book._file_key(two)] = sha
    d["air"][sha] = ask(sha)
    book.BOOK.write_text(json.dumps(d), encoding="utf-8")
    os.utime(book.BOOK, (time.time() + 5,) * 2)
    assert two.name in book.names("diffusion_models", cfg)


def test_buzz_balance(rig):
    assert rig.web.get("/api/civitai/buzz").json() == {"blue": 295, "green": 8535, "yellow": 10574}


def test_only_the_owner_may_switch_or_see_it(rig):
    r = rig.web.post("/api/people", json={"username": "alice", "password": "guest-pass-123"})
    assert r.status_code == 200, r.text
    g = TestClient(rig.web.app)
    assert g.post("/api/auth/login", json={"username": "alice", "password": "guest-pass-123"}).status_code == 200
    assert g.get("/api/civitai/buzz").status_code == 403
    assert g.post("/api/instances/civitai/set", json={"on": True}).status_code == 403
    assert g.get("/api/civitai/models").status_code == 403
    assert g.post("/api/civitai/models", json={"link": "500"}).status_code == 403
    assert g.post("/api/civitai/models/remove", json={"kind": "loras", "name": "x"}).status_code == 403
    assert "civitai" not in json.dumps(g.get("/api/instances").json()).lower()
    assert not g.get("/api/video/queue").json().get("boxes")


# ── the box program by itself ─────────────────────────────────────────────
def test_a_web_page_cannot_spend_buzz(rig):
    rig.box("civitai", on=True)
    bad = requests.post(rig.box_url + "/prompt", json={"prompt": {"1": {}}}, headers={"Origin": "http://evil.test"})
    assert bad.status_code == 403
    assert requests.post(rig.box_url + "/prompt", data='{"prompt": {"1": {}}}').status_code == 415
    assert requests.get(rig.box_url + "/system_stats", headers={"Host": "evil.test"}).status_code == 403
    assert not rig.civ.orders


def test_unknown_job_after_a_restart_is_an_error_not_a_long_wait(rig):
    got = requests.get(rig.box_url + "/history/abc").json()["abc"]["status"]
    assert got["status_str"] == "error" and marks.read(got["messages"][0])[0] == "retry"


def test_busy_civitai_is_waited_for_and_lost_answers_are_not_paid_twice(monkeypatch):
    waits, n = [], {"i": 0}

    class R:
        def __init__(self, code, data=None, headers=None):
            self.status_code, self._d, self.headers, self.text = code, data or {}, headers or {}, ""

        def json(self):
            return self._d

    seen = []

    def req(method, url, **kw):
        n["i"] += 1
        seen.append(kw["json"]["externalId"])
        if n["i"] == 1:
            return R(429, headers={"Retry-After": "7"})
        if n["i"] == 2:
            raise requests.ConnectionError()
        return R(200, {"id": "f"})

    monkeypatch.setattr(api.requests, "request", req)
    c = api.Civitai("k", sleep=waits.append)
    assert c.send(c.body({}, "sfw"), "my-id", "sfw")["id"] == "f"
    assert waits[0] == 7 and set(seen) == {"my-id"}


@pytest.mark.parametrize("img,mode,hidden", [
    ({"url": "u", "available": True}, "sfw", False),
    ({"url": "u", "available": True, "nsfwLevel": "pg13"}, "sfw", False),
    ({"url": "u", "available": True, "nsfwLevel": "r"}, "sfw", True),
    ({"url": "u", "available": True, "nsfwLevel": "x"}, "nsfw", False),
    ({"available": False}, "nsfw", True),
    ({"url": "", "available": True}, "sfw", True),
    ({"url": "u", "available": True, "blockedReason": "minor"}, "nsfw", True),
])
def test_hidden_or_not(img, mode, hidden):
    assert bool(api.why_hidden(img, mode)) is hidden


def test_marks_survive_the_way_through_an_error_text():
    text = "ComfyError: prompt failed: ['" + marks.mark("stop", "Out of Buzz (blue and green)") + "'] x"
    assert marks.read(text) == ("stop", "Out of Buzz (blue and green)")
    assert marks.read("something else")[0] == "retry"


def test_jobs_civitai_cannot_do_are_refused_before_paying():
    good = {"1": {"class_type": "UNETLoader", "inputs": {"unet_name": MODEL}},
            "2": {"class_type": "CLIPLoader", "inputs": {"type": "krea2"}},
            "3": {"class_type": "CLIPTextEncode", "inputs": {"text": "an apple"}},
            "4": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["3", 0]}},
            "5": {"class_type": "EmptySD3LatentImage", "inputs": {"width": 512, "height": 512, "batch_size": 1}},
            "6": {"class_type": "KSampler", "inputs": {
                "model": ["1", 0], "positive": ["3", 0], "negative": ["4", 0], "latent_image": ["5", 0],
                "seed": 1, "steps": 8, "cfg": 1.0, "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}}}
    air = lambda kind, name: AIR                                                                # noqa: E731
    assert graph.to_input(good, air)["prompt"] == "an apple"

    def broken(**change):
        w = json.loads(json.dumps(good))
        for k, v in change.items():
            node, field = k.split("_", 1)
            w[node[1:]]["inputs"][field] = v
        return w

    for w in ({}, broken(n6_denoise=0.5), broken(n2_type="flux"), broken(n5_width=4096),
              broken(n6_sampler_name="res_3s"), broken(n3_text=" "), {**good, "9": {"class_type": "FaceDetailer"}}):
        with pytest.raises(graph.Refused):
            graph.to_input(w, air)


def test_this_pc_follows_its_engine_to_another_port():
    from prompt_factory import instances

    cfg = {"paths": {"comfy_url": "http://127.0.0.1:8190"}, "comfy_instances": [
        {"id": "local", "name": "This PC", "url": "http://127.0.0.1:8188"},
        {"id": "civitai", "name": "CivitAI", "url": "http://127.0.0.1:7950/civitai", "paid": True}]}
    assert [i["url"] for i in instances.load(cfg)] == ["http://127.0.0.1:8190", "http://127.0.0.1:7950/civitai"]
    assert instances.default_instance(cfg)["id"] == "local"


# ── the same model on any number of boxes ─────────────────────────────────
def test_names_match_over_three_boxes():
    from prompt_factory.remote.identity import match_names

    got = match_names({"a": ["anima/silverMoonThe_v10.safetensors", "one.safetensors", "solo.safetensors"],
                       "b": ["Silver_Moon_-the_.safetensors", "sub/one.safetensors"],
                       "c": ["ONE.safetensors", "two.safetensors"],
                       "d": ["two.safetensors", "silverMoonThe.safetensors"]}, exact_only={"d"})
    by = {e["key"]: e["per_box"] for e in got["matched"]}
    assert by["one.safetensors"] == {"a": "one.safetensors", "b": "sub/one.safetensors", "c": "ONE.safetensors"}
    assert by["two.safetensors"] == {"c": "two.safetensors", "d": "two.safetensors"}
    assert set(by["anima/silverMoonThe_v10.safetensors"]) == {"a", "b"}     # a guess never goes to the paid box
    assert got["only"]["a"] == ["solo.safetensors"]
    assert box_state.base_id("civitai#12") == "civitai"
