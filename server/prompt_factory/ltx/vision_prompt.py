"""LTX I2V motion-prompt builder: image-aware when vision LLM is up, rich offline fallback."""
from __future__ import annotations

import base64
import random
import re
from pathlib import Path
from typing import Any

# Kinetic expansions for common action/pose tags (Illustrious + FFrince style)
_ACTION_MOTION: dict[str, str] = {
    "doggy_style": (
        "she stays on all fours as hips rock rhythmically back and forth, "
        "breasts sway with each thrust, arms brace for balance, hair tosses slightly"
    ),
    "doggystyle": (
        "continuous doggystyle thrusting motion, hips drive forward and back, "
        "back arches, head dips then lifts, natural body jiggle"
    ),
    "reverse_cowgirl": (
        "she rides facing away, hips rolling in reverse cowgirl rhythm, "
        "hands on thighs for leverage, torso rises and settles each stroke"
    ),
    "cowgirl": (
        "she rides on top facing him, hips grinding in circular then up-down motion, "
        "hands on his chest, hair falls forward with each bounce"
    ),
    "missionary": (
        "missionary thrusting: her legs wrap or lift, hips meet in steady rhythm, "
        "shoulders press into the surface, face turns with each motion"
    ),
    "mating_press": (
        "deep mating-press folds her legs toward her chest, heavy rhythmic thrusts, "
        "body compresses and rebounds, breath hitches"
    ),
    "full_nelson": (
        "full nelson hold: arms locked under her knees, body lifts and drops with each thrust, "
        "toes curl, head leans back"
    ),
    "prone_bone": (
        "prone-bone: she lies face-down as hips are driven, slight bounce of the mattress, "
        "cheek pressed to the surface, fingers grip sheets"
    ),
    "against_wall": (
        "pinned against the wall, legs lift or wrap, body slides slightly with each thrust, "
        "hands brace the wall, hair shakes"
    ),
    "suspended": (
        "suspended congress: she is held aloft in his lap/arms, legs spread around him, "
        "body lifts and drops as he thrusts upward, arms cling to his shoulders or neck, "
        "hair and breasts move with the bounce"
    ),
    "reverse_suspended": (
        "reverse suspended congress: she sits suspended in his lap facing outward or sideways, "
        "hips driven by his upward thrusts, legs locked around him, torso undulates, "
        "arms grip for balance, continuous sexual bounce"
    ),
    "blowjob": (
        "oral motion: head bobbing along his length, lips seal and slide, "
        "hands steady on thighs, occasional eye contact upward"
    ),
    "deepthroat": (
        "deepthroat: head pushes deep then pulls back, throat works, "
        "hands grip for control, wet sounds implied by motion only"
    ),
    "facefuck": (
        "facefuck rhythm: hands guide her head, deeper strokes, tears/glaze optional, "
        "keep identity fixed"
    ),
    "paizuri": (
        "paizuri: breasts pressed together sliding along his shaft, "
        "shoulders roll, hands squeeze inward each stroke"
    ),
    "handjob": (
        "hand strokes his shaft with wrist twist, other hand steadies, "
        "subtle upper-body lean"
    ),
    "cunnilingus": (
        "his head between her thighs, her hips roll against his mouth, "
        "fingers in his hair, thighs tremble"
    ),
    "standing_sex": (
        "standing sex: legs lift or wrap, bodies pressed, slight vertical bounce, "
        "balance adjustments"
    ),
    "spooning": (
        "spooning thrusts from behind while lying on side, her top leg lifts slightly, "
        "bodies rock together"
    ),
    "facesitting": (
        "she sits on his face, hips grind slowly, hands brace, thighs flex"
    ),
    "bent_over": (
        "bent over surface: hips pushed back to meet thrusts, back arches, "
        "hands grip the edge"
    ),
}

_POSE_MOTION: dict[str, str] = {
    "on_all_fours": "weight shifts on hands and knees, back dips and arches",
    "lying_on_bed": "body sinks into mattress with each impact, sheets wrinkle",
    "sitting_on_lap": "she settles deeper into his lap with each bounce, legs adjust grip",
    "from_behind": "camera favors rear three-quarter; impact ripples through hips and back",
    "spread_legs": "legs open wider then ease, toes flex",
    "high_angle_looking_down": "slight downward camera drift maintaining high angle",
    "threequarter_view": "slow orbit maintaining three-quarter framing",
    "three_quarter_view": "slow orbit maintaining three-quarter framing",
}

_CAMERA_VARIANTS = (
    "Slow cinematic push-in toward the couple, keep both subjects tack-sharp, no depth-of-field blur.",
    "Gentle lateral pan, subjects centered and crisp, mild parallax on background only.",
    "Handheld micro-drift, intimate POV feel; faces and body detail stay razor sharp.",
    "Subtle orbit around the pair, lighting consistent, full-frame focus throughout.",
    "Static tripod with natural body physics only — maximize subject motion, pin-sharp detail.",
    "Slight boom-down then settle, emphasizing lap and torso movement with crisp edges.",
)


def _norm(s: str) -> str:
    t = (s or "").lower().replace("-", "_").replace(" ", "_")
    t = re.sub(r"_+", "_", t)
    return t.strip("_")


def _find_motion(blob: str, table: dict[str, str]) -> list[str]:
    b = _norm(blob)
    b_sp = b.replace("_", " ")
    hits = []
    for key, motion in table.items():
        k = _norm(key)
        if k in b or k.replace("_", " ") in b_sp or k in b_sp.replace(" ", "_"):
            hits.append(motion)
    return hits


def expand_motion_from_meta(
    meta: dict[str, Any],
    *,
    variant_index: int = 0,
    refresh: bool = False,
) -> str:
    """
    Offline / fallback motion prompt: turn tag soup into kinetic I2V language.
    Prefer describing the *motion of the act*, not a single keyword.
    """
    mut = meta.get("mutable") or {}
    setting = mut.get("setting") or meta.get("setting") or "intimate scene"
    pose = mut.get("pose") or ""
    action = mut.get("action") or ""
    outfit = mut.get("outfit") or ""
    lighting = mut.get("lighting") or ""
    camera = mut.get("camera") or ""
    nsfw = (mut.get("nsfw_level") or meta.get("category") or "sfw").lower()
    positive = (meta.get("positive") or "")[:500]

    blob = " ".join([pose, action, outfit, setting, camera, positive])

    bn = _norm(blob)
    act_bits: list[str] = []
    pose_bits = _find_motion(blob, _POSE_MOTION)

    # Prefer specific multi-word acts first (image/tag reality over a single wrong tag)
    if "reverse" in bn and "suspend" in bn:
        act_bits.append(_ACTION_MOTION["reverse_suspended"])
    elif "suspend" in bn and ("congress" in bn or "lap" in bn):
        act_bits.append(_ACTION_MOTION["suspended"])
    elif any(x in bn for x in ("sitting_on_lap", "sit_on_lap", "on_his_lap", "in_his_lap")):
        act_bits.append(
            "she rides in his lap, hips roll and bounce, his hands support her waist, "
            "legs stay wrapped or braced, continuous intimate up-down motion"
        )
    else:
        act_bits.extend(_find_motion(blob, _ACTION_MOTION))

    # If we already have a strong lap/suspended act, drop conflicting doggy phrasing
    strong = " ".join(act_bits).lower()
    if "lap" in strong or "suspended" in strong:
        act_bits = [a for a in act_bits if "all fours" not in a.lower() and "doggystyle" not in a.lower()]

    if not act_bits and action:
        act_bits.append(
            f"perform continuous motion of '{action.replace('_', ' ')}' with natural rhythm, "
            f"weight shifts, and secondary bounce"
        )
    if not act_bits:
        act_bits.append(
            "natural breathing, subtle body sway, settle deeper into the current pose"
        )

    cam = _CAMERA_VARIANTS[int(variant_index) % len(_CAMERA_VARIANTS)]
    if refresh:
        cam = _CAMERA_VARIANTS[random.randint(0, len(_CAMERA_VARIANTS) - 1)]
    if camera:
        cam = f"Camera style: {camera.replace('_', ' ')}. {cam}"

    body = "; ".join(dict.fromkeys(act_bits + pose_bits))  # unique preserve order

    parts = [
        "Image-to-video: keep the same people, faces, hair, and framing composition.",
        f"Location atmosphere: {setting.replace('_', ' ')}.",
    ]
    if outfit:
        parts.append(f"Clothing/state: {outfit.replace('_', ' ')}.")
    if lighting:
        parts.append(f"Lighting: {lighting.replace('_', ' ')}.")
    parts.append(f"Primary motion: {body}.")
    parts.append(cam)
    parts.append(
        "Smooth 8-second loop-friendly motion, natural skin and physics, no identity morph. "
        "High detail, sharp focus, preserve fine hair and facial features; avoid soft focus or motion blur."
    )
    if nsfw in ("nsfw", "explicit"):
        parts.append("Explicit adult motion allowed; stay consistent with the still.")
    else:
        parts.append("Keep motion tasteful and non-explicit.")

    return " ".join(parts)


def _try_vision_endpoints(cfg: dict) -> list[dict[str, Any]]:
    """Ordered list of {base_url, model_id, api_key, timeout} to try."""
    ltx = cfg.get("ltx") or {}
    vision = dict(ltx.get("vision_llm") or {})
    llm = cfg.get("llm") or {}
    endpoints: list[dict[str, Any]] = []

    def _add(url: str | None, model: str | None = None, key: str | None = None,
             timeout: float = 45, *, send_image: bool = True):
        if not url:
            return
        u = url.rstrip("/")
        endpoints.append(
            {
                "base_url": u,
                "model_id": model or vision.get("model_id") or llm.get("model") or "local",
                "api_key": key or vision.get("api_key") or "lm-studio",
                "timeout": float(timeout),
                # text-only endpoints (models without a vision projector) must
                # NOT receive an image or the request fails.
                "send_image": bool(send_image),
                "max_tokens": vision.get("max_tokens"),
                "keep_alive": vision.get("keep_alive"),
                "no_think": vision.get("no_think", False),
            }
        )

    if vision.get("enabled", True) is not False:
        _add(
            vision.get("base_url"),
            vision.get("model_id"),
            vision.get("api_key"),
            vision.get("connect_timeout_sec") or vision.get("timeout_sec") or 20,
            send_image=vision.get("send_image", True) is not False,
        )
        for fb in vision.get("fallback_urls") or []:
            _add(fb, vision.get("model_id"), vision.get("api_key"), 15,
                 send_image=vision.get("send_image", True) is not False)

    # Local Gemma / llama-server as last-resort text (has vision via mmproj)
    if llm.get("base_url"):
        _add(llm.get("base_url"), llm.get("model"), "local", 25, send_image=True)

    # de-dupe
    seen = set()
    out = []
    for e in endpoints:
        k = e["base_url"]
        if k in seen:
            continue
        seen.add(k)
        out.append(e)
    return out


def _strip_thinking_artifacts(text: str) -> str:
    """Remove Gemma / llama-server chain-of-thought; keep the final motion prompt only."""
    t = (text or "").strip()
    if not t:
        return ""
    # Common thinking wrappers
    for pat in (
        r"<think\b[^>]*>[\s\S]*?</think>",
        r"<thinking\b[^>]*>[\s\S]*?</thinking>",
        r"<reasoning\b[^>]*>[\s\S]*?</reasoning>",
        r"<\|channel\|>[\s\S]*?<\|message\|>",  # some chat templates
        r"<\|begin_of_thought\|>[\s\S]*?<\|end_of_thought\|>",
        r"<\|begin_of_solution\|>\s*",
        r"\s*<\|end_of_solution\|>",
    ):
        t = re.sub(pat, "", t, flags=re.IGNORECASE)
    # Unclosed think block: drop everything through last end tag, or drop think prefix
    t = re.sub(r"^[\s\S]*?</think>\s*", "", t, flags=re.IGNORECASE)
    t = re.sub(r"^[\s\S]*?</thinking>\s*", "", t, flags=re.IGNORECASE)
    # "Thinking:" / "Reasoning:" preamble until a blank line then answer
    if re.match(r"^(thinking|reasoning|analysis)\s*:", t, flags=re.IGNORECASE):
        parts = re.split(r"\n\s*\n", t, maxsplit=1)
        if len(parts) > 1 and len(parts[1].strip()) > 40:
            t = parts[1]
    t = re.sub(r"^```(?:\w+)?\s*", "", t)
    t = re.sub(r"\s*```$", "", t)
    return " ".join(t.split()).strip()


def _message_final_text(msg: dict[str, Any]) -> str:
    """
    Prefer final answer content. Never return pure chain-of-thought as the prompt.

    Gemma-thinking builds often put CoT in reasoning_content and the real answer
    in content — or dump CoT into content with <think> tags.
    """
    content = (msg.get("content") or "").strip()
    reasoning = (
        msg.get("reasoning_content")
        or msg.get("reasoning")
        or msg.get("thinking")
        or ""
    )
    reasoning = str(reasoning).strip()

    # 1) Prefer cleaned content
    cleaned = _strip_thinking_artifacts(content)
    if cleaned and len(cleaned) >= 24:
        # Reject if it still looks like meta-thinking only
        low = cleaned.lower()
        thinky = (
            low.startswith("i need to")
            or low.startswith("let me think")
            or low.startswith("the user wants")
            or "i should write" in low[:80]
            or low.count(" because ") > 4
            and "camera" not in low
            and "motion" not in low
        )
        if not thinky:
            return cleaned[:900]

    # 2) Content empty but reasoning has a final paragraph that looks like a prompt
    if reasoning:
        # Sometimes the answer is after the last blank line of reasoning
        chunks = [c.strip() for c in re.split(r"\n\s*\n", reasoning) if c.strip()]
        for chunk in reversed(chunks):
            c2 = _strip_thinking_artifacts(chunk)
            low = c2.lower()
            if len(c2) >= 40 and any(
                w in low
                for w in (
                    "motion",
                    "camera",
                    "hips",
                    "slow",
                    "push",
                    "body",
                    "thrust",
                    "ride",
                    "image-to-video",
                    "i2v",
                )
            ):
                return c2[:900]
        # Last resort: cleaned reasoning only if short-ish and not pure "I need to"
        r2 = _strip_thinking_artifacts(reasoning)
        if r2 and len(r2) >= 40 and not r2.lower().startswith("i "):
            # Prefer last sentence cluster
            sents = re.split(r"(?<=[.!?])\s+", r2)
            if len(sents) > 3:
                r2 = " ".join(sents[-4:])
            if any(
                w in r2.lower()
                for w in ("motion", "camera", "hips", "body", "thrust")
            ):
                return r2[:900]

    # 3) Cleaned content even if short
    if cleaned:
        return cleaned[:900]
    return ""


# The motion-prompt system instruction lives in an EXTERNAL text file so it can
# be edited (via the Qwen Prompt Editor GUI) without touching code or restarting
# PF — it is re-read from disk on every call. This DEFAULT is only the fallback
# used when the file is missing.
SYSTEM_PROMPT_FILE = Path(__file__).resolve().parents[2] / "muse_system_prompt.txt"
_DEFAULT_SYSTEM_PROMPT = (
    "You write motion prompts for LTX image-to-video from a still frame. "
    "Describe ONLY physical motion actually implied by the described scene: "
    "body, hips, hands, hair, clothing, camera. "
    "Animate ONLY the people actually present. If the subject is solo or the "
    "tags say 1girl/1boy/solo, describe that ONE person's movement alone and "
    "NEVER invent a partner, a second person, or a sex act involving someone "
    "else. Only when two or more people are clearly present may you name an "
    "interaction between them. Do not add people, acts, or objects not in the tags. "
    "Favor bold, continuous, visible motion over idle stillness: chain three "
    "to five distinct physical actions (shift, turn, arch, reach, lean, sway, "
    "adjust) so the subject clearly moves throughout - never just 'breathes' - "
    "but keep every action physically plausible from the starting pose. "
    "Keep faces/identity unchanged. Demand sharp focus and fine detail - "
    "never request shallow depth of field, soft focus, bokeh, or motion blur. "
    "Write one tight paragraph of two to four sentences. No markdown. "
    "Never count words, never number anything, never show scratch notes or "
    "working - output ONLY the final motion prompt paragraph, nothing before it."
)


def _load_system_prompt() -> str:
    """The active motion-prompt instruction, read fresh on every generation.

    Comes from the named presets now, so a user can keep several styles and
    switch between them. Falls back to the old single file, then to the
    built-in default, so an install that predates the presets still works.
    """
    try:
        from prompt_factory.prompt_presets import active_body

        txt = active_body(None, "vision").strip()
        if txt:
            return txt
    except Exception:
        pass
    try:
        if SYSTEM_PROMPT_FILE.is_file():
            txt = SYSTEM_PROMPT_FILE.read_text(encoding="utf-8").strip()
            if txt:
                return txt
    except Exception:
        pass
    return _DEFAULT_SYSTEM_PROMPT


def _call_vision_llm(
    endpoint: dict[str, Any],
    *,
    source: Path,
    context: str,
    previous_prompt: str | None,
    refresh: bool,
    temperature: float,
    guidance: str | None = None,
) -> str | None:
    import requests

    system = _load_system_prompt()
    if refresh:
        system += " Give a different camera path than any previous prompt."

    user_text = (
        f"Context tags (may be wrong — trust the image more):\n{context}\n"
        f"File: {source.name}\n"
        "Write the I2V motion prompt only — no analysis, no bullet points."
    )
    # What the user actually asked for. This is the opposite of previous_prompt:
    # that one says "do not repeat this", this one says "do this, but make it fit
    # the picture you can see".
    if guidance:
        user_text += (
            "\n\nThe user wants this to happen:\n"
            f"{guidance[:700]}\n"
            "Keep their intent. Rewrite it as a motion prompt that suits THIS "
            "image — use the subject, framing and setting you can actually see. "
            "Drop anything their text asks for that the image cannot support."
        )
    if previous_prompt:
        user_text += f"\nPrevious (do not repeat):\n{previous_prompt[:350]}"

    # Image as native Ollama side-channel (raw base64, no data: URI).
    images: list[str] = []
    _send_img = endpoint.get("send_image", True) is not False
    try:
        if not _send_img:
            raise ValueError("text-only endpoint")  # skip image, use user_text
        # Always re-encode through Pillow. Ollama's image loader can't read webp
        # (SwarmUI's default output), so we normalize EVERY input to PNG/JPEG.
        from PIL import Image
        import io

        im = Image.open(source)
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGB")
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        # cap payload — shrink + JPEG if the PNG is too big
        if len(b64) > 900_000:
            im2 = im.convert("RGB")
            im2.thumbnail((1024, 1024))
            buf = io.BytesIO()
            im2.save(buf, format="JPEG", quality=85)
            b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        images = [b64]
        user_text += "\nDescribe motion from what you SEE."
    except Exception:
        images = []

    # Use the configured model id verbatim when given;
    # only auto-pick from /models when nothing specific was configured.
    model_id = endpoint.get("model_id") or "local"
    if model_id in ("local", "", None):
        try:
            mr = requests.get(endpoint["base_url"].rstrip("/") + "/models", timeout=5)
            if mr.status_code == 200:
                models = (mr.json() or {}).get("models") or (mr.json() or {}).get("data") or []
                if models:
                    mid = models[0].get("model") or models[0].get("id") or models[0].get("name")
                    if mid:
                        model_id = mid
        except Exception:
            pass

    # Native /api/chat with think=false — the OpenAI-compat endpoint cannot
    # disable thinking (Qwen 3.6 burned minutes per call through it).
    from prompt_factory.llm.client import ollama_native_chat

    umsg: dict[str, Any] = {"role": "user", "content": user_text}
    if images:
        umsg["images"] = images
    timeout = float(endpoint.get("timeout") or 20)
    try:
        text = ollama_native_chat(
            endpoint["base_url"],
            model_id,
            [{"role": "system", "content": system}, umsg],
            sampling={"temperature": temperature},
            max_tokens=int(endpoint.get("max_tokens") or 8192),
            timeout=max(timeout, 45.0),
        )
    except Exception:
        return None
    text = _clean_reasoning_leak(text or "")
    return text[:900] if text else None


def _clean_reasoning_leak(text: str) -> str:
    """Salvage output from reasoning models that count words / narrate inline.

    Turns 'Word count? Let's count roughly: Keep(1) the2 same3 pose.' into
    'Keep the same pose.' Strips a leading count-preamble, inline (N) markers,
    and word-position digits glued onto tokens.
    """
    t = (text or "").strip()
    if not t:
        return ""
    # drop a leading meta preamble like "Word count? Let's count roughly:" or
    # "Let me count: ..." up to the first colon, only if it mentions counting.
    m = re.match(r"^\s*[^:\n]{0,80}\b(count|counting|words?)\b[^:\n]{0,80}:\s*", t, re.I)
    if m:
        t = t[m.end():]
    t = re.sub(r"\((\d+)\)", "", t)              # remove "(1)" markers
    t = re.sub(r"([A-Za-z,.;!?])(\d+)\b", r"\1", t)  # "the2" -> "the", "shifts.43" -> "shifts."
    t = re.sub(r"\s{2,}", " ", t).strip()
    return t


def build_vision_motion_prompt(
    cfg: dict,
    source: Path,
    meta: dict[str, Any],
    *,
    dry_run: bool = True,
    refresh: bool = False,
    variant_index: int | None = None,
    previous_prompt: str | None = None,
    guidance: str | None = None,
) -> str:
    """
    Preferred: vision LLM looking at the still.
    Fallback: rich kinetic expansion from pose/action tags (never raw error strings).
    """
    if variant_index is None:
        variant_index = random.randint(0, 7) if refresh else 0

    offline = expand_motion_from_meta(
        meta, variant_index=int(variant_index), refresh=refresh
    )

    vision_cfg = (cfg.get("ltx") or {}).get("vision_llm") or {}
    # dry-run still tries local/short vision if allow_on_dry_run; else rich offline
    if dry_run and not vision_cfg.get("allow_on_dry_run", True):
        return offline

    if vision_cfg.get("enabled", True) is False:
        return offline

    # Feed the LLM the RAW ground-truth tags (not the offline motion guess, which
    # would make it elaborate on an invented act). Offline stays as the fallback.
    _mut = meta.get("mutable") or {}
    _raw = (meta.get("positive") or meta.get("prompt") or meta.get("tags") or "").strip()
    _ctx_bits = []
    if _raw:
        _ctx_bits.append(_raw[:600])
    for _k in ("pose", "action", "outfit", "setting", "lighting", "camera", "nsfw_level"):
        if _mut.get(_k):
            _ctx_bits.append(f"{_k}: {_mut[_k]}")
    context = " | ".join(_ctx_bits) if _ctx_bits else offline
    temp = float(vision_cfg.get("temperature", 0.65))
    if refresh:
        temp = min(1.15, temp + 0.3)

    last_err = None
    for ep in _try_vision_endpoints(cfg):
        try:
            text = _call_vision_llm(
                ep,
                source=source,
                context=context,
                previous_prompt=previous_prompt,
                refresh=refresh,
                temperature=temp,
                guidance=guidance,
            )
            if text:
                # strip accidental meta suffixes
                text = re.sub(r"\s*\[vision[^\]]*\]\s*$", "", text).strip()
                return text
        except Exception as e:
            last_err = e
            continue

    # Offline rich prompt — do NOT append connection errors into LTX positive
    if last_err and vision_cfg.get("append_errors_to_prompt"):
        return offline + f" [vision offline: {type(last_err).__name__}]"
    return offline
