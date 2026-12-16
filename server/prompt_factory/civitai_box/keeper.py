"""The Forge's side: add the CivitAI box once, and keep its program running."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

import requests

from prompt_factory import box_state

ROOT = Path(__file__).resolve().parents[2]
BOX_ID = "civitai"
PORT = 7950
URL = f"http://127.0.0.1:{PORT}/civitai"
ROW = {"id": BOX_ID, "name": "CivitAI", "url": URL, "gpu": "CivitAI", "features": ["images"],
       "enabled": True, "paid": True}


def look_again() -> None:
    """A new model file is here: tell the box program. Never waits, never fails."""
    def tell() -> None:
        try:
            requests.post(URL + "/look", timeout=3)
        except requests.RequestException:
            pass                        # it does not run; it looks by itself when it starts

    threading.Thread(target=tell, daemon=True, name="civitai-look").start()


def add_once(cfg: dict[str, Any], cfg_path: str | Path) -> bool:
    """Put the box in the list the first time. If the owner deletes it later, it stays deleted."""
    from prompt_factory import instances
    from prompt_factory.downloads import keys

    if (box_state.load().get(BOX_ID) or {}).get("added") or not keys.get_civitai_key(cfg)[0]:
        return False
    rows = [i for i in instances.load(cfg) if not i.get("agent")]
    if not any(i.get("paid") for i in rows):
        instances.save(Path(cfg_path), rows + [ROW])
    box_state.update(BOX_ID, added=True, on=False)
    return True


def running() -> bool:
    try:
        return requests.get(URL + "/system_stats", timeout=2).status_code == 200
    except requests.RequestException:
        return False


def start(cfg_path: str | None) -> None:
    cmd = [sys.executable, "-X", "utf8", "-m", "prompt_factory.civitai_box", "--parent", str(os.getpid())]
    if cfg_path:
        cmd += ["--config", str(Path(cfg_path).resolve())]
    with (ROOT / "data" / "civitai_box.log").open("a", encoding="utf-8") as log:
        subprocess.Popen(cmd, cwd=str(ROOT), stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def watch(load_cfg: Callable[[], dict[str, Any]], cfg_path: str | None) -> None:
    """Start the box program when the box is switched on, and again when it dies.
    Also adds the box as soon as there is a CivitAI key."""
    from prompt_factory import instances
    from prompt_factory.config import DEFAULT_CONFIG

    def loop() -> None:
        while True:
            try:
                add_once(load_cfg(), cfg_path or DEFAULT_CONFIG)
                inst = instances.by_id(load_cfg(), BOX_ID)
                if inst and inst.get("paid") and box_state.is_on(inst) and not running():
                    start(cfg_path)
                    time.sleep(12)
            except Exception as e:  # noqa: BLE001
                print("CivitAI box:", e, flush=True)
            time.sleep(4)

    threading.Thread(target=loop, daemon=True, name="civitai-keeper").start()
