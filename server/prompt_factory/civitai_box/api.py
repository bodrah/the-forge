"""Talk to CivitAI: price, send, look, fetch, cancel, and the Buzz balance."""
from __future__ import annotations

import io
import os
import time
from typing import Any
from urllib.parse import quote, urlparse

import requests

BASE = os.environ.get("CIVITAI_ORCHESTRATION_URL", "https://orchestration.civitai.com").rstrip("/")
SITE = os.environ.get("CIVITAI_SITE_URL", "https://civitai.com").rstrip("/")
FLOWS = "/v2/consumer/workflows"
MONEY_WORDS = ("insufficient", "not enough", "buzz", "funds", "payment")


class Stop(Exception):
    """Take no more jobs: no Buzz, bad key, or CivitAI is away."""


class No(Exception):
    """CivitAI says no to this one job."""


class Blurred(Exception):
    """The picture is made, but CivitAI does not show it."""


def _say(r: requests.Response) -> str:
    try:
        d = r.json()
    except ValueError:
        return r.text[:200]
    if not isinstance(d, dict):
        return str(d)[:200]
    parts = [str(d.get("detail") or d.get("title") or d.get("message") or "")]
    errors = d.get("errors")
    if isinstance(errors, dict):
        for field, errs in errors.items():
            parts.append(f"{field}: {' '.join(map(str, errs)) if isinstance(errs, list) else errs}")
    return " ".join(p for p in parts if p)[:280]


class Civitai:
    def __init__(self, key: str, *, sleep=time.sleep, tries: int = 5):
        self.key, self.sleep, self.tries = key, sleep, tries

    def _call(self, method: str, url: str, *, timeout: float = 60, **kw: Any) -> dict[str, Any]:
        """One request. Waits when CivitAI is busy, tries again when the line drops."""
        last = ""
        for n in range(self.tries):
            try:
                r = requests.request(method, url, timeout=timeout, **kw,
                                     headers={"Authorization": f"Bearer {self.key}"})
            except requests.RequestException as e:
                last = f"CivitAI does not answer ({type(e).__name__})"
                self.sleep(min(2 ** n * 2, 20))
                continue
            if r.status_code in (200, 202):
                try:
                    return r.json()
                except ValueError:
                    last = "CivitAI sent an answer I cannot read"
                    self.sleep(3)
                    continue
            said = _say(r)
            if r.status_code == 429:
                try:
                    wait = float(r.headers.get("Retry-After") or 15)
                except ValueError:
                    wait = 15.0
                last = "CivitAI says: too many requests"
                self.sleep(max(1.0, min(wait, 65.0)))
                continue
            if r.status_code >= 500:
                last = f"CivitAI is broken right now ({r.status_code})"
                self.sleep(min(2 ** n * 2, 20))
                continue
            if r.status_code == 401:
                raise Stop("CivitAI does not accept the key")
            if r.status_code == 402 or (r.status_code in (400, 403)
                                        and any(w in said.lower() for w in MONEY_WORDS)):
                raise Stop(f"Out of Buzz. CivitAI says: {said}")
            if r.status_code == 403:
                raise Stop(f"CivitAI says this key may not do that. {said}")
            raise No(said or f"CivitAI said no ({r.status_code})")
        raise Stop(last or "CivitAI does not answer")

    # ── one picture job ───────────────────────────────────────────────────
    @staticmethod
    def body(step_input: dict[str, Any], mode: str) -> dict[str, Any]:
        """SFW pays with blue and green Buzz only, NSFW with yellow only."""
        nsfw = mode == "nsfw"
        return {
            "steps": [{"$type": "imageGen", "input": step_input}],
            "allowMatureContent": nsfw,
            "currencies": ["yellow"] if nsfw else ["blue", "green"],
            # never switch to another kind of Buzz by itself
            "upgradeMode": "manual",
        }

    def price(self, body: dict[str, Any]) -> dict[str, Any]:
        """Free question: what does this cost, and is there enough Buzz?"""
        d = self._call("POST", BASE + FLOWS, params={"whatif": "true"}, json=body)
        return {"cost": (d.get("cost") or {}).get("total"),
                "enough": not (d.get("transactions") or {}).get("insufficientBuzz")}

    def send(self, body: dict[str, Any], my_id: str, mode: str) -> dict[str, Any]:
        # externalId: if the answer gets lost and I ask again, CivitAI gives the
        # SAME job back. So one picture is never paid twice.
        return self._call("POST", BASE + FLOWS, params=self._show(mode), json={**body, "externalId": my_id})

    def look(self, flow_id: str, mode: str, wait: int = 5) -> dict[str, Any]:
        return self._call("GET", f"{BASE}{FLOWS}/{flow_id}", params={**self._show(mode), "wait": wait},
                          timeout=wait + 45)

    # ── is the model on CivitAI's computers? ──────────────────────────────
    def where(self, air: str) -> dict[str, Any]:
        """{"status": "available" | "loading" | "queued" | "unavailable" | "unsupported", ...}"""
        d = self._call("GET", f"{BASE}/v2/resources/{quote(air, safe=':@')}", timeout=40)
        return d.get("availability") or {}

    def load(self, air: str) -> None:
        """Ask CivitAI to put the model on its computers. Only when that is free."""
        body = {"steps": [{"$type": "prepareResource", "input": {"resource": air}}],
                "currencies": ["blue", "green"], "upgradeMode": "manual"}
        if self.price(body)["cost"] != 0:
            raise Stop("CivitAI wants Buzz for loading this model")
        self._call("POST", BASE + FLOWS, json=body)

    def cancel(self, flow_id: str) -> None:
        try:
            requests.delete(f"{BASE}{FLOWS}/{flow_id}", timeout=20,
                            headers={"Authorization": f"Bearer {self.key}"})
        except requests.RequestException:
            pass

    @staticmethod
    def _show(mode: str) -> dict[str, str]:
        # In SFW mode a hidden picture comes back with no link at all, instead
        # of a blurred one. That is how it is noticed.
        return {"hideMatureContent": "false" if mode == "nsfw" else "true"}

    def fetch(self, image: dict[str, Any], mode: str, width: int, height: int) -> bytes:
        """The finished picture. Raises Blurred when CivitAI hides it."""
        hidden = why_hidden(image, mode)
        if hidden:
            raise Blurred(hidden)
        url = str(image["url"])
        last = ""
        for n in range(self.tries):
            headers = {}
            if n and urlparse(url).netloc == urlparse(BASE).netloc:
                headers = {"Authorization": f"Bearer {self.key}"}       # CivitAI's own address only
            try:
                r = requests.get(url, timeout=120, headers=headers)
            except requests.RequestException as e:
                last = type(e).__name__
                self.sleep(2 * (n + 1))
                continue
            if "/blobs/blocked/" in r.url.lower():
                raise Blurred("CivitAI put a blurred picture in its place")
            if r.status_code == 200 and r.content:
                check_picture(r.content, width, height)
                return r.content
            last = str(r.status_code)
            self.sleep(2 * (n + 1))
        raise ConnectionError(f"the picture is made, but I could not fetch it ({last})")

    # ── Buzz ──────────────────────────────────────────────────────────────
    def balance(self) -> dict[str, int]:
        d = self._call("GET", f"{SITE}/api/trpc/buzz.getBuzzAccount", timeout=20)
        got = (((d.get("result") or {}).get("data") or {}).get("json")) or {}
        return {c: int(got.get(c) or 0) for c in ("blue", "green", "yellow")}


# ── is the picture hidden? ────────────────────────────────────────────────
def why_hidden(image: dict[str, Any], mode: str) -> str:
    """Empty when the picture can be used, else the reason in plain words."""
    if image.get("blockedReason"):
        return f"CivitAI blocked the picture ({image['blockedReason']})"
    level = str(image.get("nsfwLevel") or "").lower()
    if mode != "nsfw" and level in ("r", "x", "xxx"):
        return f"CivitAI rates the picture {level.upper()} and hides it in SFW mode"
    if image.get("available") is False or not image.get("url"):
        return "CivitAI hides the picture"
    if "/blobs/blocked/" in str(image["url"]).lower():
        return "CivitAI put a blurred picture in its place"
    return ""


def detail(img: Any) -> float:
    """How much fine detail a picture has. Every real picture has some; a blurred
    stand-in has almost none."""
    from PIL import ImageChops, ImageFilter, ImageStat

    g = img.convert("L")
    fine = ImageChops.difference(g, g.filter(ImageFilter.GaussianBlur(2)))
    return float(ImageStat.Stat(fine).mean[0])


BLUR_LIMIT = 0.12       # measured: sharp pictures 0.24 to 4, blurred ones 0.00 to 0.09


def check_picture(data: bytes, width: int, height: int) -> None:
    from PIL import Image

    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception as e:  # noqa: BLE001
        raise ConnectionError(f"the picture from CivitAI is broken ({type(e).__name__})") from e
    if abs(img.width - width) > 16 or abs(img.height - height) > 16:
        raise Blurred(f"CivitAI sent {img.width}x{img.height} and not the {width}x{height} picture")
    if detail(img) < BLUR_LIMIT:
        raise Blurred("the picture from CivitAI is blurred")
