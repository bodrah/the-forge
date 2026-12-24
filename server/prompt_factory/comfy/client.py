"""Minimal ComfyUI HTTP API client."""
from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import requests

from prompt_factory import live as _live


class ComfyError(RuntimeError):
    pass


class ComfyMissing(ComfyError):
    """ComfyUI refused the job: a model file or a node pack is missing."""

    def __init__(self, message: str, items: list[dict]):
        super().__init__(message)
        self.items = items


class ComfyClient:
    def __init__(self, base_url: str = "http://127.0.0.1:8188", timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.client_id = str(uuid.uuid4())
        # "sfw" / "nsfw" for one job on the CivitAI box. None = the box's own switch.
        self.civitai_mode: str | None = None

    def alive(self) -> bool:
        try:
            r = requests.get(f"{self.base_url}/system_stats", timeout=3)
            return r.status_code == 200
        except requests.RequestException:
            return False

    def system_stats(self) -> dict[str, Any]:
        r = requests.get(f"{self.base_url}/system_stats", timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def interrupt(self, prompt_id: str | None = None) -> None:
        """prompt_id: the CivitAI box runs several jobs at once and stops only
        the one that is named. ComfyUI stops whatever is on its GPU."""
        kw: dict[str, Any] = {}
        if prompt_id and self.base_url.endswith("/civitai"):
            kw["json"] = {"prompt_id": prompt_id}
        try:
            requests.post(f"{self.base_url}/interrupt", timeout=5, **kw)
        except requests.RequestException:
            pass

    # Model inputs whose nested names carry an OS path separator. Windows Comfy
    # lists them with backslashes, Linux Comfy with forward slashes - the
    # workflow must speak the TARGET box's dialect or validation fails with
    # "not found" / value_not_in_list.
    _MODEL_NAME_KEYS = frozenset({
        "ckpt_name", "vae_name", "lora_name", "clip_name", "unet_name",
        "control_net_name", "model_name", "text_encoder", "style_model_name",
    })

    def _target_is_posix(self) -> bool:
        """True when this URL is really a Linux/macOS box behind the agent link.

        A dial-in box is reached through a LOOPBACK proxy URL, so the host name
        says "this PC" while the renderer is on the far side of the internet.
        Only the agent hub knows which, so ask it.
        """
        try:
            from prompt_factory.agents.hub import target_is_posix

            return target_is_posix(self.base_url)
        except Exception:       # noqa: BLE001
            return False

    def _localize_model_names(self, workflow: dict[str, Any]) -> dict[str, Any]:
        """Remote (Linux) box: swap backslash model paths to forward slashes."""
        host = (self.base_url.split("//")[-1].split(":")[0] or "").lower()
        if host in ("127.0.0.1", "localhost") and not self._target_is_posix():
            return workflow
        for node in workflow.values():
            ins = node.get("inputs") if isinstance(node, dict) else None
            if not isinstance(ins, dict):
                continue
            for k, v in ins.items():
                if k in self._MODEL_NAME_KEYS and isinstance(v, str) and "\\" in v:
                    ins[k] = v.replace("\\", "/")
        return workflow

    def queue_prompt(self, workflow: dict[str, Any]) -> str:
        payload = {"prompt": self._localize_model_names(workflow), "client_id": self.client_id}
        if self.civitai_mode and self.base_url.endswith("/civitai"):
            payload["extra_data"] = {"civitai_mode": self.civitai_mode}
        # A picture job from the queue: ask for its half-done pictures and listen
        # for them. ComfyUI makes none unless the job itself asks.
        live = _live.current()
        if live is not None:
            payload.setdefault("extra_data", {})["preview_method"] = _live.PREVIEW
            live.prompt(workflow)
            if getattr(self, "_prog_thread", None) is None:
                self.start_progress_listen()
                self._own_ears = True
        r = requests.post(
            f"{self.base_url}/prompt",
            json=payload,
            timeout=self.timeout,
        )
        if r.status_code != 200:
            # A missing model file or node pack: offer to get it (missing_deps),
            # and say plainly what is missing instead of ComfyUI's raw answer.
            try:
                from prompt_factory import missing_deps

                items = missing_deps.parse_refusal(r.json())
                if items:
                    missing_deps.report(items, base_url=self.base_url)
                    raise ComfyMissing(missing_deps.summary_for(items), items)
            except ComfyMissing:
                raise
            except Exception:  # noqa: BLE001 - not JSON: the plain error below
                pass
            raise ComfyError(f"queue failed {r.status_code}: {r.text[:500]}")
        data = r.json()
        if "error" in data:
            raise ComfyError(str(data["error"]))
        pid = data.get("prompt_id")
        if not pid:
            raise ComfyError(f"no prompt_id in response: {data}")
        return str(pid)

    def get_history(self, prompt_id: str) -> dict[str, Any] | None:
        r = requests.get(
            f"{self.base_url}/history/{prompt_id}",
            timeout=self.timeout,
        )
        r.raise_for_status()
        data = r.json()
        return data.get(prompt_id)

    def _ws_url(self) -> str:
        u = urlparse(self.base_url)
        scheme = "wss" if u.scheme == "https" else "ws"
        host = u.netloc or u.path
        # Keep the path. A dial-in box lives UNDER a path on this server
        # (/api/agentbox/<secret>/<id>); dropping it sent every preview socket
        # to the Forge's own root instead of the box.
        prefix = u.path.rstrip("/") if u.netloc else ""
        return f"{scheme}://{host}{prefix}/ws?clientId={self.client_id}"

    def start_progress_listen(
        self,
        *,
        on_progress: Callable[[int, int], None] | None = None,
        on_preview: Callable[[str], None] | None = None,
        on_preview_bytes: Callable[[bytes, str], None] | None = None,
    ) -> None:
        """Open Comfy WebSocket *before* queueing so no latent previews are missed.

        Call :meth:`set_progress_prompt_id` after ``queue_prompt``, then
        :meth:`wait_history` (which only polls HTTP — listener already running).
        Stop with :meth:`stop_progress_listen`.
        """
        self.stop_progress_listen()
        self._prog_stop = threading.Event()
        self._prog_prompt_id: str | None = None
        self._prog_connected = threading.Event()
        self._on_progress = on_progress
        self._on_preview = on_preview
        self._on_preview_bytes = on_preview_bytes
        self._own_ears = False
        stop, connected = self._prog_stop, self._prog_connected
        live = _live.current()

        def _emit_preview(blob: bytes, mime: str) -> None:
            if not blob:
                return
            if live is not None:
                live.picture(blob, mime)
            try:
                if self._on_preview_bytes is not None:
                    self._on_preview_bytes(blob, mime)
                if self._on_preview is not None:
                    import base64

                    b64 = base64.b64encode(blob).decode("ascii")
                    self._on_preview(f"data:{mime};base64,{b64}")
            except Exception:
                pass

        def _handle_binary(raw: bytes) -> None:
            import struct

            if len(raw) < 8:
                return
            try:
                event = struct.unpack(">I", raw[:4])[0]
            except Exception:
                return
            payload = bytes(raw[4:])
            # 1 = PREVIEW_IMAGE  [image_type u32 BE][jpeg/png]
            if event == 1 and len(payload) >= 5:
                try:
                    img_type = struct.unpack(">I", payload[:4])[0]
                    blob = payload[4:]
                    if not blob:
                        return
                    mime = (
                        "image/png"
                        if img_type == 2 or blob[:8] == b"\x89PNG\r\n\x1a\n"
                        else "image/jpeg"
                    )
                    _emit_preview(blob, mime)
                except Exception:
                    return
            # 2 = UNENCODED_PREVIEW_IMAGE → server converts to type 1 before wire
            # 4 = PREVIEW_IMAGE_WITH_METADATA  [meta_len u32][json][image]
            elif event == 4 and len(payload) >= 4:
                try:
                    mlen = struct.unpack(">I", payload[:4])[0]
                    img_blob = payload[4 + mlen :]
                    if not img_blob:
                        return
                    mime = (
                        "image/png"
                        if img_blob[:8] == b"\x89PNG\r\n\x1a\n"
                        else "image/jpeg"
                    )
                    _emit_preview(img_blob, mime)
                except Exception:
                    return

        def _listen_ws() -> None:
            try:
                import websocket  # type: ignore
            except ImportError:
                connected.set()
                return
            # The line can break in the middle of a picture: open it again.
            while not stop.is_set() and (live is None or live.open):
                _listen_once(websocket)
                connected.set()
                stop.wait(2.0)

        def _listen_once(websocket: Any) -> None:
            ws = None
            try:
                ws = websocket.WebSocket()
                # Short recv timeout so stop is responsive; previews keep flowing
                ws.settimeout(0.25)
                ws.connect(self._ws_url(), timeout=5)
                connected.set()
                while not stop.is_set() and (live is None or live.open):
                    try:
                        raw = ws.recv()
                    except (websocket.WebSocketTimeoutException, TimeoutError):
                        continue
                    except Exception:
                        break
                    if raw is None:
                        continue
                    if isinstance(raw, (bytes, bytearray)):
                        if self._on_preview is None and self._on_preview_bytes is None and live is None:
                            continue
                        _handle_binary(bytes(raw))
                        continue
                    if not isinstance(raw, str):
                        continue
                    if self._on_progress is None and live is None:
                        continue
                    try:
                        msg = json.loads(raw)
                    except Exception:
                        continue
                    if msg.get("type") != "progress":
                        continue
                    data = msg.get("data") or {}
                    pid = data.get("prompt_id")
                    want = self._prog_prompt_id
                    if want and pid and str(pid) != str(want):
                        continue
                    try:
                        value, most = int(data.get("value") or 0), int(data.get("max") or 0)
                        if live is not None:
                            live.step(value, most, data.get("node"))
                        if self._on_progress is not None:
                            self._on_progress(value, most)
                    except Exception:
                        pass
            except Exception:
                connected.set()
            finally:
                try:
                    if ws is not None:
                        ws.close()
                except Exception:
                    pass

        self._prog_thread = threading.Thread(
            target=_listen_ws, daemon=True, name="comfy-progress-ws"
        )
        self._prog_thread.start()
        # Wait until socket is up (or failed) so queue_prompt doesn't race previews
        self._prog_connected.wait(timeout=6.0)

    def set_progress_prompt_id(self, prompt_id: str | None) -> None:
        self._prog_prompt_id = str(prompt_id) if prompt_id else None

    def stop_progress_listen(self) -> None:
        stop = getattr(self, "_prog_stop", None)
        if stop is not None:
            stop.set()
        t = getattr(self, "_prog_thread", None)
        if t is not None and t.is_alive():
            t.join(timeout=2.0)
        self._prog_thread = None
        self._prog_stop = None
        self._own_ears = False

    def wait_history(
        self,
        prompt_id: str,
        *,
        poll: float = 0.35,
        timeout: float = 600.0,
        on_progress: Callable[[int, int], None] | None = None,
        on_preview: Callable[[str], None] | None = None,
        on_preview_bytes: Callable[[bytes, str], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
        already_listening: bool = False,
    ) -> dict[str, Any]:
        """Wait for prompt completion; optional step/preview via Comfy WebSocket.

        Prefer :meth:`start_progress_listen` *before* ``queue_prompt``, then
        ``already_listening=True`` here so previews aren't missed mid-start.

        Comfy binary frames: [event_type u32 BE][payload].
        PREVIEW_IMAGE (1): [image_type u32 BE][jpeg/png bytes] where 1=JPEG, 2=PNG.
        """
        own_listen = not already_listening and (
            on_progress is not None
            or on_preview is not None
            or on_preview_bytes is not None
        )
        if own_listen:
            self.start_progress_listen(
                on_progress=on_progress,
                on_preview=on_preview,
                on_preview_bytes=on_preview_bytes,
            )
            self.set_progress_prompt_id(prompt_id)
        else:
            self.set_progress_prompt_id(prompt_id)

        deadline = time.time() + timeout
        try:
            while time.time() < deadline:
                if should_cancel and should_cancel():
                    self.interrupt(prompt_id)
                    raise ComfyError(f"cancelled waiting for prompt {prompt_id}")
                hist = self.get_history(prompt_id)
                if hist and hist.get("outputs"):
                    return hist
                if hist and hist.get("status", {}).get("status_str") == "error":
                    raise ComfyError(f"prompt failed: {hist.get('status')}")
                time.sleep(poll)
            raise ComfyError(f"timeout waiting for prompt {prompt_id}")
        finally:
            if own_listen or getattr(self, "_own_ears", False):
                self.stop_progress_listen()
            else:
                self.set_progress_prompt_id(None)

    def upload_image(
        self,
        path: str | Path,
        *,
        name: str | None = None,
        overwrite: bool = True,
        image_type: str = "input",
        subfolder: str = "",
    ) -> str:
        """Upload a local image to Comfy input folder; returns Comfy-side filename."""
        path = Path(path)
        if not path.is_file():
            raise ComfyError(f"upload missing file: {path}")
        name = name or path.name
        mime = "image/png"
        if path.suffix.lower() in (".jpg", ".jpeg"):
            mime = "image/jpeg"
        elif path.suffix.lower() == ".webp":
            mime = "image/webp"
        with path.open("rb") as f:
            r = requests.post(
                f"{self.base_url}/upload/image",
                files={"image": (name, f, mime)},
                data={
                    "overwrite": "true" if overwrite else "false",
                    "type": image_type,
                    "subfolder": subfolder,
                },
                timeout=120,
            )
        if r.status_code != 200:
            raise ComfyError(f"upload failed {r.status_code}: {r.text[:400]}")
        data = r.json()
        # Prefer name as Comfy reports (may include subfolder)
        returned = data.get("name") or name
        sub = data.get("subfolder") or ""
        if sub:
            return f"{sub}/{returned}".replace("\\", "/")
        return str(returned)

    def download_image(
        self,
        *,
        filename: str,
        subfolder: str = "",
        folder_type: str = "output",
        dest: str | Path,
    ) -> Path:
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        params = {
            "filename": filename,
            "subfolder": subfolder,
            "type": folder_type,
        }
        r = requests.get(
            f"{self.base_url}/view",
            params=params,
            timeout=120,
        )
        r.raise_for_status()
        dest.write_bytes(r.content)
        return dest

    def free_memory(self, unload_models: bool = True) -> None:
        """Best-effort VRAM free (Comfy may ignore on older builds)."""
        try:
            requests.post(
                f"{self.base_url}/free",
                json={"unload_models": unload_models, "free_memory": True},
                timeout=30,
            )
        except requests.RequestException:
            pass

    def object_info(self, node_class: str | None = None) -> dict[str, Any]:
        url = f"{self.base_url}/object_info"
        if node_class:
            url = f"{url}/{node_class}"
        r = requests.get(url, timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def has_node(self, class_type: str) -> bool:
        try:
            info = self.object_info(class_type)
            return class_type in info or bool(info)
        except Exception:
            return False

    def collect_output_images(self, history: dict[str, Any]) -> list[dict[str, str]]:
        """Return list of {filename, subfolder, type} from history outputs (images + gifs)."""
        images: list[dict[str, str]] = []
        outputs = history.get("outputs") or {}
        for _nid, node_out in outputs.items():
            for key in ("images", "gifs", "videos"):
                for img in node_out.get(key) or []:
                    if not isinstance(img, dict):
                        continue
                    fn = img.get("filename") or ""
                    if not fn:
                        continue
                    images.append(
                        {
                            "filename": fn,
                            "subfolder": img.get("subfolder", "") or "",
                            "type": img.get("type", "output") or "output",
                        }
                    )
        return images
