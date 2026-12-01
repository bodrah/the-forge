"""Caption / reverse-prompt an image via local vision LLM (llama-server + mmproj)."""
from __future__ import annotations

import base64
import io
import re
from pathlib import Path
from typing import Any

import requests

# Styles for the user-facing dropdown
STYLE_PRESETS: dict[str, dict[str, str]] = {
    "sd_tags": {
        "label": "Danbooru / SD tags",
        "system": (
            "You reverse-engineer image generation prompts. "
            "Look at the image carefully. Output ONLY a comma-separated list of "
            "danbooru-style tags and short descriptors (underscores OK). "
            "Include subject, body, clothing, pose, setting, lighting, camera, quality. "
            "Do not invent underage or child traits. Assume adults 18+. "
            "No markdown, no explanation — tags only, one line preferred."
        ),
        "user": "Write the generation prompt tags for this image.",
    },
    "natural": {
        "label": "Natural language",
        "system": (
            "You describe images for text-to-image models. "
            "Write a detailed natural-language prompt (2–5 sentences) covering subject, "
            "appearance, clothing, pose, environment, lighting, and camera. "
            "Do not invent underage or child traits. Assume adults 18+. "
            "No markdown headings — prompt text only."
        ),
        "user": "Write a detailed image-generation prompt for this picture.",
    },
    "anima": {
        "label": "Anima / photoreal prose",
        "system": (
            "You write photoreal image prompts for Anima / DiT models. "
            "Output a single paragraph of natural prose: age-appropriate adult subject, "
            "hair, eyes, body, clothing, pose, setting, lighting, camera, mood. "
            "Be specific and visual. No markdown. No underage description."
        ),
        "user": "Write a photoreal generation prompt for this image.",
    },
}


def _llm_endpoints(cfg: dict) -> list[dict[str, Any]]:
    """Prefer local llama-server; optional ltx.vision_llm first if configured."""
    llm = cfg.get("llm") or {}
    vision = ((cfg.get("ltx") or {}).get("vision_llm") or {})
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(url: str | None, model: str | None = None, key: str = "local", timeout: float = 90):
        if not url:
            return
        u = url.rstrip("/")
        if u in seen:
            return
        seen.add(u)
        out.append(
            {
                "base_url": u,
                "model_id": model or llm.get("model") or "local",
                "api_key": key,
                "timeout": timeout,
            }
        )

    if vision.get("enabled", True) is not False and vision.get("base_url"):
        add(
            vision.get("base_url"),
            vision.get("model_id"),
            vision.get("api_key") or "lm-studio",
            float(vision.get("timeout_sec") or 60),
        )
    add(llm.get("base_url"), llm.get("model"), "local", 90)
    return out


def _image_to_data_url(path: Path | None = None, raw: bytes | None = None, mime: str | None = None) -> tuple[str, str]:
    """Return (mime, base64) suitable for data URL, thumbnailed if huge."""
    if path is not None:
        raw = path.read_bytes()
        suf = path.suffix.lower()
        mime = mime or (
            "image/webp"
            if suf == ".webp"
            else "image/jpeg"
            if suf in (".jpg", ".jpeg")
            else "image/png"
        )
    if not raw:
        raise ValueError("no image data")
    mime = mime or "image/png"
    b64 = base64.b64encode(raw).decode("ascii")
    if len(b64) > 900_000:
        from PIL import Image

        im = Image.open(io.BytesIO(raw)).convert("RGB")
        im.thumbnail((1280, 1280))
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=88)
        raw = buf.getvalue()
        mime = "image/jpeg"
        b64 = base64.b64encode(raw).decode("ascii")
    return mime, b64


def _ensure_llm(cfg: dict) -> dict[str, Any]:
    from prompt_factory.llm.server import is_alive, start_server

    if is_alive(cfg):
        return {"ok": True, "status": "already_running"}
    return start_server(cfg)


def caption_image(
    cfg: dict,
    *,
    path: Path | None = None,
    image_bytes: bytes | None = None,
    mime: str | None = None,
    style: str = "sd_tags",
    extra_instruction: str = "",
    ensure_server: bool = True,
) -> dict[str, Any]:
    """
    Image → prompt string via vision chat completions.
    Provide path= or image_bytes=.
    """
    if ensure_server:
        st = _ensure_llm(cfg)
        if not st.get("ok") and st.get("status") != "already_running":
            return {
                "ok": False,
                "error": f"vision LLM not available: {st}",
                "prompt": "",
            }

    style_key = style if style in STYLE_PRESETS else "sd_tags"
    preset = STYLE_PRESETS[style_key]
    try:
        mime_out, b64 = _image_to_data_url(path=path, raw=image_bytes, mime=mime)
    except Exception as e:
        return {"ok": False, "error": f"image read failed: {e}", "prompt": ""}

    user_text = preset["user"]
    if (extra_instruction or "").strip():
        user_text += "\nAdditional direction: " + extra_instruction.strip()

    content = [
        {"type": "text", "text": user_text},
        {
            "type": "image_url",
            "image_url": {"url": f"data:{mime_out};base64,{b64}"},
        },
    ]

    last_err: str | None = None
    for ep in _llm_endpoints(cfg):
        url = ep["base_url"].rstrip("/") + "/chat/completions"
        # resolve model id from /models if possible
        model_id = ep.get("model_id") or "local"
        try:
            mr = requests.get(ep["base_url"].rstrip("/") + "/models", timeout=5)
            if mr.status_code == 200:
                models = (mr.json() or {}).get("models") or (mr.json() or {}).get("data") or []
                if models:
                    mid = models[0].get("model") or models[0].get("id") or models[0].get("name")
                    if mid:
                        model_id = mid
        except Exception:
            pass

        payload = {
            "model": model_id,
            "messages": [
                {"role": "system", "content": preset["system"]},
                {"role": "user", "content": content},
            ],
            "temperature": 0.4,
            "max_tokens": 500,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        try:
            r = requests.post(
                url,
                json=payload,
                headers={"Authorization": f"Bearer {ep.get('api_key') or 'local'}"},
                timeout=(10, float(ep.get("timeout") or 90)),
            )
            if r.status_code != 200:
                last_err = f"{url} → HTTP {r.status_code}: {r.text[:200]}"
                continue
            msg = r.json()["choices"][0]["message"]
            text = (msg.get("content") or msg.get("reasoning_content") or "").strip()
            text = re.sub(r"^```(?:\w+)?\s*", "", text)
            text = re.sub(r"\s*```$", "", text).strip()
            if text:
                return {
                    "ok": True,
                    "prompt": text,
                    "style": style_key,
                    "endpoint": ep["base_url"],
                    "model": model_id,
                }
            last_err = "empty model response"
        except Exception as e:
            last_err = f"{url}: {e}"
            continue

    return {
        "ok": False,
        "error": last_err or "all vision endpoints failed",
        "prompt": "",
        "hint": "Start llama-server with mmproj (Generate uses the same LLM). "
        "Check config llm.base_url / mmproj_path / enable_mmproj.",
    }
