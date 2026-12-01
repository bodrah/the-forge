"""End-to-end test of the dial-in agent link.

Three real processes' worth of moving parts, in one process:

    fake ComfyUI  <--  forge_agent.py  ==WebSocket==>  the Forge's hub

Nothing is mocked on the wire. The test drives the loopback proxy exactly the
way ComfyClient does, so it catches the things that actually break: a dropped
URL path, a corrupted frame, a truncated download, a preview socket that never
delivers a byte.
"""
from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import json
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

import requests
import uvicorn
from fastapi import FastAPI, Request, WebSocket

try:
    import pytest
except ImportError:                 # the Forge's own Python has no pytest;
    pytest = None                   # `python tests/test_agent_link.py` still runs

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from prompt_factory.agents import store                     # noqa: E402
from prompt_factory.agents.hub import HUB                   # noqa: E402
from prompt_factory.agents.routes import router             # noqa: E402

BIG = b"x" * (3 * 1024 * 1024)      # a stand-in for a finished render
MODEL = bytes(range(256)) * 8192    # 2 MiB "model", never all the same byte


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _serve(app: FastAPI, port: int) -> uvicorn.Server:
    cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(cfg)
    server.install_signal_handlers = lambda: None    # not the main thread
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(200):
        if server.started:
            return server
        time.sleep(0.05)
    raise RuntimeError(f"server on {port} never started")


def _fake_comfy() -> FastAPI:
    """Just enough ComfyUI to prove the tunnel carries the real traffic."""
    app = FastAPI()

    @app.get("/system_stats")
    def stats():
        return {"devices": [{"name": "cuda:0 NVIDIA GeForce RTX 4090 : native",
                             "vram_total": 25 * 1024 ** 3, "type": "cuda"}]}

    @app.post("/prompt")
    async def prompt(body: dict):
        return {"prompt_id": "abc-123", "echo": body}

    @app.get("/view")
    def view():
        from fastapi.responses import Response
        return Response(BIG, media_type="image/png")

    @app.get("/model.safetensors")
    def model(request: Request):
        """A model source that honours Range, so resume is really tested."""
        from fastapi.responses import Response

        rng = request.headers.get("range") or ""
        if rng.startswith("bytes="):
            start = int(rng.split("=", 1)[1].split("-", 1)[0] or 0)
            body = MODEL[start:]
            return Response(body, status_code=206, headers={
                "content-range": f"bytes {start}-{len(MODEL) - 1}/{len(MODEL)}",
                "accept-ranges": "bytes",
            })
        return Response(MODEL, media_type="application/octet-stream",
                        headers={"accept-ranges": "bytes"})

    @app.websocket("/ws")
    async def ws(sock: WebSocket):
        await sock.accept()
        await sock.send_text(json.dumps({"type": "progress",
                                         "data": {"value": 7, "max": 20}}))
        await sock.send_bytes(b"\x00\x00\x00\x01binary-preview")
        try:
            got = await sock.receive_text()
            await sock.send_text(json.dumps({"echo": got}))
        except Exception:       # noqa: BLE001
            pass

    return app


def _load_agent_module():
    spec = importlib.util.spec_from_file_location(
        "forge_agent", ROOT / "agent" / "forge_agent.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)                            # type: ignore[union-attr]
    return mod


# Details of the box the fixture built, for the checks that need more than
# the proxy URL (where models land on it, where a fake model is served from).
BOX: dict[str, str] = {}


@contextlib.contextmanager
def _linked_box():
    """A paired, connected agent. Yields (proxy_base_url, agent_id)."""
    # The download tests queue real jobs. Keep them out of the Forge's own
    # data/download_jobs.json, or they show up in the Summoning page.
    from prompt_factory.downloads import manager as _dlm
    real_state, _dlm.STATE_PATH = _dlm.STATE_PATH, Path(tempfile.mkdtemp(prefix="forge-dljobs-")) / "download_jobs.json"
    comfy_port, forge_port = _free_port(), _free_port()
    comfy = _serve(_fake_comfy(), comfy_port)

    forge_app = FastAPI()
    forge_app.include_router(router)
    forge = _serve(forge_app, forge_port)

    code = store.create_code("pytest")["code"]
    r = requests.post(f"http://127.0.0.1:{forge_port}/api/agent/pair",
                      json={"code": code, "name": "pytest-box", "os": "nt"},
                      timeout=10)
    assert r.status_code == 200, r.text
    paired = r.json()

    models_root = tempfile.mkdtemp(prefix="forge-agent-models-")
    agent_mod = _load_agent_module()
    agent = agent_mod.Agent({
        "server": f"http://127.0.0.1:{forge_port}",
        "agent_id": paired["agent_id"],
        "token": paired["token"],
        "comfy_url": f"http://127.0.0.1:{comfy_port}",
        "name": "pytest-box",
        "models_root": models_root,
    })
    BOX.update(models_root=models_root,
               source=f"http://127.0.0.1:{comfy_port}/model.safetensors")
    threading.Thread(target=agent.session, daemon=True).start()

    for _ in range(200):                    # wait for the link to register
        if HUB.get(paired["agent_id"]) is not None:
            break
        time.sleep(0.05)
    assert HUB.get(paired["agent_id"]) is not None, "agent never linked"

    base = (f"http://127.0.0.1:{forge_port}/api/agentbox/"
            f"{store.proxy_secret()}/{paired['agent_id']}")
    try:
        yield base, paired["agent_id"]
    finally:
        agent.shutdown()
        store.forget(paired["agent_id"])
        forge.should_exit = True
        comfy.should_exit = True
        shutil.rmtree(models_root, ignore_errors=True)
        shutil.rmtree(_dlm.STATE_PATH.parent, ignore_errors=True)
        _dlm.STATE_PATH = real_state


if pytest is not None:

    @pytest.fixture(scope="module")
    def linked_box():
        with _linked_box() as pair:
            yield pair


def test_get_passes_through(linked_box):
    base, _ = linked_box
    r = requests.get(base + "/system_stats", timeout=20)
    assert r.status_code == 200
    assert "4090" in r.json()["devices"][0]["name"]


def test_post_body_survives(linked_box):
    base, _ = linked_box
    payload = {"prompt": {"1": {"class_type": "KSampler"}}, "client_id": "abc"}
    r = requests.post(base + "/prompt", json=payload, timeout=20)
    assert r.status_code == 200
    assert r.json()["prompt_id"] == "abc-123"
    assert r.json()["echo"] == payload      # nothing mangled on the way


def test_big_download_is_not_truncated(linked_box):
    """A finished render must arrive byte for byte, not almost."""
    base, _ = linked_box
    r = requests.get(base + "/view", timeout=60)
    assert r.status_code == 200
    assert len(r.content) == len(BIG)
    assert r.content == BIG


def test_preview_socket(linked_box):
    """Progress and preview frames have to survive both hops."""
    import websocket

    base, _ = linked_box
    url = base.replace("http://", "ws://") + "/ws?clientId=test"
    sock = websocket.WebSocket()
    sock.settimeout(15)
    sock.connect(url)
    try:
        first = sock.recv()
        assert json.loads(first)["data"]["value"] == 7
        second = sock.recv()
        assert isinstance(second, (bytes, bytearray))
        assert b"binary-preview" in second
        sock.send("hello")
        assert json.loads(sock.recv())["echo"] == "hello"
    finally:
        sock.close()


def test_missing_box_is_a_clear_error(linked_box):
    base, _ = linked_box
    dead = base.rsplit("/", 1)[0] + "/no-such-box"
    r = requests.get(dead + "/system_stats", timeout=20)
    assert r.status_code == 503


def test_wrong_secret_looks_like_nothing(linked_box):
    base, agent_id = linked_box
    root = base.split("/api/agentbox/")[0]
    r = requests.get(f"{root}/api/agentbox/deadbeef/{agent_id}/system_stats", timeout=20)
    assert r.status_code == 404


def test_box_shows_up_as_an_instance(linked_box):
    """A dialled-in box must appear in the render-box list on its own."""
    from prompt_factory import instances

    _, agent_id = linked_box
    boxes = instances.load({"serve": {"port": 7860},
                            "comfy_instances": [{"id": "local", "url": "http://x"}]})
    mine = [b for b in boxes if b["id"] == agent_id]
    assert mine, f"{agent_id} missing from {[b['id'] for b in boxes]}"
    assert mine[0]["agent"] is True
    assert "/api/agentbox/" in mine[0]["url"]
    assert mine[0]["gpu"] == "NVIDIA GeForce RTX 4090"


def test_agent_boxes_never_reach_config(linked_box):
    """Saving instances must not persist a live-only box.

    A loopback proxy URL written into config.yaml is a dead address the moment
    the agent disconnects, and it would outlive the box for ever.
    """
    import tempfile

    from prompt_factory import instances

    _, agent_id = linked_box
    cfg = {"serve": {"port": 7860},
           "comfy_instances": [{"id": "local", "url": "http://x"}]}
    boxes = instances.load(cfg)
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "config.yaml"
        p.write_text("paths: {}\n", encoding="utf-8")
        saved = instances.save(p, boxes)
        written = p.read_text(encoding="utf-8")
    assert all(b["id"] != agent_id for b in saved)
    assert "agentbox" not in written


def test_preview_url_keeps_the_box_path():
    """Dropping the path sent every preview socket to the Forge's own root."""
    from prompt_factory.comfy.client import ComfyClient

    c = ComfyClient("http://127.0.0.1:7860/api/agentbox/sekrit/box2")
    assert c._ws_url().startswith("ws://127.0.0.1:7860/api/agentbox/sekrit/box2/ws?")
    plain = ComfyClient("http://127.0.0.1:8188")
    assert plain._ws_url().startswith("ws://127.0.0.1:8188/ws?")


# -- putting a model on the box, with no SSH anywhere -----------------
def _inst(linked_box):
    base, agent_id = linked_box
    return {"id": agent_id, "url": base, "agent": True}


def test_box_reports_its_models_folder(linked_box):
    from prompt_factory.agents import fetch

    got = fetch.info(_inst(linked_box))
    assert got["models_root"] == BOX["models_root"]
    assert got["models_root_exists"] is True
    assert got["free_gb"] > 0


def test_model_lands_on_the_box(linked_box):
    """The whole point: a model arrives, complete, with no SSH involved."""
    from prompt_factory.agents import fetch

    seen: list[tuple[int, int]] = []
    res = fetch.download(
        _inst(linked_box), url=BOX["source"], subdir="checkpoints",
        filename="pytest_model.safetensors", expected_bytes=len(MODEL),
        progress=lambda d, t: seen.append((d, t)),
    )
    landed = Path(BOX["models_root"]) / "checkpoints" / "pytest_model.safetensors"
    assert res["ok"] and landed.is_file()
    assert landed.read_bytes() == MODEL
    assert res["bytes"] == len(MODEL)
    assert res["sha256"] == hashlib.sha256(MODEL).hexdigest()
    assert not landed.with_suffix(landed.suffix + ".part").exists()


def test_second_fetch_is_skipped(linked_box):
    """A model already on the box must not be downloaded twice."""
    from prompt_factory.agents import fetch

    res = fetch.download(
        _inst(linked_box), url=BOX["source"], subdir="checkpoints",
        filename="pytest_model.safetensors", expected_bytes=len(MODEL),
    )
    assert res.get("skipped") is True


def test_a_broken_transfer_resumes(linked_box):
    """A half-file must be finished, not started again from zero."""
    from prompt_factory.agents import fetch

    half = len(MODEL) // 2
    part = Path(BOX["models_root"]) / "loras" / "half.safetensors.part"
    part.parent.mkdir(parents=True, exist_ok=True)
    part.write_bytes(MODEL[:half])

    res = fetch.download(
        _inst(linked_box), url=BOX["source"], subdir="loras",
        filename="half.safetensors", expected_bytes=len(MODEL),
    )
    landed = Path(BOX["models_root"]) / "loras" / "half.safetensors"
    assert res["ok"]
    # Byte-exact proves the resume joined at the right offset rather than
    # appending a whole second copy.
    assert landed.read_bytes() == MODEL


def test_size_mismatch_is_refused(linked_box):
    """A short file must fail loudly instead of posing as a model."""
    from prompt_factory.agents import fetch

    try:
        fetch.download(
            _inst(linked_box), url=BOX["source"], subdir="vae",
            filename="wrong_size.safetensors", expected_bytes=len(MODEL) + 999,
        )
    except RuntimeError as e:
        assert "size mismatch" in str(e)
    else:
        raise AssertionError("a wrong-sized download was accepted")
    kept = Path(BOX["models_root"]) / "vae" / "wrong_size.safetensors.part"
    assert kept.is_file(), "the part file must survive so a retry resumes"


def test_path_escape_is_refused(linked_box):
    """A name with .. in it must not be able to write outside the models folder."""
    from prompt_factory.agents import fetch

    try:
        fetch.download(
            _inst(linked_box), url=BOX["source"], subdir="../../..",
            filename="escaped.bin", expected_bytes=0,
        )
    except RuntimeError as e:
        assert "outside the models folder" in str(e) or "refused" in str(e)
    else:
        raise AssertionError("a path escape was allowed")


def test_all_boxes_still_sends_when_this_pc_already_has_it(linked_box):
    """The point of the tick box.

    A model already sitting on this PC used to end the story. With "all boxes"
    it must still be checked against, and sent to, every other box.
    """
    from prompt_factory.downloads import download_manager as dm

    _, agent_id = linked_box
    local_root = Path(tempfile.mkdtemp(prefix="forge-local-models-"))
    here = local_root / "checkpoints" / "shared.safetensors"
    here.parent.mkdir(parents=True, exist_ok=True)
    here.write_bytes(MODEL)                 # already on this PC

    cfg = {"serve": {"port": 7860},
           "paths": {"comfy_url": "http://127.0.0.1:8188"},
           "comfy_instances": [{"id": "local", "name": "this PC",
                                "url": "http://127.0.0.1:8188"}]}
    try:
        out = dm.enqueue_everywhere(
            cfg=cfg, url=BOX["source"], filename="shared.safetensors",
            subdir="checkpoints", models_root=local_root, source="url",
        )
        kinds = {j["box"] or "local": j for j in out["jobs"]}
        assert "local" in kinds, out
        assert kinds["local"]["meta"].get("skipped_existing") is True, \
            "this PC should report it already had the file"
        assert agent_id in kinds, f"the dial-in box was not sent it: {list(kinds)}"
        assert kinds[agent_id]["status"] in ("queued", "running", "done")
    finally:
        shutil.rmtree(local_root, ignore_errors=True)


def test_a_box_that_cannot_take_a_model_is_reported_not_fatal(linked_box):
    """One unusable box must not cancel the send to the others."""
    from prompt_factory.downloads import download_manager as dm

    cfg = {"serve": {"port": 7860},
           "paths": {"comfy_url": "http://127.0.0.1:8188"},
           "comfy_instances": [
               {"id": "local", "name": "this PC", "url": "http://127.0.0.1:8188"},
               {"id": "ghost", "name": "Ghost box", "url": "http://127.0.0.1:9",
                "models_root": ""},
           ]}
    ready, blocked = dm.delivery_targets(cfg)
    assert any(b["box"] == "ghost" for b in blocked), blocked
    assert any(i.get("agent") for i in ready), "the live box should still be a target"


def _main() -> int:
    """Run the same checks without pytest, for the Forge's own Python."""
    import inspect

    checks = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    with _linked_box() as pair:
        for fn in checks:
            try:
                fn(pair) if inspect.signature(fn).parameters else fn()
                print(f"  ok    {fn.__name__}")
            except Exception as e:      # noqa: BLE001
                failed += 1
                print(f"  FAIL  {fn.__name__}: {type(e).__name__}: {e}")
    print("all checks passed" if not failed else f"{failed} check(s) failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(_main())
