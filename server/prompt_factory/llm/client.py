"""LLM client (llama-server OpenAI-compatible) for mutable field edits."""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

import requests

from prompt_factory.stitch.stitcher import MutableFields

SYSTEM_PROMPT = """You are a prompt-field editor for Illustrious (danbooru/e621 tag style).

You ONLY edit these JSON keys:
pose, action, outfit, setting, lighting, camera, nsfw_level, extra_tags,
loras (array, max 2), embeddings (array, max 1)

Rules:
- EXTRA_DIRECTION (when present) is the user's direct order for this evolve.
  It is TOP priority after identity locks: apply it to your output even if it
  means changing more fields than max_changes, and if it conflicts with
  SCENE_GUIDANCE or the current values, EXTRA_DIRECTION wins. Your output must
  visibly reflect it (as tags) — never ignore it.
- Danbooru/e621 style tags: underscores, comma-separated, concise
- When SCENE_GUIDANCE includes REQUIRED for THIS job: you MUST honor those
  setting/action/outfit/pose/lighting/camera values (rewrite as tags, same meaning).
- Change as many mutable fields as needed to match REQUIRED + diversify
  (ignore small max_changes when REQUIRED is present; still keep identity locks).
- Without REQUIRED: change at most {max_changes} fields; copy the rest.
- Do NOT collapse every job to towel_only + bedroom — use the full location/action/outfit palette.
- Do NOT output LoRA/embedding syntax for the locked base stack
- loras: up to 2 objects {{"name": "...", "weight": 0.7}} chosen ONLY from CANDIDATES
- embeddings: up to 1 object {{"name": "..."}} chosen ONLY from CANDIDATES
- Do not invent LoRA/embedding names not listed in CANDIDATES
- Preserve shy subordinate / nervous power-imbalance tone in extra_tags / expression
- Never change hair color, eye color, body identity, or quality enhancers
- For NSFW actions: prefer FFF_* / FFrince\\ embeddings from CANDIDATES. Max 1 embedding.
- Return JSON only, no markdown
"""


def _native_root(base_url: str) -> str:
    """Ollama's own root, i.e. the base URL without the OpenAI /v1 suffix."""
    return re.sub(r"/v1/?$", "", (base_url or "").rstrip("/"))


_ROOM_LOCK = threading.Lock()
_ROOM_LAST = 0.0          # when the engine was last restarted to make room
_ROOM_MIN_GAP = 180.0     # never restart it twice inside this many seconds
_ROOM_BIG_GB = 8.0        # an engine holding less than this is not in the way


def make_room_for_llm(base_url: str, *, log=lambda m: None) -> dict[str, Any]:
    """Free the shared memory before the LLM loads.

    This PC has ONE pool of memory (about 31.6 GB) that the image engine and
    the LLM both draw from. After a render ComfyUI keeps its model (about
    24 GB) and the 27B LLM needs about 26 GB, so Ollama starves and gives up
    after 5 minutes ("timed out waiting for llama-server to start"); the LLM
    then never comes back.

    ComfyUI's own /free call does NOT help here (it only moves the weights to
    ordinary RAM, which is the same pool) and it crashed the engine when
    tried. Restarting the engine really returns the memory, and its model
    reloads in about 20 s on the next render. So: if the LLM is not loaded,
    the engine is idle and it holds a big model, restart it. Never raises.
    """
    global _ROOM_LAST
    out: dict[str, Any] = {"restarted": False, "reason": ""}
    import os
    import subprocess
    import time as _time

    if os.name != "nt":
        out["reason"] = "not windows"
        return out
    try:
        from prompt_factory.config import load_config

        cfg = load_config()
        if not ((cfg.get("llm") or {}).get("free_engine_before_load", True)):
            out["reason"] = "switched off in config"
            return out
        comfy = str((cfg.get("paths") or {}).get("comfy_url") or "").rstrip("/")
        root = Path(cfg.get("_root") or Path(__file__).resolve().parents[2])
    except Exception as e:                              # noqa: BLE001
        out["reason"] = f"no config: {e}"
        return out
    if not comfy:
        out["reason"] = "no comfy url"
        return out
    with _ROOM_LOCK:
        try:
            ps = requests.get(_native_root(base_url) + "/api/ps", timeout=4).json()
            if ps.get("models"):
                out["reason"] = "llm already loaded"
                return out
            q = requests.get(comfy + "/queue", timeout=4).json()
            if q.get("queue_running") or q.get("queue_pending"):
                out["reason"] = "engine is busy"
                return out
            st = requests.get(comfy + "/system_stats", timeout=6).json()
            dev = (st.get("devices") or [{}])[0]
            held_gb = (float(dev.get("vram_total") or 0) - float(dev.get("vram_free") or 0)) / 2**30
        except Exception as e:                          # noqa: BLE001
            out["reason"] = f"could not check: {str(e)[:100]}"
            return out
        if held_gb < _ROOM_BIG_GB:
            out["reason"] = f"engine holds only {held_gb:.1f} GB"
            return out
        if _time.time() - _ROOM_LAST < _ROOM_MIN_GAP:
            out["reason"] = "engine was just restarted"
            return out
        log(f"making room for the LLM: restarting ComfyUI (it held {held_gb:.0f} GB)")
        ok, why = _restart_engine(root)
        out["restarted"] = ok
        out["reason"] = why or f"engine held {held_gb:.0f} GB"
        return out


def _restart_engine(root: Path) -> tuple[bool, str]:
    """Run the elevated "Restart ComfyUI" task and wait for it to finish."""
    global _ROOM_LAST
    import subprocess
    import time as _time

    done = root / "data" / "comfy_restart.done"
    try:
        done.unlink(missing_ok=True)
        r = subprocess.run(["schtasks", "/run", "/tn", "Restart ComfyUI"], capture_output=True,
                           text=True, timeout=20, creationflags=0x08000000)
    except Exception as e:                              # noqa: BLE001
        return False, f"restart task failed: {str(e)[:100]}"
    if r.returncode != 0:
        return False, "Restart ComfyUI task is not set up"
    _ROOM_LAST = _time.time()
    end = _time.time() + 150
    while _time.time() < end and not done.exists():
        _time.sleep(1)
    return done.exists(), ""


def engine_sleep_loop(log=lambda m: None) -> None:
    """Let the image engine go to sleep when it has been idle a while.

    Other apps (Aion, the Ollama window, anything) load the LLM on their own,
    without asking Forge. They fail when ComfyUI still holds its model, because
    both draw from the same 31.6 GB. So when ComfyUI has had nothing to do for
    `llm.engine_sleep_after_min` minutes (default 3), holds a big model, and
    no LLM is loaded, restart it. Its model reloads in about 20 s on the next
    render. Set the minutes to 0 to switch this off. Never raises.
    """
    import os
    import time as _time

    if os.name != "nt":
        return
    idle_since = 0.0
    while True:
        _time.sleep(30)
        try:
            from prompt_factory.config import load_config

            cfg = load_config()
            llm = cfg.get("llm") or {}
            minutes = float(llm.get("engine_sleep_after_min", 3))
            if minutes <= 0:
                idle_since = 0.0
                continue
            comfy = str((cfg.get("paths") or {}).get("comfy_url") or "").rstrip("/")
            base = str(llm.get("base_url") or "http://127.0.0.1:11434/v1")
            q = requests.get(comfy + "/queue", timeout=4).json()
            if q.get("queue_running") or q.get("queue_pending"):
                idle_since = 0.0
                continue
            if not idle_since:
                idle_since = _time.time()
            if _time.time() - idle_since < minutes * 60:
                continue
            if _time.time() - _ROOM_LAST < _ROOM_MIN_GAP:
                continue
            ps = requests.get(_native_root(base) + "/api/ps", timeout=4).json()
            if ps.get("models"):
                continue                                # the LLM is up: leave both alone
            st = requests.get(comfy + "/system_stats", timeout=6).json()
            dev = (st.get("devices") or [{}])[0]
            held_gb = (float(dev.get("vram_total") or 0) - float(dev.get("vram_free") or 0)) / 2**30
            if held_gb < _ROOM_BIG_GB:
                continue
            root = Path(cfg.get("_root") or Path(__file__).resolve().parents[2])
            log(f"engine idle {minutes:g} min and holding {held_gb:.0f} GB: putting it to sleep")
            ok, why = _restart_engine(root)
            log("engine asleep" if ok else f"engine sleep failed: {why}")
            idle_since = 0.0
        except Exception:                               # noqa: BLE001
            continue


def preload_model(base_url: str, model_id: str, timeout: float = 600.0) -> dict[str, Any]:
    """Get the model into VRAM BEFORE the real work starts.

    A cold 35B model takes minutes to load, and that load time is charged to
    whichever request triggers it. That request was always the first job card,
    which then blew its 120 s timeout and silently kept its old prompt while
    every later card - now warm - succeeded. Classic symptom: "it transmuted
    everything except the first one".

    Ollama loads a model when asked to chat with it, so an empty message list
    with keep_alive set loads it and generates nothing. Never raises: a failed
    pre-load only means the first real call pays the cost, as before.
    """
    out: dict[str, Any] = {"ok": False, "seconds": 0.0, "error": ""}
    import time as _time

    started = _time.time()
    make_room_for_llm(base_url)         # the engine may be holding the memory
    started = _time.time()
    try:
        r = requests.post(
            _native_root(base_url) + "/api/chat",
            json={"model": model_id, "messages": [], "stream": False, "keep_alive": 300},
            timeout=timeout,
        )
        out["ok"] = r.status_code == 200
        if not out["ok"]:
            out["error"] = f"HTTP {r.status_code}: {(r.text or '')[:160]}"
    except Exception as e:                              # noqa: BLE001
        out["error"] = str(e)[:200]
    out["seconds"] = round(_time.time() - started, 1)
    return out


def edit_mutable_fields(
    *,
    base_url: str,
    model: str,
    current: MutableFields | dict[str, Any],
    candidates: list[dict[str, Any]],
    policy: dict[str, Any] | None = None,
    sampling: dict[str, Any] | None = None,
    max_changes: int = 3,
    timeout: float = 120.0,
    scene_guidance: dict[str, Any] | None = None,
    extra_instruction: str | None = None,
) -> dict[str, Any]:
    """
    Call local llama-server /v1/chat/completions.
    Returns parsed dict with mutable fields + optional loras/embeddings lists.
    """
    policy = policy or {}
    sampling = sampling or {}
    cur = current.as_dict() if isinstance(current, MutableFields) else dict(current)
    extra = (extra_instruction or "").strip()

    cand_lines = []
    for c in candidates:
        kind = c.get("kind", "lora")
        cats = ",".join(c.get("categories") or [])
        cand_lines.append(
            f"- [{kind}] name={c.get('name')} path={c.get('rel_path')} "
            f"weight={c.get('default_weight', 0.7)} cats={cats} "
            f"triggers={c.get('triggers', '')!r} "
            f"example={str(c.get('example_prompt', ''))[:120]!r}"
        )
    user = {
        "policy": policy,
        "current": cur,
        "CANDIDATES": cand_lines,
        "limits": {"max_loras": 2, "max_embeddings": 1},
    }
    if extra:
        user["EXTRA_DIRECTION"] = extra
    if scene_guidance:
        user["SCENE_GUIDANCE"] = {
            "rating": scene_guidance.get("rating"),
            "rule": scene_guidance.get("nsfw_rule"),
            "categories": scene_guidance.get("blocks"),
            "instructions": scene_guidance.get("prompt_text"),
        }
    # Prefer whatever model id the server advertises (full GGUF path)
    model_id = model
    # Only auto-discover when nothing specific is configured. Against Ollama,
    # /models lists EVERY installed model — models[0] could be a 16GB one.
    if not model or model in ("local", "auto"):
        try:
            mr = requests.get(base_url.rstrip("/") + "/models", timeout=5)
            if mr.status_code == 200:
                models = (mr.json() or {}).get("models") or (mr.json() or {}).get("data") or []
                if models:
                    mid = models[0].get("model") or models[0].get("id") or models[0].get("name")
                    if mid:
                        model_id = mid
        except requests.RequestException:
            pass

    payload = {
        "model": model_id,
        "messages": [
            {
                "role": "system",
                "content": SYSTEM_PROMPT.format(max_changes=max_changes)
                + (
                    "\n\n" + (scene_guidance.get("prompt_text") or "")
                    if scene_guidance
                    else ""
                )
                + "\n\nOutput the JSON object only. No chain-of-thought.",
            },
            {
                "role": "user",
                "content": (
                    # User direction FIRST, as plain text — buried JSON keys get
                    # ignored, especially by small models.
                    (
                        "=== USER DIRECTION (MANDATORY — apply to the fields you output; "
                        "overrides SCENE_GUIDANCE on conflict; identity locks still apply) ===\n"
                        f"{extra}\n"
                        "=== END USER DIRECTION ===\n\n"
                        if extra
                        else ""
                    )
                    + "Edit the scene fields for an alternate image. "
                    "Use SCENE_GUIDANCE categories when present. "
                    + "Return ONE JSON object only.\n"
                    + json.dumps(user, ensure_ascii=False)
                ),
            },
        ],
        "temperature": sampling.get("temperature", 0.55),
        "top_p": sampling.get("top_p", 0.9),
        "max_tokens": sampling.get("max_tokens", 800),
    }
    # Native /api/chat with think=false (see ollama_native_chat) — same
    # sampling, JSON-constrained output.
    content = ollama_native_chat(
        base_url,
        model_id,
        payload["messages"],
        schema="json",
        sampling={
            "temperature": payload["temperature"],
            "top_p": payload["top_p"],
            **({"top_k": sampling["top_k"]} if "top_k" in sampling else {}),
            **({"repeat_penalty": sampling["repeat_penalty"]} if "repeat_penalty" in sampling else {}),
        },
        max_tokens=int(payload["max_tokens"]),
        timeout=timeout,
    )
    return parse_json_object(content)


def parse_json_object(text: str) -> dict[str, Any]:
    text = text.strip()
    # strip markdown fences
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if fence:
        text = fence.group(1).strip()
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    # Scan for the first parseable {...} — raw_decode tolerates trailing text
    # (models love to append commentary after the JSON).
    dec = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch == "{":
            try:
                obj, _end = dec.raw_decode(text[i:])
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                return obj
    raise ValueError(f"LLM did not return JSON object: {text[:200]!r}")


def ollama_native_chat(
    base_url: str,
    model_id: str,
    messages: list,
    *,
    schema: Any = None,
    sampling: dict | None = None,
    max_tokens: int = 4096,
    timeout: float = 120.0,
) -> str:
    """POST to Ollama's NATIVE /api/chat with think=false.

    The OpenAI-compat endpoint cannot disable thinking — Qwen 3.6 ignores the
    /no_think soft switch there and silently burns 1-3 minutes reasoning per
    call (measured 74-160s vs 1-2s native). Native /api/chat has a real
    `think` parameter. `schema` may be a JSON schema dict (grammar-forced
    output) or the string "json". Falls back to the OpenAI endpoint when the
    server has no /api/chat (e.g. rollback to raw llama-server).
    """
    sampling = sampling or {}
    options: dict[str, Any] = {
        "temperature": sampling.get("temperature", 0.6),
        "num_predict": max_tokens,
    }
    for k in ("top_k", "top_p", "repeat_penalty", "min_p"):
        if k in sampling:
            options[k] = sampling[k]

    root = _native_root(base_url)
    make_room_for_llm(base_url)         # no-op unless the engine is holding the memory
    payload: dict[str, Any] = {
        "model": model_id,
        "messages": messages,
        "stream": False,
        "think": False,
        "keep_alive": 300,
        "options": options,
    }
    if schema is not None:
        payload["format"] = schema
    r = requests.post(root + "/api/chat", json=payload, timeout=timeout)
    if r.status_code == 400 and "think" in (r.text or "").lower():
        # Model without a thinking mode — resend without the parameter
        payload.pop("think", None)
        r = requests.post(root + "/api/chat", json=payload, timeout=timeout)
    if r.status_code == 404:
        # No native endpoint (llama-server) — OpenAI-compat fallback
        p2: dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "temperature": options["temperature"],
            "max_tokens": max_tokens,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        for k in ("top_k", "top_p", "repeat_penalty"):
            if k in options:
                p2[k] = options[k]
        if isinstance(schema, dict):
            p2["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "out", "schema": schema, "strict": True},
            }
        elif schema is not None:
            p2["response_format"] = {"type": "json_object"}
        r = requests.post(base_url.rstrip("/") + "/chat/completions", json=p2, timeout=timeout)
        if r.status_code == 400 and isinstance(schema, dict):
            p2["response_format"] = {"type": "json_object"}
            r = requests.post(base_url.rstrip("/") + "/chat/completions", json=p2, timeout=timeout)
        r.raise_for_status()
        msg = r.json()["choices"][0]["message"]
        return (
            msg.get("content")
            or msg.get("reasoning_content")
            or msg.get("reasoning")
            or ""
        ).strip()
    r.raise_for_status()
    msg = (r.json() or {}).get("message") or {}
    return (msg.get("content") or "").strip()


FULL_PROMPT_SYSTEM = """You write image-generation scene descriptions for a multi-job batch.

Your job is ONLY the scene: where the character is, what she is doing, her pose, her outfit, the mood and lighting. The character herself (hair, eyes, face, body, art style, quality terms) is already described elsewhere and will be added automatically — NEVER describe her identity and NEVER add quality/style boilerplate.

Uncensored: explicit sexual scenes are fine when the rating asks for them — describe the act plainly and concretely.

Rules:
- Every SCENE INGREDIENT you are given (setting, action, outfit, pose) must appear, rewritten naturally.
- The user's MOOD/DIRECTION, when given, is mandatory and must be clearly visible in the scene.
- One location only. Concrete physical detail beats vague adjectives.
- Match the requested style: natural language for Anima, danbooru tags for Illustrious.
- 25-80 words. Output JSON only, no markdown.
"""

# The evolve system prompt can be edited (via the Qwen Prompt Editor GUI)
# without touching code or restarting PF — re-read fresh on every call.
EVOLVE_PROMPT_FILE = Path(__file__).resolve().parents[2] / "evolve_system_prompt.txt"

# Identity extracted from a master is cached per (model, master) — one LLM
# call per master, not per job, and every job gets the identical identity.
_IDENTITY_CACHE: dict[str, str] = {}

# Rotating composition directives — deterministic per job_index so a batch
# gets structurally different shots even when the setting repeats.
_COMPOSITIONS = [
    "low-angle close-up, subject fills the frame, intense direct energy",
    "wide shot from behind, full body visible, environment prominent",
    "side profile medium shot, dramatic rim light, caught mid-motion",
    "POV looking down at her, intimate first-person framing",
    "full-body shot from a three-quarter angle, dynamic diagonal composition",
    "extreme close-up on the action, shallow crop, raw and immediate",
    "eye-level medium-long shot, symmetrical framing, bold silhouette",
    "over-the-shoulder framing, foreground partially blocking the view, voyeuristic",
]


def extract_identity_from_master(
    *, base_url: str, model_id: str, master: str, timeout: float = 120.0
) -> str:
    """Split the LOCKED master into 'who she is' vs 'what she's doing'.

    Returns only the identity/style/quality portion so a fresh scene can fully
    replace pose/action/location (otherwise evolves barely change anything —
    the master's original scene words keep dominating the image).
    Falls back to the full master when extraction fails validation.
    """
    import hashlib

    key = hashlib.sha1(f"{model_id}|{master}".encode()).hexdigest()
    if key in _IDENTITY_CACHE:
        return _IDENTITY_CACHE[key]

    schema = {
        "type": "object",
        "properties": {
            "identity_traits": {
                "type": "array",
                "items": {"type": "string", "minLength": 2, "maxLength": 200},
                "minItems": 3,
                "maxItems": 40,
            }
        },
        "required": ["identity_traits"],
        "additionalProperties": False,
    }
    messages = [
        {
            "role": "system",
            "content": (
                "You split image prompts. Return identity_traits: an array of SHORT "
                "phrases copied from the prompt (verbatim words, same order), one trait "
                "per item, covering only WHO the character is and the rendering style: "
                "gender/age class, hair, eyes, face, skin, body shape, breast/butt "
                "descriptors, permanent accessories, her signature clothing items, "
                "artist/style tags, quality tags, <lora:...> and <segment:...> blocks. "
                "DROP everything situational: location, background, furniture, lighting, "
                "camera, pose, action, gestures, sex acts, partners (1boy etc.), and "
                "clothing state (open/removed/pulled aside). Never add or reword "
                "anything. Output JSON only."
            ),
        },
        {"role": "user", "content": master},
    ]
    try:
        content = ollama_native_chat(
            base_url,
            model_id,
            messages,
            schema=schema,
            sampling={"temperature": 0.1},
            max_tokens=4096,
            timeout=timeout,
        )
        traits = parse_json_object(content).get("identity_traits") or []
        # Post-filter in code — the model reliably keeps identity but tends to
        # drag situational leftovers along and invent "(weighted:x)" tokens.
        _SITU = re.compile(
            r"\b(background|backdrop|studio|lighting|lit|illuminat|room|bed\b|beach|"
            r"wall|floor|standing|sitting|kneeling|lying|posed?|gesture|scene|setting|"
            r"close-?up|wide shot|shot\b|camera|framing|angle|weighted)",
            re.I,
        )
        def _junk(t: str) -> bool:
            t = str(t).strip(" ,.")
            if not re.search(r"[A-Za-z0-9]{2}", t):
                return True  # "<" or "," on its own
            return t.startswith("<") and ">" not in t  # a tag that was cut off

        kept = [
            str(t).strip(" ,.")
            for t in traits
            if str(t).strip()
            and not _junk(str(t))
            and not _SITU.search(str(t))
            and "..." not in str(t)  # placeholder echoed from instructions
            and "…" not in str(t)
        ]
        ident = ", ".join(dict.fromkeys(kept))  # dedupe, keep order
        ident = re.sub(r"\s{2,}", " ", ident).strip(" ,.")
        # Validate: a real subset of master (≥80% of its words come from master),
        # and not degenerate
        m_low = master.lower()
        w = re.findall(r"[a-z0-9_]{3,}", ident.lower())
        if (
            ident
            and len(ident) >= 20
            and w
            and sum(1 for x in w if x in m_low) / len(w) >= 0.8
        ):
            _IDENTITY_CACHE[key] = ident
            return ident
    except Exception:
        pass
    _IDENTITY_CACHE[key] = master  # fallback: old behavior
    return master


def _load_evolve_prompt() -> str:
    """The active still-scene instruction. Presets first, then the old file."""
    try:
        from prompt_factory.prompt_presets import active_body

        txt = active_body(None, "still").strip()
        if txt:
            return txt
    except Exception:
        pass
    try:
        if EVOLVE_PROMPT_FILE.is_file():
            txt = EVOLVE_PROMPT_FILE.read_text(encoding="utf-8").strip()
            if txt:
                return txt
    except Exception:
        pass
    return FULL_PROMPT_SYSTEM


def style_prefix() -> str:
    """The active still style's opener ("" if none or if the store cannot be read)."""
    try:
        from prompt_factory.prompt_presets import active_prefix

        return active_prefix(None, "still")
    except Exception:
        return ""


def strip_prefix(text: str, prefix: str) -> str:
    """Remove the opener wherever the model wrote it (front or middle), so it is never doubled."""
    core = (prefix or "").strip().rstrip(" ,.:;")
    if not core:
        return text
    out = re.sub(re.escape(core) + r"[\s,:;]*", "", text, flags=re.I)
    return re.sub(r"\s{2,}", " ", out).strip(" ,")


def apply_prefix(text: str, prefix: str) -> str:
    """`prefix` + the text, with any copy of the opener the model wrote removed first."""
    prefix = (prefix or "").strip()
    if not prefix:
        return text
    body = strip_prefix(text, prefix)
    return f"{prefix} {body}".strip()


# Words that mark a clause of the Master as CLOTHING (default outfit, accessories worn, bare-skin outfit notes).
_CLOTHING_RX = re.compile(
    r"\b(wearing|wears|jacket|coat|raincoat|blazer|hoodie|cardigan|sweater|shirt|tee|blouse|top|halter|bra|bikini|"
    r"lingerie|panties|thong|underwear|pants|trousers|jeans|shorts|skirt|dress|gown|uniform|suit|robe|kimono|"
    r"cap|hat|beanie|helmet|gloves?|wrap|wrist|belt|collar|choker|necklace|earrings?|scarf|lining|sleeves?|"
    r"midriff|boots?|shoes?|heels?|socks?|stockings?|tights|leggings|glasses)\b",
    re.I,
)


def drop_clothing(identity: str) -> str:
    """The identity text without any clothing clause (a comma list; each clause is kept or dropped whole).

    Returns the text unchanged if dropping would leave almost nothing (a Master that is not a comma list)."""
    clauses = [c.strip() for c in re.split(r",", identity or "") if c.strip()]
    kept = [c for c in clauses if not _CLOTHING_RX.search(c)]
    out = ", ".join(kept).strip(" ,")
    return out if len(out) >= 20 else identity


# Words from OUR instructions that the writer sometimes pastes into the prompt as if they were scene text
# ("plus three or four named objects", "exactly as is"). A plain script removes them AFTER the writer is done — no model.
_BUILTIN_STRIP = [
    r"\b(?:plus\s+)?(?:three|four|3|4)(?:\s*(?:or|to|-)\s*(?:three|four|3|4))?\s+named\s+objects?\b",
    r"\bnamed\s+objects?\b",
    r"\bexactly\s+as\s+is\b",
    r"\bin\s+this\s+order\b",
    r"\b(?:with\s+)?these\s+exact\s+words\b",
]


def strip_instruction_phrases(text: str, extra: str | None = None) -> str:
    """Cut leaked instruction wording out of the writer's scene.

    Built-in list plus the user's own lines (one per line; plain words match in any spacing and case; a line that
    starts with ``re:`` is a regular expression; ``#`` starts a comment). Returns the text unchanged when cutting
    would leave almost nothing."""
    rxs = [re.compile(p, re.I) for p in _BUILTIN_STRIP]
    for line in (extra or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        pat = line[3:].strip() if line.lower().startswith("re:") else r"\s*".join(re.escape(w) for w in line.split())
        try:
            rxs.append(re.compile(pat, re.I))
        except re.error:
            continue
    out = text
    for rx in rxs:
        out = rx.sub(" ", out)
    out = re.sub(r"\s+([,.;])", r"\1", out)
    out = re.sub(r"([,;])(\s*[,;])+", r"\1", out)
    out = re.sub(r"\s{2,}", " ", out).strip(" ,;")
    return out if len(out) >= 20 else text


def outfit_is_replaced(required_assignment: dict | None) -> bool:
    """True when this job's scene carries its own outfit (picked from the palette) or the writer invents one."""
    if not required_assignment:
        return True  # writer invents the whole scene, outfit included
    return bool(str(required_assignment.get("outfit") or "").strip())


# Hard ceiling on one scene line from the writer. Far above any real style; it only stops a model that will not stop.
_SCENE_MAX_CHARS = 2400


# ======================================================================================================================
# ONE-PASS WRITER — The Mountain Transmute
#
# The model gets ONE clear set of instructions, the whole MASTER PROMPT, the owner's notes about her (vibe, look,
# place), the extra direction, and this job's ingredients. It writes the finished prompt for the picture.
# Code then checks it (her description survived, the place is there), puts the style opener first, cuts leaked
# instruction words, and adds the required tags at the very end. If the model cannot do it after two tries, the
# older two-step writer runs instead, so a job never comes back empty.
# The instructions live in data/transmute_instructions.txt when that file exists (edit it to change them).
# ======================================================================================================================
ONE_PASS_DEFAULT = True
_TRANSMUTE_INSTRUCTIONS_FILE = Path(__file__).resolve().parents[2] / "data" / "transmute_instructions.txt"

TRANSMUTE_SYSTEM = """You write image-generation prompts in a fixed painterly art style. Use plain natural sentences and phrases. Never use tags, underscores, markdown or lists, even if the request asks for tags. You write the final prompt for ONE picture of ONE recurring character.

WHAT YOU RECEIVE
- MASTER PROMPT: the finished prompt that defines this character. It holds two kinds of words. (a) WHO SHE IS: her age, face, skin, hair, eyes, makeup, piercings, body, and her signature look. (b) WHAT THE MASTER PICTURE SHOWS: her clothes, hands, pose, expression, the room, the light, the objects around her, the camera view.
- SCENE DETAILS: the place, action, outfit, pose, lighting, camera view and mood for this one picture only.
- ABOUT HER: the owner's notes on her personality, her look and where she lives. Use this information to create prompts that make sense for the character.
- EXTRA DIRECTION: the owner's note for this batch. It can be empty.

WHAT YOU DO
Write one new prompt in the same voice and order as the MASTER PROMPT. Make it about as long as the MASTER, within 20 percent.
1. Keep (a) WHO SHE IS word for word from the MASTER. Do not change, shorten or reorder her age, face, skin, hair, eyes, makeup, piercings or body words.
2. Replace (b) with the SCENE DETAILS. Delete every old detail of (b) that the SCENE DETAILS do not keep, so the old room, clothes and pose never leak into the new picture. If the SCENE DETAILS say to keep the MASTER outfit, keep those clothes and write no others.
3. ABOUT HER and EXTRA DIRECTION MUST be used if present. Show them in her expression, her body language, her clothes and the place. If ABOUT HER names a city or region, the place must look like a real spot there.
4. Wear the outfit listed in the SCENE DETAILS. If it makes no sense for that place or action, replace the outfit only, never the place or the action, with one that fits the place and ABOUT HER.
5. Logic is king. One place, one action, one pose a body can really do, clothes that suit the place. Example: no beds in elevators. Name three or four real objects that belong in the place, and never write instructions about objects.
6. Start with the MASTER's first words (its art-style opener) exactly as written. Use the MASTER's finishing words (the style and quality words near its end) exactly once, in the MASTER's order, near the end.
7. Follow the RATING in the request. SFW: only safe-for-work prompts. NSFW: only NSFW prompts. Both: an equal mix. When the rating allows explicit content, describe it plainly and concretely.
8. Never write labels such as MASTER, SCENE DETAILS, ABOUT HER, "outfit:" or "setting:". Never repeat these instructions.

ANSWER
Output one JSON object only, with no chain-of-thought, and with these fields:
- positive: the finished prompt for this picture.
- scene: one short sentence that says what is happening and where.
- outfit, setting, action, pose, lighting, camera: a few words each, what the picture really shows.
- nsfw_level: "sfw" or "nsfw"."""

_RATING_RULES = {
    "sfw": "SFW. Only safe-for-work prompts: no explicit sexual acts and no bare genitals.",
    "nsfw": "NSFW. Only NSFW prompts. Explicit acts are allowed and expected. Describe them plainly and concretely.",
    "both": "BOTH. The batch is an equal mix of SFW and NSFW prompts. Follow the action in the SCENE DETAILS: "
            "a non-sexual action stays SFW, a sexual action is NSFW and is described plainly and concretely.",
}


def _transmute_system() -> str:
    try:
        if _TRANSMUTE_INSTRUCTIONS_FILE.is_file():
            t = _TRANSMUTE_INSTRUCTIONS_FILE.read_text(encoding="utf-8").strip()
            if t:
                return t
    except Exception:
        pass
    return TRANSMUTE_SYSTEM


_ONE_PASS_SCHEMA = {
    "type": "object",
    "properties": {
        "positive": {"type": "string", "minLength": 200, "maxLength": 5000},
        "scene": {"type": "string", "minLength": 15, "maxLength": 500},
        "outfit": {"type": "string", "maxLength": 80},
        "setting": {"type": "string", "maxLength": 80},
        "action": {"type": "string", "maxLength": 80},
        "pose": {"type": "string", "maxLength": 80},
        "lighting": {"type": "string", "maxLength": 80},
        "camera": {"type": "string", "maxLength": 80},
        "nsfw_level": {"type": "string", "enum": ["sfw", "nsfw"]},
    },
    "required": ["positive", "scene", "outfit", "setting", "action", "pose", "nsfw_level"],
    "additionalProperties": False,
}

_WHO_STOP = re.compile(
    r"\b(hand|hands|finger|fingers|gaze|smirk|gesture|chin|reaches|tugging|looking|standing|sitting|kneeling|"
    r"room|background|light|lighting|glowing|candle|curtain)\b",
    re.I,
)


def _who_clauses(master: str) -> list[str]:
    """The leading clauses of the Master that say WHO she is. Stops at the first clause about clothes or a gesture."""
    out: list[str] = []
    for c in master.split(","):
        c = re.sub(r"\s+", " ", c).strip(" .").lower()
        if not c:
            continue
        if _CLOTHING_RX.search(c) or _WHO_STOP.search(c):
            break
        out.append(re.sub(r"^(a|an|the)\s+", "", c))
        if len(out) >= 10:
            break
    return out


def _one_pass_user(*, master, job_id, required_assignment, keep_default_outfit, about, extra, rating, job_index):
    ra = dict(required_assignment or {})
    if keep_default_outfit:
        ra.pop("outfit", None)
    labels = [("setting", "Place"), ("action", "Action"), ("outfit", "Outfit"), ("pose", "Pose"),
              ("lighting", "Lighting"), ("camera", "Camera view"), ("extra_tags", "Mood")]
    lines = [f"- {lab}: {str(ra.get(k)).strip()}" for k, lab in labels if str(ra.get(k) or "").strip()]
    if keep_default_outfit:
        lines.append("- Outfit: keep the MASTER's own clothes exactly. Write no other clothes.")
    if not lines:
        lines = ["- No fixed ingredients. Invent a fresh place, action, outfit and pose that suit her. "
                 "Every picture of the batch is a different scenario."]
    return (
        "MASTER PROMPT (it starts after the first === line and ends before the second):\n===\n"
        + master
        + "\n===\n\n"
        + f"SCENE DETAILS (picture {job_id}):\n" + "\n".join(lines) + "\n\n"
        + "ABOUT HER:\n" + (about or "(nothing given)") + "\n\n"
        + "EXTRA DIRECTION:\n" + (extra or "(nothing given)") + "\n\n"
        + "RATING: " + _RATING_RULES.get((rating or "sfw").lower(), _RATING_RULES["sfw"]) + "\n\n"
        + "COMPOSITION: " + _COMPOSITIONS[job_index % len(_COMPOSITIONS)] + "\n\n"
        + "Write the prompt for this picture now."
    )


def strip_instruction_echoes(text: str, corpus: str, min_words: int = 5) -> str:
    """Cut any run of `min_words` or more words that the model copied straight out of OUR instructions.

    The corpus is only the fixed instruction text (rule book and fixed request lines). It never holds the Master, her
    notes, the ingredients or the composition, so words that belong in the picture are never touched. No list to
    keep: when the instructions change, what counts as an echo changes with them."""
    def words(s: str):
        return [(m.group(0).lower(), m.start(), m.end()) for m in re.finditer(r"[A-Za-z0-9']+", s)]

    cw = [w for w, _, _ in words(corpus)]
    grams = {tuple(cw[i:i + min_words]) for i in range(max(0, len(cw) - min_words + 1))}
    tw = words(text)
    hit = [False] * len(tw)
    for i in range(len(tw) - min_words + 1):
        if tuple(w for w, _, _ in tw[i:i + min_words]) in grams:
            for k in range(i, i + min_words):
                hit[k] = True
    if not any(hit):
        return text
    out, last, i = [], 0, 0
    while i < len(tw):
        if hit[i]:
            j = i
            while j + 1 < len(tw) and hit[j + 1]:
                j += 1
            out.append(text[last:tw[i][1]])
            last = tw[j][2]
            i = j + 1
        else:
            i += 1
    out.append(text[last:])
    res = "".join(out)
    res = re.sub(r"\s+([,.;])", r"\1", res)
    res = re.sub(r"([,;])(\s*[,;])+", r"\1", res)
    res = re.sub(r"\s{2,}", " ", res).strip(" ,;")
    return res if len(res) >= 0.8 * len(text) else text


# the fixed lines of the request (see _one_pass_user); the Master, her notes, the ingredients and the composition are NOT here
_USER_FIXED_TEXT = (
    "MASTER PROMPT (it starts after the first === line and ends before the second) "
    "SCENE DETAILS ABOUT HER EXTRA DIRECTION (nothing given) "
    "Outfit: keep the MASTER's own clothes exactly. Write no other clothes. "
    "No fixed ingredients. Invent a fresh place, action, outfit and pose that suit her. "
    "Every picture of the batch is a different scenario. Write the prompt for this picture now. "
    "YOUR PREVIOUS ANSWER WAS REJECTED because: Write the corrected JSON now and fix every listed problem."
)


def _append_required_tags(pos: str, req_tags: list[str]) -> str:
    """Put the required tags at the very end. The writer's own copy is removed so each shows once."""
    for t in req_tags:
        # never cut a word tag out of a <lora:...> tag
        pos = re.sub(r"(?<![\w<:/\-])" + re.escape(t) + r"(?![\w>:/\-])", " ", pos, flags=re.I)
    pos = re.sub(r"\s+,", ",", pos)
    pos = re.sub(r",(\s*,)+", ",", pos)
    pos = re.sub(r"\s{2,}", " ", pos).strip(" ,")
    return pos + ", " + ", ".join(req_tags)


_ONE_PASS_LEAK = re.compile(
    r"user[_ ]?direction|required[_ ]?scene|scene[_ ]?guidance|nsfw[_ ]?level|\bMASTER\b|SCENE DETAILS|ABOUT HER|"
    r"EXTRA DIRECTION|<\s*(?:master|scene details)",
    re.I,
)


def _one_pass_write(*, base_url, model_id, master, required_assignment, rating, job_id, job_index, extra, about,
                    req_tags, strip_phrases, keep_default_outfit, avoid_scenes, sampling, timeout) -> dict:
    """The one-pass writer. Raises ValueError when the model cannot produce a usable prompt (the caller falls back)."""
    system = _transmute_system() + "\n\nOutput the JSON object only. No chain-of-thought."
    user = _one_pass_user(master=master, job_id=job_id, required_assignment=required_assignment,
                          keep_default_outfit=keep_default_outfit, about=about, extra=extra, rating=rating,
                          job_index=job_index)
    who = _who_clauses(master)
    req_set = str((required_assignment or {}).get("setting") or "").strip()

    def call(addendum: str = "") -> dict:
        content = ollama_native_chat(
            base_url, model_id,
            [{"role": "system", "content": system}, {"role": "user", "content": user + addendum}],
            schema=_ONE_PASS_SCHEMA, sampling=sampling,
            max_tokens=int(sampling.get("max_tokens", 4096)), timeout=timeout,
        )
        return parse_json_object(content)

    def issues(o: dict) -> tuple[list[str], list[str]]:
        """(hard problems, soft problems). Hard ones mean the prompt cannot be used."""
        hard: list[str] = []
        soft: list[str] = []
        pos = re.sub(r"\s+", " ", str(o.get("positive") or "")).strip()
        low = pos.lower()
        if len(pos) < 300:
            hard.append("the prompt is empty or far too short")
        if _ONE_PASS_LEAK.search(pos):
            hard.append("the prompt contains instruction labels - write only the picture's words, never the labels")
        miss = [c for c in who if c not in low]
        if who and len(who) >= 3 and len(miss) > int(len(who) * 0.2):
            hard.append("you changed her description. Copy these parts of the MASTER word for word: "
                        + "; ".join(miss[:6]))
        if req_set:
            w = req_set.lower().split()[0]
            if len(w) > 2 and w not in low:
                soft.append(f"the place '{req_set}' does not appear in the prompt")
        if extra:
            words = re.findall(r"[a-z]{4,}", extra.lower())
            if words and not any(w in low for w in words):
                soft.append(f"the EXTRA DIRECTION ('{extra[:80]}') is not visible in the prompt")
        head = " ".join(re.findall(r"[a-z]+", str(o.get("scene") or "").lower())[:7])
        for ps in (avoid_scenes or [])[-4:]:
            if head and head == " ".join(re.findall(r"[a-z]+", str(ps).lower())[:7]):
                soft.append("the scene opens exactly like an earlier picture - start from a different detail")
                break
        return hard, soft

    obj = call()
    hard, soft = issues(obj) if isinstance(obj, dict) else (["no object returned"], [])
    if hard or soft:
        obj = call("\n\nYOUR PREVIOUS ANSWER WAS REJECTED because: " + "; ".join(hard + soft)
                   + ". Write the corrected JSON now and fix every listed problem.")
        hard, soft = issues(obj) if isinstance(obj, dict) else (["no object returned"], [])
    if hard:
        raise ValueError("one-pass writer failed: " + "; ".join(hard))

    pos = re.sub(r"\s+", " ", str(obj.get("positive") or "")).strip()
    # the writer sometimes copies an instruction ("X is required in every prompt"): keep the word, drop the rest
    pos = re.sub(r"\b([\w-]+)\s+(?:is|are)\s+required\s+in\s+(?:every|each|all)\s+prompts?"
                 r"(?:\s+exactly\s+as\s+is)?", r"\1", pos, flags=re.I)
    pos = strip_instruction_phrases(pos, strip_phrases)
    # anything copied word for word out of the rule book or the fixed request lines is removed (automatic, no list)
    pos = strip_instruction_echoes(pos, system + "\n" + "\n".join(_RATING_RULES.values()) + "\n" + _USER_FIXED_TEXT)
    opener = style_prefix()
    if opener and not pos.lower().startswith(opener.strip().rstrip(" ,.:;").lower()):
        pos = apply_prefix(pos, opener)
    if req_tags:
        pos = _append_required_tags(pos, req_tags)
    obj["positive"] = pos
    obj["scene"] = re.sub(r"\s+", " ", str(obj.get("scene") or "")).strip()
    return obj


def evolve_full_prompt_from_master(
    *,
    base_url: str,
    model: str,
    master_prompt: str,
    required_assignment: dict[str, Any] | None = None,
    rating: str = "sfw",
    profile: str = "anima",
    job_id: str = "j01",
    job_index: int = 0,
    scene_guidance: dict[str, Any] | None = None,
    extra_instruction: str | None = None,
    sampling: dict[str, Any] | None = None,
    timeout: float = 120.0,
    avoid_scenes: list[str] | None = None,
    keep_default_outfit: bool = False,
    about: str | None = None,
    required_tags: str | None = None,
    strip_phrases: str | None = None,
    one_pass: bool | None = None,
) -> dict[str, Any]:
    """Derive one job positive FROM locked MASTER (MASTER is never modified here)."""
    sampling = sampling or {}
    master = (master_prompt or "").strip()
    if not master:
        raise ValueError("master_prompt is empty")
    extra = (extra_instruction or "").strip()
    about = (about or "").strip()
    # Tags the user wants in EVERY prompt. Code adds them AFTER the writer is done, at the very end.
    req_tags = [t.strip() for t in re.split(r"[,\n]", required_tags or "") if t.strip()]

    model_id = model
    # Only auto-discover when nothing specific is configured. Against Ollama,
    # /models lists EVERY installed model — models[0] could be a 16GB one.
    if not model or model in ("local", "auto"):
        try:
            mr = requests.get(base_url.rstrip("/") + "/models", timeout=5)
            if mr.status_code == 200:
                models = (mr.json() or {}).get("models") or (mr.json() or {}).get("data") or []
                if models:
                    mid = models[0].get("model") or models[0].get("id") or models[0].get("name")
                    if mid:
                        model_id = mid
        except requests.RequestException:
            pass

    # New default: ONE clear set of instructions, the whole Master, her notes and the job go to the model, and it writes
    # the finished prompt. If it cannot (twice), fall through to the older two-step writer below.
    if ONE_PASS_DEFAULT if one_pass is None else one_pass:
        try:
            return _one_pass_write(
                base_url=base_url, model_id=model_id, master=master, required_assignment=required_assignment,
                rating=rating, job_id=job_id, job_index=job_index, extra=extra, about=about, req_tags=req_tags,
                strip_phrases=strip_phrases, keep_default_outfit=keep_default_outfit, avoid_scenes=avoid_scenes,
                sampling=sampling, timeout=timeout,
            )
        except Exception as _e:  # noqa: BLE001
            import logging as _lg

            _lg.getLogger(__name__).warning("one-pass writer failed for %s (%s); using the two-step writer", job_id, _e)

    # ARCHITECTURE: the model writes ONLY the scene fragment; code concatenates
    # positive = MASTER + ", " + scene. The 8B reliably writes a scene, but it
    # can NOT reliably do "extract identity from MASTER and rewrite" — asking
    # for that produced verbatim copies, input echoes, or label salad. With
    # this split, MASTER survives 100% by construction (it's LOCKED anyway)
    # and the model's small remaining job is trivially validated.
    # Anima AND Krea 2 read plain sentences (a Qwen text encoder); only the SDXL family wants danbooru tags.
    # Krea 2 used to fall into the tag branch, so its scenes came back as comma-separated underscore tags.
    tag_style = (profile or "anima").lower() not in ("anima", "krea2", "k2", "kroma", "chimera")
    style_line = (
        "danbooru tags, comma-separated, underscores"
        if tag_style
        else "natural language, one flowing sentence chain"
    )
    guidance_txt = ""
    if scene_guidance:
        gt = (scene_guidance.get("prompt_text") or "")[:800]
        if gt:
            guidance_txt = "Category context (secondary):\n" + gt + "\n\n"
    # "About her": the user's own words on her personality and the vibe, so place, action AND clothes suit HER.
    about_txt = (
        "ABOUT HER (her personality and the vibe to go for. Every choice of place, action, pose, mood and outfit "
        "must suit her):\n" + about + "\n\n"
        if about
        else ""
    )
    # The palette picks the outfit and the place at random, apart from each other, so they can clash (black latex in
    # a doctor's office). The writer may swap the OUTFIT (never the place) when they clash.
    _outfit_in = str((required_assignment or {}).get("outfit") or "").strip()
    outfit_check = (
        "OUTFIT CHECK: the outfit ingredient is a starting idea, not a law. Ask: would she wear this in this place, "
        "doing this action? If NOT, replace it with a different outfit that fits the place and her personality, "
        "keep the place and the action as they are, and write the outfit she really wears in the \"outfit\" field. "
        "(Example: latex does not suit a doctor's office. A white lab coat or a nurse uniform does.) "
        "If it does fit, keep it. Name the outfit once, in the scene.\n\n"
        if (_outfit_in and not keep_default_outfit)
        else ""
    )
    user_content = (
        f"Write the SCENE for image job {job_id} (index {job_index}). Rating: "
        + (rating or "sfw").lower()
        + ".\n\n"
        "The character herself is already fully described elsewhere — do NOT "
        "describe her identity (no hair, eye, face, body descriptions) and do "
        "NOT mention quality terms. You write ONLY what is happening and where:\n\n"
        + (
            "SCENE INGREDIENTS (all must appear, rewritten naturally"
            + ("; the outfit may be replaced, see OUTFIT CHECK" if (_outfit_in and not keep_default_outfit) else "")
            + "):\n"
            + json.dumps(required_assignment, ensure_ascii=False)
            + "\n\n"
            if required_assignment
            else
            "INVENT the scene yourself: choose a fresh location, action, "
            + ("" if keep_default_outfit else "outfit ")
            + "and pose that fit the rating. Every job must be a completely "
            "different scenario — new place, new act, new energy.\n\n"
        )
        + (
            "MOOD/DIRECTION from the user (mandatory, must visibly appear):\n"
            + extra
            + "\n\n"
            if extra
            else ""
        )
        + guidance_txt
        + about_txt
        + outfit_check
        + (
            "Her usual outfit is already described elsewhere and stays as it is. Do NOT mention any clothing, "
            "footwear, hats, gloves or accessories. Describe only the place, action, pose, mood and lighting.\n\n"
            if keep_default_outfit
            else ""
        )
        # Deterministic per-job composition — variety comes from CODE, not from
        # hoping the model varies itself. (Showing it previous scenes to "avoid"
        # backfired: the 8B copies whatever is in context.)
        + "COMPOSITION for this job (must be followed):\n"
        + _COMPOSITIONS[job_index % len(_COMPOSITIONS)]
        + "\n\n"
        + f"Style: {style_line}. Use the length your instructions give (if they give none, about 25-80 words). "
        "Be bold and vivid — a completely "
        'fresh scenario, not a variation of the same shot. Fill "scene" plus the short tag fields.'
    )

    _SCENE_SCHEMA = {
        "type": "object",
        "properties": {
            # A style sets its own length (the painterly line runs ~120 words). This is only a runaway guard, not the
            # style's word count: it used to be 900 characters, which cut that style off mid-sentence.
            "scene": {"type": "string", "minLength": 25, "maxLength": _SCENE_MAX_CHARS},
            "pose": {"type": "string", "maxLength": 60},
            "action": {"type": "string", "maxLength": 60},
            "outfit": {"type": "string", "maxLength": 60},
            "setting": {"type": "string", "maxLength": 60},
            "lighting": {"type": "string", "maxLength": 60},
            "camera": {"type": "string", "maxLength": 60},
            "nsfw_level": {"type": "string", "enum": ["sfw", "nsfw"]},
            "extra_tags": {"type": "string", "maxLength": 200},
        },
        "required": ["scene", "pose", "action", "outfit", "setting", "nsfw_level"],
        "additionalProperties": False,
    }

    messages = [
        {
            "role": "system",
            "content": _load_evolve_prompt()
            + "\n\nOutput the JSON object only. No chain-of-thought.",
        },
        {"role": "user", "content": user_content},
    ]

    def _call() -> dict:
        # Native /api/chat with think=false — the OpenAI-compat endpoint can't
        # disable thinking and Qwen 3.6 burns minutes reasoning through it.
        content = ollama_native_chat(
            base_url,
            model_id,
            messages,
            schema=_SCENE_SCHEMA,
            sampling=sampling,
            max_tokens=int(sampling.get("max_tokens", 4096)),
            timeout=timeout,
        )
        return parse_json_object(content)

    def _sanitize_positive(pos: str) -> str:
        """Strip leaked section labels the model may paste as pseudo-tags.
        Keeps legit SwarmUI/Comfy tags (<segment:...>, <lora:...>) intact."""
        s = pos
        # The writer sometimes COPIES an instruction instead of obeying it ("gothgirlface is required in EVERY prompt
        # exactly as is"). Keep the word, drop the instruction around it.
        s = re.sub(
            r"\b([\w-]+)\s+(?:is|are)\s+required\s+in\s+(?:every|each|all)\s+prompts?(?:\s+exactly\s+as\s+is)?",
            r"\1",
            s,
            flags=re.I,
        )
        # <user_direction> / <required_scene> / <rating...> / <profile...> etc.
        s = re.sub(
            r"<\s*(user[_ ]?direction|required[_ ]?scene|scene[_ ]?guidance|rating|profile|master)[^>]*>?",
            " ",
            s,
            flags=re.I,
        )
        # nsfw_level=nsfw / nsfw_level: nsfw
        s = re.sub(r"\bnsfw[_ ]?level\s*[=:]\s*\w+", " ", s, flags=re.I)
        # 'Setting: Beach. Action: Blowjob.' → keep values, drop the labels
        s = re.sub(r"\b(setting|action|outfit|pose|lighting|camera|rating|profile)\s*:\s*", "", s, flags=re.I)
        # stray profile token the model sometimes appends as a tag
        s = re.sub(r"(,\s*)(anima|illustrious)(\s*,|\s*$)", r"\1", s, flags=re.I)
        s = re.sub(r"\s{2,}", " ", s).strip(" ,.")
        return s

    _LEAK_RE = re.compile(
        r"user[_ ]?direction|required[_ ]?scene|scene[_ ]?guidance|nsfw[_ ]?level|\bMASTER\b",
        re.I,
    )

    def _issues(o: dict) -> list[str]:
        """The model's only job is the scene — validate exactly that."""
        scene = str(o.get("scene") or "")
        low = scene.lower()
        probs: list[str] = []
        if len(scene.strip()) < 20:
            probs.append("scene is empty or too short")
        if _LEAK_RE.search(scene):
            probs.append(
                "scene contains literal section labels — express their content "
                "as scene words, never the labels"
            )
        req_set = str((required_assignment or {}).get("setting") or "").strip()
        if req_set:
            w = req_set.lower().split()[0]
            if len(w) > 2 and w not in low:
                probs.append(f"the required setting '{req_set}' does not appear in scene")
        if extra:
            words = [w for w in re.findall(r"[a-z]{4,}", extra.lower())]
            if words and not any(w in low for w in words):
                probs.append(f"the user direction ('{extra[:80]}') does not appear in scene")
        # Similarity check vs earlier jobs (previous scenes are never shown to
        # the model — it would copy them — only compared here)
        head = " ".join(re.findall(r"[a-z]+", low)[:7])
        for ps in (avoid_scenes or [])[-4:]:
            ph = " ".join(re.findall(r"[a-z]+", str(ps).lower())[:7])
            if head and head == ph:
                probs.append(
                    "scene opens exactly like an earlier job — start from a completely "
                    "different detail and sentence structure"
                )
                break
        # Freestyle mode (no checkbox palette): the invented VENUE must differ
        # from earlier jobs, not just the wording.
        if not required_assignment and avoid_scenes:
            set_words = re.findall(
                r"[a-z]{4,}", str(o.get("setting") or "").lower().replace("_", " ")
            )
            for ps in avoid_scenes[-4:]:
                pl = str(ps).lower()
                hits = sum(1 for w in set_words if w in pl)
                if set_words and hits >= max(1, (len(set_words) + 1) // 2):
                    probs.append(
                        f"the location '{o.get('setting')}' repeats an earlier job — "
                        "invent a completely different venue"
                    )
                    break
        return probs

    obj = _call()
    probs = _issues(obj) if isinstance(obj, dict) else ["no object returned"]
    if probs:
        # One corrective retry with explicit feedback.
        messages[1]["content"] += (
            "\n\nYOUR PREVIOUS ATTEMPT WAS REJECTED because: "
            + "; ".join(probs)
            + ". Produce the corrected JSON now — fix every listed problem."
        )
        obj = _call()
    if not isinstance(obj, dict):
        raise ValueError("LLM returned no JSON object for scene")
    # Never accept a model-supplied master field as truth for anything
    obj.pop("master", None)
    obj.pop("master_prompt", None)
    obj.pop("MASTER", None)
    # Deterministic composition: IDENTITY (extracted once from the locked
    # master, cached) + the model's fresh scene. Using the full master here
    # made evolves look "barely changed" — its original pose/action words
    # kept fighting the new scene.
    scene = _sanitize_positive(str(obj.get("scene") or "").strip())
    scene = strip_instruction_phrases(scene, strip_phrases)
    if not scene:
        raise ValueError("LLM returned empty scene")
    # Original-PF guarantee (apply_assignment_to_mutable in the shipped
    # release): the REQUIRED palette is force-applied AFTER the LLM — the
    # model cannot drop it. Anything missing is appended deterministically.
    low = scene.lower()
    forced_missing = []
    for k in ("setting", "action", "outfit", "pose"):
        v = str((required_assignment or {}).get(k) or "").strip()
        if k == "outfit" and not keep_default_outfit and len(str(obj.get("outfit") or "").strip()) >= 3:
            continue  # the writer chose an outfit that fits the place: never force the old one back in
        if v:
            w = v.lower().split()[0]
            if len(w) > 2 and w not in low:
                forced_missing.append(v)
    if forced_missing:
        scene = scene.rstrip(" ,.") + ", " + ", ".join(forced_missing)
    identity = extract_identity_from_master(
        base_url=base_url, model_id=model_id, master=master, timeout=timeout
    )
    # The scene always names an outfit (picked from the palette, or invented by the writer). The Master's own default
    # clothes must then be dropped, or the picture gets two outfits (a swimsuit PLUS the black jacket and pink panties).
    # Keep the default only when an outfit-less ingredient list was given and the writer was not asked for clothes.
    if not keep_default_outfit and outfit_is_replaced(required_assignment):
        identity = drop_clothing(identity)
    # A style can have an opener that must lead EVERY prompt (e.g. "painterly illustration with visible brush strokes
    # of,"). Asking the model to write it was not enough: it came out in the middle, after the identity, or not at all.
    opener = style_prefix()
    if opener:
        scene = strip_prefix(scene, opener)
        identity = strip_prefix(identity, opener)
        _ol = opener.lower()
        identity = ", ".join(
            c for c in (x.strip() for x in identity.split(","))
            if c and not (len(c) >= 6 and c.lower() in _ol)   # "painterly illustration", "visible brush strokes"
        )
    obj["scene"] = scene
    obj["positive"] = identity.rstrip(" ,.") + ", " + scene
    if opener:
        obj["positive"] = opener + " " + obj["positive"]
    if req_tags:
        obj["positive"] = _append_required_tags(obj["positive"], req_tags)
    return obj
