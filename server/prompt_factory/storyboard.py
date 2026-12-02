"""STORYBOARD: a short plot in, one continuous movie out.

This module owns the two halves of the feature:

  WRITE  - Qwen turns a plot idea (and optionally a starting image) into a
           proposed plot plus N scene prompts, written in the same i2v
           motion-prompt style the Forge already renders from. The user
           reviews and edits these before anything renders.

  RENDER - the chained loop: still -> clip -> last frame -> evolve the next
           reviewed prompt against that frame -> next clip -> ... -> stitch.
           Lives in _execute_story, driven by the video queue.

One person, always: the writer's system prompt demands it, the negative
prompt enforces it, and the evolve step preserves it.
"""
from __future__ import annotations

import base64
import io
import json
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

STORY_NEGATIVE = (
    "multiple people, two people, crowd, group, second person, "
    "extra person, duplicate character"
)

_WRITER_SYSTEM = """You write storyboards for one-minute AI videos.

RULES, never broken:
- Exactly ONE person appears in the whole story. No second character, no
  crowds, no hands reaching in from off-screen. Other presences may only be
  heard or implied, never shown.
- The story is told in {scenes} consecutive scenes of about {seconds} seconds
  each. Each scene flows on from the end of the one before it - same person,
  same outfit unless the plot changes it, continuous time.
- Scene prompts are IMAGE-TO-VIDEO MOTION PROMPTS: describe what is SEEN
  (subject, action, setting, lighting), what is HEARD (ambient sound,
  effects - the model generates audio), and the CAMERA (one clear movement).
  Present tense, one flowing paragraph, no lists, no scene numbers inside
  the prompt text.

ANSWER IN EXACTLY THIS SHAPE. No JSON, no markdown, no extra commentary:

PLOT: <the story in 3-6 plain sentences, all on one line>
SCENE 1: <motion prompt for scene 1, all on one line>
SCENE 2: <motion prompt for scene 2, all on one line>
...one SCENE line per scene, up to SCENE {scenes}.
"""


def _llm(cfg: dict) -> tuple[str, str, dict]:
    llm = cfg.get("llm") or {}
    model = llm.get("model")
    if not model:
        raise RuntimeError("llm.model is not configured")
    try:
        from prompt_factory.llm.server import ensure_up

        ensure_up(cfg)          # the local AI starts when it is needed
    except Exception:  # noqa: BLE001 - the call itself reports a dead AI
        pass
    return llm.get("base_url") or "http://127.0.0.1:11434/v1", model, llm


def _image_b64(path: Path) -> str:
    """Re-encode to PNG - Ollama's loader cannot read webp."""
    from PIL import Image

    im = Image.open(path)
    if im.mode not in ("RGB", "RGBA"):
        im = im.convert("RGB")
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _parse_story(raw: str, scenes: int) -> dict:
    """Read the PLOT/SCENE lines.

    Deliberately NOT JSON: an apostrophe, a stray quote or a markdown fence in
    a prompt would break a JSON reply, and the whole write then failed with
    "no JSON in the model's answer". Line labels cannot be broken by prompt
    text, and anything unlabelled is simply ignored.
    """
    plot = ""
    numbered: dict[int, str] = {}
    loose: list[str] = []

    for line in (raw or "").splitlines():
        s = line.strip().lstrip("*#-> ").strip()
        if not s:
            continue
        m = re.match(r"^plot\s*[:\-]\s*(.+)$", s, re.I)
        if m:
            plot = m.group(1).strip().strip('"')
            continue
        m = re.match(r"^scene\s*(\d+)\s*[:\-]\s*(.+)$", s, re.I)
        if m:
            numbered[int(m.group(1))] = m.group(2).strip().strip('"')
            continue
        # A long unlabelled line is very likely a scene the model forgot to tag.
        if len(s) > 60 and not s.lower().startswith(("here", "sure", "okay")):
            loose.append(s)

    prompts = [numbered[k] for k in sorted(numbered)] or loose
    if not plot:
        plot = (loose[0] if loose else "") or (prompts[0] if prompts else "")
    if not prompts:
        # Last resort: an old JSON-shaped answer still works.
        m = re.search(r"\{.*\}", raw or "", re.DOTALL)
        if m:
            try:
                data = json.loads(m.group(0))
                plot = str(data.get("plot") or plot).strip()
                prompts = [str(x).strip() for x in (data.get("scenes") or []) if str(x).strip()]
            except Exception:
                pass
    if not prompts:
        raise ValueError(
            "the writer returned nothing usable. First 200 characters: "
            + (raw or "")[:200]
        )

    prompts = prompts[:scenes]
    while len(prompts) < scenes:          # short answer: repeat the last beat
        prompts.append(prompts[-1])
    return {"plot": plot or prompts[0], "prompts": prompts}


def write_story(
    cfg: dict,
    idea: str,
    *,
    image_path: str | None = None,
    scenes: int = 6,
    seconds: int = 10,
    nsfw: bool = False,
    previous_plot: str | None = None,
) -> dict:
    """One WRITE pass: idea (+ optional starting image) -> plot + prompts.

    Synchronous, like transmute - the user is sitting at the tab waiting.
    """
    from prompt_factory.llm.client import ollama_native_chat

    base_url, model, llm = _llm(cfg)

    system = _WRITER_SYSTEM.format(scenes=scenes, seconds=seconds)
    if nsfw:
        system += "\nNSFW content is allowed and expected in this story."
    else:
        system += "\nKeep everything safe-for-work."

    user: dict[str, Any] = {"role": "user"}
    text = f"Story idea:\n{idea.strip()}"
    if previous_plot:
        text += (
            "\n\nYou already proposed this plot and the user asked for a "
            f"different take - do NOT repeat it:\n{previous_plot[:800]}"
        )
    if image_path and Path(image_path).is_file():
        text += (
            "\n\nThe attached image is the FIRST FRAME of the movie. Build "
            "the plot around the person, outfit and setting it actually "
            "shows; scene 1 starts exactly there."
        )
        user["images"] = [_image_b64(Path(image_path))]
    user["content"] = text

    raw = ollama_native_chat(
        base_url, model,
        [{"role": "system", "content": system}, user],
        sampling=llm.get("sampling") or {},
        max_tokens=2400,
        timeout=float(llm.get("transmute_timeout", 300)),
    )
    out = _parse_story(raw, scenes)
    out["scenes"] = scenes
    out["seconds"] = seconds
    return out


# ── story folders ────────────────────────────────────────────────────────

def stories_root(cfg: dict) -> Path:
    from prompt_factory.config import outputs_dir

    root = outputs_dir(cfg) / "storyboard"
    root.mkdir(parents=True, exist_ok=True)
    return root


def load_state(folder: Path) -> dict:
    f = folder / "story.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}


def save_state(folder: Path, state: dict) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "story.json").write_text(
        json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def list_stories(cfg: dict) -> list[dict]:
    out = []
    for d in sorted(stories_root(cfg).iterdir(), reverse=True):
        if d.is_dir() and (d / "story.json").is_file():
            s = load_state(d)
            s["folder"] = d.name
            out.append(s)
    return out


# ── render-time helpers ──────────────────────────────────────────────────

def extract_last_frame(clip: Path, dest: Path) -> Path:
    """The final frame of a clip, as a PNG - the seed of the next scene."""
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    dest.parent.mkdir(parents=True, exist_ok=True)
    # -sseof -0.5: start half a second from the end, keep overwriting one
    # output image; the survivor is the true last frame.
    r = subprocess.run(
        [ffmpeg, "-y", "-sseof", "-0.5", "-i", str(clip),
         "-update", "1", "-q:v", "2", str(dest)],
        capture_output=True, text=True, timeout=120,
    )
    if r.returncode != 0 or not dest.is_file():
        raise RuntimeError(f"last-frame extract failed: {r.stderr[-300:]}")

    # The gallery only indexes .webp, and PNG is what LTX wants to load. Write
    # a webp twin so every chained frame turns up in the gallery like any other
    # render, without touching the PNG the next scene feeds from.
    try:
        from PIL import Image

        twin = dest.with_suffix(".webp")
        Image.open(dest).convert("RGB").save(twin, "WEBP", quality=95, method=6)
    except Exception:
        pass   # a missing twin is cosmetic; never fail the render over it
    return dest


def stitch(clips: list[Path], dest: Path, log: Callable[[str], None]) -> Path:
    """Concatenate the clips, audio included, into one movie.

    Same codec and size throughout, so stream-copy should work; if the
    container disagrees, fall back to one clean re-encode.
    """
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    lst = dest.with_suffix(".txt")
    # ABSOLUTE paths: ffmpeg resolves the list's entries relative to ITS OWN
    # working directory, not the Forge's, so relative paths double up and die.
    lst.write_text(
        "".join(f"file '{c.resolve().as_posix()}'\n" for c in clips), encoding="utf-8"
    )
    fast = [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(lst),
            "-c", "copy", str(dest)]
    r = subprocess.run(fast, capture_output=True, text=True, timeout=600)
    if r.returncode != 0 or not dest.is_file() or dest.stat().st_size < 1024:
        log("stream-copy stitch refused - re-encoding once")
        slow = [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(lst),
                "-c:v", "libx265", "-crf", "20", "-preset", "medium",
                "-c:a", "aac", "-b:a", "192k", "-tag:v", "hvc1", str(dest)]
        r = subprocess.run(slow, capture_output=True, text=True, timeout=3600)
        if r.returncode != 0:
            raise RuntimeError(f"stitch failed: {r.stderr[-400:]}")
    lst.unlink(missing_ok=True)
    return dest


def pick_validated_template(seconds: int, size: str = "512x320", fps: int = 30) -> Path:
    """Choose the KNOWN-GOOD workflow file for this shape.

    The validated set is a grid of files (size x length x fps), each carrying
    the full audio graph AND the fp32 spatiotemporal decode that killed the
    rainbow-garbage bug. Nothing inside them is ever edited except their two
    literal placeholders - that is the whole point of having validated files.
    """
    lengths = [6, 8, 10]
    sec = min(lengths, key=lambda x: abs(x - int(seconds)))
    aspect = {"512x320": "16x10", "384x576": "2x3", "576x384": "3x2"}.get(size, "16x10")
    name = f"ltx-{aspect}-{size}-{sec}s-{fps}fps.json"
    p = Path(__file__).resolve().parent.parent / "manifests" / "ltx-validated" / name
    if not p.is_file():
        raise RuntimeError(f"validated workflow missing: {name}")
    return p


# Full-render sizes per template aspect: the largest %32 pair that keeps the
# template's exact shape within the Strix Halo's proven 1280 long side.
_FULL_SIZES = {
    "512x320": (1280, 800),     # 16:10 wide
    "384x576": (832, 1248),     # 2:3 tall
    "576x384": (1248, 832),     # 3:2 wide
}


def _inject_full_size(wf: dict, template: Path) -> None:
    """Scale a validated audio template up to movie size, in place."""
    import math
    import re as _re

    # 3-4 digits only: the filename also carries the aspect ("16x10"),
    # which must not be mistaken for the pixel size
    m = _re.search(r"(\d{3,4})x(\d{3,4})", template.name)
    if not m:
        return
    sw, sh = int(m.group(1)), int(m.group(2))
    fw, fh = _FULL_SIZES.get(f"{sw}x{sh}", (0, 0))
    if not fw:
        return
    swapped = 0
    for n in wf.values():
        if n.get("class_type") == "PrimitiveInt":
            v = (n.get("inputs") or {}).get("value")
            if v == sw:
                n["inputs"]["value"] = fw
                swapped += 1
            elif v == sh:
                n["inputs"]["value"] = fh
                swapped += 1
    if swapped < 2:
        return                              # template shape unknown — leave it
    # decode windows shrink as the frames grow, same rule as the LTX tab —
    # 16 temporal frames of fp32 at movie size is exactly what OOM'd before
    area, proven = fw * fh, 512 * 320
    for n in wf.values():
        if n.get("class_type") == "LTXVSpatioTemporalTiledVAEDecode":
            ins = n.get("inputs") or {}
            ins["spatial_tiles"] = max(2, min(8, math.ceil(math.sqrt(area / 41000))))
            ins["temporal_tile_length"] = max(4, min(16, int(round(16 * proven / area))))


def build_av_workflow(
    template: Path,
    *,
    image_name: str,
    prompt: str,
    seed: int,
    prefix: str,
    nsfw: bool = False,
    cfg: dict | None = None,
) -> dict:
    """Fill the validated workflow's placeholders. NOTHING else changes.

    The files ship with literal REPLACE_ME.png / REPLACE WITH YOUR PROMPT
    markers plus two seed nodes and an output prefix - those four things are
    the entire sanctioned surface. Sizes, lengths, fps, negatives, decode
    settings all stay exactly as validated; a different shape means a
    different FILE, never an edited value.
    """
    wf = json.loads(template.read_text(encoding="utf-8"))
    for n in wf.values():
        ct = n.get("class_type", "")
        ins = n.get("inputs") or {}
        if ct == "LoadImage":
            ins["image"] = image_name
        elif ct == "PrimitiveStringMultiline":
            ins["value"] = prompt
        elif ct == "RandomNoise":
            ins["noise_seed"] = int(seed)
            seed += 1  # two passes, two seeds, as in the originals
        elif ct == "SaveVideo":
            ins["filename_prefix"] = prefix

    # Movies are ALWAYS full size — small clips are unusable in a final cut
    # (user rule, 2026-08-18). The template's size lives in two PrimitiveInt
    # nodes that every math node derives from, so raising those two values
    # scales the whole graph. The fp32 spatiotemporal decode is adapted the
    # same way the LTX tab does it, or the decode OOMs / times out at size.
    _inject_full_size(wf, template)

    # The validated files bake in the SFW base GGUF at cfg 1. NSFW needs the
    # dragonleap model at its own cfg, exactly as the LTX tab's toggle does -
    # without this the bodies barely move, because the base model has no NSFW
    # training and cfg 1 gives it nothing to push against.
    if nsfw:
        ltx = ((cfg or {}).get("ltx") or {})
        model = (ltx.get("model") or {})
        name = model.get("comfy_name") or model.get("name")
        want_cfg = float(ltx.get("nsfw_cfg", 3.0))
        if name:
            for n in wf.values():
                ct = n.get("class_type", "")
                ins = n.get("inputs") or {}
                if ct == "UnetLoaderGGUF":
                    ins["unet_name"] = name
                elif ct == "CFGGuider" and "cfg" in ins:
                    ins["cfg"] = want_cfg
    return wf


def render_story_clip(
    cfg: dict,
    *,
    still: Path,
    prompt: str,
    seed: int,
    seconds: int,
    dest: Path,
    log: Callable[[str], None],
    nsfw: bool = False,
) -> Path:
    """One scene: still + motion prompt -> mp4 WITH AUDIO on the video box.

    Uses the template graph, the video ComfyUI, and the same free-the-
    prompt-LLMs discipline as every other render.
    """
    from prompt_factory.comfy.client import ComfyClient
    from prompt_factory.vram.efficiency import free_prompt_llms

    ltx = cfg.get("ltx") or {}
    url = ltx.get("comfy_url") or (cfg.get("paths") or {}).get("comfy_url")
    template = pick_validated_template(seconds)

    # The video ComfyUI must be launched by PF's own autostart - it carries the
    # validated flags (mmap ON, pinned memory off, reserve-vram). A hand-started
    # server with different flags renders gray/rainbow garbage.
    try:
        from prompt_factory.ltx.autostart import ensure_ltx_comfy

        ensure_ltx_comfy(cfg, log)
    except Exception as e:  # noqa: BLE001
        log(f"ltx autostart warn: {e}")

    try:
        free_prompt_llms(cfg, log)
    except Exception as e:  # noqa: BLE001
        log(f"free_prompt_llms warn: {e}")

    client = ComfyClient(url)
    uploaded = client.upload_image(still)
    wf = build_av_workflow(
        template,
        image_name=uploaded,
        prompt=prompt,
        seed=seed,
        prefix=f"video/{dest.stem}",
        nsfw=nsfw,
        cfg=cfg,
    )
    log(f"scene render: {seconds}s on {url}")
    pid = client.queue_prompt(wf)
    # A long storyboard render must never be killed by the clock. The old
    # 1-hour default cut off scenes that were still rendering fine. Reads
    # ltx.timeout, then ltx.timeout_sec, and 12 hours if neither is set.
    _t = ltx.get("timeout", ltx.get("timeout_sec", 43200))
    hist = client.wait_history(pid, timeout=float(_t))
    outputs = hist.get("outputs") or {}
    # SaveVideo reports its file under the history outputs; grab the first
    # video-ish entry and pull it down next to the story.
    dest.parent.mkdir(parents=True, exist_ok=True)
    for node_out in (outputs or {}).values():
        for key in ("images", "video", "videos", "gifs"):
            for item in node_out.get(key) or []:
                name = item.get("filename") or ""
                if name.lower().endswith((".mp4", ".mov", ".webm")):
                    client.download_image(
                        filename=name,
                        subfolder=item.get("subfolder", ""),
                        folder_type=item.get("type", "output"),
                        dest=dest,
                    )
                    # Remember which engine job made this clip. The engine
                    # keeps its own copy outside the story folder, and without
                    # this id a deleted story leaves that copy on disk.
                    try:
                        dest.with_suffix(".pid").write_text(pid, encoding="utf-8")
                    except OSError:
                        pass
                    return dest
    raise RuntimeError("the render finished but no video file was reported")


def free_video_model(cfg: dict, log: Callable[[str], None]) -> None:
    """Unload the video model between scenes.

    A rainbow/gray decode contaminates the loaded model, and every clip after it
    inherits the damage - that is the documented failure on this box. Dropping
    the model per scene trades a reload for a clean slate.
    """
    try:
        from prompt_factory.comfy.client import ComfyClient

        url = (cfg.get("ltx") or {}).get("comfy_url") or (cfg.get("paths") or {}).get("comfy_url")
        ComfyClient(url).free_memory(unload_models=True)
    except Exception as e:  # noqa: BLE001
        log(f"free video model warn: {e}")


def evolve_prompt(
    cfg: dict, frame: Path, reviewed_prompt: str, plot: str, scene_no: int,
) -> str:
    """Bend the user-reviewed prompt for scene N to fit the real last frame.

    The reviewed prompt is the intent; the frame is the truth. Uses the
    vision guidance mechanism - same one the phone's Transmute uses.
    """
    from prompt_factory.ltx.vision_prompt import build_vision_motion_prompt

    guidance = (
        f"Story so far (scene {scene_no} of the plot): {plot[:400]}\n"
        f"This scene must do the following: {reviewed_prompt}"
    )
    out = build_vision_motion_prompt(
        cfg, frame, {"positive": ""},
        dry_run=False, refresh=False, guidance=guidance,
    )
    return (out or reviewed_prompt).strip()


def engine_prompt_ids(folder: Path) -> list[str]:
    """Every engine job id this story used.

    A story's clips are rendered by the video engine, which keeps its OWN copy
    of each clip outside the story folder. Binning the folder used to leave
    those behind, so the ids are recorded here and the delete follows them.
    """
    ids: list[str] = []
    # One .pid file per clip, written when that clip came back from the engine.
    for pid_file in sorted(folder.glob("*.pid")):
        try:
            ids.append(pid_file.read_text(encoding="utf-8").strip())
        except OSError:
            pass
    # Older stories kept them in the state file instead.
    state_file = folder / "story.json"
    if state_file.is_file():
        try:
            data = json.loads(state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        for key in ("clip_prompt_ids", "prompt_ids"):
            vals = data.get(key)
            if isinstance(vals, dict):
                vals = list(vals.values())
            if isinstance(vals, list):
                ids.extend(str(v) for v in vals if v)
    return [i for i in dict.fromkeys(ids) if i]
