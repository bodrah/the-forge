"""The box itself: speaks ComfyUI to the Forge, and CivitAI to CivitAI.

Only this PC can reach it, and only under /civitai. It spends Buzz, so it is
picky: the box must be switched on, the request must come from a program (not
from a web page in a browser), and only plain Krea 2 jobs are sent on.

One job = one thread. The answer to /prompt comes at once; everything else
(price check, sending, waiting, fetching) happens behind it and the Forge reads
the result from /history, as with a real ComfyUI.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response

from prompt_factory import box_state
from prompt_factory.civitai_box import book
from prompt_factory.civitai_box.api import Blurred, Civitai, No, Stop
from prompt_factory.civitai_box.graph import Refused, loadable, to_input, ways
from prompt_factory.civitai_box.loader import SAYS, Loader, Loading, waiting_models
from prompt_factory.civitai_box.marks import mark

ROOT = Path(__file__).resolve().parents[2]
BOX_ID = "civitai"
PORT = 7950                 # outside the port ranges the Forge searches for ComfyUI
PREFIX = "/civitai"
TOO_SLOW = 600              # seconds for one picture
HOLD = 780                  # seconds a job waits for its model
LAST = 870                  # seconds for all of it; the Forge itself gives up after 900
ENDED = ("succeeded", "failed", "expired", "canceled")
LISTS = {                   # ComfyUI loader -> (field, kind in the name book)
    "UNETLoader": ("unet_name", "diffusion_models"),
    "LoraLoader": ("lora_name", "loras"),
    "VAELoader": ("vae_name", "vae"),
    "CLIPLoader": ("clip_name", "clip"),
    "CheckpointLoaderSimple": ("ckpt_name", ""),
}


def work_dir() -> Path:
    env = os.environ.get("CIVITAI_BOX_DIR")
    p = Path(env) if env else ROOT / "data" / "civitai_box"
    p.mkdir(parents=True, exist_ok=True)
    return p


def plain(text: str) -> str:
    """Only words, so commas, dashes and big letters make no difference."""
    return " ".join(re.findall(r"[^\W_]+", text.lower()))


def pays_yellow(prompt: str) -> bool:
    """Jobs the owner wants to pay with yellow Buzz while the box is on SFW.
    data/civitai_box/yellow.txt: one sentence in each line; the prompt must have it."""
    try:
        rows = (work_dir() / "yellow.txt").read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return False
    words = f" {plain(prompt)} "
    return any(f" {plain(r)} " in words for r in rows if plain(r))


class Job:
    def __init__(self, workflow: dict[str, Any], mode: str | None = None):
        self.id = str(uuid.uuid4())
        self.workflow = workflow
        self.started = time.time()
        self.stop = threading.Event()
        self.flow_id = ""
        self.cost: Any = 0              # what was sent to CivitAI to pay; 0 = nothing sent
        self.sent = 0                   # how often it was sent to CivitAI
        self.asked = box_state.clean_mode(mode)         # what the job itself asked for, or None
        self.mode = self.asked or box_state.mode(BOX_ID)        # sfw = blue and green Buzz, nsfw = yellow
        self.way = ""                   # how it was asked the last time (graph.ways)
        self.files: list[str] = []
        self.error = ""
        self.done = False

    def history(self) -> dict[str, Any]:
        if self.error:
            return {"outputs": {}, "status": {"status_str": "error", "completed": False,
                                              "messages": [self.error]}}
        if self.done:
            return {"outputs": {"9": {"images": [
                {"filename": f, "subfolder": "civitai", "type": "output"} for f in self.files]}},
                "status": {"status_str": "success", "completed": True, "messages": []}}
        return {"outputs": {}, "status": {"status_str": "running", "completed": False, "messages": []}}


class Box:
    def __init__(self, cfg_path: str | None = None):
        self.cfg_path = cfg_path
        self.jobs: dict[str, Job] = {}
        self.lock = threading.Lock()
        self.loader = Loader()
        self.good_way: dict[str, str] = {}      # model -> the way that gave a picture
        self.look = threading.Event()           # somebody says there is a new file

    def cfg(self) -> dict[str, Any]:
        from prompt_factory.config import load_config

        return load_config(self.cfg_path)

    def client(self) -> Civitai:
        from prompt_factory.downloads import keys

        key = keys.get_civitai_key(self.cfg())[0]
        if not key:
            raise Stop("there is no CivitAI key in The Vault")
        return Civitai(key)

    def is_on(self) -> bool:
        return bool((box_state.load().get(BOX_ID) or {}).get("on"))

    def start(self, workflow: dict[str, Any], mode: str | None = None) -> Job:
        job = Job(workflow, mode)
        with self.lock:
            for old in [j for j in self.jobs.values() if time.time() - j.started > 7200]:
                self.jobs.pop(old.id, None)
            self.jobs[job.id] = job
        threading.Thread(target=self.run, args=(job,), daemon=True, name=f"civitai-{job.id[:8]}").start()
        return job

    def note(self, **row: Any) -> None:
        """One line per job: what it cost and how it ended. No prompts."""
        try:
            with self.lock, (work_dir() / "spent.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S"), **row}) + "\n")
        except OSError:
            pass

    def run(self, job: Job) -> None:
        end = "ok"
        error = ""
        try:
            self._run(job)
        except Stop as e:
            end, error = "stop", str(e)
        except Blurred as e:
            end, error = "blurred", str(e)
        except (Refused, No, LookupError) as e:
            end, error = "refused", str(e)
        except Exception as e:  # noqa: BLE001 - every end must reach the Forge
            end, error = "retry", str(e) or type(e).__name__
        self.note(result=end, flow=job.flow_id, mode=job.mode, buzz=job.cost, way=job.way,
                  secs=round(time.time() - job.started, 1))
        if error or end != "ok":
            job.error = mark(end, error or end)
        else:
            job.done = True

    def _run(self, job: Job) -> None:
        if not self.is_on():
            raise Stop("the CivitAI box is switched off")
        cfg = self.cfg()
        step = to_input(job.workflow, lambda kind, name: book.air_for(kind, name, cfg))
        if not job.asked and pays_yellow(step["prompt"]):
            job.mode = "nsfw"
        mode = job.mode
        api = self.client()
        body = api.body(step, mode)
        kinds = "yellow" if mode == "nsfw" else "blue and green"
        price = api.price(body)                             # free
        if not price["enough"]:
            raise Stop(f"Out of Buzz ({kinds})")
        if job.stop.is_set():
            raise RuntimeError("cancelled")
        model, flow = loadable(step["diffusionModel"]), {}
        self.wait_for(job, api, model)
        todo = ways(step)
        good = self.good_way.get(model)
        for way in [good] if good in todo else list(todo):
            if job.sent:                                    # it stopped without a word: is the model still there?
                self.loader.forget(model)
                self.wait_for(job, api, model)
            body = api.body(todo[way], mode)
            job.way, job.cost = way, price["cost"]
            flow = self.order(job, api, body, mode)         # this one costs Buzz
            if flow["status"] != "succeeded" and "no provider" in self.why(flow).lower():
                # CivitAI gave the Buzz back. The model is gone from its computers: load it, try once more.
                self.loader.forget(model)
                self.wait_for(job, api, model)
                flow = self.order(job, api, body, mode)
            if flow["status"] == "succeeded":
                self.good_way[model] = way
            if not self.silent(flow) or job.stop.is_set() or not self.is_on():
                break
        if flow["status"] != "succeeded":
            # Its "images" are empty places here: never read them as hidden pictures.
            why = self.why(flow)
            job.cost = (flow.get("cost") or {}).get("total", job.cost)      # 0 when the Buzz came back
            if "no provider" in why.lower():
                raise RuntimeError("No CivitAI computer can run this model now")
            if "blocked" in why.lower():
                raise Blurred(f"CivitAI blocked the job: {why}")
            # "canceled" is also what CivitAI says when the Buzz ran out half way.
            if not api.price(body)["enough"]:
                raise Stop(f"Out of Buzz ({kinds})")
            raise RuntimeError(f"CivitAI could not make the picture: {why}")
        images = self.output(flow).get("images") or []
        if not images:
            raise Blurred("CivitAI gave no picture back")
        for i, img in enumerate(images):
            data = api.fetch(img, mode, step["width"], step["height"])
            name = f"{job.id}_{i}.png"
            (work_dir() / name).write_bytes(data)
            job.files.append(name)

    def wait_for(self, job: Job, api: Civitai, model: str) -> None:
        while not self.loader.ready(api, model):
            if job.stop.wait(2):
                raise RuntimeError("cancelled")
            if not self.is_on():
                raise Stop("the CivitAI box is switched off")
            if time.time() - job.started > HOLD:
                raise Loading(self.loader.text() or SAYS)

    def order(self, job: Job, api: Civitai, body: dict[str, Any], mode: str) -> dict[str, Any]:
        """Send one job to CivitAI and wait until it ends."""
        sent = time.time()
        job.sent += 1
        flow = api.send(body, job.id if job.sent == 1 else f"{job.id}-{job.sent}", mode)
        job.flow_id = str(flow.get("id") or "")
        asked = False
        while str(flow.get("status")) not in ENDED:
            now = time.time()
            if job.stop.is_set() or now - sent > TOO_SLOW or now - job.started > LAST:
                api.cancel(job.flow_id)
                raise RuntimeError("cancelled" if job.stop.is_set() else "CivitAI was too slow")
            if asked:
                time.sleep(1)
            flow, asked = api.look(job.flow_id, mode), True
        return flow

    @staticmethod
    def output(flow: dict[str, Any]) -> dict[str, Any]:
        return ((flow.get("steps") or [{}])[0] or {}).get("output") or {}

    @classmethod
    def why(cls, flow: dict[str, Any]) -> str:
        """Why a job failed, in CivitAI's words."""
        one, out = (flow.get("steps") or [{}])[0] or {}, cls.output(flow)
        facts = [one.get(k) for k in ("reason", "blockedReason", "error")] + list(out.get("errors") or [])
        facts += [f"blocked: {i['blockedReason']}" for i in (out.get("images") or []) if i.get("blockedReason")]
        return "; ".join(str(f) for f in facts if f) or str(flow.get("status"))

    @classmethod
    def silent(cls, flow: dict[str, Any]) -> bool:
        """CivitAI's computer stopped the job, gave no reason, and the Buzz is back."""
        return flow.get("status") == "failed" and cls.why(flow) == "failed" and \
            not (flow.get("cost") or {}).get("total")

    def load_ahead(self) -> None:
        """Load the models of the waiting jobs before the Forge hands them out, and say so on the Queue page."""
        if not self.is_on():
            return
        cfg, api = self.cfg(), self.client()
        for name in waiting_models(BOX_ID)[:3]:
            air = (book.entry("diffusion_models", name, cfg) or {}).get("air") or ""
            if ":krea2:" in air.lower():
                try:
                    self.loader.ready(api, loadable(air))
                except No:
                    pass                # the job itself will say it
        said, text = box_state.why(BOX_ID), self.loader.text()
        if said != text and (not said or said.startswith(SAYS)) and self.is_on():
            box_state.update(BOX_ID, why=text)

    def clean(self) -> None:
        """The Forge keeps the pictures. My copies go after a day."""
        for p in work_dir().glob("*.png"):
            try:
                if time.time() - p.stat().st_mtime > 86400:
                    p.unlink()
            except OSError:
                pass


def create_app(cfg_path: str | None = None, port: int = PORT) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    box = Box(cfg_path)
    app.state.box = box
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    @app.middleware("http")
    async def only_programs_here(request: Request, call_next):
        # A web page open in a browser must never be able to spend Buzz: a wrong
        # host name or a page's Origin header is refused.
        if request.headers.get("host") not in hosts or request.headers.get("origin"):
            return JSONResponse({"error": "not for you"}, 403)
        return await call_next(request)

    @app.get(PREFIX + "/system_stats")
    def system_stats():
        return {"system": {"os": "civitai", "comfyui_version": "civitai"},
                "devices": [{"name": "CivitAI", "type": "civitai", "index": 0,
                             "vram_total": 0, "vram_free": 0}]}

    def names(kind: str) -> list[str]:
        """My models CivitAI can use now. One that is still loading is left out."""
        if not kind:
            return []
        cfg = box.cfg()
        return [n for n in book.names(kind, cfg)
                if not box.loader.loading(loadable((book.entry(kind, n, cfg) or {}).get("air") or ""))]

    @app.get(PREFIX + "/object_info/{node}")
    def object_info(node: str):
        if node not in LISTS:
            return {}
        field, kind = LISTS[node]
        return {node: {"input": {"required": {field: [names(kind), {}]}}, "name": node}}

    @app.get(PREFIX + "/object_info")
    def object_info_all():
        return {n: object_info(n)[n] for n in LISTS}

    @app.post(PREFIX + "/prompt")
    async def prompt(request: Request):
        if not request.headers.get("content-type", "").startswith("application/json"):
            return JSONResponse({"error": "json only"}, 415)
        sent = await request.json()
        workflow, extra = sent.get("prompt"), sent.get("extra_data")
        if not isinstance(workflow, dict) or not workflow:
            return JSONResponse({"error": mark("refused", "the job is empty")}, 400)
        mode = extra.get("civitai_mode") if isinstance(extra, dict) else None
        return {"prompt_id": box.start(workflow, mode).id, "number": 0, "node_errors": {}}

    @app.get(PREFIX + "/history/{pid}")
    def history(pid: str):
        job = box.jobs.get(pid)
        if job is None:             # this program was restarted: say so, or the Forge waits 15 minutes
            return {pid: {"outputs": {}, "status": {"status_str": "error", "messages": [
                mark("retry", "the CivitAI box was restarted")]}}}
        return {pid: job.history()}

    @app.get(PREFIX + "/queue")
    def queue():
        return {"queue_running": [[0, j.id] for j in list(box.jobs.values()) if not (j.done or j.error)],
                "queue_pending": []}

    @app.post(PREFIX + "/queue")
    def queue_post():
        return {}

    @app.post(PREFIX + "/look")
    def look():
        """A download is done: look for new files now, not at the next round."""
        box.look.set()
        return {}

    @app.post(PREFIX + "/free")
    def free():
        return {}

    @app.post(PREFIX + "/interrupt")
    async def interrupt(request: Request):
        """Stops ONE job. Without a job id nothing happens: several jobs run here
        at once, and a stop meant for one must not waste the others."""
        try:
            pid = str((await request.json()).get("prompt_id") or "")
        except Exception:  # noqa: BLE001
            pid = ""
        job = box.jobs.get(pid)
        if job:
            job.stop.set()
        return {"stopped": bool(job)}

    @app.get(PREFIX + "/view")
    def view(filename: str, subfolder: str = "", type: str = "output"):  # noqa: A002
        if not any(filename in j.files for j in list(box.jobs.values())):
            return JSONResponse({"error": "no such picture"}, 404)
        return Response((work_dir() / filename).read_bytes(), media_type="image/png")

    @app.post(PREFIX + "/upload/image")
    def upload():
        return JSONResponse({"error": mark("refused", "CivitAI cannot start from another picture here")}, 400)

    @app.websocket(PREFIX + "/ws")
    async def ws(sock: WebSocket):
        if sock.headers.get("host") not in hosts:
            await sock.close()
            return
        await sock.accept()         # CivitAI sends no half-done pictures: hold the line, say nothing
        try:
            while True:
                await sock.receive_text()
        except (WebSocketDisconnect, RuntimeError):
            pass

    return app


def alive(pid: int) -> bool:
    """Is that program still running?"""
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    h = k.OpenProcess(0x00100000, False, pid)           # only "may I wait for it"
    if not h:
        return False
    try:
        return k.WaitForSingleObject(h, 0) == 0x102     # 0x102 = still running
    finally:
        k.CloseHandle(h)


def main() -> None:
    import uvicorn

    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=None)
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--parent", type=int, default=0, help="stop when this program is gone")
    a = ap.parse_args()
    app = create_app(a.config, a.port)
    box: Box = app.state.box

    def learn() -> None:
        while True:
            later = 0
            try:
                later = book.learn(box.cfg())["later"]
            except Exception as e:  # noqa: BLE001
                print("name book:", e, flush=True)
            box.look.wait(book.STILL + 5 if later else 300)
            box.look.clear()

    def look_after() -> None:
        n = 0
        while True:
            if a.parent and not alive(a.parent):
                os._exit(0)
            if n % 1200 == 0:
                box.clean()
            n += 1
            time.sleep(3)

    def ahead() -> None:
        while True:
            try:
                box.load_ahead()
            except Exception as e:  # noqa: BLE001
                print("load ahead:", e, flush=True)
            time.sleep(20)

    threading.Thread(target=learn, daemon=True, name="name-book").start()
    threading.Thread(target=ahead, daemon=True, name="load-ahead").start()
    threading.Thread(target=look_after, daemon=True, name="look-after").start()
    uvicorn.run(app, host="127.0.0.1", port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
