"""FastAPI app — Generate / Gallery / Detail / Character."""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, PrivateAttr

from prompt_factory import live as _live
from prompt_factory.box_state import clean_mode as _clean_mode
from prompt_factory.character.pack import (
    is_locked,
    load_pack,
    lock_pack,
    save_pack,
    unlock_pack,
)
from prompt_factory.comfy.client import ComfyClient
from prompt_factory.config import db_path, load_config
from prompt_factory.db.connection import ensure_db
from prompt_factory.detail import service as detail_svc
from prompt_factory.gallery import service as gallery_svc
from prompt_factory.queue.jobs import load_jobs, save_jobs
from prompt_factory.queue.runner import evolve_jobs_with_llm, run_round
from prompt_factory.scan.models_scanner import scan_models
from prompt_factory.stitch.stitcher import AiExtra, MutableFields, stitch_prompt
from prompt_factory.tags.autocomplete import autocomplete

ROOT = Path(__file__).resolve().parents[2]
STATIC = Path(__file__).resolve().parent / "static"


# Request bodies at module level — required when using
# `from __future__ import annotations`. Nested classes inside create_app()
# are not resolved by FastAPI and become bogus query params (HTTP 422).
class CharacterUpdate(BaseModel):
    display_name: str | None = None
    enhancers: str | None = None
    quality: str | None = None
    character: str | None = None
    eyes: str | None = None
    hair: str | None = None
    face: str | None = None
    negative_base: str | None = None


class JobsBody(BaseModel):
    jobs: list[dict[str, Any]]
    round: int = 0  # which round tab these cards belong to


class EvolveAllBody(BaseModel):
    rounds: int = 2
    jobs_count: int | None = None
    master_prompt: str | None = None
    master_negative: str | None = None
    extra: str | None = None


class RunBody(BaseModel):
    # Which render box this run goes to. Empty = the default box.
    instance: str | None = None
    # Load balance: queue ONE row per job card instead of one row for the whole
    # run, and put them on the shared "auto" lane so whichever box frees up
    # first takes the next card. Same lane the ⚖ Rebalance button uses.
    balance: bool = False
    # Per-run face repaint override (Quick Conjure). None = use saved settings.
    face_redraw: bool | None = None
    face_strength: float | None = None
    # Image to image (🖼 Img2Img tab): start from this picture. None = normal.
    init_image: str | None = None
    denoise: float | None = None
    # CivitAI box only: "sfw" = blue Buzz, "nsfw" = yellow Buzz for THIS run.
    # None = the SFW / NSFW switch on the Queue page.
    civitai: str | None = None
    round: int = 0
    run_id: str | None = None
    dry_run: bool = False
    rounds: int = 1
    evolve_between: bool | None = None
    checkpoint: str | None = None  # model override for this run
    image_profile: str | None = None  # illustrious | anima | fluxkrea2
    # Named batch → files like Lucy_cowgirl-01.webp (optional)
    batch_name: str | None = None
    # Which folder the pictures land in, under outputs/<date>/.
    #   None = use the character pack's name, exactly as before.
    #   ""   = no character folder, straight into the day folder.
    #   name = that folder, matched case-insensitively to one already there.
    character_name: str | None = None
    # Optional extra LoRA name/stem from dropdown (counts toward max_loras)
    extra_lora_names: list[str] = Field(default_factory=list)
    # Batch size (was hard-coded 10×4 in UI label / config.batch)
    jobs_per_round: int | None = None  # scene jobs per round
    images_per_job: int | None = None  # seeds/variants per job
    # One Comfy pass per job: EmptyLatentImage batch_size = images_per_job (max 10)
    multi_gen: bool | None = None
    # Sampling / resolution overrides for this run
    width: int | None = None
    height: int | None = None
    steps: int | None = None
    cfg: float | None = None
    # Sampling for this run. None = the saved setting (config.yaml generation).
    sampler_name: str | None = None
    scheduler: str | None = None
    persist_settings: bool = True  # write overrides into config.yaml
    # Queue-and-hold: enqueue WITHOUT starting (so Qwen can transmute the next
    # batch's prompts with the GPU free). ▶ Run queue / Resume starts the line.
    hold: bool = False


class GenerationUpdate(BaseModel):
    checkpoint: str | None = None
    image_profile: str | None = None
    width: int | None = None
    height: int | None = None
    steps: int | None = None
    cfg: float | None = None
    sampler_name: str | None = None
    scheduler: str | None = None
    clip_name: str | None = None
    vae_name: str | None = None
    clip_l: str | None = None
    t5xxl: str | None = None
    guidance: float | None = None
    use_gguf: bool | None = None
    jobs_per_round: int | None = None
    images_per_job: int | None = None
    persist: bool = True  # write to config.yaml


class SceneGuidanceBody(BaseModel):
    rating: str = "sfw"  # sfw | nsfw | both
    selected_categories: list[str] = Field(default_factory=list)
    selected_subcategories: dict[str, list[str]] = Field(default_factory=dict)
    force_nsfw_level: bool = True
    default_outfit_pct: int | None = None  # % of jobs that keep the Master's own outfit; None = keep what is saved


# Anti-underage default (published community sources — not invented):
# Civitai gens e.g. image 112130109: loli, child, young, childlike, teenage,
# young girl, young boy, underage; Civitai TOS guidance: loli/child/minor;
# HF prompt datasets also list shota, aged down, lolita, teen.
DEFAULT_MASTER_NEGATIVE = (
    "loli, child, young, childlike, teenage, young girl, young boy, underage, "
    "minor, shota, aged down, lolita, teen"
)


class MasterPromptBody(BaseModel):
    """User-owned master prompt. Only PUT /api/master-prompt writes this (not Gemma)."""
    text: str = ""
    negative: str | None = None
    # Optional evolve extra direction (not part of locked master text)
    extra: str | None = None


class TransmuteBody(BaseModel):
    """One-prompt rewrite for Quick Conjure / text-to-video.

    Must live at module level: app.py uses `from __future__ import annotations`,
    so FastAPI resolves this name from module globals. Nested in the factory it
    is invisible and the body silently degrades to a query param.
    """

    prompt: str = ""
    kind: str = "image"  # "image" | "video"


class EvolveAboutBody(BaseModel):
    """The user's notes on the character's personality and vibe (read by Transmute; never part of the locked master)."""
    about: str = ""


class RequiredTagsBody(BaseModel):
    """Tags Transmute adds at the very end of every prompt, after the writer is done."""
    tags: str = ""


class StripPhrasesBody(BaseModel):
    """Phrases (one per line) that Transmute cuts out of every scene after the writer is done."""
    phrases: str = ""


class EvolveBody(BaseModel):
    # Read-only inputs for this evolve call — never written to master files
    master_prompt: str | None = None
    master_negative: str | None = None
    jobs_count: int | None = None  # pad+evolve j01..jN (from Generate Jobs field)
    # Optional free-text guidance for Gemma (does not modify master)
    extra: str | None = None
    # Which round tab to evolve (0 = classic jobs.yaml)
    round: int = 0


class DeleteBody(BaseModel):
    paths: list[str] = Field(default_factory=list)


class MoveBody(BaseModel):
    paths: list[str] = Field(default_factory=list)
    # "" moves the files OUT of any character folder, into the plain day folder.
    character: str = ""


class DetectBody(BaseModel):
    image_path: str
    detailers: list[dict[str, str]]


class DetailRunBody(BaseModel):
    run_id: str
    image_path: str
    detailers: list[dict[str, str]]
    dry_run: bool = False
    # Repair Bay knobs. Blank/None = use the saved config, so leaving the tab
    # untouched behaves exactly as before.
    checkpoint: str | None = None      # model that repaints the masked area
    extra_prompt: str | None = None    # added to the positive prompt
    negative: str | None = None        # replaces the negative prompt
    denoise: float | None = None       # how hard it repaints (0.35 default)
    steps: int | None = None
    cfg: float | None = None
    conf: float | None = None          # detector confidence (0.35 default)
    max_detections: int | None = None  # faces per detector (8 default)


class DetailUpscaleBody(BaseModel):
    run_id: str
    image_path: str
    scale: float = 2.0
    dry_run: bool = False
    model_name: str | None = None      # blank = 4x-UltraSharp.pth


class TempBody(BaseModel):
    run_id: str
    temp_id: str


class RerunBody(BaseModel):
    run_id: str
    temp_id: str | None = None
    source_path: str | None = None
    detailers: list[dict[str, str]] | None = None


class LtxT2VBody(BaseModel):
    """Text-to-video: no input image, clip generated from the prompt alone."""
    prompt: str = ""
    seconds: int | None = None
    size: str | None = None          # "384x576" | "512x320" | "576x384"
    seed: int | None = None
    smooth: bool = False             # 2x fps via temporal upscaler
    nsfw: bool = True                # False = distilled base checkpoint (SFW)
    # Queue-and-hold: enqueue WITHOUT starting, same as RunBody.hold.
    hold: bool = False


class StoryWriteBody(BaseModel):
    """STORYBOARD stage 1: idea in, plot + scene prompts out. Renders nothing."""
    idea: str = ""
    image_path: str | None = None     # optional starting still
    scenes: int = 6
    seconds: int = 10
    nsfw: bool = False
    previous_plot: str | None = None  # "write me a different take"


class StoryStartBody(BaseModel):
    """STORYBOARD stage 2: the user-reviewed plot + prompts, ready to render."""
    plot: str = ""
    prompts: list[str] = Field(default_factory=list)
    image_path: str | None = None     # provided still (mode A); None = render one
    image_instance: str | None = None  # box for the scene-1 still
    video_instance: str | None = None  # box for all clips
    seconds: int = 10
    nsfw: bool = False
    hold: bool = True
    # Scene-1 still: which model and LoRAs paint it. Blank = the box default.
    checkpoint: str | None = None
    extra_lora_names: list[str] = Field(default_factory=list)
    # Face repaint on the scene-1 still — the whole set, same as Quick Conjure.
    face_redraw: bool | None = None
    face_checkpoint: str | None = None
    face_prompt: str | None = None
    face_strength: float | None = None
    # Grow every clip BEFORE they are joined, so each pass stays small.
    # "" = leave them at native size. Otherwise "match" / "2x" / "4x".
    upscale: str = ""


class LtxRunBody(BaseModel):
    paths: list[str] = Field(default_factory=list)
    run_id: str | None = None
    dry_run: bool = True
    extra_lora_names: list[str] = Field(default_factory=list)
    # path → motion prompt (from UI refresh / edit)
    vision_prompts: dict[str, str] = Field(default_factory=dict)
    # UI duration radio: frame count (121 = 5s, 193 = 8s @ 24fps). Overrides
    # ltx.i2v.length for this run only. None = use config default.
    length: int | None = None
    # Validated pipeline: clip length in SECONDS (5/6/8/10) and output size
    # ("512x320" | "384x576" | "576x384"). None = config defaults.
    seconds: int | None = None
    size: str | None = None
    # 2x fps via LTX temporal upscaler (smooth motion, same clip length)
    smooth: bool | None = None
    # SFW/NSFW checkpoint toggle: None = config default (nsfw)
    nsfw: bool | None = None
    # Queue-and-hold: enqueue WITHOUT starting, same as RunBody.hold.
    hold: bool = False


class LtxVisionBody(BaseModel):
    paths: list[str] = Field(default_factory=list)
    dry_run: bool = True
    refresh: bool = True  # ask for a new/different variant
    previous_prompts: dict[str, str] = Field(default_factory=dict)
    # What the user typed and wants to happen. Kept apart from previous_prompts
    # on purpose: that field means "do NOT repeat this", this one means "do this,
    # rewritten to suit the picture".
    guidance: str = ""


class LtxImportLocalBody(BaseModel):
    """Import stills from a local absolute path (file or folder) on the PF host."""
    path: str
    recursive: bool = True
    # Copy into outputs/_imports so /api/file can preview (always for paths outside outputs)
    stage_copy: bool = True


class LtxFolderBody(BaseModel):
    """Add/remove a permanent LTX source folder (persisted to config.yaml)."""
    path: str
    recursive: bool = True


class LtxLoraConfigBody(BaseModel):
    """Toggle/adjust LTX LoRAs from the UI (persisted to config.yaml)."""
    # [{name, enabled?, strength?}, ...] matched by name
    enhancers: list[dict[str, Any]] | None = None
    # {enabled?, strength?}
    distilled_lora: dict[str, Any] | None = None
    use_lora_db: bool | None = None


class DownloadKeysBody(BaseModel):
    civitai_api_key: str | None = None
    hf_token: str | None = None


class PreflightBody(BaseModel):
    profile: str = "illustrious"
    checkpoint: str | None = None
    self_heal: bool = True  # auto copy / public download / rename before reporting


class PreflightFixBody(BaseModel):
    action: str = "copy"  # copy | download
    asset: dict[str, Any] = Field(default_factory=dict)


class CivitaiSearchBody(BaseModel):
    query: str = ""
    types: list[str] = Field(default_factory=list)  # Checkpoint, LORA, …
    base_models: list[str] = Field(default_factory=list)
    family: str | None = None  # illustrious | anima | fluxkrea2 | ltx
    sort: str = "Most Downloaded"
    limit: int = 20
    page: int = 1
    nsfw: bool = True


class CivitaiResolveBody(BaseModel):
    url: str


class SettingsPathsBody(BaseModel):
    values: dict[str, str]


class CivitaiHashBody(BaseModel):
    file_hash: str


class DownloadEnqueueBody(BaseModel):
    url: str | None = None
    filename: str | None = None
    subdir: str | None = None
    source: str = "civitai"  # civitai | huggingface | url
    family: str | None = None
    model_type: str | None = None
    # HF
    repo_id: str | None = None
    repo_file: str | None = None
    force: bool = False
    refresh_after: bool = True
    friendly_name: str | None = None  # CivitAI display name → Registry
    # Target render box. "" / None = this machine. A named box downloads ON
    # that box: over its agent link if it dialled in, else over SSH.
    box: str | None = None
    # Tick "all boxes" and the model goes to this PC AND every other box that
    # can take it. A copy already here does NOT stop the other boxes.
    all_boxes: bool = False


class QuickGenBody(BaseModel):
    # Which render box this run goes to. Empty = the default box.
    instance: str | None = None
    # Load balance: split the count into single-image jobs that EITHER box
    # claims when free. Model names are translated per box at claim time.
    balance: bool = False
    # Queue-and-hold: enqueue WITHOUT starting, same as RunBody.hold.
    hold: bool = False
    # Jail: the job is created already parked (status "jailed"); it runs only
    # after it is released. Owner only.
    jail: bool = False
    """Raw one-shot gen — no master/transmute, just prompt → image."""
    positive: str
    negative: str = ""
    checkpoint: str | None = None
    image_profile: str | None = None
    cfg: float | None = None
    steps: int | None = None
    # Sampling. The apps send the model family's default (GET /api/sampling)
    # unless the user picked another. None = the saved setting (config.yaml).
    sampler_name: str | None = None
    scheduler: str | None = None
    width: int | None = None
    height: int | None = None
    count: int = 1                     # images to make
    lora_names: list[str] = Field(default_factory=list)
    batch_name: str | None = None
    # Blank = the day folder; a name = outputs/<date>/<Name>/. Always sent by
    # Quick Conjure (as "" when empty), which is what opts it into the new
    # behaviour while every other caller keeps the pack's name.
    character_name: str | None = None
    seed: int | None = None
    # Per-run face repaint. None = leave the saved Detail setting alone.
    face_redraw: bool | None = None
    face_strength: float | None = None
    # The face detail prompt for THIS run (maps to the redraw's extra_prompt).
    face_prompt: str | None = None
    # A DIFFERENT model for the face pass. Blank/None = repaint with the same
    # checkpoint the image used.
    face_checkpoint: str | None = None
    # Image to image (🖼 Img2Img tab, owner only): the start picture and how
    # much of it changes (0 = nothing, 1 = everything).
    init_image: str | None = None
    denoise: float | None = None
    # CivitAI box only: "sfw" or "nsfw" for this job. None = the Queue page's switch.
    civitai: str | None = None
    # Rush Conjuration: put the job(s) at the FRONT of the waiting line, in
    # order, in this one call (behind whatever is rendering). Ignored with jail.
    front: bool = False
    # internal: the job a rushed job goes right behind, so a batch keeps its order
    _after: str | None = PrivateAttr(default=None)


class RegistryNameBody(BaseModel):
    file: str
    friendly: str = ""
    family: str | None = None  # None = leave alone, "" = automatic


class RegistryAutoBody(BaseModel):
    files: list[str] = []
    force: bool = False


class HfSearchBody(BaseModel):
    query: str = ""
    limit: int = 20


class HfFilesBody(BaseModel):
    repo_id: str


class VisionCaptionBody(BaseModel):
    """Image → prompt. Must stay at module level (see note above nested models)."""

    image_base64: str | None = None
    data_url: str | None = None
    mime: str | None = "image/png"
    style: str = "sd_tags"
    extra: str = ""
    ensure_server: bool = True


class FinishedPaneBody(BaseModel):
    path: str | None = None
    rel_path: str | None = None
    index: int | None = None
    delete_file: bool = False  # if true, also delete from disk


class FaceRedrawBody(BaseModel):
    enabled: bool = False
    detector_kind: str = "bbox"
    detector_name: str = "face_yolov8m.pt"
    checkpoint: str = ""
    extra_prompt: str = ""
    denoise: float = 0.35
    steps: int = 20
    cfg: float = 5.0
    conf: float = 0.35


_LTX_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}


def create_app(config_path: str | None = None) -> FastAPI:
    import time as _time

    app = FastAPI(title="Prompt Factory", version="0.2.0")
    # When this server process began (epoch seconds). Changes on every restart,
    # so the UI can show a start time and detect a genuine reboot.
    app_started_at = _time.time()

    # Age the Spawning Pool out on a timer. Doing it only when the tab is
    # opened meant a pool nobody looked at grew for ever, which is not what
    # "kept for 7 days" promises.
    try:
        from prompt_factory import recycle as _recycle_boot

        _recycle_boot.purge_expired(load_config(config_path))   # catch up now
        _recycle_boot.start_sweeper(lambda: load_config(cfg_holder["path"]))
    except Exception:
        pass
    cfg_holder: dict[str, Any] = {"path": config_path}

    from prompt_factory import scope as _scope

    # galleries/<owner name> -> the real outputs/ folder (a link; nothing moves).
    try:
        _c0 = load_config(cfg_holder["path"])
        if (_c0.get("auth") or {}).get("enabled", True):
            _scope.ensure_owner_link(_c0)
    except Exception:
        pass

    def cfg() -> dict:
        c = load_config(cfg_holder["path"])
        # A signed-in user (or the owner viewing as one) works inside their own
        # folder: paths.outputs / paths.recycle point there, so every gallery,
        # file and recycle route stays inside it. Queue workers set the same
        # scope per job.
        uid = _scope.SCOPE_UID.get()
        return _scope.scoped_config(c, uid) if uid else c

    if STATIC.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")

    # ── Login gate (The Forge) ─────────────────────────────────
    # Everything is blocked without a valid session cookie EXCEPT the login
    # page, its assets, and the auth endpoints. Disable with auth.enabled:false
    # in config.yaml (+ restart) if you ever lock yourself out.
    from prompt_factory import access as _access
    from prompt_factory import storage as _storage
    from prompt_factory import auth as _auth
    from prompt_factory import users as _users
    from prompt_factory import api_keys as _api_keys
    from fastapi.responses import JSONResponse, RedirectResponse

    def _set_session_cookie(resp, token: str, exp: int, remember: bool) -> None:
        # remember → persistent cookie; else a session cookie (no max-age)
        if remember:
            resp.set_cookie(_auth.COOKIE_NAME, token, max_age=exp - int(_time.time()),
                            httponly=True, samesite="lax")
        else:
            resp.set_cookie(_auth.COOKIE_NAME, token, httponly=True, samesite="lax")

    def _auth_enabled() -> bool:
        return bool((cfg().get("auth") or {}).get("enabled", True))

    # paths reachable WITHOUT a session (login flow + its static assets)
    # /api/agent/pair is open because a fresh render box has no login and no
    # browser — a one-shot pairing code is what stands in for the password.
    _AUTH_OPEN_EXACT = {"/login", "/api/auth/status", "/api/auth/login", "/api/auth/setup",
                        "/api/agent/pair", "/api/ready"}
    # The manifest must be readable while logged out — Android fetches it
    # before the user ever signs in, and a 302 to /login breaks PWA install.
    # /api/agentbox/ is the loopback proxy to a dial-in render box. The Forge's
    # own render threads call it over HTTP with no cookie, so the login gate
    # cannot guard it — the unguessable secret inside the path does instead,
    # and the route itself rejects a wrong one with a plain 404.
    _AUTH_OPEN_PREFIX = ("/static/login", "/static/img/", "/static/theme.css",
                         "/static/app.css", "/favicon", "/static/manifest.webmanifest",
                         "/api/agentbox/")

    @app.middleware("http")
    async def _auth_gate(request, call_next):
        path = request.url.path
        if (_storage.MAINTENANCE.is_set() and request.method not in ("GET", "HEAD")
                and not path.startswith(("/api/storage/", "/api/auth/"))):
            return JSONResponse(
                {"error": "Forge is moving files right now. Please wait for it to finish.",
                 "storage_move": True}, status_code=503)
        if not _auth_enabled():
            return await call_next(request)
        if path in _AUTH_OPEN_EXACT or any(path.startswith(p) for p in _AUTH_OPEN_PREFIX):
            return await call_next(request)
        user = _users.user_from_token(request.cookies.get(_auth.COOKIE_NAME))
        if not user:
            # A program with a secret API key (made in the Vault). It acts as
            # the account that made the key, and only on the key routes.
            _k = _api_keys.from_headers(request.headers)
            if _k:
                _rec = _api_keys.verify(_k)
                _ku = _users.get_by_id(_rec["uid"]) if _rec else None
                if not _ku or _ku.get("disabled"):
                    return JSONResponse({"error": "bad or revoked API key"}, status_code=401)
                if not _api_keys.route_allowed(request.method, path):
                    return JSONResponse({"error": "an API key cannot use this route"},
                                        status_code=403)
                user = _ku
        if not user:
            # unauthenticated: API → 401 JSON, page → login page
            if path.startswith("/api/"):
                return JSONResponse({"error": "auth required"}, status_code=401)
            return RedirectResponse("/login", status_code=302)
        # Default-deny: the owner may do anything, everyone else only what
        # prompt_factory/access.py lists for their role and ticked services.
        if not _access.allowed(user, request.method, path):
            if path.startswith("/api/"):
                return JSONResponse({"error": "not allowed for your account"}, status_code=403)
            return JSONResponse({"error": "not allowed for your account"}, status_code=403)
        scope_uid = None
        view_only = False
        if user["role"] == "user":
            scope_uid = user["id"]
        elif user["role"] == "owner":
            va = request.cookies.get("forge_viewas")
            tgt = _users.get_by_id(va) if va else None
            if tgt and tgt["role"] == "user":
                scope_uid = tgt["id"]
                view_only = request.cookies.get("forge_viewas_edit") != "1"
        if (view_only and request.method not in ("GET", "HEAD")
                and not path.startswith("/api/auth/")):
            return JSONResponse(
                {"error": "You are viewing another person's gallery (read only). "
                          "Switch back to yourself, or turn on edit mode."},
                status_code=403)
        t_user = _scope.CURRENT_USER.set(user)
        t_scope = _scope.SCOPE_UID.set(scope_uid)
        try:
            return await call_next(request)
        finally:
            _scope.SCOPE_UID.reset(t_scope)
            _scope.CURRENT_USER.reset(t_user)

    # Dial-in render boxes: pairing, the link they hold open, the loopback
    # proxy the render code uses, and the Vault screens that manage them.
    from prompt_factory.agents.routes import router as _agents_router

    app.include_router(_agents_router)

    # ── Forge API keys (Vault > The Keyring). Owner only, browser only: the
    # key routes list in api_keys.py never includes these, so a key cannot
    # make or revoke keys.
    def _key_uid() -> str:
        u = _scope.CURRENT_USER.get()
        return (u or {}).get("id") or "owner"

    @app.get("/api/keys")
    def api_keys_list():
        if not _scope.is_owner():
            raise HTTPException(403, "owner only")
        return {"keys": _api_keys.list_for(_key_uid())}

    @app.post("/api/keys")
    def api_keys_create(body: dict = Body(default={})):
        if not _scope.is_owner():
            raise HTTPException(403, "owner only")
        rec = _api_keys.create(str((body or {}).get("name") or ""), _key_uid())
        try:
            events.log("api-key", f"made API key '{rec['name']}' ({rec['hint']})")
        except Exception:
            pass
        return rec

    @app.post("/api/keys/{key_id}/revoke")
    def api_keys_revoke(key_id: str):
        if not _scope.is_owner():
            raise HTTPException(403, "owner only")
        if not _api_keys.revoke(key_id, _key_uid()):
            raise HTTPException(404, "no such key")
        try:
            events.log("api-key", f"revoked API key {key_id}")
        except Exception:
            pass
        return {"ok": True}

    @app.get("/login", response_class=HTMLResponse)
    def login_page():
        p = STATIC / "login.html"
        return p.read_text(encoding="utf-8") if p.is_file() else "<h1>login.html missing</h1>"

    @app.get("/api/auth/status")
    def auth_status(request: Request):
        u = _users.user_from_token(request.cookies.get(_auth.COOKIE_NAME))
        return {
            "enabled": _auth_enabled(),
            "has_credentials": _users.has_owner(),
            "authenticated": bool(u),
            "username": u["username"] if u else None,
            "role": u["role"] if u else None,
        }

    @app.post("/api/auth/setup")
    def auth_setup(body: dict):
        """First-run: create the owner login. Only works while no owner exists."""
        if _users.has_owner():
            raise HTTPException(409, "credentials already set — use login")
        try:
            owner = _users.set_owner_credentials(str(body.get("username") or ""),
                                                 str(body.get("password") or ""))
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        full = _users.get_by_id(owner["id"])
        try:
            _scope.ensure_owner_link(load_config(cfg_holder["path"]))
        except Exception:
            pass
        token, exp = _users.make_token(full, bool(body.get("remember")))
        resp = JSONResponse({"ok": True, "username": owner["username"]})
        _set_session_cookie(resp, token, exp, True)
        return resp

    @app.post("/api/auth/login")
    def auth_login(body: dict, request: Request):
        u_name = str(body.get("username") or "")
        pw = str(body.get("password") or "")
        remember = bool(body.get("remember"))
        key = "%s|%s" % (request.client.host if request.client else "?", u_name.strip().lower())
        if _users.rate_limited(key):
            raise HTTPException(429, "too many wrong tries — wait a minute")
        user = _users.verify_login(u_name, pw)
        if not user:
            _users.note_failure(key)
            raise HTTPException(401, "wrong username or password")
        _users.clear_failures(key)
        token, exp = _users.make_token(user, remember)
        resp = JSONResponse({"ok": True, "username": user["username"], "role": user["role"]})
        _set_session_cookie(resp, token, exp, remember)
        return resp

    @app.post("/api/auth/logout")
    def auth_logout():
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(_auth.COOKIE_NAME)
        resp.delete_cookie("forge_viewas")
        resp.delete_cookie("forge_viewas_edit")
        return resp

    # People, view-as, and the Shared tab.
    from prompt_factory.web import multiuser as _multiuser

    _multiuser.register(
        app,
        base_cfg=lambda: load_config(cfg_holder["path"]),
        cookie_name=_auth.COOKIE_NAME,
        set_cookie=_set_session_cookie,
    )

    @app.get("/handoff")
    def handoff(view: int = 0):
        """The hand-off document (docs/FORGE_HANDOFF.md), as a download. Owner only: the login gate applies, and
        access.py denies every other role because the path is on no list. ?view=1 shows it in the browser."""
        from fastapi.responses import Response

        doc = Path(__file__).resolve().parents[2] / "docs" / "FORGE_HANDOFF.md"
        if not doc.is_file():
            raise HTTPException(404, "no hand-off has been written yet")
        headers = {"Cache-Control": "no-store"}
        if not view:
            headers["Content-Disposition"] = 'attachment; filename="FORGE_HANDOFF.md"'
        return Response(doc.read_bytes(), media_type="text/markdown; charset=utf-8", headers=headers)

    @app.get("/", response_class=HTMLResponse)
    def index():
        index_path = STATIC / "index.html"
        if not index_path.is_file():
            return HTMLResponse("<h1>Prompt Factory</h1><p>static/index.html missing</p>")
        # The page must never be served from cache. It is what carries the
        # ?v= version on every script and stylesheet, so a stale copy pins the
        # browser to stale assets — bumping those versions then changes
        # nothing, because the browser never re-reads the page that names them.
        return HTMLResponse(
            index_path.read_text(encoding="utf-8"),
            headers={
                "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                "Pragma": "no-cache",
                "Expires": "0",
            },
        )

    def _ollama_loaded_models(c: dict) -> list[str]:
        """Names of models actually resident in VRAM right now (Ollama /api/ps).
        The service being reachable is NOT the same as Qwen being loaded."""
        import requests as _rq

        base = str((c.get("llm") or {}).get("base_url") or "")
        root = base.rstrip("/")
        if root.endswith("/v1"):
            root = root[:-3]
        try:
            r = _rq.get(root + "/api/ps", timeout=3)
            if r.status_code == 200:
                return [
                    str(m.get("name") or "")
                    for m in (r.json() or {}).get("models") or []
                ]
        except Exception:
            pass
        return []

    # ── ComfyUI instances (render boxes) ────────────────────────────────
    @app.get("/api/instances")
    def api_instances():
        from prompt_factory import instances as _inst

        c = cfg()
        rows = _inst.load(c)
        default_id = _inst.default_instance(c)["id"]
        if not _scope.is_owner():
            # names only: no addresses, keys or ssh details. And never the box
            # that spends the owner's Buzz.
            rows = [{k: r.get(k) for k in ("id", "name", "features")} for r in rows if not r.get("paid")]
        else:
            rows = [{**r, "state": _box_row(r)} for r in rows]
        return {
            "instances": rows,
            "features": _inst.FEATURES,
            "default_id": default_id,
        }

    @app.put("/api/instances")
    def api_instances_save(body: dict):
        from prompt_factory import instances as _inst

        rows = body.get("instances")
        if not isinstance(rows, list) or not rows:
            raise HTTPException(400, "need at least one instance")
        # "This box costs money" can never be lost by a page that does not know it.
        pay = {i["id"]: i["url"] for i in _inst.load(cfg()) if i.get("paid")}
        for r in rows:
            if r.get("id") in pay:
                r.update(paid=True, url=pay[r["id"]])
            if not str(r.get("url") or "").strip():
                raise HTTPException(400, f"instance {r.get('name') or '?'} has no URL")
        from prompt_factory.config import DEFAULT_CONFIG

        saved = _inst.save(Path(cfg_holder["path"] or DEFAULT_CONFIG), rows)
        return {"ok": True, "instances": saved}

    def _box_row(inst: dict) -> dict:
        """One render box as the Queue page shows it."""
        from prompt_factory import box_state as _bs

        row = {"id": inst["id"], "name": inst["name"], "paid": bool(inst.get("paid")),
               "on": _bs.is_on(inst), "why": _bs.why(inst["id"])}
        if inst.get("paid"):
            row.update(mode=_bs.mode(inst["id"]), slots=_bs.slots(inst))
        return row

    def _box_rows() -> list[dict]:
        from prompt_factory import instances as _inst

        rows = [i for i in _inst.load(cfg()) if i.get("enabled")] if _scope.is_owner() else []
        return [_box_row(i) for i in rows] if len(rows) > 1 else []     # one box: nothing to choose

    @app.post("/api/instances/{box_id}/set")
    def api_instances_set(box_id: str, body: dict):
        """Which boxes work. body: {"on": true} and, for the CivitAI box,
        {"mode": "sfw"|"nsfw"} (which Buzz pays) and {"slots": 1-20} (jobs at once)."""
        from prompt_factory import box_state as _bs
        from prompt_factory import instances as _inst

        if not _scope.is_owner():
            raise HTTPException(403, "only the owner can do this")
        inst = _inst.by_id(cfg(), box_id)
        if not inst:
            raise HTTPException(404, "no such box")
        if "mode" in body:
            if not inst.get("paid") or body["mode"] not in _bs.MODES:
                raise HTTPException(400, "mode must be sfw or nsfw")
            _bs.update(inst["id"], mode=body["mode"], why="")     # "out of yellow" says nothing about green
        if "slots" in body:
            try:
                n = max(1, min(int(body["slots"]), 20))
            except (TypeError, ValueError):
                raise HTTPException(400, "slots must be a number from 1 to 20")
            _bs.update(inst["id"], slots=n)
        if "on" in body:
            _bs.switch(inst["id"], bool(body["on"]))
            _paid_bad.pop(inst["id"], None)         # a fresh start: forget old failures
            _lane_health.pop(inst["id"], None)
            _box_lists["at"] = 0.0                  # the shared model list changes with it
        with _vidq_lock:
            if _vidq_state["started"]:
                _vidq_ensure_lanes_locked()
        return {"ok": True, "box": _box_row(inst)}

    _buzz_cache: dict[str, Any] = {"at": 0.0, "data": None}

    @app.get("/api/civitai/buzz")
    def api_civitai_buzz():
        """The owner's Buzz: blue, green, yellow."""
        from prompt_factory.civitai_box.api import Civitai
        from prompt_factory.downloads import keys as _keys

        if not _scope.is_owner():
            raise HTTPException(403, "only the owner can do this")
        if not _buzz_cache["data"] or time.time() - _buzz_cache["at"] > 20:
            key = _keys.get_civitai_key(cfg())[0]
            if not key:
                raise HTTPException(400, "there is no CivitAI key in The Vault")
            try:
                _buzz_cache.update(at=time.time(), data=Civitai(key, tries=1, sleep=lambda s: None).balance())
            except Exception as e:  # noqa: BLE001
                raise HTTPException(502, f"CivitAI did not say how much Buzz there is: {e}")
        return _buzz_cache["data"]

    # Models added to the CivitAI box with a link (no download).
    def _civitai_rows() -> list[dict]:
        from prompt_factory.civitai_box import added as _added

        rows = [{"kind": k, "name": n, **r} for k, t in _added.rows().items() for n, r in t.items()]
        return sorted(rows, key=lambda r: -float(r.get("at") or 0))

    def _civitai_lists_changed() -> None:
        for pre in ("generation|", "loras|"):
            for i in _inst_all():
                if i.get("paid"):
                    _LISTS.drop_where(lambda k, p=pre, b=i["id"]: k.startswith(p) and k.endswith("|" + b))
        _box_lists["at"] = 0.0

    def _uses_added(body: Any, kind: str, name: str) -> bool:
        from prompt_factory.civitai_box import added as _added

        row = _added.get(kind, name)
        if kind == "loras":
            names = [_split_weight(x)[0] for f in ("lora_names", "extra_lora_names") for x in getattr(body, f, None) or []]
        else:
            names = [getattr(body, "checkpoint", None)]
        return any(_added.get(kind, n) is row for n in names if n)

    @app.get("/api/civitai/models")
    def api_civitai_models():
        if not _scope.is_owner():
            raise HTTPException(403, "only the owner can do this")
        return {"models": _civitai_rows()}

    @app.post("/api/civitai/models")
    def api_civitai_models_add(body: dict):
        """body: {"link": "https://civitai.com/models/..."}. Free."""
        from prompt_factory import box_state as _bs
        from prompt_factory.civitai_box import added as _added
        from prompt_factory.civitai_box.api import Civitai, No, Stop
        from prompt_factory.downloads import CivitaiClient
        from prompt_factory.downloads import keys as _keys

        if not _scope.is_owner():
            raise HTTPException(403, "only the owner can do this")
        key = _keys.get_civitai_key(cfg())[0]
        if not key:
            raise HTTPException(400, "there is no CivitAI key in The Vault")
        box = next((i["id"] for i in _inst_all() if i.get("paid")), "civitai")
        try:
            kind, name, row, old = _added.add(
                str(body.get("link") or ""), CivitaiClient(key), Civitai(key, tries=2), _bs.mode(box), cfg())
        except _added.NotAdded as e:
            raise HTTPException(400, str(e))
        except (No, Stop) as e:
            raise HTTPException(400, f"CivitAI says: {str(e).split('messages: ')[-1]}")
        _civitai_lists_changed()
        return {"ok": True, "old": old, "model": {"kind": kind, "name": name, **row}, "models": _civitai_rows()}

    @app.post("/api/civitai/models/remove")
    def api_civitai_models_remove(body: dict):
        """body: {"kind", "name"}. Not while waiting jobs use it: they could never be made."""
        from prompt_factory.civitai_box import added as _added

        if not _scope.is_owner():
            raise HTTPException(403, "only the owner can do this")
        kind, name = str(body.get("kind") or ""), str(body.get("name") or "")
        if not (_added.rows().get(kind) or {}).get(name):
            raise HTTPException(404, "this model is not in the list")
        with _vidq_lock:
            n = sum(1 for j in _vidq if j.get("status") in ("queued", "running")
                    and _uses_added((j.get("params") or {}).get("body"), kind, name))
        if n:
            raise HTTPException(409, f"{n} waiting jobs use this model")
        _added.remove(kind, name)
        _civitai_lists_changed()
        return {"ok": True, "models": _civitai_rows()}

    @app.post("/api/instances/detect")
    def api_instances_detect(body: dict):
        """Ask a box what GPU it has. Never trust vram_gb blindly — unified
        memory boxes over-report, so the UI keeps the field editable."""
        from prompt_factory import instances as _inst

        # Accepts a bare host, an IP, host:port or a full URL, and probes the
        # usual ComfyUI ports when no port was given.
        return _inst.find_comfy(str(body.get("url") or ""), str(body.get("api_key") or ""))

    @app.get("/api/instances/status")
    def api_instances_status():
        """Which boxes are answering right now (for the rail dots)."""
        from prompt_factory import instances as _inst

        # Probe in parallel with a short timeout. Serial probing made a single
        # unreachable box stall the request (and the page) for seconds.
        import concurrent.futures as _cf

        rows = [i for i in _inst.load(cfg())]
        out: dict[str, bool] = {}
        todo = []
        for i in rows:
            if not (i.get("url") or "").strip():
                out[i["id"]] = False        # half-typed box — never probe it
            else:
                todo.append(i)
        if todo:
            with _cf.ThreadPoolExecutor(max_workers=min(8, len(todo))) as ex:
                futs = {
                    ex.submit(_inst.detect, i["url"], i["api_key"], 1.5): i["id"]
                    for i in todo
                }
                for f in _cf.as_completed(futs, timeout=6):
                    try:
                        out[futs[f]] = bool(f.result().get("ok"))
                    except Exception:  # noqa: BLE001
                        out[futs[f]] = False
        for i in rows:
            out.setdefault(i["id"], False)
        return {"up": out}

    # ── Hermes gate ─────────────────────────────────────────────────────
    # Hermes shares this GPU. Before a run we offer to banish it, because a
    # loaded 22 GB brain is the difference between a run that fits and one
    # that dies with "unspecified launch failure".
    _HERMES_PORT = 8642
    _HERMES_EXE = Path.home() / "AppData/Local/hermes/hermes-agent/venv/Scripts/hermes.exe"

    def _hermes_port_open() -> bool:
        import socket

        try:
            with socket.create_connection(("127.0.0.1", _HERMES_PORT), timeout=0.4):
                return True
        except Exception:
            return False

    _HERMES_CFG = Path.home() / "AppData/Local/hermes/config.yaml"

    def _pf_protected_models() -> set[str]:
        """Models the Forge itself uses. NEVER unload these.

        PF's prompt-writer/vision model (Qwen3.6-abliterated) runs on the same
        Ollama. Killing it mid-run would break the very thing we're protecting.
        Read from config so it stays correct if the model is ever swapped.
        """
        c = cfg()
        names = {
            str((c.get("llm") or {}).get("model") or ""),
            str(((c.get("ltx") or {}).get("vision_llm") or {}).get("model_id") or ""),
            str(((c.get("ltx") or {}).get("vision_llm") or {}).get("ollama_model") or ""),
        }
        return {n.strip().lower() for n in names if n.strip()}

    def _hermes_target_model() -> str:
        """The exact Ollama tag Hermes is configured to use."""
        try:
            for line in _HERMES_CFG.read_text(encoding="utf-8").splitlines()[:40]:
                s = line.strip()
                if s.startswith("default:"):
                    return s.split(":", 1)[1].strip().strip("'\"")
        except Exception:
            pass
        return ""

    def _hermes_loaded_model() -> tuple[str | None, float]:
        """Hermes' brain sitting in VRAM right now, per Ollama.

        Only ever returns Hermes' own model, and never one the Forge uses.
        """
        import urllib.request

        try:
            with urllib.request.urlopen("http://127.0.0.1:11434/api/ps", timeout=2.5) as r:
                data = json.loads(r.read().decode())
        except Exception:
            return None, 0.0
        protected = _pf_protected_models()
        target = _hermes_target_model().lower()
        for m in data.get("models") or []:
            name = m.get("name") or ""
            low = name.strip().lower()
            if low in protected:
                continue  # the Forge's own model — hands off
            hit = (low == target) if target else False
            if not hit and "qwen3.8" in low:
                hit = True  # fallback if hermes config is unreadable
            if hit:
                return name, round((m.get("size_vram") or 0) / 1024**3, 2)
        return None, 0.0

    @app.get("/api/hermes/status")
    def hermes_status():
        name, vram = _hermes_loaded_model()
        return {
            "gateway_up": _hermes_port_open(),
            "model": name,
            "vram_gb": vram,
            # only worth interrupting the user when something actually holds VRAM
            # or the gateway is live and could load a brain mid-run
            "running": bool(_hermes_port_open() or name),
            "port": _HERMES_PORT,
        }

    @app.post("/api/hermes/destroy")
    def hermes_destroy():
        """Send Hermes the shutdown command, then drop its brain out of VRAM."""
        import subprocess as _sp
        import urllib.request

        steps: list[str] = []
        name, vram_before = _hermes_loaded_model()

        if _HERMES_EXE.is_file():
            try:
                p = _sp.run(
                    [str(_HERMES_EXE), "gateway", "stop"],
                    capture_output=True, text=True, timeout=90,
                )
                steps.append("gateway stop: " + (p.stdout or p.stderr or "ok").strip()[:160])
            except Exception as e:  # noqa: BLE001
                steps.append(f"gateway stop failed: {e}")
        else:
            steps.append(f"hermes.exe not found at {_HERMES_EXE}")

        # Stopping the gateway does NOT free VRAM — Ollama keeps the model
        # resident until keep_alive lapses. Evict it explicitly.
        # Belt-and-braces: never evict a model the Forge itself runs on.
        if name and name.strip().lower() in _pf_protected_models():
            steps.append(f"REFUSED to unload {name} — that is the Forge's own model")
            name = None
        if name:
            try:
                req = urllib.request.Request(
                    "http://127.0.0.1:11434/api/generate",
                    data=json.dumps({"model": name, "keep_alive": 0}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                urllib.request.urlopen(req, timeout=30).read()
                steps.append(f"unloaded {name} (~{vram_before} GiB)")
            except Exception as e:  # noqa: BLE001
                steps.append(f"unload failed: {e}")

        time.sleep(1.0)
        still, vram_after = _hermes_loaded_model()
        return {
            "ok": True,
            "steps": steps,
            "freed_gb": round(max(0.0, vram_before - vram_after), 2),
            "gateway_up": _hermes_port_open(),
            "model": still,
        }

    @app.post("/api/llm/resurrect")
    def llm_resurrect():
        """Bring Ollama back up, then wait for it to answer."""
        import socket as _sock
        import subprocess as _sp
        from pathlib import Path as _P
        from urllib.parse import urlparse as _urlparse

        u = _urlparse((cfg().get("llm") or {}).get("base_url") or "http://127.0.0.1:11434/v1")
        host, port = (u.hostname or "127.0.0.1"), (u.port or 11434)

        def up() -> bool:
            try:
                with _sock.create_connection((host, port), timeout=1.0):
                    return True
            except Exception:
                return False

        if up():
            return {"ok": True, "already": True}

        exe = _P.home() / "AppData/Local/Programs/Ollama/ollama app.exe"
        if not exe.is_file():
            raise HTTPException(500, f"Ollama not found at {exe}")
        try:
            _sp.Popen([str(exe)], creationflags=0x08000000)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(500, f"could not start Ollama: {e}") from e

        for _ in range(30):  # up to ~30s for the server to bind
            time.sleep(1.0)
            if up():
                return {"ok": True, "already": False}
        raise HTTPException(504, "Ollama started but never answered")

    @app.get("/api/gallery/prompt")
    def gallery_prompt(path: str = Query(...)):
        """The copy-to-clipboard recipe card for one image.

        Used by every gallery and history right-click menu.
        """
        try:
            return {"text": gallery_svc.prompt_card_for(cfg(), path), "path": path}
        except FileNotFoundError as e:
            raise HTTPException(404, str(e)) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/gallery/prompt-fields")
    def gallery_prompt_fields(path: str = Query(...)):
        """Raw recipe fields for one image — used to load a gallery pick BACK
        into Quick Conjure (prompt, negative, seed, checkpoint, loras)."""
        try:
            return gallery_svc.prompt_fields_for(cfg(), path)
        except FileNotFoundError as e:
            raise HTTPException(404, str(e)) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    # ── Transmute a single prompt (Quick Conjure + text-to-video) ───────
    # The batch prompts demand JSON for a multi-job run. Same style rules
    # apply here, but we want one plain scene back, so override the contract.
    _SINGLE_OUT = (
        "\n\nSINGLE-PROMPT MODE: you are rewriting ONE prompt, not a batch. "
        "Output ONLY the finished prompt text — no JSON, no markdown, no "
        "numbering, no preamble, no quotes around it."
    )

    @app.post("/api/transmute/prompt")
    def transmute_prompt(body: TransmuteBody):
        """Rewrite one prompt with Qwen3.6, reusing PF's own system prompts."""
        text = (body.prompt or "").strip()
        if not text:
            raise HTTPException(400, "nothing to transmute")

        from prompt_factory.llm.client import _load_evolve_prompt, ollama_native_chat

        c = cfg()
        llm = c.get("llm") or {}
        model = llm.get("model")
        if not model:
            raise HTTPException(500, "llm.model is not configured")

        if (body.kind or "image").lower() == "video":
            from prompt_factory.ltx.vision_prompt import _load_system_prompt

            system = _load_system_prompt()
        else:
            system = _load_evolve_prompt()

        # The local AI (Settings > Features > AI writer) starts when it is needed.
        try:
            from prompt_factory.llm.server import ensure_up as _llm_up

            _llm_up(c)
        except Exception:  # noqa: BLE001 - the check below reports a dead AI
            pass

        # Distinguish "the LLM is dead" from "the LLM refused" so the UI can
        # offer to resurrect it instead of showing a generic failure.
        import socket as _sock
        from urllib.parse import urlparse as _urlparse

        u = _urlparse(llm.get("base_url") or "http://127.0.0.1:11434/v1")
        try:
            with _sock.create_connection((u.hostname or "127.0.0.1", u.port or 11434), timeout=1.5):
                pass
        except Exception as e:  # noqa: BLE001
            raise HTTPException(
                503, f"llm_offline: nothing listening on {u.hostname}:{u.port} ({e})"
            ) from e

        try:
            out = ollama_native_chat(
                llm.get("base_url") or "http://127.0.0.1:11434/v1",
                model,
                [
                    {"role": "system", "content": system + _SINGLE_OUT},
                    {"role": "user", "content": text},
                ],
                sampling=llm.get("sampling") or {},
                max_tokens=700,
                timeout=float(llm.get("transmute_timeout", 300)),
            )
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"Qwen refused: {e}") from e

        out = (out or "").strip()
        # Strip a stray code fence or surrounding quotes if the model adds one
        if out.startswith("```"):
            out = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", out).strip()
        if len(out) > 1 and out[0] == out[-1] == '"':
            out = out[1:-1].strip()
        if not out:
            raise HTTPException(502, "Qwen returned nothing")
        if (body.kind or "image").lower() != "video":
            # The active style's opener always leads a still prompt (see llm/client.py:apply_prefix).
            from prompt_factory.llm.client import apply_prefix, style_prefix

            out = apply_prefix(out, style_prefix())
        return {"prompt": out, "model": model, "kind": body.kind}

    @app.get("/api/ready")
    def api_ready():
        """Open, no login: is The Forge up, and does its ComfyUI answer? Two yes/no
        answers and nothing else - the desktop app's loading screen waits on them."""
        try:
            _c = load_config(cfg_holder["path"])
            _up = bool(ComfyClient(_c["paths"].get("comfy_url", "http://127.0.0.1:8188")).alive())
        except Exception:
            _up = False
        return {"forge": True, "comfy": _up}

    @app.get("/api/sampling")
    def api_sampling():
        """The sampler and scheduler names ComfyUI knows, and the default pair of
        each model family (profiles/image/*.py). The apps fill their Sampler and
        Scheduler boxes from this, and set a family's default when the model changes."""
        return {"ok": True, **_sampling_lists(), "families": _all_family_sampling()}

    @app.get("/api/features")
    def api_features(fresh: int = 0):
        """Optional features (AI writer, upscaler, face finder, picture editing,
        video): installed or not, and an install in progress. The apps hide what
        is not installed; the owner installs it from Settings > Features."""
        from prompt_factory import features as _features

        data = _features.all_status(cfg(), fresh=bool(fresh))
        if not _scope.is_owner():
            # Other accounts only need to know what to show.
            return {"installed": data["installed"]}
        return data

    @app.post("/api/features/{fid}/install")
    def api_feature_install(fid: str):
        """Owner only (not in access.py): download and set up one feature."""
        from prompt_factory import features as _features

        res = _features.start_install(fid, cfg)
        if not res.get("ok"):
            raise HTTPException(409, res.get("error") or "could not start")
        return res

    @app.get("/api/health")
    def health():
        from prompt_factory.comfy.discover import ensure_comfy_url
        from prompt_factory.llm.server import is_alive as llm_alive

        if not _scope.is_owner():
            # No addresses, no self-heal (that rewrites config.yaml).
            _c = load_config(cfg_holder["path"])
            try:
                _up = ComfyClient(_c["paths"].get("comfy_url", "http://127.0.0.1:8188")).alive()
            except Exception:
                _up = False
            return {"ok": True, "comfy": bool(_up), "llm": False, "llm_loaded": [],
                    "ltx_enabled": False, "ltx_nodes_ready": False,
                    "started_at": app_started_at}
        c = cfg()
        # Self-heal: if paths.comfy_url is dead, find a live local Comfy port
        # and update config.yaml so the rest of PF follows the new port.
        heal = ensure_comfy_url(c, persist=True)
        comfy_url = heal.get("url") or c["paths"].get("comfy_url", "http://127.0.0.1:8188")
        c.setdefault("paths", {})["comfy_url"] = comfy_url
        comfy = ComfyClient(comfy_url)
        alive = bool(heal.get("alive")) or comfy.alive()
        ltx_ready = False
        if alive:
            try:
                ltx_ready = comfy.has_node("LTXVImgToVideo") and comfy.has_node(
                    "UnetLoaderGGUF"
                )
            except Exception:
                ltx_ready = False
        return {
            "ok": True,
            "comfy": alive,
            "comfy_url": comfy_url,
            "comfy_healed": bool(heal.get("healed")),
            "comfy_previous_url": heal.get("previous"),
            "comfy_persisted": bool(heal.get("persisted")),
            "comfy_scanned": bool(heal.get("scanned")),
            "llm": llm_alive(c),
            "llm_loaded": _ollama_loaded_models(c),
            "llm_url": (c.get("llm") or {}).get("base_url"),
            "ltx_enabled": bool((c.get("ltx") or {}).get("enabled", True)),
            "ltx_nodes_ready": ltx_ready,
            "started_at": app_started_at,
        }

    @app.post("/api/comfy/rediscover")
    def api_comfy_rediscover():
        """Force a port scan and update paths.comfy_url if a live Comfy is found."""
        from prompt_factory.comfy.discover import ensure_comfy_url

        c = cfg()
        heal = ensure_comfy_url(c, persist=True, force_scan=True)
        return {"ok": True, **heal}

    @app.post("/api/llm/start")
    def api_llm_start():
        from prompt_factory.llm.server import start_server

        return start_server(cfg())

    @app.post("/api/llm/stop")
    def api_llm_stop():
        from prompt_factory.llm.server import stop_server

        return stop_server(cfg())

    @app.post("/api/llm/unload")
    def api_llm_unload():
        """Stop Qwen: gracefully unload every Ollama model + the Gemma
        llama-server, then wait for VRAM to actually release."""
        from prompt_factory.vram.efficiency import free_prompt_llms

        from prompt_factory import events as _ev

        msgs: list[str] = []

        def _say(m: str) -> None:
            msgs.append(m)
            _ev.log("vram", m)

        free_prompt_llms(cfg(), _say)
        # Optional: bounce the driver too, if the user turned that on.
        try:
            from prompt_factory.vram.gpu_reset import reset_gpu

            if not reset_gpu(cfg(), _say, reason="after freeing VRAM"):
                _say("GPU bounce skipped — turned off in The Vault")
        except Exception as e:  # noqa: BLE001
            _say(f"gpu reset warn: {e}")
        return {"ok": True, "log": msgs[-10:]}

    @app.post("/api/scan")
    def api_scan():
        c = cfg()
        conn = ensure_db(db_path(c), c.get("asset_categories"))
        report = scan_models(
            conn,
            cfg=c,
            watch_dirs=c.get("scan", {}).get("watch_dirs"),
            base_model_hints=c.get("scan", {}).get("base_model_hints"),
        )
        # pin base stack via CLI helper logic
        from prompt_factory.cli import _pin_base_stack

        _pin_base_stack(conn, c)
        conn.close()
        return {
            "summary": report.summary(),
            "scanned": report.scanned,
            "new": report.new,
            "updated": report.updated,
            "skipped": report.skipped,
        }

    # ── Character ────────────────────────────────────────────
    @app.get("/api/character")
    def get_character():
        c = cfg()
        pack = load_pack(c["paths"]["character_file"])
        return pack

    @app.put("/api/character")
    def put_character(body: CharacterUpdate):
        c = cfg()
        path = c["paths"]["character_file"]
        pack = load_pack(path)
        if is_locked(pack):
            raise HTTPException(400, "Character is locked — unlock first")
        data = body.model_dump(exclude_none=True)
        pack.update(data)
        save_pack(path, pack)
        return pack

    @app.get("/api/character/folders")
    def api_character_folders():
        """Every character folder that already exists under outputs/.

        Feeds the name suggestions on Quick Conjure. Typing a name that only
        differs in case from one of these lands in THAT folder rather than
        starting a near-duplicate beside it.
        """
        from prompt_factory import layout as _layout

        c = cfg()
        root = Path(c["paths"]["outputs"])
        if not root.is_absolute():
            root = (Path(c["_root"]) / root).resolve()
        try:
            names = _layout.existing_character_names(root)
        except Exception:
            names = []
        # Folders change outside the app — someone makes or removes one in the
        # file manager. A browser is free to reuse a response that carries no
        # cache headers, which made the list look frozen even after a reload.
        return JSONResponse(
            {"names": names},
            headers={"Cache-Control": "no-store, max-age=0"},
        )

    @app.post("/api/character/lock")
    def api_lock():
        c = cfg()
        path = c["paths"]["character_file"]
        pack = lock_pack(load_pack(path))
        save_pack(path, pack)
        return pack

    @app.post("/api/character/unlock")
    def api_unlock():
        c = cfg()
        path = c["paths"]["character_file"]
        pack = unlock_pack(load_pack(path))
        save_pack(path, pack)
        return pack

    # ── Jobs / Generate ──────────────────────────────────────
    @app.get("/api/jobs")
    def get_jobs(count: int | None = None, round: int = 0):
        """Jobs with full stitched positive/negative so the UI can show & edit them.

        Optional ``count`` pads jobs.yaml to at least N (from Generate “Jobs” field)
        and returns only the first N cards (j01..jN). ``round`` selects a round
        tab: 0 = jobs.yaml, 1+ = data/rounds/round_XX.yaml (falls back to the
        round-0 cards when that tab hasn't been evolved yet).
        """
        from prompt_factory.queue.jobs import ensure_jobs_count
        from prompt_factory.queue.rounds import round_jobs_path

        c = cfg()
        path = round_jobs_path(c["_root"], max(0, int(round)))
        tab_exists = path.is_file()
        if not tab_exists:
            path = Path(c["_root"]) / "data" / "jobs.yaml"
        n = None
        if count is not None:
            n = max(1, min(int(count), 64))
            jobs = ensure_jobs_count(path, n)
            jobs = jobs[:n]
        else:
            try:
                jobs = load_jobs(path)
            except FileNotFoundError:
                jobs = ensure_jobs_count(path, int((c.get("batch") or {}).get("jobs_per_round", 10)))
        pack = {}
        try:
            pack = load_pack(c["paths"]["character_file"])
        except Exception:
            pass
        limits = c.get("ai_limits") or {}
        max_loras = int(limits.get("max_loras", 2))
        max_emb = int(limits.get("max_embeddings", 1))
        enriched = []
        for j in jobs:
            j = dict(j)
            mut = MutableFields.from_dict(j.get("mutable") or {})
            ai_extras = [
                AiExtra(
                    kind=str(e.get("kind", "lora")),
                    rel_path=str(e.get("rel_path") or e.get("comfy_ref") or ""),
                    weight=float(e.get("weight") or e.get("default_weight") or 0.7),
                    name=str(e.get("name") or ""),
                )
                for e in (j.get("ai_extras") or [])
                if e.get("rel_path") or e.get("comfy_ref")
            ]
            try:
                stitched = stitch_prompt(
                    pack,
                    mut,
                    ai_extras=ai_extras,
                    max_loras=max_loras,
                    max_embeddings=max_emb,
                )
                j["positive_stitched"] = stitched.positive
                j["negative_stitched"] = stitched.negative
            except Exception as e:
                j["positive_stitched"] = ""
                j["negative_stitched"] = ""
                j["stitch_error"] = str(e)
            # Effective prompt shown in UI: override if set, else stitched
            j["positive"] = (
                str(j.get("positive_override") or "").strip() or j.get("positive_stitched") or ""
            )
            j["negative"] = (
                str(j.get("negative_override") or "").strip() or j.get("negative_stitched") or ""
            )
            enriched.append(j)
        return {"jobs": enriched, "round": max(0, int(round)), "tab_exists": tab_exists}

    @app.put("/api/jobs")
    def put_jobs(body: JobsBody):
        """Save jobs (incl. overrides) to the given round tab's file."""
        from prompt_factory.queue.rounds import round_jobs_path

        c = cfg()
        path = round_jobs_path(c["_root"], max(0, int(body.round or 0)))
        path.parent.mkdir(parents=True, exist_ok=True)
        # Preserve structure; keep override fields when non-empty
        cleaned = []
        for i, j in enumerate(body.jobs):
            j = dict(j)
            # Drop ephemeral stitched previews from client if re-posted
            j.pop("positive_stitched", None)
            j.pop("negative_stitched", None)
            j.pop("stitch_error", None)
            j["id"] = f"j{i + 1:02d}"
            # positive/negative from UI → store as overrides when provided
            if "positive" in j and j.get("positive") is not None:
                pos = str(j.pop("positive") or "").strip()
                if pos:
                    j["positive_override"] = pos
                elif "positive_override" in j and not str(j.get("positive_override") or "").strip():
                    j.pop("positive_override", None)
            if "negative" in j and j.get("negative") is not None:
                neg = str(j.pop("negative") or "").strip()
                if neg:
                    j["negative_override"] = neg
                elif "negative_override" in j and not str(j.get("negative_override") or "").strip():
                    j.pop("negative_override", None)
            cleaned.append(j)
        # Keep any extra jobs beyond the UI count (user may lower Jobs then raise it)
        try:
            existing = load_jobs(path)
        except FileNotFoundError:
            existing = []
        if len(existing) > len(cleaned):
            for i, j in enumerate(existing[len(cleaned) :], start=len(cleaned)):
                j = dict(j)
                j["id"] = f"j{i + 1:02d}"
                cleaned.append(j)
        save_jobs(path, cleaned)
        return {"ok": True, "count": len(cleaned)}

    def cfg_for_instance(iid: str | None) -> dict:
        """Config with paths.comfy_url aimed at ONE render box.

        This is how a tab lists its own box's models: everything downstream
        already reads comfy_url, so swapping just that key re-points the whole
        lookup without touching the 94 call sites.
        """
        import copy

        c = cfg()
        if not iid:
            # A COPY even with no box chosen. Callers mutate what they get back
            # (per-run face-redraw overrides, for one), and handing out the live
            # config let a The Mountain run's face prompt leak into every
            # later Quick Conjure / storyboard run in the same process.
            return copy.deepcopy(c)

        from prompt_factory import instances as _inst

        inst = _inst.by_id(c, iid)
        if not inst or not inst.get("url"):
            return copy.deepcopy(c)   # unknown box: still never the live object
        c2 = copy.deepcopy(c)
        c2.setdefault("paths", {})["comfy_url"] = inst["url"]
        if inst.get("paid"):
            c2["_paid"] = True          # this job uses nothing of this PC, and costs money
        return c2

    # Saved copies of the model and LoRA lists (see prompt_factory/list_cache.py): served at once,
    # re-read in the background, kept on disk so a Forge restart does not lose them.
    from prompt_factory.list_cache import ListCache as _ListCache

    _LISTS = _ListCache(ROOT / "data" / "list_cache", max_age=30)

    def _generation_compute(filter: str = "illustrious", instance: str = ""):
        """Current generation settings + profile-filtered model list."""
        from prompt_factory.generation_settings import list_checkpoints

        c = cfg_for_instance(instance)
        mode = (filter or "illustrious").lower()
        allowed = (
            "illustrious",
            "anima",
            "fluxkrea2",
            "flux",
            "krea2",
            "all",
        )
        if mode not in allowed:
            mode = "illustrious"
        data = list_checkpoints(c, filter_mode=mode)
        # The selected checkpoint's REAL architecture, sniffed from the file.
        # The UI trusts this over the saved image_profile, so the model list
        # can never disagree with the model that's actually selected.
        try:
            from prompt_factory.generation_settings import detect_arch

            _cur = str((c.get("generation") or {}).get("checkpoint") or "")
            data["detected_profile"] = detect_arch(c, _cur) if _cur else None
            data["arch_by_name"] = {
                n: detect_arch(c, n) for n in (data.get("checkpoints") or [])[:600]
            }
        except Exception:
            data["detected_profile"] = None
        batch = c.get("batch") or {}
        data["batch"] = {
            "jobs_per_round": int(batch.get("jobs_per_round", 10)),
            "images_per_job": int(batch.get("images_per_job", 4)),
            "multi_gen": bool(batch.get("multi_gen", False)),
        }
        # Friendly display names from the Registry (real filename stays the value)
        try:
            from prompt_factory import model_names

            data["friendly_names"] = model_names.get_map()
        except Exception:
            data["friendly_names"] = {}
        if c.get("_paid"):
            from prompt_factory.civitai_box import added as _added

            data["friendly_names"] = {
                **{n: r["title"] for n, r in _added.rows()["diffusion_models"].items()}, **data["friendly_names"]}
        return data

    @app.get("/api/generation")
    def api_generation(filter: str = "illustrious", instance: str = "", refresh: int = 0):
        """The model list and settings. A saved copy answers at once; a real re-read happens behind it.
        ?refresh=1 waits for the re-read (and still falls back to the saved copy if the box is down)."""
        return _LISTS.get(
            f"generation|{(filter or '').lower()}|{instance}",
            lambda: _generation_compute(filter, instance),
            fresh=bool(refresh),
        )

    def _load_illustrious_lora_manifest() -> dict[str, Any]:
        path = ROOT / "manifests" / "loras_illustrious.json"
        if not path.is_file():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    @app.get("/api/loras/illustrious")
    def api_loras_illustrious(q: str = "", limit: int = 0):
        """
        Illustrious LoRA dropdown catalog:
        - All local files from manifests/loras_illustrious.json (or live disk scan fallback)
        - Essential locked-stack download links
        - DB assets merged for triggers / base_stack flags
        """
        c = cfg()
        manifest = _load_illustrious_lora_manifest()
        items = list(manifest.get("items") or [])
        essential = list(manifest.get("essential_items") or [])

        # Live-merge DB for is_base_stack / triggers
        db_by_stem: dict[str, dict] = {}
        try:
            conn = ensure_db(db_path(c), c.get("asset_categories"))
            rows = conn.execute(
                """
                SELECT id, name, rel_path, abs_path, comfy_ref, default_weight,
                       triggers, base_model, is_base_stack
                FROM assets
                WHERE kind='lora' AND active=1
                  AND (
                    lower(coalesce(base_model,'')) LIKE '%illustrious%'
                    OR lower(coalesce(rel_path,'')) LIKE '%illustrious%'
                    OR lower(coalesce(abs_path,'')) LIKE '%illustrious%'
                    OR lower(coalesce(comfy_ref,'')) LIKE '%illustrious%'
                  )
                """
            ).fetchall()
            conn.close()
            for r in rows:
                d = dict(r) if not isinstance(r, dict) else r
                stem = str(d.get("name") or Path(str(d.get("comfy_ref") or "")).stem).lower()
                db_by_stem[stem] = d
        except Exception:
            pass

        locked_names = {
            "anime_detailer",
            "hyperrealistic_illustrious",
            "eye_focus_illus",
            "eye_focus",
        }
        catalog: list[dict[str, Any]] = []
        qn = (q or "").strip().lower()
        for it in items:
            name = it.get("name") or Path(str(it.get("filename") or "")).stem
            stem = str(name).lower()
            if qn and qn not in stem and qn not in str(it.get("filename") or "").lower():
                continue
            # Skip inventory rows with no download URL (hash-miss stripped / incomplete)
            is_locked_fn = stem in locked_names or any(
                k in stem
                for k in (
                    "anime_detailer",
                    "hyperrealistic_illustrious",
                    "eye_focus_illus",
                )
            )
            if not it.get("url") and not it.get("essential") and not is_locked_fn:
                continue
            db = db_by_stem.get(stem) or {}
            is_locked = bool(
                it.get("essential")
                or db.get("is_base_stack")
                or is_locked_fn
            )
            catalog.append(
                {
                    "name": name,
                    "filename": it.get("filename"),
                    "comfy_ref": it.get("comfy_ref") or db.get("comfy_ref"),
                    "abs_path": it.get("abs_path") or db.get("abs_path"),
                    "rel_path": it.get("rel_path") or db.get("rel_path"),
                    "size_mb": it.get("size_mb"),
                    "installed": bool(it.get("installed", True)),
                    "selectable": not is_locked,  # locked stack always-on; don't double-pick
                    "essential": is_locked,
                    "is_base_stack": bool(db.get("is_base_stack") or is_locked),
                    "url": it.get("url"),
                    "page": it.get("page"),
                    "triggers": db.get("triggers") or it.get("trained_words"),
                    "source": it.get("source") or "local",
                }
            )
        # DB-only assets not in local scan
        seen = {str(c.get("name") or "").lower() for c in catalog}
        for stem, db in db_by_stem.items():
            if stem in seen:
                continue
            name = db.get("name") or stem
            if qn and qn not in str(name).lower():
                continue
            catalog.append(
                {
                    "name": name,
                    "filename": Path(str(db.get("comfy_ref") or db.get("rel_path") or name)).name,
                    "comfy_ref": db.get("comfy_ref"),
                    "abs_path": db.get("abs_path"),
                    "rel_path": db.get("rel_path"),
                    "size_mb": None,
                    "installed": True,
                    "selectable": not bool(db.get("is_base_stack")),
                    "essential": bool(db.get("is_base_stack")),
                    "is_base_stack": bool(db.get("is_base_stack")),
                    "url": None,
                    "page": None,
                    "triggers": db.get("triggers"),
                    "source": "db",
                }
            )
        catalog.sort(key=lambda x: (not x.get("essential"), str(x.get("name") or "").lower()))
        if limit and limit > 0:
            catalog = catalog[:limit]
        return {
            "essential": essential,
            "catalog": catalog,
            "count": len(catalog),
            "locked": [e for e in essential],
            "max_loras": int((c.get("ai_limits") or {}).get("max_loras", 2)),
            "manifest_fetched_at": manifest.get("fetched_at"),
            "subdir": "loras/illustrious",
        }

    def _lora_families(ref: str) -> set:
        """Infer model families from a lora path/filename (Swarm's folder is flat,
        so the filename is the only signal). A lora may hit several families."""
        import re as _re

        from prompt_factory import lora_upload as _lu
        from prompt_factory.civitai_box import added as _added

        _saved = _lu.family_override(ref)      # set at upload (or by hand): beats guessing from the name
        if _saved:
            return _saved
        if _added.get("loras", ref):
            return {"krea2"}                   # added with a CivitAI link
        s = ref.lower()
        fams: set = set()
        if _re.search(r"ltx|wan[_-]?2|hunyuan|svd|animatediff", s):
            fams.add("video")
        if _re.search(r"anima(?![a-z])|qwen", s):
            fams.add("anima")
        if _re.search(r"z[_-]?image", s):
            fams.add("zimage")
        if _re.search(r"flux", s):
            fams.add("flux")
        if _re.search(r"illustrious|illust|ilxl|noob|pony|sdxl|\bxl\b|[_-]il(?:[_.\-\s)]|$)|\bil\b", s):
            fams.add("sdxl")
        return fams

    def _loras_local_compute(profile: str = "", instance: str = ""):
        """
        The Generate-tab dropdown source of truth: the IMAGE COMFY BACKEND's own
        loadable-lora list (object_info/LoraLoader) — i.e. the SwarmUI Models/Lora
        folder plus any extra mounted paths. One library, no second copy.
        Falls back to a disk scan of the Swarm folder if the backend is down.
        Filtered by name-inferred family vs the given image profile.
        """
        import os as _os

        c = cfg_for_instance(instance)
        prof = (profile or "").strip().lower()

        refs: list[str] = []
        source = "backend"
        comfy_url = str((c.get("paths") or {}).get("comfy_url") or "http://127.0.0.1:7823")
        try:
            import requests as _rq

            if c.get("_paid"):
                from prompt_factory.civitai_box import book as _book

                refs = _book.names("loras", c)
            else:
                r = _rq.get(comfy_url.rstrip("/") + "/object_info/LoraLoader", timeout=8)
                r.raise_for_status()
                refs = list(
                    r.json()["LoraLoader"]["input"]["required"]["lora_name"][0] or []
                )
        except Exception:
            source = "disk"
            # Fallback: scan the Swarm lora folder + PF's own
            scan_roots = [
                *(r / "Lora" for r in _swarm_roots()),
                Path(str((c.get("paths") or {}).get("models_root") or "models")) / "loras",
            ]
            for root in scan_roots:
                if not root.is_dir():
                    continue
                for dirpath, _dirs, files in _os.walk(root):
                    for fn in files:
                        if fn.lower().endswith((".safetensors", ".pt", ".ckpt", ".gguf")):
                            refs.append(
                                str((Path(dirpath) / fn).relative_to(root)).replace("\\", "/")
                            )
        refs = sorted(set(refs), key=str.lower)

        # DB merge for base-stack flags / weights (informational)
        db_by_stem: dict[str, dict] = {}
        try:
            conn = ensure_db(db_path(c), c.get("asset_categories"))
            for r in conn.execute(
                "SELECT name, comfy_ref, triggers, is_base_stack, default_weight "
                "FROM assets WHERE kind='lora' AND active=1"
            ).fetchall():
                d = dict(r) if not isinstance(r, dict) else r
                db_by_stem[str(d.get("name") or "").lower()] = d
            conn.close()
        except Exception:
            pass

        from prompt_factory.civitai_box import added as _added

        found: list[dict] = []
        for ref in refs:
            stem = Path(ref).stem
            # Hard-baked always-on loras are invisible to the user — the anima
            # graph injects TURBO itself; listing it would invite double-adds.
            if "turbo_for_anima" in ref.lower():
                continue
            fams = _lora_families(ref)
            is_video = "video" in fams
            if prof in ("anima", "qwen", "qwen-image"):
                compatible = (not is_video) and ("anima" in fams)
            elif prof in ("illustrious", "sdxl", "pony", "noobai"):
                # unknown-family loras default to the SDXL bucket — that's the
                # dominant family in this library
                compatible = (not is_video) and ("sdxl" in fams or not fams)
            elif prof == "flux":
                compatible = (not is_video) and ("flux" in fams)
            else:
                compatible = not is_video
            db = db_by_stem.get(stem.lower()) or {}
            found.append(
                {
                    "name": stem,
                    "filename": Path(ref).name,
                    "family": "+".join(sorted(fams)) if fams else "unknown",
                    "comfy_ref": ref,
                    "is_base_stack": bool(db.get("is_base_stack")),
                    "triggers": db.get("triggers") or ", ".join((_added.get("loras", ref) or {}).get("words") or []) or None,
                    "default_weight": 1.0,
                    "compatible": compatible,
                    "video": is_video,
                }
            )
        found.sort(key=lambda x: (not x["compatible"], x["name"].lower()))
        compat = [f for f in found if f["compatible"]]
        return {
            "profile": prof or None,
            "source": source,
            "loras": found,
            "compatible": compat,
            "count_total": len(found),
            "count_compatible": len(compat),
            "max_loras": int((c.get("ai_limits") or {}).get("max_loras", 2)),
        }

    @app.get("/api/loras/local")
    def api_loras_local(profile: str = "", instance: str = "", refresh: int = 0):
        """The LoRA list for one box. A saved copy answers at once; a real re-read happens behind it."""
        is_local = (instance or "") in ("", "local")

        def good(new, old):
            # The disk fallback lists THIS machine's folders. For a remote box that is the wrong
            # list, so it may never replace (or become) the saved copy of a remote box.
            return (new or {}).get("source") == "backend" or (old is None and is_local)

        return _LISTS.get(
            f"loras|{(profile or '').lower()}|{instance}",
            lambda: _loras_local_compute(profile, instance),
            valid=good,
            fresh=bool(refresh),
        )

    @app.put("/api/generation")
    def api_generation_put(body: GenerationUpdate):
        """Set generation.checkpoint (and optional sampler/batch fields) in config.yaml."""
        from prompt_factory.generation_settings import set_generation_in_yaml

        _LISTS.drop("generation|")      # the saved lists carry the CURRENT model: do not serve the old one

        c = cfg()
        updates = body.model_dump(exclude_none=True)
        updates.pop("persist", None)
        if not updates:
            raise HTTPException(400, "no fields to update")
        batch_updates = {}
        for k in ("jobs_per_round", "images_per_job"):
            if k in updates:
                batch_updates[k] = int(updates.pop(k))
        path = c.get("_config_path") or (Path(c["_root"]) / "config.yaml")
        gen = {**(c.get("generation") or {})}
        batch = {**(c.get("batch") or {})}
        if body.persist:
            if updates:
                gen = set_generation_in_yaml(path, updates)
            if batch_updates:
                import yaml as _yaml

                text = Path(path).read_text(encoding="utf-8")
                data = _yaml.safe_load(text) or {}
                b = data.setdefault("batch", {})
                b.update(batch_updates)
                data["batch"] = b
                Path(path).write_text(
                    _yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
                    encoding="utf-8",
                )
                batch = b
        else:
            gen = {**gen, **updates}
            batch = {**batch, **batch_updates}
        return {
            "ok": True,
            "generation": gen,
            "batch": {
                "jobs_per_round": int(batch.get("jobs_per_round", 10)),
                "images_per_job": int(batch.get("images_per_job", 4)),
            },
            "persisted": bool(body.persist),
        }

    @app.get("/api/gen/progress")
    def api_gen_progress(instance: str = ""):
        """Near real-time generation board (overall + current job).

        Each render box has its own board. Ask for one by name, or omit
        `instance` and get whichever box is actually rendering — so the tab
        keeps showing live progress without the caller tracking boxes.
        """
        from prompt_factory.gen_progress import GenState, all_boards, board_for

        if not _scope.is_owner():
            lane = _my_running_lane()
            if lane is None:
                return GenState().to_dict()
            d = board_for(lane).snapshot()
            for k in ("log_lines", "finished_images", "errors"):
                d[k] = []
            for k in ("message", "summary", "run_id", "last_error"):
                d[k] = None
            d["finished_count"] = 0
            return d
        from prompt_factory import live as _live

        boards = all_boards()
        lane = instance or next((k for k, b in boards.items() if b.is_running()), "")
        d = board_for(lane).snapshot()
        if d.get("is_running"):
            d["job_pct"] = _live.percent_for(lane)
        return d

    @app.get("/api/gen/live")
    def api_gen_live():
        """Every picture that is being made now: size, percent, and the number
        of its newest half-done picture (seq, 0 = none yet)."""
        from prompt_factory import live as _live

        rows = _live.rows()
        if rows and not _scope.is_owner():
            with _vidq_lock:
                mine = {j["id"] for j in _vidq if j["status"] == "running" and _mine(j)}
            rows = [r for r in rows if r["id"] in mine]
        return {"items": rows}

    @app.get("/api/gen/live/picture")
    def api_gen_live_picture(id: str, seq: int = 0):  # noqa: A002
        """The newest half-done picture of one running job."""
        from fastapi.responses import Response

        from prompt_factory import live as _live

        if not _scope.is_owner():
            with _vidq_lock:
                if not any(j["id"] == id and _mine(j) for j in _vidq):
                    raise HTTPException(404, "no picture yet")
        blob, mime = _live.frame(id)
        if not blob:
            raise HTTPException(404, "no picture yet")
        return Response(content=blob, media_type=mime, headers={"Cache-Control": "no-store"})

    @app.get("/api/gen/progress/lanes")
    def api_gen_progress_lanes():
        """One board per render box, so the UI can show a live line above EACH
        busy queue instead of only the first one it finds."""
        from prompt_factory.gen_progress import all_boards

        from prompt_factory import instances as _inst
        from prompt_factory.box_state import base_id as _base_id

        c = cfg()
        default_id = _inst.default_instance(c)["id"]
        if not _scope.is_owner():
            return {"lanes": {}, "default": default_id}
        out: dict[str, Any] = {}
        for lane, board in all_boards().items():
            # "" is the default box's board — name it so the UI can match it
            # against the lane on each job. The CivitAI box has one board per
            # job at once; on the page it is one box.
            name = _base_id(lane or default_id)
            if (out.get(name) or {}).get("running"):
                continue
            snap = board.snapshot()
            out[name] = {
                "status": snap.get("status"),
                "running": board.is_running(),
                "total_images": snap.get("total_images"),
                "completed_images": snap.get("completed_images"),
                "phase": snap.get("phase"),
                "phase_text": snap.get("phase_text"),
            }
        return {"lanes": out, "default": default_id}

    @app.get("/api/gen/preview")
    def api_gen_preview(seq: int | None = None, instance: str = ""):
        """Latest live latent preview JPEG/PNG for the in-progress pane.

        Poll progress for ``preview_seq``; when it changes, load this URL so the
        UI streams frames without embedding multi‑MB base64 in JSON.
        """
        from fastapi.responses import Response

        from prompt_factory.gen_progress import BOARD, all_boards, board_for

        if not _scope.is_owner():
            lane = _my_running_lane()
            if lane is None:
                raise HTTPException(404, "no preview yet")
            BOARD = board_for(lane)   # their own lane's board
        elif instance:
            BOARD = board_for(instance)
        else:                         # the same board /api/gen/progress shows
            BOARD = next((b for b in all_boards().values() if b.is_running()), BOARD)
        blob, mime = BOARD.get_preview_bytes()
        if not blob:
            raise HTTPException(404, "no preview yet")
        return Response(
            content=blob,
            media_type=mime or "image/jpeg",
            headers={
                "Cache-Control": "no-store, no-cache, must-revalidate",
                "X-Preview-Seq": str(BOARD.snapshot().get("preview_seq") or 0),
            },
        )

    @app.get("/api/face-redraw")
    def api_face_redraw_get():
        """Face redraw settings + detector/checkpoint catalogs."""
        from prompt_factory.detail.face_redraw import (
            list_face_detectors,
            load_face_redraw_state,
        )
        from prompt_factory.generation_settings import list_checkpoints

        c = cfg()
        state = load_face_redraw_state(c)
        detectors = list_face_detectors(c)
        # Prefer face-named first already; include all for dropdown
        ck = list_checkpoints(c, filter_mode="all")
        return {
            "state": state,
            "detectors": detectors,
            "checkpoints": ck.get("checkpoints") or [],
            "current_checkpoint": (c.get("generation") or {}).get("checkpoint"),
        }

    @app.put("/api/face-redraw")
    def api_face_redraw_put(body: FaceRedrawBody):
        from prompt_factory.detail.face_redraw import save_face_redraw_state

        c = cfg()
        state = save_face_redraw_state(c, body.model_dump())
        return {"ok": True, "state": state}

    @app.post("/api/gen/finished/remove")
    def api_gen_finished_remove(body: FinishedPaneBody):
        """Remove one image from the finished preview pane."""
        from prompt_factory.gen_progress import BOARD

        key = (body.rel_path or body.path or "").strip()
        ok = BOARD.remove_finished(
            rel_path=key or None,
            path=body.path,
            index=body.index,
        )
        deleted = None
        if body.delete_file and key:
            try:
                deleted = gallery_svc.delete_gallery_items(cfg(), [key])
            except Exception as e:
                deleted = {"ok": False, "error": str(e)}
        return {
            "ok": ok,
            "progress": BOARD.snapshot(),
            "deleted": deleted,
        }

    @app.post("/api/gen/finished/clear")
    def api_gen_finished_clear():
        """Clear finished preview pane (files stay on disk)."""
        from prompt_factory.gen_progress import BOARD

        n = BOARD.clear_finished()
        return {"ok": True, "cleared": n, "progress": BOARD.snapshot()}

    @app.get("/api/push/stream")
    async def api_push_stream(request: Request, since: int = -1):
        """Server-Sent Events: "queue" and "picture" the moment they change, for
        every box. Clients read the data they need once per event instead of
        polling. Async on purpose: an open stream holds no worker thread.
        See prompt_factory/push.py."""
        from fastapi.responses import StreamingResponse

        from prompt_factory import push as _push

        last_id = str(request.headers.get("last-event-id") or "")
        if since < 0 and last_id.isdigit():
            since = int(last_id)
        return StreamingResponse(
            _push.stream(request.is_disconnected, since=since),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/gen/progress/stream")
    def api_gen_progress_stream():
        import json
        import time as _time

        from fastapi.responses import StreamingResponse

        from prompt_factory.gen_progress import BOARD

        def gen():
            last = ""
            while True:
                snap = BOARD.snapshot()
                payload = json.dumps(snap, ensure_ascii=False)
                if payload != last:
                    yield f"data: {payload}\n\n"
                    last = payload
                if snap.get("status") in ("done", "failed", "cancelled", "idle") and snap.get(
                    "finished_at"
                ):
                    # one last idle-friendly tick then end
                    yield f"data: {payload}\n\n"
                    break
                _time.sleep(0.4)

        return StreamingResponse(gen(), media_type="text/event-stream")

    def _cancel_audit(source: str, request: Request | None = None) -> None:
        """Forensic log: every cancel gets a timestamped line. If a phantom
        cancel ever happens again, this file proves bug vs cat."""
        try:
            import time as _t

            line = (
                f"{_t.strftime('%Y-%m-%d %H:%M:%S')} {source}"
                f" client={request.client.host if request and request.client else '?'}\n"
            )
            p = Path(__file__).resolve().parents[2] / "data" / "cancel_audit.log"
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "a", encoding="utf-8") as f:
                f.write(line)
        except Exception:
            pass

    def _flag_running_boards(*, interrupt: bool) -> list[str]:
        """Flag EVERY render box's board that is running right now (and optionally interrupt that box's engine).

        Cancel used to flag only the DEFAULT board. The queue runs each job on its box's OWN board (the lane is the
        box's name, e.g. "local"), so the run never saw the flag. The engine interrupt killed the image in flight,
        then the run simply started the next image of the same job: Cancel looked dead unless it was pressed on the
        very last image."""
        from prompt_factory.comfy.client import ComfyClient as _CC
        from prompt_factory.gen_progress import all_boards

        hit: list[str] = []
        for lane, b in all_boards().items():
            try:
                if not lane or not b.is_running():
                    continue
                b.request_cancel()
                hit.append(lane)
                if interrupt:
                    _url = (cfg_for_instance(lane).get("paths") or {}).get("comfy_url")
                    _CC(_url or "http://127.0.0.1:8188").interrupt()
            except Exception:       # noqa: BLE001
                pass                # one box being away must never stop the others from being cancelled
        return hit

    @app.post("/api/gen/cancel")
    def api_gen_cancel(request: Request):
        from prompt_factory.comfy.client import ComfyClient
        from prompt_factory.gen_progress import BOARD

        _cancel_audit("gen/cancel", request)
        BOARD.request_cancel()
        try:
            c = cfg()
            ComfyClient(c["paths"].get("comfy_url", "http://127.0.0.1:8188")).interrupt()
        except Exception:
            pass
        _flag_running_boards(interrupt=True)
        return {"ok": True, "progress": BOARD.snapshot()}

    @app.post("/api/gen/cancel-all")
    def api_gen_cancel_all(request: Request):
        """Stop everything: tell PF's run loop to stop queuing, CLEAR the
        Comfy pending queue, then interrupt the job currently executing."""
        import requests as _rq

        from prompt_factory.gen_progress import BOARD

        _cancel_audit("gen/cancel-all", request)
        c = cfg()
        url = str((c.get("paths") or {}).get("comfy_url") or "http://127.0.0.1:8188").rstrip("/")
        BOARD.request_cancel()  # run loop stops between images/rounds
        _flag_running_boards(interrupt=False)   # the boxes' own boards too (the engines are interrupted below)

        pending = 0
        try:
            q = _rq.get(url + "/queue", timeout=5).json()
            pending = len(q.get("queue_pending") or [])
        except Exception:
            pass
        cleared = interrupted = False
        try:  # drop everything not yet started
            cleared = _rq.post(url + "/queue", json={"clear": True}, timeout=10).status_code < 400
        except Exception:
            pass
        try:  # kill the one in flight
            interrupted = _rq.post(url + "/interrupt", timeout=10).status_code < 400
        except Exception:
            pass
        # Interrupt EVERY box, not just the default one.
        #
        # This used to talk only to paths.comfy_url. A job running on another
        # render box kept going, and once a run is split across boxes that is
        # most of the work still rendering after you pressed Cancel all.
        from prompt_factory import instances as _inst_ca

        for _b in _inst_ca.load(c):
            _u = str(_b.get("url") or "").rstrip("/")
            if not _u or _u == url:
                continue
            for _path, _payload in (("/queue", {"clear": True}), ("/interrupt", None)):
                try:
                    _rq.post(_u + _path, json=_payload, timeout=8)
                except Exception:       # noqa: BLE001
                    pass                # a box that is away has nothing to stop

        # Clear the FORGE's own line too.
        #
        # Cancel all only ever emptied ComfyUI's queue and set the run loop's
        # stop flag. Every row waiting in the Forge's line stayed, so the next
        # one simply started — which looks exactly like "Cancel all does
        # nothing". The running row was worse: no endpoint could ever move it
        # off "running", so the line stayed blocked by a job whose GPU work
        # had already been interrupted.
        rows_cancelled = 0
        running_ids: list[str] = []
        try:
            with _vidq_lock:
                for j in _vidq:
                    if j.get("status") == "queued":
                        j["status"] = "cancelled"
                        j["finished"] = time.time()
                        rows_cancelled += 1
                    elif j.get("status") == "running":
                        # Its GPU work was just interrupted; free the line.
                        # The worker's own finally writes a terminal status,
                        # and "cancelled" is what it should end up as.
                        j["status"] = "cancelled"
                        j["finished"] = time.time()
                        j["error"] = "cancelled by Cancel all"
                        running_ids.append(j.get("id") or "?")
                        rows_cancelled += 1
                _vidq_save_locked()
        except Exception:               # noqa: BLE001
            pass

        try:
            BOARD.log(
                f"CANCEL ALL — cleared {pending if cleared else 0} queued on the box, "
                f"{rows_cancelled} row(s) off the Forge line, "
                f"interrupted current: {interrupted}"
            )
        except Exception:
            pass
        return {
            "ok": True,
            "pending_cleared": pending if cleared else 0,
            "cleared": cleared,
            "interrupted": interrupted,
            "rows_cancelled": rows_cancelled,
            "running_stopped": running_ids,
            "progress": BOARD.snapshot(),
        }

    def _execute_img(
        body: RunBody, jobs_path_override: str | None = None,
        instance: str | None = None, turn: Any = None,
    ) -> dict:
        """One full image run (rounds, transmute fallback, redraws). Called by
        the shared queue worker. ``jobs_path_override`` points at the per-job
        SNAPSHOT taken at queue time, so prompts edited/transmuted after
        queueing never leak into an already-queued job. ``turn``: when it may
        use ComfyUI (queue/ahead.py)."""
        import threading

        import copy

        from prompt_factory.gen_progress import BOARD
        from prompt_factory.queue.jobs import ensure_jobs_count

        # Render on the box this job was assigned to, not the default one.
        c = copy.deepcopy(cfg_for_instance(instance))
        # Per-run face repaint: overrides the saved Detail setting for THIS run
        # only. The state file on disk is never written.
        _fr = getattr(body, "face_redraw", None)
        _fs = getattr(body, "face_strength", None)
        _fp = getattr(body, "face_prompt", None)
        _fck = getattr(body, "face_checkpoint", None)
        if _fr is not None:
            # The tab's toggle is on (or off) EXPLICITLY, so the tab's boxes
            # ARE the settings. Blank prompt = no extra prompt; blank model =
            # same as the image model. Nothing inherits from the Detail tab's
            # saved file — that inheritance is how a stale "(blue eyes):1.4"
            # saved months ago repainted every Quick Conjure face blue.
            ov: dict = {
                "enabled": bool(_fr),
                "extra_prompt": str(_fp or "").strip(),
                "checkpoint": str(_fck or "").strip(),
            }
            if _fs is not None:
                ov["denoise"] = float(_fs)
            c.setdefault("detail", {})["face_redraw_override"] = ov
        elif _fs is not None or _fp is not None or _fck is not None:
            ov = {}
            if _fs is not None:
                ov["denoise"] = float(_fs)
            if _fp is not None and str(_fp).strip():
                ov["extra_prompt"] = str(_fp).strip()
            if _fck is not None and str(_fck).strip():
                ov["checkpoint"] = str(_fck).strip()
            c.setdefault("detail", {})["face_redraw_override"] = ov
        jobs = (
            Path(jobs_path_override)
            if jobs_path_override
            else Path(c["_root"]) / "data" / "jobs.yaml"
        )
        run_id = (body.run_id or "").strip() or None
        ckpt = (body.checkpoint or "").strip() or None
        extras = [x for x in (body.extra_lora_names or []) if str(x).strip()]
        img_prof = (body.image_profile or "").strip() or None

        # Self-heal Comfy port before queueing (persist if we found a new live port).
        # Never for the CivitAI box: its address must not become this PC's engine.
        try:
            from prompt_factory.comfy.discover import ensure_comfy_url

            # (Made ready while ComfyUI draws: it is there, and a slow answer
            # must not look like "it moved to another port".)
            heal = {} if c.get("_paid") or (turn is not None and turn.waiting) else ensure_comfy_url(c, persist=True)
            if heal.get("url"):
                c.setdefault("paths", {})["comfy_url"] = heal["url"]
        except Exception:
            pass

        # Apply UI overrides into a deep-copied cfg for this run
        gen = dict(c.get("generation") or {})
        batch = dict(c.get("batch") or {})
        if ckpt:
            gen["checkpoint"] = ckpt
        if img_prof:
            gen["image_profile"] = img_prof
        if body.width is not None:
            gen["width"] = max(64, min(int(body.width), 4096))
        if body.height is not None:
            gen["height"] = max(64, min(int(body.height), 4096))
        if body.steps is not None:
            gen["steps"] = max(1, min(int(body.steps), 150))
        if body.cfg is not None:
            gen["cfg"] = float(body.cfg)
        for _k in ("sampler_name", "scheduler"):
            _v = str(getattr(body, _k, None) or "").strip()
            if _v and re.fullmatch(r"[A-Za-z0-9_.\-]{1,64}", _v):
                gen[_k] = _v
        _i2i = (getattr(body, "init_image", None) or "").strip()
        if _i2i:
            gen["init_image"] = _i2i
            _dn = getattr(body, "denoise", None)
            gen["denoise"] = float(_dn) if _dn is not None else 0.6
        else:
            gen.pop("init_image", None)
        gen["civitai_mode"] = _clean_mode(getattr(body, "civitai", None))
        if body.jobs_per_round is not None:
            batch["jobs_per_round"] = max(1, min(int(body.jobs_per_round), 64))
        if body.images_per_job is not None:
            batch["images_per_job"] = max(1, min(int(body.images_per_job), 32))
        if body.multi_gen is not None:
            batch["multi_gen"] = bool(body.multi_gen)
            if batch["multi_gen"]:
                # Cap images/job at 10 when multi-gen is on
                batch["images_per_job"] = max(
                    1, min(int(batch.get("images_per_job", 4)), 10)
                )
        c["generation"] = gen
        c["batch"] = batch

        # Persist defaults so next open of UI keeps last values
        if body.persist_settings and not c.get("_paid"):
            try:
                from prompt_factory.generation_settings import set_generation_in_yaml
                import yaml as _yaml

                path = c.get("_config_path") or (Path(c["_root"]) / "config.yaml")
                gen_persist = {
                    k: gen[k]
                    for k in (
                        "checkpoint",
                        "image_profile",
                        "width",
                        "height",
                        "steps",
                        "cfg",
                    )
                    if k in gen and gen[k] is not None
                }
                if gen_persist:
                    set_generation_in_yaml(path, gen_persist)
                text = Path(path).read_text(encoding="utf-8")
                data = _yaml.safe_load(text) or {}
                data.setdefault("batch", {}).update(
                    {
                        "jobs_per_round": int(batch.get("jobs_per_round", 10)),
                        "images_per_job": int(batch.get("images_per_job", 4)),
                        "multi_gen": bool(batch.get("multi_gen", False)),
                    }
                )
                Path(path).write_text(
                    _yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
                    encoding="utf-8",
                )
            except Exception:
                pass

        n_jobs = max(1, min(int(batch.get("jobs_per_round", 10)), 64))
        n_imgs = max(1, min(int(batch.get("images_per_job", 4)), 32))
        if batch.get("multi_gen"):
            n_imgs = min(n_imgs, 10)
        n_rounds = max(1, int(body.rounds or 1))
        # Pad jobs.yaml so generate always has j01..jN (not only evolve)
        try:
            ensure_jobs_count(jobs, n_jobs)
        except Exception:
            pass
        total_images = n_jobs * n_imgs * n_rounds
        # Fresh auto run_id → do not resume/skip from prior partial runs
        resume_run = bool((body.run_id or "").strip())

        def _run() -> dict:
            # Always go through run_rounds so 1-round and N-round share the same
            # plan logging / evolve-between path (evolve only when N>1 and checked).
            from prompt_factory.queue.runner import run_rounds

            reports = run_rounds(
                c,
                jobs_path=jobs,
                start_round=int(body.round or 0),
                num_rounds=n_rounds,
                run_id=run_id,
                dry_run=body.dry_run,
                evolve_between=body.evolve_between,
                checkpoint=ckpt,
                image_profile=img_prof,
                batch_name=(body.batch_name or "").strip() or None,
                character_name=body.character_name,
                extra_lora_names=extras or None,
                progress=lambda m: BOARD.log(m),
                # New auto run_id: never skip. Explicit run_id: resume missing slots only.
                resume=resume_run,
            )
            if not reports:
                # run_rounds breaks out of its loop the moment a cancel is
                # pending — including before the FIRST round, which leaves
                # nothing to report. Saying "list index out of range" made a
                # cancelled job look like a crash on a box the user then had
                # to go hunting through.
                return {
                    "summary": "cancelled before any round started",
                    "run_id": run_id, "round": int(body.round or 0),
                    "generated": 0, "skipped": 0, "failed": 0,
                    "errors": [], "cancelled": True,
                }
            last = reports[-1]
            return {
                "summary": " | ".join(r.summary() for r in reports),
                "run_id": last.run_id,
                "round": last.round_num,
                "generated": sum(r.generated for r in reports),
                "skipped": sum(r.skipped for r in reports),
                "failed": sum(r.failed for r in reports),
                "errors": [e for r in reports for e in r.errors],
                "rounds_run": len(reports),
                "batch_name": (body.batch_name or "").strip() or None,
                "checkpoint": ckpt or gen.get("checkpoint"),
            }

        # Runs synchronously on the queue worker thread — BOARD carries live
        # progress exactly as before; the queue serializes GPU access.
        #
        # Boxes have their own lanes, so an image job on one box can overlap one on
        # another. The board only tracks one run, so the second waits its turn
        # here rather than failing — a queued job must never come back with
        # "a generation is already running".
        # Each box reports to its OWN board, so two boxes never collide and a
        # queued job is never rejected however long the line is.
        from prompt_factory.gen_progress import all_boards as _all_boards
        from prompt_factory.gen_progress import board_for as _board_for

        # A Cancel pressed earlier can outlive its run: the button flags the
        # DEFAULT board, while lane runs begin() (and therefore clear) only
        # their own board. The leftover flag then kills every later run at
        # "cancelled before any round started". A cancel may only apply to
        # runs alive when it was pressed — so before starting, wipe the flag
        # from every board that is not actually running right now.
        lane = str(instance or "")
        c["_lane"] = lane
        board = _board_for(lane)
        token = ""

        def _begin(real=board) -> None:
            nonlocal token
            for _b in _all_boards().values():
                if _b.cancel_requested() and not _b.is_running():
                    _b.clear_cancel()
            token = real.begin(
                total_images=total_images,
                rounds_total=n_rounds,
                run_id=run_id,
                message=f"Queued {total_images} image(s) across {n_rounds} round(s)…",
                wait_secs=1,   # same-box reuse only: waits forever, never fails
            )
            real.bind_worker(threading.current_thread())

        if turn is None:
            _begin()
        else:
            # The box's board belongs to the job that uses ComfyUI.
            board = c["_seat"] = turn.sit_on(board, _begin)
            c["_turn"] = turn
        try:
            result = _run()
            failed = int(result.get("failed") or 0)
            generated = int(result.get("generated") or 0)
            # (A picture that is drawn already: this Cancel is for the next one.)
            if board.cancel_requested() or (
                    BOARD.cancel_requested() and not (turn is not None and turn.state == "drawn")):
                board.finish(status="cancelled", summary=result.get("summary") or "Cancelled")
            elif failed and not generated:
                board.finish(
                    status="failed",
                    summary=result.get("summary"),
                    error="; ".join(result.get("errors") or []) or "All images failed",
                )
            elif failed:
                board.finish(
                    status="done",
                    summary=(result.get("summary") or "") + f" ({failed} failed)",
                )
            else:
                board.finish(status="done", summary=result.get("summary"))
        except Exception as e:  # noqa: BLE001
            board.finish(status="failed", error=str(e))
            raise
        result["token"] = token
        return result

    _engine_cache: dict[str, Any] = {"t": 0.0, "mode": None}

    def _guard_user_generation(body) -> None:
        """Normal users: a cap on waiting pictures, and no model choice that
        would force a ComfyUI restart (that would fail other people's jobs).
        Only the owner switches the engine."""
        cap = int(_users.get_settings().get("max_queued_per_user", 20))
        me = _scope.current_uid()
        with _vidq_lock:
            open_imgs = sum(
                _vidq_job_images(j) for j in _vidq
                if (j.get("owner") or "owner") == me
                and j.get("status") in ("queued", "running"))
        if open_imgs + int(body.count or 1) > cap:
            raise HTTPException(
                429, f"You already have {open_imgs} pictures waiting. The limit is {cap}.")
        try:
            from prompt_factory.generation_settings import _is_krea2 as _looks_krea2
            from prompt_factory.vram import engine_mode as _em

            profile = (body.image_profile or "").strip() or (
                "krea2" if _looks_krea2(body.checkpoint or "") else "")
            want = _em.mode_for_profile(profile)
            if time.time() - _engine_cache["t"] > 15:
                _engine_cache.update(t=time.time(), mode=_em.service_mode())
            have = _engine_cache["mode"]
            if have and want != have:
                raise HTTPException(
                    409, "The render engine is set up for a different kind of model "
                         "right now. Pick a model of the same kind, or ask the owner "
                         "to switch it.")
        except HTTPException:
            raise
        except Exception:
            pass

    @app.post("/api/quickgen")
    def api_quickgen(body: QuickGenBody, _bid: str | None = None):
        """Quick Conjure: raw prompt → image(s) on the shared queue. Writes a
        one-off single-job file (positive_override = your text, no stitching, no
        transmute) and enqueues an ``img`` job pointing at it.

        ``_bid``: internal — the balanced loop passes its batch id down so the
        child jobs join the parent's stats ledger instead of opening their own.
        """
        import time as _t

        import yaml as _yaml

        if not _scope.is_owner():
            # Normal users: their own folder on the default box, never a held queue.
            body.instance = None
            body.balance = False
            body.hold = False
            body.jail = False
            if body.character_name is None:
                # Blank must mean "no character folder". Left as None the runner
                # falls back to the OWNER's character name from their pack.
                body.character_name = ""
            if (body.init_image or "").strip():
                # A start picture is a path on this machine. Owner only.
                raise HTTPException(403, "image to image is owner only")
            _guard_user_generation(body)

        if (body.init_image or "").strip():
            if not Path(body.init_image.strip()).is_file():
                raise HTTPException(400, f"start picture is missing: {body.init_image}")
            # A face repaint makes no sense on top of a picture you chose.
            body.face_redraw = False
            if body.denoise is not None:
                body.denoise = max(0.0, min(float(body.denoise), 1.0))

        # -1 means "random", same as blank. Normalise it to None BEFORE the
        # balanced loop, which does seed+i — otherwise -1 becomes a real
        # fixed sequence (-1, 0, 1, …) instead of random per image.
        if body.seed is not None and int(body.seed) < 0:
            body.seed = None

        # One box means there is nothing to balance across. Fall back to a
        # plain pinned run rather than parking jobs on the shared "auto" lane,
        # which only ever pays off with a second box to claim them. Matters
        # most for a single-machine install, where balance is on by default.
        try:
            from prompt_factory import instances as _inst

            if body.balance and len(_inst.for_feature(cfg(), "images")) < 2:
                body.balance = False
        except Exception:
            pass

        # N images ALWAYS become N single-image jobs — one queue row each.
        #
        # This used to happen only when Load balance was ticked, so "Queue 10"
        # with it off made ONE row holding ten pictures: you could not see the
        # progress, could not cancel picture seven, could not reorder, and the
        # whole batch was stuck on one box even when the other sat idle.
        #
        # Splitting and balancing are now separate things, because they are:
        #   split  — always, so the queue shows the real amount of work
        #   lane   — Load balance decides SHARED ("auto", either box claims it)
        #            versus pinned to the box named in the Render box picker
        rush = bool(body.front) and not bool(body.jail)
        if int(body.count or 1) > 1:
            total = max(1, min(64, int(body.count)))
            bid = f"qb_{int(_t.time() * 1000)}"
            ids = []
            prev = body._after               # Rush: each picture goes behind the one before
            for i in range(total):
                one = body.model_copy(deep=True)
                one.count = 1
                one.balance = False
                # Only a balanced run goes on the shared lane; otherwise keep
                # the caller's chosen box so the picker still means something.
                one.instance = "auto" if body.balance else body.instance
                one.seed = (body.seed + i) if body.seed is not None else None
                # Unchanged from before: a balanced run still falls back to the
                # "Balanced" label. Splitting an UNbalanced run must not start
                # stamping "Balanced" on files that were never balanced.
                one.batch_name = (
                    body.batch_name or ("Balanced" if body.balance else "")
                ).strip() or None
                one._after = prev
                r = api_quickgen(one, _bid=bid)
                ids.append(r.get("job_id"))
                prev = r.get("job_id") or prev
            _batch_init(bid, ids)
            if not body.jail:
                _vidq_hold_if_asked(bool(body.hold))
            return {"ok": True, "queued": True, "job_id": ids[0], "job_ids": ids,
                    "position": 0, "count": total,
                    "balanced": bool(body.balance), "batch": bid,
                    "jailed": bool(body.jail), "front": rush}
        if body.balance:
            body.instance = "auto"

        # A remote box must never inherit THIS box's default checkpoint - it
        # probably does not have it. No explicit pick + remote box = ask the
        # box what it actually lists and use its first model.
        if body.instance and not (body.checkpoint or "").strip():
            try:
                from prompt_factory.comfy.client import ComfyClient as _CC

                c_i = cfg_for_instance(body.instance)
                oi = _CC((c_i.get("paths") or {}).get("comfy_url")).object_info(
                    "CheckpointLoaderSimple"
                )
                names = oi["CheckpointLoaderSimple"]["input"]["required"]["ckpt_name"][0]
                if names:
                    body.checkpoint = names[0]
            except Exception:
                pass  # fall through - the box will name what is missing

        pos = (body.positive or "").strip()
        if not pos:
            raise HTTPException(400, "positive prompt required")
        c = cfg()
        root = Path(c["_root"])
        # Second-resolution names COLLIDE: two runs queued inside the same
        # second shared one folder, so the second overwrote the first's
        # jobs.yaml and both rendered the same prompt. Found it when five
        # different faces came back as two. A counter makes it unique.
        import itertools as _it

        stamp = _t.strftime("qg_%Y%m%d_%H%M%S")
        import os as _os_qd

        # FORGE_QUICKGEN_DIR lets the tests keep their own folder: they used to
        # drop dozens of fake "prompt 0" batches into the real one.
        qroot = (Path(_os_qd.environ["FORGE_QUICKGEN_DIR"]) if _os_qd.environ.get("FORGE_QUICKGEN_DIR")
                 else root / "data" / "quickgen")
        qdir = qroot / stamp
        for _n in _it.count(1):
            try:
                qdir.mkdir(parents=True, exist_ok=False)
                break
            except FileExistsError:
                qdir = qroot / f"{stamp}_{_n}"
        job_row = {
            "id": "j01",
            "seed_base": int(body.seed) if body.seed is not None else 1000,
            "mutable": {"nsfw_level": "nsfw"},
            "positive_override": pos,
            "ai_extras": [],
        }
        if (body.negative or "").strip():
            job_row["negative_override"] = body.negative.strip()
        (qdir / "jobs.yaml").write_text(
            _yaml.safe_dump({"jobs": [job_row]}, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        count = max(1, min(int(body.count or 1), 32))
        rbody = RunBody(
            rounds=1,
            evolve_between=False,
            jobs_per_round=1,
            images_per_job=count,
            checkpoint=(body.checkpoint or None),
            image_profile=(body.image_profile or None),
            width=body.width,
            height=body.height,
            steps=body.steps,
            cfg=body.cfg,
            sampler_name=(body.sampler_name or None),
            scheduler=(body.scheduler or None),
            extra_lora_names=list(body.lora_names or []),
            batch_name=(body.batch_name or None),
            character_name=(body.character_name if body.character_name is not None
                            else None),
            persist_settings=False,
            face_redraw=body.face_redraw,
            face_strength=body.face_strength,
            init_image=((body.init_image or "").strip() or None),
            denoise=body.denoise,
            civitai=_clean_mode(body.civitai),
        )
        _i2i_mark = "🖼 " if (body.init_image or "").strip() else "⚡ "
        label = _i2i_mark + (pos[:44] + ("…" if len(pos) > 44 else ""))
        job, ahead = _vidq_add(
            "img", label, {"body": rbody, "jobs_path": str(qdir / "jobs.yaml")},
            # Route to the chosen box's lane - without this the job queues on
            # the default lane even though the render targets the chosen box.
            instance=getattr(body, "instance", None),
            jailed=bool(body.jail),
            rush=rush,
            after=body._after,
        )
        # Every Quick Conjure job belongs to a stats batch. A balanced child
        # joins its parent's; a solo submit opens its own.
        bid = _bid or f"qb_{int(_t.time() * 1000)}"
        job["batch"] = bid
        if not _bid:
            _batch_init(bid, [job["id"]])
        if not body.jail:
            _vidq_hold_if_asked(bool(body.hold))
        return {"ok": True, "queued": True, "job_id": job["id"], "position": ahead,
                "count": count, "batch": bid, "jailed": bool(body.jail), "front": rush}

    # ── Quick Conjure import over the API ────────────────────────────────
    # ── Sampling: lists + each family's default pair ─────────────────────
    _SAMPLERS_FALLBACK = [
        "euler", "euler_ancestral", "heun", "dpm_2", "dpm_2_ancestral", "lms",
        "dpm_fast", "dpm_adaptive", "dpmpp_2s_ancestral", "dpmpp_sde", "dpmpp_2m",
        "dpmpp_2m_sde", "dpmpp_3m_sde", "ddpm", "lcm", "ipndm", "deis",
        "res_multistep", "er_sde", "uni_pc", "uni_pc_bh2", "ddim",
    ]
    _SCHEDULERS_FALLBACK = [
        "simple", "normal", "karras", "exponential", "sgm_uniform", "ddim_uniform",
        "beta", "linear_quadratic", "kl_optimal",
    ]
    _sampling_cache: dict = {"t": 0.0, "data": None}

    def _sampling_lists() -> dict:
        """Live lists from ComfyUI's KSampler (custom nodes can add names), kept
        10 minutes; the built-in lists when ComfyUI does not answer."""
        if _sampling_cache["data"] and time.time() - _sampling_cache["t"] < 600:
            return _sampling_cache["data"]
        data = {"samplers": list(_SAMPLERS_FALLBACK), "schedulers": list(_SCHEDULERS_FALLBACK),
                "live": False}
        try:
            import urllib.request as _ur

            _c = load_config(cfg_holder["path"])
            url = str(_c["paths"].get("comfy_url", "http://127.0.0.1:8188")).rstrip("/")
            with _ur.urlopen(url + "/object_info/KSampler", timeout=3) as r:
                req = json.loads(r.read().decode("utf-8"))["KSampler"]["input"]["required"]
            samplers = [str(x) for x in req["sampler_name"][0]]
            schedulers = [str(x) for x in req["scheduler"][0]]
            if samplers and schedulers:
                data = {"samplers": samplers, "schedulers": schedulers, "live": True}
                _sampling_cache.update(t=time.time(), data=data)
        except Exception:  # noqa: BLE001 - ComfyUI down or old: the built-in lists
            pass
        return data

    def _family_sampling(profile: str | None) -> dict:
        """{"sampler_name", "scheduler"} a model family is made for, or {}."""
        try:
            from prompt_factory.profiles import get_image_profile

            d = (get_image_profile(str(profile or "")) or {}).get("defaults") or {}
        except Exception:  # noqa: BLE001
            return {}
        return {k: str(d[k]) for k in ("sampler_name", "scheduler") if d.get(k)}

    def _all_family_sampling() -> dict:
        out = {}
        for fam in ("anima", "illustrious", "fluxkrea2", "krea2"):
            pair = _family_sampling(fam)
            if pair:
                out[fam] = pair
        return out

    # POST /api/quickgen/import takes the WHOLE import file (the JSON the
    # forge-prompt-import skill writes: {"defaults": {...}, "jobs": [...]}, or
    # a bare list) and queues every job, one /api/quickgen call each — the
    # same thing the page's "Queue all" button does. Field names, aliases,
    # "size", "loras" and the box rules match the page exactly.
    #   ?jail=1     every job goes straight into the Jail
    #   ?hold=1     queue without starting (same as the page's hold)
    #   ?dry_run=1  check the file and report, queue nothing
    # A field missing from both the job and defaults uses the Forge default.
    _QGI_ALIASES = {
        "prompt": ["prompt", "positive", "text"],
        "negative": ["negative", "negative_prompt"],
        "count": ["count", "images", "image_count"],
        "seed": ["seed"],
        "checkpoint": ["checkpoint", "model", "ckpt"],
        "loras": ["loras", "lora"],
        "character": ["character", "character_name", "folder"],
        "width": ["width"], "height": ["height"], "size": ["size", "resolution"],
        "steps": ["steps"], "cfg": ["cfg"],
        "sampler_name": ["sampler", "sampler_name"],
        "scheduler": ["scheduler", "schedule"],
        "face_redraw": ["face_redraw", "repaint_faces", "face_repaint"],
        "face_strength": ["face_strength"],
        "face_prompt": ["face_prompt", "face_detail_prompt"],
        "face_model": ["face_model", "face_checkpoint"],
        "box": ["box", "machine", "render_box", "gpu_box"],
        "civitai": ["civitai", "civitai_mode", "civitai_rating", "buzz"],
    }
    # Same safety table as the page: model families a box must NOT be given.
    _QGI_BOX_BLOCK = {
        # Example: "box2": {"krea2": "Krea 2 cannot run on this box"},
    }
    _QGI_CFG = {"krea2": 1.0, "k2": 1.0, "kroma": 1.0, "chimera": 1.0}

    def _qgi_canon(k: Any) -> str | None:
        key = re.sub(r"[\s-]+", "_", str(k or "").strip().lower())
        for canon, names in _QGI_ALIASES.items():
            if key in names:
                return canon
        return None

    def _qgi_loras(v: Any) -> list[dict] | None:
        if v is None:
            return None
        toks = v if isinstance(v, list) else re.split(r"[,;\n]+", str(v))
        out: list[dict] = []
        for t in toks:
            if isinstance(t, dict):
                n = str(t.get("name") or t.get("lora") or "").strip()
                try:
                    w = float(t.get("weight"))
                except (TypeError, ValueError):
                    w = 1.0
                if n:
                    out.append({"name": n, "weight": w})
                continue
            s = str("" if t is None else t).strip()
            if not s or re.fullmatch(r"(?i)none|no|-", s):
                continue
            m = re.match(r"^(.*?)\s*(?:::|:|@)\s*(-?\d*\.?\d+)\s*$", s)
            if m and m.group(1):
                out.append({"name": m.group(1).strip(), "weight": float(m.group(2))})
            else:
                out.append({"name": s, "weight": 1.0})
        return out

    def _qgi_norm(raw: Any) -> dict:
        o: dict = {}
        for k, v in (raw or {}).items():
            c = _qgi_canon(k)
            if c and v is not None and v != "":
                o[c] = v

        def _int(v):
            try:
                return int(float(v))
            except (TypeError, ValueError):
                return None

        def _flt(v):
            try:
                return float(v)
            except (TypeError, ValueError):
                return None

        def _str(v):
            return str(v).replace("\r\n", "\n").replace("\r", "\n").strip()

        out: dict = {}
        if "prompt" in o:
            out["prompt"] = " ".join(str(o["prompt"]).split())
        if "negative" in o:
            out["negative"] = _str(o["negative"])
        if "count" in o and _int(o["count"]) is not None:
            out["count"] = max(1, min(32, _int(o["count"])))
        if "seed" in o:
            out["seed"] = _int(o["seed"])
        for k in ("checkpoint", "character", "face_prompt", "face_model", "box"):
            if k in o:
                out[k] = _str(o[k])
        for k in ("sampler_name", "scheduler"):
            if k in o:
                out[k] = _str(o[k]).lower()
        for k in ("width", "height", "steps"):
            if k in o:
                out[k] = _int(o[k])
        if "size" in o:
            m = re.search(r"(\d{3,4})\s*[x×*]\s*(\d{3,4})", str(o["size"]), re.I)
            if m:
                out["width"], out["height"] = int(m.group(1)), int(m.group(2))
        for k in ("cfg", "face_strength"):
            if k in o:
                out[k] = _flt(o[k])
        if "face_redraw" in o:
            out["face_redraw"] = (o["face_redraw"] is True) or bool(
                re.fullmatch(r"(?i)1|true|yes|y|on", str(o["face_redraw"]).strip()))
        if "loras" in o:
            out["loras"] = _qgi_loras(o["loras"])
        if "civitai" in o:
            out["civitai"] = _clean_mode(o["civitai"])
        return {k: v for k, v in out.items() if v is not None}

    def _qgi_profile(ck: str) -> str | None:
        if not ck:
            return None
        try:
            from prompt_factory.generation_settings import detect_arch

            p = detect_arch(cfg(), ck)
            if p:
                return p
        except Exception:
            pass
        n = ck.lower().replace("\\", "/")
        if "anima" in n and "illust" not in n:
            return "anima"
        if any(t in n for t in ("krea2", "krea_2", "krea-2", "kroma", "chimera")):
            return "krea2"
        if "flux" in n or "krea" in n:
            return "fluxkrea2"
        if any(t in n for t in ("illust", "noob", "pony", "nova", "wai")):
            return "illustrious"
        return None

    def _qgi_box(text: str) -> tuple[str | None, list[dict]]:
        from prompt_factory import instances as _inst

        boxes = _inst.load(cfg())
        t = (text or "").strip().lower()
        if t in ("this pc", "local", "the mountain"):
            return _inst.DEFAULT_ID, boxes
        for b in boxes:
            if str(b.get("id", "")).lower() == t:
                return b["id"], boxes
        for b in boxes:
            if t and t in str(b.get("name") or "").lower():
                return b["id"], boxes
        return None, boxes

    @app.post("/api/quickgen/import")
    def api_quickgen_import(
        payload: Any = Body(...),
        jail: bool = False,
        hold: bool = False,
        dry_run: bool = False,
        front: bool = False,
    ):
        if (jail or hold) and not _scope.is_owner():
            raise HTTPException(403, "jail and hold are owner only")
        data = payload
        if isinstance(data, str):
            try:
                data = json.loads(data.lstrip("﻿"))
            except Exception as e:
                raise HTTPException(400, f"That is not valid JSON ({e}).")
        defaults: dict = {}
        lst = data
        if isinstance(data, dict):
            if isinstance(data.get("defaults"), dict):
                defaults = _qgi_norm(data["defaults"])
            lst = data.get("jobs") or data.get("prompts")
        if not isinstance(lst, list):
            raise HTTPException(
                400, 'The JSON must be a list of prompts, or {"defaults": {...}, "jobs": [...]}.')

        results: list[dict] = []
        plan: list[tuple[int, dict, QuickGenBody]] = []
        for i, it in enumerate(lst, 1):
            raw = {"prompt": it} if isinstance(it, str) else (it if isinstance(it, dict) else {})
            m = dict(defaults)
            m.update(_qgi_norm(raw))
            if not m.get("prompt"):
                results.append({"n": i, "ok": False, "skipped": "no prompt"})
                continue
            ck = m.get("checkpoint") or ""
            prof = _qgi_profile(ck)
            box = None
            if m.get("box"):
                box, boxes = _qgi_box(m["box"])
                if not box:
                    results.append({"n": i, "ok": False, "skipped": f'no box called "{m["box"]}"'})
                    continue
                if len([b for b in boxes if b.get("enabled", True)]) >= 2:
                    why = (_QGI_BOX_BLOCK.get(box) or {}).get(prof or "")
                    if why:
                        results.append({"n": i, "ok": False, "skipped": why, "box": box})
                        continue
            face = bool(m.get("face_redraw", False))
            cfg_v = m.get("cfg")
            if cfg_v is None and prof:
                cfg_v = _QGI_CFG.get(prof, 4.0)
            # No sampler / scheduler in the file: the model family's default.
            fam_s = _family_sampling(prof) if prof else {}
            body = QuickGenBody(
                instance=box,
                balance=False,
                hold=bool(hold),
                jail=bool(jail),
                positive=m["prompt"],
                negative=m.get("negative", ""),
                checkpoint=ck or None,
                image_profile=prof,
                cfg=cfg_v,
                steps=m.get("steps"),
                sampler_name=m.get("sampler_name") or fam_s.get("sampler_name"),
                scheduler=m.get("scheduler") or fam_s.get("scheduler"),
                width=m.get("width"),
                height=m.get("height"),
                count=int(m.get("count") or 1),
                lora_names=[f'{l["name"]}::{l["weight"]}' for l in (m.get("loras") or [])],
                character_name=m.get("character", ""),
                seed=m.get("seed"),
                face_redraw=face,
                face_strength=m.get("face_strength") if face else None,
                face_prompt=m.get("face_prompt") if face else None,
                face_checkpoint=m.get("face_model") if face else None,
                civitai=m.get("civitai"),
            )
            plan.append((i, m, body))

        queued = images = failed = 0
        # ?front=1 (Rush): the whole file goes to the front of the line, in
        # file order — each prompt's jobs behind the previous prompt's.
        rush = bool(front) and not bool(jail)
        prev_id = None
        for i, m, body in plan:
            row = {"n": i, "prompt": m["prompt"][:80], "box": body.instance,
                   "checkpoint": body.checkpoint, "count": body.count}
            if body.civitai:
                row["civitai"] = body.civitai
            if dry_run:
                row["ok"] = True
                results.append(row)
                continue
            try:
                if rush:
                    body.front = True
                    body._after = prev_id
                r = api_quickgen(body)
                got = r.get("job_ids") or [r.get("job_id")]
                if rush and got and got[-1]:
                    prev_id = got[-1]
                row.update(ok=True, job_ids=got,
                           jailed=bool(r.get("jailed")))
                queued += 1
                images += int(r.get("count") or body.count)
            except HTTPException as e:
                row.update(ok=False, error=str(e.detail))
                failed += 1
            except Exception as e:
                row.update(ok=False, error=str(e))
                failed += 1
            results.append(row)
        results.sort(key=lambda r: r["n"])
        skipped = sum(1 for r in results if r.get("skipped"))
        return {
            "ok": failed == 0,
            "dry_run": bool(dry_run),
            "jail": bool(jail),
            "front": rush,
            "prompts": len(lst),
            "queued": queued,
            "images": images,
            "skipped": skipped,
            "failed": failed,
            "results": results,
        }

    @app.post("/api/quickgen/cancel-all")
    def api_quickgen_cancel_all(request: Request):
        """Stop every Quick Conjure job. Queued ones leave the line; running
        ones get their OWN box's board flagged and their OWN box's engine
        interrupted — the old cancel only ever reached the default box."""
        from prompt_factory.comfy.client import ComfyClient as _CC
        from prompt_factory.gen_progress import board_for as _bf

        _cancel_audit("quickgen/cancel-all", request)
        cancelled: list[str] = []
        running: list[tuple[str, str]] = []
        with _vidq_lock:
            for j in _vidq:
                if not str(j.get("batch") or "").startswith("qb_"):
                    continue
                if not _mine(j):
                    continue
                if j["status"] == "queued":
                    j["status"] = "cancelled"
                    j["finished"] = time.time()
                    cancelled.append(j["id"])
                elif j["status"] == "running":
                    running.append((j["id"], j.get("board") or _lane_of(j)))
            _vidq_save_locked()
        interrupted: list[str] = []
        for jid, lane in running:
            try:
                _bf(lane).request_cancel()
            except Exception:
                pass
            try:
                c_i = cfg_for_instance(lane)
                _CC((c_i.get("paths") or {}).get("comfy_url")).interrupt()
                interrupted.append(jid)
            except Exception:
                pass
        return {"ok": True, "cancelled": cancelled, "interrupted": interrupted}

    @app.get("/api/sacguard")
    def api_sacguard(force: bool = False):
        """Is a Windows App Control policy blocking the GPU stack?

        Distribution safety: on some PCs Windows silently blocks the unsigned
        ROCm/torch DLLs — the engine dies with no explanation. The UI shows
        the FACT as a banner (generation cannot run; see the Windows event
        log). Deliberately no remediation advice — the app never tells anyone
        to change their security settings."""
        from prompt_factory import sacguard

        return sacguard.check(force=bool(force))

    @app.get("/api/session/stats")
    def api_session_stats():
        """Live queue-session stats for the person asking. `closed` flips true
        when THEIR pictures have all finished, and `seq` bumps once per close so
        the UI reports it once. The time is how long their pictures took to
        render, not how long they waited in line."""
        with _sess_lock:
            s = dict(_sess_rec(_scope.current_uid()))
        spans = list(s["spans"])
        dur = _sess_busy_secs(spans)
        return {
            "start": min((a for a, _b in spans), default=None),
            "end": max((b for _a, b in spans), default=None),
            "count": s["count"],
            "failed": s["failed"],
            "elapsed": dur,
            "closed": s["closed"],
            "seq": s["seq"],
            "mvp": s.get("mvp"),
            "workers": sorted(
                ({"name": k, "count": v} for k, v in s["by_worker"].items()),
                key=lambda w: -w["count"],
            ),
        }

    @app.post("/api/session/stats/ack")
    def api_session_stats_ack():
        """The report was shown — zero out so the next drain starts fresh."""
        uid = _scope.current_uid()
        with _sess_lock:
            _sess_by[uid] = _sess_new(_sess_rec(uid)["seq"])
        return {"ok": True}

    @app.get("/api/quickgen/batch/{bid}")
    def api_quickgen_batch(bid: str):
        """Server-truth stats for one Quick Conjure batch: total time from
        first item queued to last item done, and images per worker box."""
        if not re.fullmatch(r"[A-Za-z0-9_\-]+", bid):
            raise HTTPException(400, "bad batch id")
        p = _batch_path(bid)
        if not p.is_file():
            raise HTTPException(404, "no such batch")
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            raise HTTPException(500, "ledger unreadable")
        recs = data.get("records") or []
        per: dict[str, int] = {}
        done = failed = 0
        for r in recs:
            n = int(r.get("images") or 0)
            if r.get("ok"):
                done += n
                w = str(r.get("worker") or "?")
                per[w] = per.get(w, 0) + n
            else:
                failed += 1
        started = data.get("created")
        ends = [r.get("ended") for r in recs if r.get("ended")]
        ended = max(ends) if ends else None
        ids = data.get("ids") or []
        return {
            "batch": bid,
            "jobs_total": len(ids) or len(recs),
            "jobs_finished": len(recs),
            "complete": bool(ids) and len(recs) >= len(ids),
            "done": done,
            "failed": failed,
            "started": started,
            "ended": ended,
            "elapsed": (ended - started) if started and ended else None,
            "workers": sorted(
                ({"name": k, "count": v} for k, v in per.items()),
                key=lambda w: -w["count"],
            ),
        }

    @app.post("/api/run-round")
    def api_run_round(body: RunBody, background: bool = True):
        """Queue a generation run on the shared GPU line (images + videos).

        Default ``background=true``: enqueues and returns immediately; poll
        ``GET /api/gen/progress``. Hitting Run while anything renders QUEUES
        instead of rejecting. ``?background=false`` = legacy blocking (CLI).
        """
        if not background:
            try:
                return _execute_img(body)
            except Exception as e:
                raise HTTPException(400, str(e)) from e

        batch = cfg().get("batch") or {}
        n_jobs = int(body.jobs_per_round or batch.get("jobs_per_round", 10))
        n_imgs = int(body.images_per_job or batch.get("images_per_job", 4))
        n_rounds = max(1, int(body.rounds or 1))
        total = n_jobs * n_imgs * n_rounds
        label = f"{total} image(s) · {n_rounds} round(s)" + (
            f" · {body.batch_name.strip()}" if (body.batch_name or "").strip() else ""
        )
        # Refuse a run id that has ALREADY produced images.
        #
        # Resume skips any image whose file is already on disk. Re-using a
        # finished run id therefore queues the whole batch and skips every
        # single job — "generated=0 skipped=1" on every row. From the outside
        # that looks like the queue emptying in seconds with nothing rendered,
        # and there is no error anywhere to explain it. Catch it HERE, before
        # a single job is queued, and say what to do about it.
        _wanted_id = (getattr(body, "run_id", None) or "").strip()
        if _wanted_id:
            try:
                _out = Path((cfg().get("paths") or {}).get("outputs") or "outputs")
                _already = 0
                for _p in _out.rglob(f"{_wanted_id}*.webp"):
                    _already += 1
                    if _already >= 1:
                        break
            except Exception:       # noqa: BLE001
                _already = 0
            if _already:
                raise HTTPException(
                    409,
                    f"run id '{_wanted_id}' has already produced images. Every job "
                    f"would be skipped and nothing would render. Use a new run id "
                    f"(leave it blank and one is made for you), or delete that run's "
                    f"images first if you meant to redo them.",
                )

        # SNAPSHOT the prompts at queue time — transmuting/editing afterwards
        # must never change what an already-queued job renders.
        import shutil as _sh
        import time as _t

        root = Path(cfg()["_root"])
        snap = root / "data" / "queue_snapshots" / _t.strftime("qs_%Y%m%d_%H%M%S")
        try:
            snap.mkdir(parents=True, exist_ok=True)
            src_jobs = root / "data" / "jobs.yaml"
            if src_jobs.is_file():
                _sh.copy2(src_jobs, snap / "jobs.yaml")
            src_rounds = root / "data" / "rounds"
            if src_rounds.is_dir():
                (snap / "rounds").mkdir(exist_ok=True)
                for i in range(1, n_rounds):
                    rf = src_rounds / f"round_{i:02d}.yaml"
                    if rf.is_file():
                        _sh.copy2(rf, snap / "rounds" / rf.name)
            jobs_path_snap = str(snap / "jobs.yaml")
        except Exception:
            jobs_path_snap = None  # fall back to live files
        # Load balance: one queue row per job CARD, on the shared lane.
        #
        # The whole run used to be a single row, so there was nothing for a
        # second box to take — "balanced" would just hand all 40 pictures to
        # whichever box claimed the one row. Splitting is what makes the
        # existing "auto" lane (the same one ⚖ Rebalance uses) able to spread
        # the work: each box takes the next card when it frees up.
        #
        # Each child renders ONE card once (rounds=1, jobs_per_round=1) from
        # its own snapshot file, so no round-tab lookup is involved and the
        # prompts stay frozen exactly as they were at queue time.
        from prompt_factory import instances as _inst_mod

        # Splitting and balancing are two different things — the same lesson
        # Quick Conjure already learned:
        #   split — ALWAYS, so the queue shows the real amount of work. One
        #           row holding 80 pictures cannot be reordered, cannot be
        #           cancelled picture by picture, shows no honest progress,
        #           and blocks the line if it wedges.
        #   lane  — Load balance decides SHARED ("auto", either box claims the
        #           next card) versus pinned to the box in the picker.
        _balanced = bool(body.balance) and len(_inst_mod.for_feature(cfg(), "images")) > 1
        if jobs_path_snap:                           # no snapshot = nothing to split
            from prompt_factory.queue.jobs import load_jobs as _load_jobs
            from prompt_factory.queue.jobs import save_jobs as _save_jobs

            bid = f"sm_{int(_t.time() * 1000)}"
            _base_run = _wanted_id or _t.strftime("run_%Y%m%d_%H%M%S")
            ids: list[str] = []
            for rnd in range(n_rounds):
                src = (snap / "jobs.yaml") if rnd == 0 else (snap / "rounds" / f"round_{rnd:02d}.yaml")
                if not src.is_file():
                    src = snap / "jobs.yaml"      # tab never transmuted — use tab 1
                try:
                    cards = _load_jobs(src)[:n_jobs]
                except Exception:
                    cards = []
                for idx, card in enumerate(cards):
                    child = snap / f"card_r{rnd:02d}_j{idx + 1:02d}.yaml"
                    _save_jobs(child, [card])
                    one = body.model_copy(deep=True)
                    one.balance = False
                    one.rounds = 1
                    one.round = 0
                    one.jobs_per_round = 1
                    one.evolve_between = False    # nothing to evolve between
                    # Every child renders a ONE-card file, and the Forge
                    # renumbers a lone card to j01. Sharing a run id on top of
                    # that made all 20 children write the SAME filenames: the
                    # first one rendered and the other 19 saw the files already
                    # there and skipped ("generated=0 skipped=N"). A run id per
                    # child keeps their paths apart.
                    one.run_id = f"{_base_run}_r{rnd:02d}j{idx + 1:02d}"
                    # Balanced = the shared line. Otherwise keep the chosen
                    # box, so the Render box picker still means something.
                    one.instance = "auto" if _balanced else body.instance
                    cid = str(card.get("id") or f"j{idx + 1:02d}")
                    lbl = f"{n_imgs} image(s) · {cid}" + (
                        f" · round {rnd + 1}" if n_rounds > 1 else "")
                    j, _ = _vidq_add("img", lbl, {"body": one, "jobs_path": str(child)},
                                     instance=one.instance)
                    if _balanced:
                        j["balanced"] = True
                    ids.append(j["id"])
            if ids:
                _vidq_hold_if_asked(bool(body.hold))
                return {
                    "ok": True, "async": True, "queued": True,
                    "balanced": _balanced,
                    "job_id": ids[0], "job_ids": ids, "batch": bid,
                    "position": 0, "total_images": total, "rounds": n_rounds,
                    "message": (
                        f"Split into {len(ids)} card(s) on the shared line — "
                        f"whichever box frees up first takes the next one"
                        if _balanced else
                        f"Split into {len(ids)} card(s) in the line, in order"
                    ),
                }
            # Nothing to split (no cards on disk) — fall through to one row.

        job, ahead = _vidq_add(
            "img", label, {"body": body, "jobs_path": jobs_path_snap},
            instance=getattr(body, "instance", None),
        )
        _vidq_hold_if_asked(bool(body.hold))
        return {
            "ok": True,
            "async": True,
            "queued": True,
            "job_id": job["id"],
            "position": ahead,
            "total_images": total,
            "rounds": n_rounds,
            "message": (
                "Generation started — poll /api/gen/progress"
                if ahead == 0
                else f"Queued behind {ahead} job(s) — the GPU line runs in order"
            ),
            "checkpoint": (body.checkpoint or "").strip()
            or (cfg().get("generation") or {}).get("checkpoint"),
        }

    @app.post("/api/rounds/evolve-all")
    def api_rounds_evolve_all(body: EvolveAllBody):
        """Pre-evolve every round tab in one chained Qwen pass (1→2→…→N)."""
        import copy

        from prompt_factory.gen_progress import BOARD
        from prompt_factory.queue import rounds as rounds_mod

        c = copy.deepcopy(cfg())
        rounds_n = max(2, min(int(body.rounds or 2), 50))
        n_jobs = max(1, min(int(body.jobs_count or (c.get("batch") or {}).get("jobs_per_round", 10)), 64))
        # fall back to saved master/neg/extra like the run-time evolve does
        root = Path(c["_root"])
        master = (body.master_prompt or "").strip() or None
        if master is None:
            mp = root / "data" / "master_prompt.txt"
            master = mp.read_text(encoding="utf-8").strip() or None if mp.is_file() else None
        neg = (body.master_negative or "").strip() or None
        if neg is None:
            mnp = root / "data" / "master_negative.txt"
            neg = mnp.read_text(encoding="utf-8").strip() or None if mnp.is_file() else None
        # An EMPTY extra direction box means "no extra direction" — not "use
        # whatever I typed last time". Only a field that was never sent at all
        # (None) falls back to the saved one; "" is an explicit choice and is
        # passed straight through.
        if body.extra is None:
            ep = root / "data" / "evolve_extra.txt"
            extra = ep.read_text(encoding="utf-8").strip() or None if ep.is_file() else None
        else:
            extra = body.extra.strip()
        started = rounds_mod.start_evolve_all(
            c,
            rounds=rounds_n,
            jobs_count=n_jobs,
            master_prompt=master,
            master_negative=neg,
            extra=extra,
            progress=lambda m: BOARD.log(m),
        )
        if not started:
            raise HTTPException(409, "an evolve-all pass is already running")
        return {"ok": True, "rounds": rounds_n, "jobs_count": n_jobs, "status": rounds_mod.status()}

    @app.get("/api/rounds/evolve-all/status")
    def api_rounds_evolve_all_status():
        from prompt_factory.queue import rounds as rounds_mod

        return rounds_mod.status()

    @app.get("/api/scene-taxonomy")
    def api_scene_taxonomy(rating: str = "sfw"):
        """Categories + subcategories filtered by SFW/NSFW/both."""
        from prompt_factory.scene.taxonomy import (
            filter_taxonomy,
            load_guidance_state,
            load_taxonomy,
        )

        r = (rating or "sfw").lower()
        if r not in ("sfw", "nsfw", "both"):
            r = "sfw"
        tax = load_taxonomy()
        state = load_guidance_state()
        return {
            "rating": r,
            "categories": filter_taxonomy(tax, rating=r),
            "saved": state,
            "version": tax.get("version"),
        }

    @app.get("/api/scene-guidance")
    def api_scene_guidance_get():
        from prompt_factory.scene.taxonomy import (
            build_llm_guidance,
            filter_taxonomy,
            load_guidance_state,
        )

        state = load_guidance_state()
        cats = filter_taxonomy(rating=state.get("rating") or "sfw")
        preview = build_llm_guidance(
            rating=state.get("rating") or "sfw",
            selected_categories=state.get("selected_categories") or None,
            selected_subcategories=state.get("selected_subcategories") or None,
            seed=0,
        )
        return {
            "state": state,
            "categories": cats,
            "preview": {
                "prompt_text": preview.get("prompt_text"),
                "flat_hints": (preview.get("flat_hints") or [])[:20],
            },
        }

    @app.put("/api/scene-guidance")
    def api_scene_guidance_put(body: SceneGuidanceBody):
        from prompt_factory.scene.taxonomy import (
            filter_taxonomy,
            save_guidance_state,
        )

        rating = (body.rating or "sfw").lower()
        if rating not in ("sfw", "nsfw", "both"):
            raise HTTPException(400, "rating must be sfw, nsfw, or both")
        allowed_ids = {c["id"] for c in filter_taxonomy(rating=rating)}
        cats = [c for c in body.selected_categories if c in allowed_ids]
        # filter subcats to known labels under allowed cats
        by_id = {c["id"]: set(c["subcategories"]) for c in filter_taxonomy(rating=rating)}
        subs: dict[str, list[str]] = {}
        for cid, lst in (body.selected_subcategories or {}).items():
            if cid not in allowed_ids:
                continue
            ok = by_id.get(cid) or set()
            cleaned = [s for s in lst if s in ok]
            if cleaned:
                subs[cid] = cleaned
        from prompt_factory.scene.taxonomy import load_guidance_state

        pct = body.default_outfit_pct
        if pct is None:
            pct = load_guidance_state().get("default_outfit_pct", 25)
        state = save_guidance_state(
            {
                "rating": rating,
                "selected_categories": cats,
                "selected_subcategories": subs,
                "force_nsfw_level": body.force_nsfw_level,
                "default_outfit_pct": pct,
            }
        )
        return {"ok": True, "state": state}

    def _master_prompt_path() -> Path:
        return Path(cfg()["_root"]) / "data" / "master_prompt.txt"

    def _master_negative_path() -> Path:
        return Path(cfg()["_root"]) / "data" / "master_negative.txt"

    def _evolve_extra_path() -> Path:
        return Path(cfg()["_root"]) / "data" / "evolve_extra.txt"

    def _load_master_negative() -> str:
        p = _master_negative_path()
        if p.is_file():
            t = p.read_text(encoding="utf-8").strip()
            if t:
                return t
        return DEFAULT_MASTER_NEGATIVE

    def _save_master_negative(text: str) -> str:
        p = _master_negative_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        neg = (text or "").strip() or DEFAULT_MASTER_NEGATIVE
        p.write_text(neg, encoding="utf-8")
        return neg

    def _load_evolve_extra() -> str:
        p = _evolve_extra_path()
        if p.is_file():
            return p.read_text(encoding="utf-8").strip()
        return ""

    def _save_evolve_extra(text: str | None) -> str:
        """Persist optional extra direction (separate from locked master)."""
        p = _evolve_extra_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        val = (text or "").strip()
        p.write_text(val, encoding="utf-8")
        return val

    @app.get("/api/master-prompt")
    def api_master_prompt_get():
        p = _master_prompt_path()
        text = p.read_text(encoding="utf-8") if p.is_file() else ""
        neg = _load_master_negative()
        extra = _load_evolve_extra()
        return {
            "text": text,
            "negative": neg,
            "extra": extra,
            "default_negative": DEFAULT_MASTER_NEGATIVE,
            "path": str(p),
            "negative_path": str(_master_negative_path()),
            "extra_path": str(_evolve_extra_path()),
        }

    @app.put("/api/master-prompt")
    def api_master_prompt_put(body: MasterPromptBody):
        p = _master_prompt_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        text = body.text if body.text is not None else ""
        p.write_text(text, encoding="utf-8")
        neg = _save_master_negative(
            body.negative if body.negative is not None else _load_master_negative()
        )
        # Extra is optional on put — only update when client sends the field
        extra = _load_evolve_extra()
        if body.extra is not None:
            extra = _save_evolve_extra(body.extra)
        return {
            "ok": True,
            "text": text,
            "chars": len(text),
            "negative": neg,
            "negative_chars": len(neg),
            "extra": extra,
        }

    def _evolve_about_path() -> Path:
        return Path(cfg()["_root"]) / "data" / "evolve_about.txt"

    @app.get("/api/evolve-about")
    def api_evolve_about_get():
        p = _evolve_about_path()
        return {"about": p.read_text(encoding="utf-8").strip() if p.is_file() else ""}

    @app.put("/api/evolve-about")
    def api_evolve_about_put(body: EvolveAboutBody):
        p = _evolve_about_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        val = (body.about or "").strip()
        p.write_text(val, encoding="utf-8")
        return {"ok": True, "about": val, "chars": len(val)}

    def _required_tags_path() -> Path:
        return Path(cfg()["_root"]) / "data" / "required_tags.txt"

    @app.get("/api/required-tags")
    def api_required_tags_get():
        p = _required_tags_path()
        return {"tags": p.read_text(encoding="utf-8").strip() if p.is_file() else ""}

    @app.put("/api/required-tags")
    def api_required_tags_put(body: RequiredTagsBody):
        p = _required_tags_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        val = (body.tags or "").strip()
        p.write_text(val, encoding="utf-8")
        return {"ok": True, "tags": val, "chars": len(val)}

    def _strip_phrases_path() -> Path:
        return Path(cfg()["_root"]) / "data" / "strip_phrases.txt"

    @app.get("/api/strip-phrases")
    def api_strip_phrases_get():
        p = _strip_phrases_path()
        return {"phrases": p.read_text(encoding="utf-8") if p.is_file() else ""}

    @app.put("/api/strip-phrases")
    def api_strip_phrases_put(body: StripPhrasesBody):
        p = _strip_phrases_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        val = (body.phrases or "").strip()
        p.write_text(val, encoding="utf-8")
        return {"ok": True, "phrases": val, "lines": len([x for x in val.splitlines() if x.strip()])}

    @app.post("/api/evolve")
    def api_evolve(body: EvolveBody | None = None):
        """Evolve job cards only. MASTER is read-only — never written by Gemma/evolve.

        Master / master-negative on disk change only via PUT /api/master-prompt
        (user Save). Request body may pass a one-shot master for this evolve
        call; that text is an input, not a file update.
        """
        import copy

        from prompt_factory.queue.rounds import round_jobs_path

        c = copy.deepcopy(cfg())
        _rnd = max(0, int(getattr(body, "round", 0) or 0)) if body else 0
        jobs = round_jobs_path(c["_root"], _rnd)
        if _rnd > 0 and not jobs.is_file():
            # first evolve of a later tab: seed it from round 0's cards
            import shutil as _sh

            jobs.parent.mkdir(parents=True, exist_ok=True)
            base = Path(c["_root"]) / "data" / "jobs.yaml"
            if base.is_file():
                _sh.copy2(base, jobs)
        master = None
        master_neg = None
        n_jobs = None
        # Snapshot locked master on disk — must be identical after evolve
        mp = _master_prompt_path()
        mnp = _master_negative_path()
        master_before = mp.read_text(encoding="utf-8") if mp.is_file() else ""
        neg_before = mnp.read_text(encoding="utf-8") if mnp.is_file() else ""

        if body and body.master_prompt is not None:
            # In-memory input only (UI textarea). Does NOT overwrite locked file.
            master = body.master_prompt
        else:
            master = master_before
        if body and body.master_negative is not None:
            master_neg = body.master_negative
        else:
            master_neg = _load_master_negative()
        # Extra direction: request body wins; else last saved (for between-round reuse)
        if body and body.extra is not None:
            extra = str(body.extra or "").strip()
            # Remember for multi-round evolve-between (does not touch master)
            try:
                _save_evolve_extra(extra)
            except Exception:
                pass
        else:
            extra = _load_evolve_extra()
        if body and body.jobs_count is not None:
            n_jobs = max(1, min(int(body.jobs_count), 64))
            c.setdefault("batch", {})["jobs_per_round"] = n_jobs
            # Persist so run-round uses the same count
            try:
                import yaml as _yaml

                path = c.get("_config_path") or (Path(c["_root"]) / "config.yaml")
                text = Path(path).read_text(encoding="utf-8")
                data = _yaml.safe_load(text) or {}
                data.setdefault("batch", {})["jobs_per_round"] = n_jobs
                Path(path).write_text(
                    _yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
                    encoding="utf-8",
                )
            except Exception:
                pass
        # LOCKED: do not write master_prompt.txt or master_negative.txt here.
        conn = ensure_db(db_path(c), c.get("asset_categories"))
        try:
            # Salt by round so hand-transmuting tab N differs from tab N-1;
            # seed avoidance from the previous tab's scenes when there is one.
            _avoid_seed = None
            if _rnd > 0:
                try:
                    import yaml as _yl

                    prev = round_jobs_path(c["_root"], _rnd - 1)
                    if prev.is_file():
                        pd = _yl.safe_load(prev.read_text(encoding="utf-8")) or {}
                        _avoid_seed = [
                            str(j.get("scene") or "").strip()
                            for j in (pd.get("jobs") or [])
                            if j.get("scene")
                        ]
                except Exception:
                    _avoid_seed = None
            updated = evolve_jobs_with_llm(
                c,
                jobs,
                conn=conn,
                ensure_server=True,
                master_prompt=(master or "").strip() or None,
                master_negative=(master_neg or "").strip() or None,
                jobs_count=n_jobs,
                extra_instruction=extra or None,
                variety_salt=_rnd,
                avoid_scenes_seed=_avoid_seed,
            )
        except Exception as e:
            raise HTTPException(400, str(e)) from e
        finally:
            conn.close()

        master_after = mp.read_text(encoding="utf-8") if mp.is_file() else ""
        neg_after = mnp.read_text(encoding="utf-8") if mnp.is_file() else ""
        # The evolve pipeline itself NEVER writes master files. If they changed
        # during this evolve, the USER clicked "Save master" while it ran —
        # their save always wins. (The old snapshot-restore here clobbered the
        # user's save and raised a bogus "Master prompt is locked" error.)
        user_saved_during = master_after != master_before or neg_after != neg_before

        return {
            "jobs": updated,
            "from_master": bool((master or "").strip()),
            "master_chars": len((master or "").strip()),
            "master_negative_chars": len((master_neg or "").strip()),
            "extra": extra or "",
            "extra_chars": len(extra or ""),
            "master_locked": True,
            "master_unchanged": not user_saved_during,
            "jobs_count": len(updated),
            "job_ids": [j.get("id") for j in updated],
        }

    # ── Gallery ──────────────────────────────────────────────
    @app.get("/api/runs")
    def api_runs():
        return {"runs": gallery_svc.list_runs(cfg())}

    @app.get("/api/gallery")
    def api_gallery(
        request: Request,
        run_id: str | None = None, source: str = "all", instances: str = ""
    ):
        """Gallery across every render box.

        `instances` is a comma-separated list of box ids; empty means ALL.
        A remote box writes to its own disk, so each one is read through its
        `output_path` (a mapped share or mount). A box with no output_path is
        read from the Forge's own outputs folder.
        """
        import copy
        import gzip as _gzip

        from fastapi.responses import Response as _Resp

        from prompt_factory import instances as _inst

        c = cfg()
        # Several browsers ask in the same moment (tablet, Linux PC, this PC, and
        # the page's own refresh after every finished job). They share ONE build.
        _rk = (_scope.SCOPE_UID.get() or "", run_id or "", source, instances,
               str(c["paths"].get("outputs") or ""))
        _hit = gallery_svc.RESP_CACHE.get(_rk)
        _now = time.time()

        def _reply(raw: bytes, gz: bytes):
            wants = "gzip" in (request.headers.get("accept-encoding") or "").lower()
            hdr = {"Vary": "Accept-Encoding"}
            if wants:
                hdr["Content-Encoding"] = "gzip"
            return _Resp(content=gz if wants else raw, media_type="application/json",
                         headers=hdr)

        if _hit is not None and _now - _hit[0] <= gallery_svc.RESP_TTL:
            return _reply(_hit[1], _hit[2])
        pack = load_pack(c["paths"]["character_file"])
        if c.get("_scoped"):
            pack = None     # the owner's character name must not label other people's pictures
        want = {x.strip() for x in instances.split(",") if x.strip()}
        boxes = [i for i in _inst.load(c) if not want or i["id"] in want]

        # Group boxes by the folder they write to, so the default box and any
        # box without its own path are only scanned once.
        seen_roots: dict[str, str] = {}
        for b in boxes:
            key = (b.get("output_path") or "").strip() or "__local__"
            seen_roots.setdefault(key, b["id"])

        items: list = []
        for root_key, box_id in seen_roots.items():
            c2 = c
            if root_key != "__local__":
                c2 = copy.deepcopy(c)
                c2.setdefault("paths", {})["outputs"] = root_key
            try:
                got = gallery_svc.list_gallery(
                    c2, run_id=run_id, source=source, character_pack=pack
                )
            except Exception:  # noqa: BLE001
                continue      # unreachable share must not break the gallery
            for it in got:
                it["instance"] = box_id
            items.extend(got)
        _payload = {"items": items, "boxes": [
            {"id": b["id"], "name": b["name"]} for b in _inst.load(c)
        ]}
        # 10,000 pictures is megabytes of JSON; it squeezes ~8x, which is the
        # difference between instant and a long wait over Tailscale to a tablet.
        _raw = json.dumps(_payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        _gz = _gzip.compress(_raw, compresslevel=4)
        if len(gallery_svc.RESP_CACHE) > 16:
            gallery_svc.RESP_CACHE.clear()
        gallery_svc.RESP_CACHE[_rk] = (time.time(), _raw, _gz)
        return _reply(_raw, _gz)

    def _resolve_outputs_path(raw: str) -> Path:
        """Resolve a path under outputs/ (abs or relative). Raises HTTPException."""
        c = cfg()
        root = Path(c["paths"]["outputs"])
        if not root.is_absolute():
            root = Path(c.get("_root") or ROOT) / root
        root = root.resolve()
        raw = (raw or "").strip()
        if not raw:
            raise HTTPException(400, "path required")
        p_in = Path(raw)
        if p_in.is_absolute():
            p = p_in.resolve()
        else:
            rel = raw.replace("\\", "/").lstrip("/")
            root_name = root.name.replace("\\", "/")
            for prefix in (f"{root_name}/", "outputs/"):
                if rel.lower().startswith(prefix.lower()):
                    rel = rel[len(prefix) :]
                    break
            p = (root / rel).resolve()
        try:
            p.relative_to(root)
        except ValueError as e:
            raise HTTPException(403, "path outside outputs") from e
        return p

    # ── Old path -> new path, via the reorg manifest ─────────────────
    # The 2026-08-18 day/character reorg moved 1800 files, but job results
    # and history entries still hold the OLD paths (some files were even
    # renamed -2/-3 on collision). The manifest logged every move, so a miss
    # on the old path can be answered with the file's real home instead of
    # a 404 — that 404 was showing up as "no preview" in the go-big card.
    _reorg_map: dict[str, str] = {}
    _reorg_loaded = {"done": False}

    def _reorg_lookup(missing: Path) -> Path | None:
        if not _scope.is_owner():
            return None     # old-layout fallbacks point into the owner's tree
        if not _reorg_loaded["done"]:
            _reorg_loaded["done"] = True
            root = Path(__file__).resolve().parents[2]
            for mf in sorted(root.glob("reorg_manifest_*.json")):
                try:
                    for row in json.loads(mf.read_text(encoding="utf-8")):
                        for a, b in (("src", "dst"), ("src_json", "dst_json")):
                            if row.get(a) and row.get(b):
                                _reorg_map[str(Path(row[a]).resolve()).lower()] = row[b]
                except Exception:
                    continue
        got = _reorg_map.get(str(missing).lower().replace("/", "\\"))
        if not got:
            try:
                got = _reorg_map.get(str(missing.resolve()).lower())
            except OSError:
                got = None
        if got and Path(got).is_file():
            return Path(got)
        return None

    @app.post("/api/gallery/zip")
    def api_gallery_zip(body: dict):
        """Zip the selected gallery files and hand the archive back.

        Accepts the same path forms as /api/file (abs under outputs, rel_path,
        or with a leading outputs/ segment) and the same reorg fallback, so
        whatever the gallery shows can be zipped. Store-only: webp/mp4 are
        already compressed, deflating them again just burns CPU.
        """
        import os
        import tempfile
        import zipfile
        from datetime import datetime as _dt

        from starlette.background import BackgroundTask

        raw = [str(x) for x in (body.get("paths") or []) if str(x).strip()]
        if not raw:
            raise HTTPException(400, "pick at least one file")
        if len(raw) > 500:
            raise HTTPException(400, "too many files (max 500 per zip)")
        files: list[Path] = []
        for r in raw:
            q = _resolve_outputs_path(r)
            if not q.is_file():
                moved = _reorg_lookup(q)
                if moved is None:
                    raise HTTPException(404, f"not found: {r}")
                q = moved
            files.append(q)
        fd, tmp = tempfile.mkstemp(suffix=".zip")
        os.close(fd)
        used: set[str] = set()
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
            for q in files:
                name = q.name
                n = 1
                while name in used:
                    n += 1
                    name = f"{q.stem}_{n}{q.suffix}"
                used.add(name)
                z.write(q, name)
        stamp = _dt.now().strftime("%Y%m%d_%H%M%S")
        return FileResponse(
            tmp,
            media_type="application/zip",
            filename=f"forge_{stamp}.zip",
            background=BackgroundTask(lambda: Path(tmp).unlink(missing_ok=True)),
        )

    @app.get("/api/file")
    def api_file(request: Request, path: str, download: bool = False):
        """Serve an image under outputs/ only.

        Accepts:
          - abs path under outputs
          - path relative to outputs (rel_path), e.g. run_x/r00/j00/00.webp
          - path that still includes a leading ``outputs/`` segment (common bug
            when gallery returned Path("outputs/...") without resolving)

        ``download=true`` forces Content-Disposition: attachment; default is
        inline so lightbox/preview expand instead of downloading.
        """
        p = _resolve_outputs_path(path)
        if not p.is_file():
            moved = _reorg_lookup(p)
            if moved is not None:
                p = moved
            else:
                raise HTTPException(404, "not found")
        media = None
        suf = p.suffix.lower()
        if suf == ".webp":
            media = "image/webp"
        elif suf == ".png":
            media = "image/png"
        elif suf in (".jpg", ".jpeg"):
            media = "image/jpeg"
        elif suf == ".gif":
            media = "image/gif"
        elif suf == ".mp4":
            media = "video/mp4"
        # filename= on FileResponse often triggers download in browsers — only
        # pass it when the client asked for download.
        if download:
            return FileResponse(
                p,
                media_type=media,
                filename=p.name,
                content_disposition_type="attachment",
            )
        # The browser keeps the picture and asks "has it changed?" each time.
        # Unchanged → a tiny 304 with no picture in it; changed (face redraw
        # overwrites in place) → the new file. `no-cache` means "check first",
        # so it can never show a stale picture.
        from fastapi.responses import Response as _Resp

        st = p.stat()
        etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
        # With a `v` stamp in the URL the picture can never change under that URL
        # (a new version gets a new stamp), so the browser keeps it for a year and
        # never asks again. Without one, keep the "check first" rule.
        if request.query_params.get("v"):
            hdr = {"ETag": etag, "Cache-Control": "private, max-age=31536000, immutable"}
        else:
            hdr = {"ETag": etag, "Cache-Control": "private, no-cache"}
        if request.headers.get("if-none-match") == etag:
            return _Resp(status_code=304, headers=hdr)
        return FileResponse(
            p,
            media_type=media,
            content_disposition_type="inline",
            headers=hdr,
        )

    # ── Small cached previews ────────────────────────────────────────────
    # Gallery tiles used to pull the FULL picture every time. This makes one
    # small webp per picture, keeps it in data/thumbs, and tells the browser
    # to keep it too — so each device downloads a given thumbnail once.
    _thumb_gate = threading.Semaphore(3)   # never let thumbnails starve a render

    @app.get("/api/thumb")
    def api_thumb(request: Request, path: str, w: int = 480):
        """Preview of a picture under outputs/ (same path rules as /api/file).
        Anything that is not a still image (video, gif) or that cannot be
        shrunk is served as the original, so a tile never goes blank."""
        import hashlib
        import os as _os

        from fastapi.responses import Response

        p = _resolve_outputs_path(path)
        if not p.is_file():
            moved = _reorg_lookup(p)
            if moved is None:
                raise HTTPException(404, "not found")
            p = moved
        if p.suffix.lower() not in (".webp", ".png", ".jpg", ".jpeg"):
            return api_file(request, path)
        w = max(96, min(1024, int(w)))
        st = p.stat()
        key = hashlib.sha1(
            f"{p}|{st.st_mtime_ns}|{st.st_size}|{w}".encode("utf-8", "replace")
        ).hexdigest()
        etag = f'"{key[:32]}"'
        # 10 min with no request at all, then a quick "changed?" check — a
        # face redraw that overwrites the picture shows up within minutes.
        # (a `v` stamp in the URL means a changed picture has a new URL: keep for good)
        hdr = {
            "Cache-Control": ("private, max-age=31536000, immutable"
                              if request.query_params.get("v") else "private, max-age=600"),
            "ETag": etag,
        }
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers=hdr)
        c = cfg()
        troot = (c.get("paths") or {}).get("thumbs")
        tdir = (Path(str(troot)) if troot else Path(c.get("_root") or ROOT) / "data" / "thumbs") / key[:2]
        tp = tdir / f"{key}.webp"
        if not tp.is_file():
            # A waiting request holds one of the server's worker threads. A whole
            # gallery of new thumbnails used to park enough of them to make the
            # whole page stop answering for a minute. Wait a few seconds at most,
            # then say "busy, try again" — the page retries by itself.
            if not _thumb_gate.acquire(timeout=4):
                raise HTTPException(503, "thumbnails are busy", headers={"Retry-After": "2"})
            try:
                try:
                    from PIL import Image

                    if not tp.is_file():
                        tdir.mkdir(parents=True, exist_ok=True)
                        with Image.open(p) as im:
                            im.seek(0)
                            has_a = "A" in im.getbands() or "transparency" in im.info
                            im = im.convert("RGBA" if has_a else "RGB")
                            im.thumbnail((w, w))
                            tmp = tp.with_suffix(f".{_os.getpid()}.tmp")
                            im.save(tmp, "WEBP", quality=80, method=4)
                        _os.replace(tmp, tp)
                except Exception:
                    return api_file(request, path)
            finally:
                _thumb_gate.release()
        return Response(content=tp.read_bytes(), media_type="image/webp", headers=hdr)

    @app.post("/api/reveal-path")
    def api_reveal_path(body: dict[str, Any] | None = None):
        """Open the file's folder in the OS file manager (Windows Explorer / xdg).

        Local PF helper: runs on the host that serves the UI.
        """
        import platform
        import subprocess
        import sys

        raw = ""
        if isinstance(body, dict):
            raw = str(body.get("path") or body.get("rel_path") or "")
        p = _resolve_outputs_path(raw)
        if not p.exists():
            raise HTTPException(404, "not found")
        target = p if p.is_file() else p
        folder = p.parent if p.is_file() else p
        system = platform.system().lower()
        method = "unknown"
        try:
            if system == "windows" or sys.platform == "win32":
                # Select the file in Explorer when it's a file
                if p.is_file():
                    subprocess.Popen(
                        ["explorer", f"/select,{p}"],
                        shell=False,
                    )
                    method = "explorer /select"
                else:
                    subprocess.Popen(["explorer", str(folder)], shell=False)
                    method = "explorer"
            elif system == "darwin":
                if p.is_file():
                    subprocess.Popen(["open", "-R", str(p)])
                    method = "open -R"
                else:
                    subprocess.Popen(["open", str(folder)])
                    method = "open"
            else:
                # Linux: prefer FileManager1 ShowItems (highlights the file)
                if p.is_file():
                    uri = p.resolve().as_uri()
                    try:
                        r = subprocess.run(
                            [
                                "dbus-send",
                                "--session",
                                "--dest=org.freedesktop.FileManager1",
                                "--type=method_call",
                                "/org/freedesktop/FileManager1",
                                "org.freedesktop.FileManager1.ShowItems",
                                f"array:string:{uri}",
                                "string:",
                            ],
                            capture_output=True,
                            timeout=5,
                            check=False,
                        )
                        if r.returncode == 0:
                            method = "FileManager1.ShowItems"
                        else:
                            raise RuntimeError("dbus ShowItems failed")
                    except Exception:
                        subprocess.Popen(["xdg-open", str(folder)])
                        method = "xdg-open folder"
                else:
                    subprocess.Popen(["xdg-open", str(folder)])
                    method = "xdg-open"
        except Exception as e:
            raise HTTPException(500, f"reveal failed: {e}") from e
        return {
            "ok": True,
            "method": method,
            "path": str(p),
            "folder": str(folder),
        }

    # ── The Spawning Pool (recycle bin) ──────────────────────────
    #
    # Deleting a picture moves it here instead of erasing it. These endpoints
    # are the whole contract: look, put back, or destroy on purpose.

    @app.get("/api/recycle")
    def api_recycle_list():
        from prompt_factory import recycle as _recycle

        c = cfg()
        # Cheap, and it means the pool cannot silently grow past its window
        # just because nobody opened the tab.
        try:
            _recycle.purge_expired(c)
        except Exception:
            pass
        return {"items": _recycle.list_items(c), "stats": _recycle.stats(c)}

    def _bin_file(path) -> bool:
        """Send one file to the Spawning Pool instead of erasing it.

        Videos used to be unlinked outright while pictures were recycled —
        the same click, two different levels of forgiveness, for no reason
        anyone could have guessed from the UI.
        """
        from pathlib import Path as _P

        from prompt_factory import recycle as _recycle
        from prompt_factory.layout import sidecar_for as _sc

        f = _P(str(path))
        if not f.is_file():
            return False
        try:
            js = _sc(f)
            _recycle.send_to_bin(cfg(), f, js if (js and js.is_file()) else None)
            return True
        except Exception:
            return False

    # ── Prompt presets ───────────────────────────────────────────
    #
    # Named system prompts for the two models that write prompts: the vision
    # model that turns a still into LTX motion, and the model that writes
    # still-image scenes. One hard-coded file per kind meant one style for
    # everybody; these are switchable and editable.

    @app.get("/api/prompts")
    def api_prompts_list(kind: str = ""):
        from prompt_factory import prompt_presets as _pp

        try:
            data = _pp.list_presets(cfg(), kind or None)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return JSONResponse(data, headers={"Cache-Control": "no-store, max-age=0"})

    @app.post("/api/prompts/save")
    def api_prompts_save(body: dict):
        """Create a preset, or update one when `id` is supplied."""
        from prompt_factory import prompt_presets as _pp

        try:
            return _pp.save_preset(
                cfg(), str((body or {}).get("kind") or ""),
                name=str((body or {}).get("name") or ""),
                body=str((body or {}).get("body") or ""),
                preset_id=str((body or {}).get("id") or ""),
                prefix=(str(body["prefix"]) if body and "prefix" in body and body["prefix"] is not None else None),
            )
        except KeyError as e:
            raise HTTPException(404, str(e)) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/prompts/delete")
    def api_prompts_delete(body: dict):
        from prompt_factory import prompt_presets as _pp

        try:
            return _pp.delete_preset(
                cfg(), str((body or {}).get("kind") or ""),
                str((body or {}).get("id") or ""))
        except KeyError as e:
            raise HTTPException(404, str(e)) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/prompts/active")
    def api_prompts_active(body: dict):
        """Switch which preset the models actually get sent."""
        from prompt_factory import prompt_presets as _pp

        try:
            return _pp.set_active(
                cfg(), str((body or {}).get("kind") or ""),
                str((body or {}).get("id") or ""))
        except KeyError as e:
            raise HTTPException(404, str(e)) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/prompts/duplicate")
    def api_prompts_duplicate(body: dict):
        from prompt_factory import prompt_presets as _pp

        try:
            return _pp.duplicate_preset(
                cfg(), str((body or {}).get("kind") or ""),
                str((body or {}).get("id") or ""))
        except KeyError as e:
            raise HTTPException(404, str(e)) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/recycle/file")
    def api_recycle_file(id: str):
        """Serve one file out of the pool so it can be previewed.

        The pool lives outside outputs/, so /api/file cannot reach it — and
        should not, since that endpoint's whole job is refusing paths outside
        the gallery. This one only ever serves a file the index knows about.
        """
        from fastapi.responses import FileResponse

        from prompt_factory import recycle as _recycle

        if not re.fullmatch(r"[A-Za-z0-9_\-]+", id or ""):
            raise HTTPException(400, "bad id")
        c = cfg()
        root = _recycle.recycle_root(c)
        row = next((r for r in _recycle.list_items(c) if r.get("id") == id), None)
        if not row:
            raise HTTPException(404, "not in the pool")
        f = (root / id / str(row.get("filename"))).resolve()
        try:
            f.relative_to(root)          # never serve outside the pool
        except ValueError:
            raise HTTPException(403, "outside the pool") from None
        if not f.is_file():
            raise HTTPException(404, "file missing from the pool")
        return FileResponse(str(f))

    @app.post("/api/recycle/restore")
    def api_recycle_restore(body: dict):
        from prompt_factory import recycle as _recycle

        ids = [str(x) for x in (body or {}).get("ids") or []]
        if not ids:
            raise HTTPException(400, "nothing selected")
        res = _recycle.restore(cfg(), ids)
        gallery_svc.forget_cached()          # the files are back on disk
        gallery_svc.forget_listing()
        return res

    @app.post("/api/recycle/purge")
    def api_recycle_purge(body: dict):
        """Delete for good. The ONLY route in the app that truly erases a
        render, and it takes an explicit list — never 'everything visible'."""
        from prompt_factory import recycle as _recycle

        ids = [str(x) for x in (body or {}).get("ids") or []]
        if not ids:
            raise HTTPException(400, "nothing selected")
        return _recycle.purge(cfg(), ids)

    @app.post("/api/recycle/empty")
    def api_recycle_empty():
        from prompt_factory import recycle as _recycle

        return _recycle.empty(cfg())

    @app.post("/api/recycle/keep-days")
    def api_recycle_keep_days(body: dict):
        """How long a deleted picture waits before it dissolves."""
        from prompt_factory import recycle as _recycle

        try:
            days = max(1, min(365, int((body or {}).get("days"))))
        except (TypeError, ValueError) as exc:
            raise HTTPException(400, "days must be a whole number") from exc
        path = cfg_holder["path"] or str(Path(cfg()["_root"]) / "config.yaml")
        import yaml as _yaml

        p = Path(path)
        data = {}
        if p.is_file():
            try:
                data = _yaml.safe_load(p.read_text(encoding="utf-8")) or {}
            except Exception:
                data = {}
        data.setdefault("recycle", {})["keep_days"] = days
        p.write_text(_yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
                     encoding="utf-8")
        return {"ok": True, "keep_days": days, "stats": _recycle.stats(cfg())}

    @app.post("/api/gallery/upload")
    async def api_gallery_upload(
        files: list[UploadFile] = File(...),
        character: str = Form(""),
        day: str = Form(""),
    ):
        """Bring outside pictures and clips into the gallery.

        ``character`` blank puts them in the plain date folder — the same
        "unsorted" spot a render with no character name uses. A name files
        them under ``outputs/<Character>/<date>/``, matched case-insensitively
        so a typo does not start a second folder.

        ``day`` lets the caller say when the file was actually made (the
        browser knows each file's last-modified date). Anything unparseable
        falls back to today, and a date in the future is refused — an upload
        should not be able to invent a folder for next year.
        """
        import re as _re
        from datetime import datetime as _dt

        from prompt_factory import layout as _layout

        if not files:
            raise HTTPException(400, "no files")
        c = cfg()
        root = Path(c["paths"]["outputs"])
        if not root.is_absolute():
            root = Path(c.get("_root") or ROOT) / root
        root = root.resolve()

        today = _dt.now().strftime("%Y-%m-%d")
        want_day = str(day or "").strip()
        if not _layout._DAY_RE.match(want_day) or want_day > today:
            want_day = today

        who = _layout.resolve_character_name(root, character)
        dest_dir = _layout.character_dir(root, want_day, who)
        jdir = dest_dir / _layout.JSON_DIRNAME
        dest_dir.mkdir(parents=True, exist_ok=True)
        jdir.mkdir(parents=True, exist_ok=True)

        oks = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff",
               ".mp4", ".webm", ".mkv", ".mov"}
        saved, skipped, errors = [], [], []
        for uf in files:
            base = Path((uf.filename or "upload").replace("\\", "/")).name
            ext = Path(base).suffix.lower()
            if ext not in oks:
                skipped.append(f"{base}: not a picture or clip")
                continue
            safe = _re.sub(r"[^\w.\-]+", "_", base) or f"upload{ext}"
            target = _layout.unique_path(dest_dir / safe)
            try:
                data = await uf.read()
                if not data:
                    skipped.append(f"{base}: empty file")
                    continue
                target.write_bytes(data)
            except Exception as exc:
                errors.append(f"{base}: {exc}")
                continue
            # A sidecar, so the gallery's date and character filters see it the
            # same way they see a render rather than treating it as an orphan.
            try:
                (jdir / f"{target.stem}.json").write_text(
                    json.dumps({
                        "created_at": f"{want_day}T00:00:00",
                        "character_name": who,
                        "display_name": target.stem,
                        "gallery_filename": target.name,
                        "uploaded": True,
                        "original_filename": base,
                    }, indent=1),
                    encoding="utf-8",
                )
            except Exception:
                pass          # the picture matters more than its sidecar
            saved.append(str(target.relative_to(root)).replace("\\", "/"))

        gallery_svc.forget_listing()
        return {"ok": True, "saved": saved, "count": len(saved),
                "skipped": skipped, "errors": errors,
                "character": who, "day": want_day,
                "folder": str(dest_dir.relative_to(root)).replace("\\", "/")}

    @app.post("/api/gallery/move")
    def api_gallery_move(body: MoveBody):
        """File the selected pictures under a character.

        Each one lands in ``outputs/<the day it was made>/<Character>/`` — its
        own day, never today's. Moving a picture is filing it, not remaking
        it, so a batch spread over three nights goes back to those three
        nights and the date filter still agrees with the folder tree.
        """
        if not body.paths:
            raise HTTPException(400, "nothing selected")
        res = gallery_svc.move_gallery_items(cfg(), body.paths, body.character)
        # The finished-preview board still points at the old locations.
        try:
            from prompt_factory.gen_progress import BOARD

            for p in body.paths:
                try:
                    BOARD.remove_finished(rel_path=p, path=p, index=None)
                except Exception:
                    pass
        except Exception:
            pass
        return res

    @app.post("/api/gallery/delete")
    def api_gallery_delete(body: DeleteBody):
        """Destroy files AND scrub every ghost of them in one shot:
        finished-preview board entries + LTX history rows (videos)."""
        res = gallery_svc.delete_gallery_items(cfg(), body.paths)
        try:
            from prompt_factory.gen_progress import BOARD

            for p in body.paths:
                try:
                    BOARD.remove_finished(rel_path=p, path=p, index=None)
                except Exception:
                    pass
        except Exception:
            pass
        try:
            import sqlite3 as _sq3

            names = {Path(str(p)).name for p in body.paths if p}
            if names:
                con = _sq3.connect(_LTX_HISTORY_DB)
                try:
                    for n in names:
                        # tombstone first so the logger can't resurrect the rows
                        for (pid,) in con.execute(
                            "SELECT prompt_id FROM jobs WHERE out_file=? OR out_path LIKE ?",
                            (n, f"%{n}"),
                        ).fetchall():
                            _ltx_hist_tombstone(con, pid)
                        con.execute(
                            "DELETE FROM jobs WHERE out_file=? OR out_path LIKE ?",
                            (n, f"%{n}"),
                        )
                    con.commit()
                finally:
                    con.close()
        except Exception:
            pass
        return res

    # ── Vision (image → prompt) ──────────────────────────────
    @app.get("/api/vision/styles")
    def api_vision_styles():
        from prompt_factory.vision.caption import STYLE_PRESETS

        return {
            "styles": [
                {"id": k, "label": v.get("label") or k} for k, v in STYLE_PRESETS.items()
            ]
        }

    @app.post("/api/vision/caption")
    def api_vision_caption(body: VisionCaptionBody):
        """JSON: image as base64 or data_url → generation prompt via vision LLM."""
        import base64 as _b64

        from prompt_factory.vision.caption import caption_image

        c = cfg()
        b64 = (body.image_base64 or "").strip()
        mime = body.mime or "image/png"
        if not b64 and body.data_url:
            data_url = body.data_url
            if data_url.startswith("data:") and "," in data_url:
                header, b64 = data_url.split(",", 1)
                if "image/jpeg" in header or "image/jpg" in header:
                    mime = "image/jpeg"
                elif "image/webp" in header:
                    mime = "image/webp"
                elif "image/png" in header:
                    mime = "image/png"
            else:
                raise HTTPException(400, "data_url must be a data:image/...;base64,... URL")
        if not b64:
            raise HTTPException(400, "image_base64 or data_url required")
        try:
            raw = _b64.b64decode(b64)
        except Exception as e:
            raise HTTPException(400, f"invalid base64: {e}") from e
        result = caption_image(
            c,
            image_bytes=raw,
            mime=mime,
            style=str(body.style or "sd_tags"),
            extra_instruction=str(body.extra or ""),
            ensure_server=bool(body.ensure_server),
        )
        if not result.get("ok"):
            # 503 so UI can show LLM-not-ready separately from bad image
            err = result.get("error") or "caption failed"
            hint = result.get("hint") or ""
            raise HTTPException(503 if "LLM" in err or "llama" in err.lower() else 400, err + ((" — " + hint) if hint else ""))
        return result

    # ── Detail ───────────────────────────────────────────────
    @app.get("/api/detail/detectors")
    def api_detectors():
        return detail_svc.list_available_detectors(cfg())

    @app.post("/api/detail/detect")
    def api_detect(body: DetectBody):
        try:
            return detail_svc.detect_only(
                cfg(), image_path=body.image_path, detailers=body.detailers
            )
        except Exception as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/detail/run")
    def api_detail_run(body: DetailRunBody):
        try:
            return detail_svc.run_detail(
                cfg(),
                run_id=body.run_id,
                source_path=body.image_path,
                detailers=body.detailers,
                dry_run=body.dry_run,
                overrides={
                    "checkpoint": body.checkpoint,
                    "extra_prompt": body.extra_prompt,
                    "negative": body.negative,
                    "denoise": body.denoise,
                    "steps": body.steps,
                    "cfg": body.cfg,
                    "conf": body.conf,
                    "max_detections": body.max_detections,
                },
            )
        except Exception as e:
            raise HTTPException(400, str(e)) from e

    # ── Deferred upscale queue ───────────────────────────────────────
    # Upscales must NEVER cut into a run. PF submits one Comfy prompt at a
    # time, so a direct upscale would execute between images. Instead we park
    # requests here and a worker drains them once PF is fully idle.
    _ups_q: list[dict] = []
    _ups_lock = threading.Lock()
    _ups_state: dict = {"worker": None, "current": None, "done": [], "failed": []}

    def _ups_pump() -> None:
        from prompt_factory.gen_progress import BOARD

        while True:
            time.sleep(3)
            with _ups_lock:
                if not _ups_q:
                    _ups_state["worker"] = None
                    return
                if BOARD.is_running():
                    continue          # a run owns the GPU — wait it out
                job = _ups_q.pop(0)
                _ups_state["current"] = job.get("source_path")
            try:
                res = detail_svc.run_upscale(cfg(), **job)
                _ups_state["done"].append(res.get("out") or job.get("source_path"))
                BOARD.log(f"upscale done: {Path(str(res.get('out') or '')).name}")
            except Exception as e:
                _ups_state["failed"].append(f"{job.get('source_path')}: {e}")
                try:
                    BOARD.log(f"upscale FAILED: {e}")
                except Exception:
                    pass
            finally:
                _ups_state["current"] = None

    @app.get("/api/detail/upscale/models")
    def api_detail_upscale_models():
        """Whatever ESRGAN-style models ComfyUI can actually see."""
        from prompt_factory.comfy.client import ComfyClient as _CC

        url = cfg().get("paths", {}).get("comfy_url", "http://127.0.0.1:7823")
        try:
            info = _CC(url).object_info("UpscaleModelLoader")
            spec = info["UpscaleModelLoader"]["input"]["required"]["model_name"]
            names = spec[1].get("options") if isinstance(spec[1], dict) else spec[0]
            if not isinstance(names, list):
                names = spec[0] if isinstance(spec[0], list) else []
        except Exception:
            names = []
        return {"models": names, "default": "4x-UltraSharp.pth"}

    @app.post("/api/detail/upscale")
    def api_detail_upscale(body: DetailUpscaleBody):
        from prompt_factory.gen_progress import BOARD

        job = {
            "run_id": body.run_id,
            "source_path": body.image_path,
            "scale": body.scale,
            "dry_run": body.dry_run,
            "model_name": (body.model_name or None),
        }
        # Idle and nothing waiting → do it now (instant feedback, old behaviour)
        with _ups_lock:
            backlog = len(_ups_q)
        if not BOARD.is_running() and backlog == 0:
            try:
                return detail_svc.run_upscale(cfg(), **job)
            except Exception as e:
                raise HTTPException(400, str(e)) from e
        # Otherwise queue behind every pending run
        with _ups_lock:
            _ups_q.append(job)
            pos = len(_ups_q)
            if _ups_state["worker"] is None:
                t = threading.Thread(target=_ups_pump, daemon=True, name="pf-upscale-q")
                _ups_state["worker"] = t
                t.start()
        try:
            BOARD.log(f"upscale queued (#{pos}) — runs after the current run finishes")
        except Exception:
            pass
        return {"queued": True, "position": pos, "out": None,
                "message": f"queued #{pos} — will run after the current run finishes"}

    @app.get("/api/detail/upscale/queue")
    def api_detail_upscale_queue():
        with _ups_lock:
            return {
                "pending": len(_ups_q),
                "items": [Path(str(j.get("source_path") or "")).name for j in _ups_q],
                "current": _ups_state.get("current"),
                "done": _ups_state["done"][-10:],
                "failed": _ups_state["failed"][-5:],
            }

    @app.get("/api/detail/temps")
    def api_temps(run_id: str):
        return {"temps": detail_svc.list_temps(cfg(), run_id)}

    @app.post("/api/detail/accept")
    def api_accept(body: TempBody):
        try:
            return detail_svc.accept_temp(cfg(), body.run_id, body.temp_id)
        except Exception as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/detail/reject")
    def api_reject(body: TempBody):
        return detail_svc.reject_temp(cfg(), body.run_id, body.temp_id)

    @app.post("/api/detail/rerun")
    def api_rerun(body: RerunBody):
        try:
            return detail_svc.rerun_detail(
                cfg(),
                run_id=body.run_id,
                temp_id=body.temp_id,
                source_path=body.source_path,
                detailers=body.detailers,
            )
        except Exception as e:
            raise HTTPException(400, str(e)) from e

    # ── Tags ─────────────────────────────────────────────────
    @app.get("/api/complete")
    def api_complete(q: str, limit: int = 20):
        c = cfg()
        conn = ensure_db(db_path(c), c.get("asset_categories"))
        hits = autocomplete(
            conn,
            q,
            sources=c.get("tags", {}).get("sources"),
            limit=limit,
        )
        conn.close()
        return {"hits": hits}

    # ── LTX animated WebP ────────────────────────────────────
    def _load_ltx_lora_manifest() -> dict[str, Any]:
        """Load manifests/loras_ltx.json (catalog + essential download links)."""
        path = ROOT / "manifests" / "loras_ltx.json"
        if not path.is_file():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    @app.get("/api/ltx/stack")
    def api_ltx_stack():
        from prompt_factory.ltx.loras import build_ltx_lora_stack, search_ltx_loras

        c = cfg()
        conn = ensure_db(db_path(c), c.get("asset_categories"))
        stack = build_ltx_lora_stack(c, conn=conn)
        enh = [s.name for s in stack if s.is_base_stack or s.source == "enhancer"]
        cands = search_ltx_loras(conn, c, limit=40, exclude_names=enh)
        # Disk/DB name stems for installed detection
        installed_stems: set[str] = set()
        for row in cands:
            n = str(row.get("name") or "")
            installed_stems.add(n.lower())
            ref = str(row.get("comfy_ref") or row.get("rel_path") or "")
            if ref:
                installed_stems.add(Path(ref).stem.lower())
        for s in stack:
            installed_stems.add(s.name.lower())
            if s.comfy_ref:
                installed_stems.add(Path(s.comfy_ref).stem.lower())
        conn.close()

        manifest = _load_ltx_lora_manifest()
        catalog_raw = list(manifest.get("items") or [])
        essential_raw = list(manifest.get("essential_items") or [])
        # Catalog for dropdown: prefer installed DB hits; append manifest extras with download urls
        catalog: list[dict[str, Any]] = []
        seen_stems: set[str] = set()
        for row in cands:
            stem = Path(str(row.get("name") or row.get("comfy_ref") or "x")).stem.lower()
            if stem in seen_stems:
                continue
            seen_stems.add(stem)
            catalog.append(
                {
                    "name": row.get("name"),
                    "comfy_ref": row.get("comfy_ref") or row.get("rel_path"),
                    "source": "installed",
                    "installed": True,
                    "selectable": True,
                    "url": None,
                    "page": None,
                    "filename": Path(str(row.get("comfy_ref") or row.get("name") or "")).name,
                    "thumbs_up": None,
                    "creator": None,
                    "model_name": None,
                }
            )
        for it in catalog_raw:
            fname = it.get("filename") or ""
            stem = Path(fname).stem.lower() if fname else str(it.get("id") or "").lower()
            if not stem or stem in seen_stems:
                # Enrich installed entry with download page if we have a match
                if stem in seen_stems:
                    for c_entry in catalog:
                        if Path(str(c_entry.get("filename") or c_entry.get("name") or "")).stem.lower() == stem:
                            c_entry["url"] = c_entry.get("url") or it.get("url")
                            c_entry["page"] = c_entry.get("page") or it.get("page")
                            c_entry["creator"] = it.get("creator")
                            c_entry["model_name"] = it.get("model_name")
                            c_entry["thumbs_up"] = it.get("thumbs_up")
                            break
                continue
            seen_stems.add(stem)
            installed = stem in installed_stems
            catalog.append(
                {
                    "name": it.get("name") or Path(fname).stem,
                    "comfy_ref": f"LTX-2.3/{fname}" if fname else None,
                    "source": "catalog",
                    "installed": installed,
                    "selectable": installed,  # only runnable once on disk / in DB
                    "url": it.get("url"),
                    "page": it.get("page"),
                    "filename": fname,
                    "thumbs_up": it.get("thumbs_up"),
                    "creator": it.get("creator"),
                    "model_name": it.get("model_name"),
                    "size_mb": it.get("size_mb"),
                    "trained_words": it.get("trained_words") or [],
                }
            )

        return {
            "stack": [s.to_dict() for s in stack],
            "max_total": ((c.get("ltx") or {}).get("loras") or {}).get("max_total", 3),
            "candidates": cands,  # installed only (backward compat)
            "catalog": catalog,  # installed + Civitai catalog for dropdown
            "essential": essential_raw,
            "manifest_fetched_at": manifest.get("fetched_at"),
            "manifest_source": manifest.get("source_search"),
            "model": (c.get("ltx") or {}).get("model"),
            "dual_clip": (c.get("ltx") or {}).get("dual_clip"),
            "vae": (c.get("ltx") or {}).get("vae"),
            "i2v": (c.get("ltx") or {}).get("i2v"),
            "output": (c.get("ltx") or {}).get("output"),
        }

    @app.get("/api/ltx/loras-catalog")
    def api_ltx_loras_catalog():
        """Full LTX LoRA download catalog from manifests/loras_ltx.json."""
        manifest = _load_ltx_lora_manifest()
        if not manifest:
            # No catalog ships with The Forge: an empty list, not an error.
            return {"items": [], "essential_items": [], "item_count": 0, "essential_count": 0,
                    "subdir": "loras/LTX-2.3", "description": "No LoRA catalog. Download LoRAs in The Summoning Circle."}
        return manifest

    def _ltx_import_dir(c: dict) -> Path:
        from datetime import datetime

        root = Path(c["paths"]["outputs"]).resolve() / "_imports" / "ltx"
        batch = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = root / batch
        dest.mkdir(parents=True, exist_ok=True)
        return dest

    def _ltx_item_from_path(p: Path, *, bucket: str = "import") -> dict[str, Any]:
        p = p.resolve()
        # rel_path must be relative to the outputs root (posix), because the UI
        # builds /api/file?path=<rel_path> and that endpoint joins it under
        # outputs/. Using just p.name resolved to outputs/<name> → 404 → the
        # "Open file(s) / Open folder / From path" thumbnails showed broken links.
        c = cfg()
        out_root = Path(c["paths"]["outputs"])
        if not out_root.is_absolute():
            out_root = Path(c.get("_root") or ROOT) / out_root
        out_root = out_root.resolve()
        try:
            rel = p.relative_to(out_root).as_posix()
        except ValueError:
            rel = p.name  # outside outputs (shouldn't happen for staged imports)
        return {
            "path": str(p),
            "rel_path": rel,
            "filename": p.name,
            "display_name": p.stem,
            "bucket": bucket,
            "run_id": "",
            "meta": {},
            "external": True,
        }

    def _collect_image_files(src: Path, *, recursive: bool) -> list[Path]:
        if src.is_file():
            if src.suffix.lower() in _LTX_IMAGE_EXTS:
                return [src.resolve()]
            return []
        if not src.is_dir():
            return []
        files: list[Path] = []
        if recursive:
            for p in src.rglob("*"):
                if p.is_file() and p.suffix.lower() in _LTX_IMAGE_EXTS:
                    files.append(p.resolve())
        else:
            for p in src.iterdir():
                if p.is_file() and p.suffix.lower() in _LTX_IMAGE_EXTS:
                    files.append(p.resolve())
        files.sort(key=lambda x: str(x).lower())
        return files

    def _stage_images_for_ltx(
        c: dict,
        sources: list[Path],
        *,
        force_copy: bool = True,
    ) -> list[dict[str, Any]]:
        """
        Ensure each image is under outputs/ so /api/file can preview it.
        Copies into outputs/_imports/ltx/<batch>/ when outside outputs.
        """
        import shutil
        import re

        out_root = Path(c["paths"]["outputs"]).resolve()
        need_copy: list[Path] = []
        staged: list[dict[str, Any]] = []
        for src in sources:
            src = src.resolve()
            if not src.is_file():
                continue
            try:
                src.relative_to(out_root)
                under = True
            except ValueError:
                under = False
            if under and not force_copy:
                staged.append(_ltx_item_from_path(src, bucket="outputs"))
            else:
                need_copy.append(src)

        if need_copy:
            dest_dir = _ltx_import_dir(c)
            used_names: set[str] = set()
            for src in need_copy:
                safe = re.sub(r"[^\w.\-]+", "_", src.name, flags=re.UNICODE)
                if not safe or safe.startswith("."):
                    safe = f"img{src.suffix.lower() or '.png'}"
                name = safe
                n = 1
                while name.lower() in used_names or (dest_dir / name).exists():
                    stem = Path(safe).stem
                    name = f"{stem}_{n}{Path(safe).suffix}"
                    n += 1
                used_names.add(name.lower())
                dest = dest_dir / name
                shutil.copy2(src, dest)
                item = _ltx_item_from_path(dest, bucket="import")
                item["source_original"] = str(src)
                staged.append(item)
        return staged

    @app.post("/api/ltx/import-upload")
    async def api_ltx_import_upload(files: list[UploadFile] = File(...)):
        """Browser Open file(s) / Open folder — multipart upload into outputs/_imports/ltx."""
        import re

        c = cfg()
        if not files:
            raise HTTPException(400, "no files")
        dest_dir = _ltx_import_dir(c)
        items: list[dict[str, Any]] = []
        used: set[str] = set()
        for uf in files:
            raw_name = uf.filename or "image.png"
            # strip webkitdirectory relative paths → basename
            base = Path(raw_name.replace("\\", "/")).name
            ext = Path(base).suffix.lower()
            if ext not in _LTX_IMAGE_EXTS:
                continue
            safe = re.sub(r"[^\w.\-]+", "_", base, flags=re.UNICODE) or f"img{ext}"
            name = safe
            n = 1
            while name.lower() in used or (dest_dir / name).exists():
                name = f"{Path(safe).stem}_{n}{ext}"
                n += 1
            used.add(name.lower())
            dest = dest_dir / name
            data = await uf.read()
            if not data:
                continue
            dest.write_bytes(data)
            item = _ltx_item_from_path(dest, bucket="import")
            item["upload_name"] = raw_name
            items.append(item)
        if not items:
            raise HTTPException(400, "no supported images (png/jpg/webp/bmp)")
        return {
            "items": items,
            "count": len(items),
            "import_dir": str(dest_dir),
            "mode": "upload",
        }

    @app.post("/api/ltx/import-local")
    def api_ltx_import_local(body: LtxImportLocalBody):
        """Open file or folder by absolute path on the machine running Prompt Factory."""
        c = cfg()
        raw = (body.path or "").strip().strip('"')
        if not raw:
            raise HTTPException(400, "path required")
        src = Path(raw)
        if not src.exists():
            raise HTTPException(404, f"path not found: {raw}")
        files = _collect_image_files(src, recursive=bool(body.recursive))
        if not files:
            raise HTTPException(400, "no images found at path")
        # Cap runaway folder imports
        max_n = 200
        truncated = len(files) > max_n
        files = files[:max_n]
        out_root = Path(c["paths"]["outputs"]).resolve()
        force_copy = bool(body.stage_copy)
        # Always stage outside outputs so previews work via /api/file
        for f in files:
            try:
                f.relative_to(out_root)
            except ValueError:
                force_copy = True
                break
        items = _stage_images_for_ltx(c, files, force_copy=force_copy)
        return {
            "items": items,
            "count": len(items),
            "truncated": truncated,
            "source_path": str(src.resolve()),
            "mode": "local",
        }

    # ── Permanent LTX source folders (persisted; live-served, no copy) ────────
    def _ltx_saved_folders(c: dict) -> list[str]:
        raw = ((c.get("ltx") or {}).get("source_folders")) or []
        out: list[str] = []
        for f in raw:
            s = str(f).strip()
            if s and s not in out:
                out.append(s)
        return out

    def _persist_ltx_folders(c: dict, folders: list[str]) -> None:
        import yaml as _yaml

        path = c.get("_config_path") or (Path(c["_root"]) / "config.yaml")
        text = Path(path).read_text(encoding="utf-8")
        data = _yaml.safe_load(text) or {}
        data.setdefault("ltx", {})["source_folders"] = folders
        Path(path).write_text(
            _yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )

    # The folder these files used to live in, on the machine this was built
    # on. Only ever used to KEEP an existing install working — never created.
    DOCS_LEGACY = str(Path.home() / "Documents")

    def _swarm_roots() -> list[Path]:
        """SwarmUI Models folders on this machine, best first."""
        from prompt_factory.model_roots import model_roots

        return [r for r in model_roots(cfg()) if (r / "Stable-Diffusion").is_dir()]

    def _comfy_output_root() -> str:
        """Where ComfyUI writes its renders on this machine.

        Config first, then the output/ folder beside any discovered ComfyUI
        models root, then the project's own outputs/. Used to be hard-coded to
        one developer's home folder, username and all.
        """
        c = cfg()
        want = ((c.get("paths") or {}).get("comfy_output") or "").strip()
        if want:
            return str(Path(want).expanduser())

        # The install we actually talk to. Config already names it, and asking
        # it first avoids the trap that made this wrong: the first model root
        # happened to belong to SwarmUI, whose output/ folder is NOT where
        # ComfyUI writes clips — so LTX looked in an empty directory and said
        # "no preview available" about a video that had rendered fine.
        cdir = str((c.get("ltx") or {}).get("comfy_dir") or "").strip()
        if cdir:
            cand = Path(cdir).expanduser() / "output"
            if cand.is_dir():
                return str(cand)

        from prompt_factory.model_roots import model_roots

        # Only a root that really is a ComfyUI tree — a sibling output/ alone
        # is not enough, plenty of tools have one.
        for r in model_roots(c):
            base = r.parent
            cand = base / "output"
            if cand.is_dir() and (base / "comfy_extras").is_dir():
                return str(cand)
        for r in model_roots(c):
            cand = r.parent / "output"
            if cand.is_dir():
                return str(cand)
        return str(Path(c["_root"]) / "outputs")

    def _machine_path(key: str, legacy: str, fallback) -> str:
        """Resolve a path that used to be hard-coded to one developer's box.

        Order: an explicit `paths.<key>` in config.yaml, then the legacy
        location if it still exists (so an existing install keeps its data),
        then a sane per-project default. Nothing here names a user or a drive.
        """
        from pathlib import Path as _P

        want = ((cfg().get("paths") or {}).get(key) or "").strip()
        if want:
            return str(_P(want).expanduser())
        try:
            if legacy and _P(legacy).exists():
                return legacy          # do not orphan an existing install
        except OSError:
            pass
        return str(fallback)

    # ---- LTX history logger (standalone comfy_logger.py daemon) ----------
    _LOGGER_SCRIPT = _machine_path(
        "comfy_logger", rf"{DOCS_LEGACY}\comfy_logger.py",
        Path(cfg()["_root"]) / "tools" / "comfy_logger.py")
    _LOGGER_PID = _machine_path(
        "comfy_logger_pid", rf"{DOCS_LEGACY}\.comfy_logger.pid",
        Path(cfg()["_root"]) / "data" / ".comfy_logger.pid")

    def _logger_running() -> bool:
        import os
        import subprocess as _sp

        if not os.path.isfile(_LOGGER_PID):
            return False
        try:
            pid = int(open(_LOGGER_PID, encoding="ascii").read().strip())
        except Exception:
            return False
        try:
            out = _sp.run(["tasklist", "/FI", f"PID eq {pid}"],
                          capture_output=True, text=True, timeout=6).stdout
            return str(pid) in out
        except Exception:
            return False

    def _logger_start() -> bool:
        import os
        import subprocess as _sp
        import sys

        if _logger_running():
            return True
        if not os.path.isfile(_LOGGER_SCRIPT):
            return False
        flags = getattr(_sp, "CREATE_NO_WINDOW", 0) | getattr(_sp, "DETACHED_PROCESS", 0)
        _sp.Popen([sys.executable, _LOGGER_SCRIPT, "--daemon"],
                  stdout=_sp.DEVNULL, stderr=_sp.DEVNULL, creationflags=flags)
        return True

    def _logger_stop() -> None:
        import subprocess as _sp
        import sys

        try:
            _sp.run([sys.executable, _LOGGER_SCRIPT, "--stop"],
                    capture_output=True, timeout=10)
        except Exception:
            pass

    def _persist_ltx_logging(c: dict, enabled: bool) -> None:
        import yaml as _yaml

        path = c.get("_config_path") or (Path(c["_root"]) / "config.yaml")
        data = _yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        data.setdefault("ltx", {}).setdefault("logging", {})["enabled"] = bool(enabled)
        Path(path).write_text(
            _yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8"
        )

    @app.get("/api/ltx/logger")
    def api_ltx_logger_get():
        c = cfg()
        enabled = bool(((c.get("ltx") or {}).get("logging") or {}).get("enabled", True))
        return {"enabled": enabled, "running": _logger_running()}

    @app.post("/api/ltx/logger")
    def api_ltx_logger_set(body: dict):
        enabled = bool(body.get("enabled"))
        _persist_ltx_logging(cfg(), enabled)
        if enabled:
            _logger_start()
        else:
            _logger_stop()
        return {"ok": True, "enabled": enabled, "running": _logger_running()}

    # Auto-start the logger on PF boot if it was left enabled.
    try:
        if bool(((cfg().get("ltx") or {}).get("logging") or {}).get("enabled", True)):
            _logger_start()
    except Exception:
        pass

    # ---- LTX video history (reads the standalone logger's SQLite DB) --------
    _LTX_HISTORY_DB = _machine_path(
        "ltx_history_db", rf"{DOCS_LEGACY}\comfy_ltx_history.db",
        Path(cfg()["_root"]) / "data" / "comfy_ltx_history.db")

    def _ltx_hist_tombstone(con, pid: str) -> None:
        """Mark a prompt_id as user-removed so the logger daemon (which
        re-ingests Comfy /history) can never resurrect it."""
        con.execute(
            "CREATE TABLE IF NOT EXISTS removed(prompt_id TEXT PRIMARY KEY, removed_ts REAL)"
        )
        con.execute(
            "INSERT OR IGNORE INTO removed(prompt_id, removed_ts) VALUES(?, ?)",
            (pid, time.time()),
        )
    _LTX_OUTPUT_BASE = _comfy_output_root()

    def _ltx_hist_rows(limit: int = 200) -> list[dict]:
        import os
        import sqlite3

        if not os.path.isfile(_LTX_HISTORY_DB):
            return []
        con = sqlite3.connect(_LTX_HISTORY_DB)
        con.row_factory = sqlite3.Row
        try:
            cur = con.execute(
                "SELECT prompt_id,status,render_s,finished_ts,out_file,out_path,"
                "model,loras,seed,prompt,width,height,fps,frames,size_mb "
                "FROM jobs WHERE status='success' AND out_file<>'' "
                "ORDER BY finished_ts DESC LIMIT ?", (int(limit),))
            return [dict(r) for r in cur.fetchall()]
        finally:
            con.close()

    # ── Text-to-Video (t2v) ──────────────────────────────────────────
    # Self-contained: dummy frame + text_to_video bypass (proven 2026-08-13).
    # Runs in a background thread; the finished clip is logged into the same
    # LTX history DB so it appears in the Video history grid.
    _t2v_state: dict = {"running": False, "phase": "idle", "started": 0.0,
                        "elapsed": 0, "prompt": "", "result": None, "error": None,
                        "prompt_id": None}
    _t2v_lock = threading.Lock()

    def _t2v_worker(prompt: str, seconds: int, w: int, h: int, seed: int, smooth: bool, nsfw: bool = True):
        import os as _os
        import sqlite3 as _sq

        from PIL import Image as _Img

        from prompt_factory.comfy.client import ComfyClient
        from prompt_factory.ltx.workflow import build_ltx_validated_workflow
        from prompt_factory.gen_progress import BOARD

        c = cfg()
        ltx = c.get("ltx") or {}
        url = str(ltx.get("comfy_url") or "http://127.0.0.1:7999")
        out_base = Path(str((ltx.get("comfy_dir") or _LTX_OUTPUT_BASE))) / "output" \
            if not str(_LTX_OUTPUT_BASE).endswith("output") else Path(_LTX_OUTPUT_BASE)
        t0 = time.time()
        try:
            with _t2v_lock:
                _t2v_state.update(running=True, phase="freeing VRAM", started=t0,
                                  prompt=prompt, result=None, error=None, prompt_id=None)
            # free prompt-writer VRAM before the video model loads
            try:
                from prompt_factory.vram.efficiency import free_prompt_llms
                free_prompt_llms(c, lambda m: None)
            except Exception:
                pass

            # Video engine down? Start it and show the user what's happening.
            from prompt_factory.ltx import progress as ltx_prog
            from prompt_factory.ltx.autostart import ensure_ltx_comfy

            ltx_prog.begin("t2v", prompt)
            ltx_prog.set_segment("engine")

            def _t2v_status(msg: str) -> None:
                with _t2v_lock:
                    _t2v_state["phase"] = msg

            eng = ensure_ltx_comfy(c, on_status=_t2v_status)
            if not eng["alive"]:
                raise RuntimeError(eng.get("error") or "video ComfyUI failed to start")
            if eng["started"]:
                with _t2v_lock:
                    _t2v_state["phase"] = f"video engine started ({eng['waited_s']}s) — generating"
            ltx_prog.set_segment("load")

            client = ComfyClient(url)
            # live step feed for the segmented progress bar
            client.start_progress_listen(on_progress=ltx_prog.event)
            # neutral dummy frame (bypassed, but the loader needs a valid image)
            dummy = Path(str(c.get("paths", {}).get("models_root") or "models")) / "_t2v_dummy.png"
            dummy.parent.mkdir(parents=True, exist_ok=True)
            _Img.new("RGB", (w, h), (64, 64, 64)).save(dummy)
            image_name = client.upload_image(dummy)

            with _t2v_lock:
                _t2v_state["phase"] = "generating"
            pretty = re.sub(r"[^A-Za-z0-9]+", "_", prompt)[:60].strip("_") or "t2v"
            from prompt_factory.ltx.workflow import ltx_variant_overrides

            var_model, var_cfg = ltx_variant_overrides(
                {**ltx, "variant": "nsfw" if nsfw else "sfw"}
            )
            wf = build_ltx_validated_workflow(
                image_name=image_name, positive=prompt,
                negative=str(ltx.get("negative") or "") or None,
                width=w, height=h, seconds=seconds, seed=seed,
                filename_prefix=f"VIDEO/LTX/T2V/{pretty}",
                temporal_x2=bool(smooth), text_to_video=True,
                model_name=var_model, cfg=var_cfg,
            )
            pid = client.queue_prompt(wf)
            client.set_progress_prompt_id(pid)
            ltx_prog.set_prompt_id(pid)
            with _t2v_lock:
                _t2v_state["prompt_id"] = pid
            hist = client.wait_history(pid, timeout=float(ltx.get("timeout_sec") or 1800), poll=2.0)
            client.stop_progress_listen()
            imgs = client.collect_output_images(hist)
            vid = next((x for x in imgs if x["filename"].lower().endswith((".mp4", ".webm", ".mkv"))), None)
            if not vid:
                raise RuntimeError("t2v produced no video file")
            full = out_base / (vid.get("subfolder") or "") / vid["filename"]
            render_s = time.time() - t0
            # log into the LTX history DB so it shows in the Video history grid
            try:
                con = _sq.connect(_LTX_HISTORY_DB)
                con.execute(
                    "INSERT OR REPLACE INTO jobs(prompt_id,status,started_ts,finished_ts,"
                    "render_s,out_file,out_subfolder,out_path,model,seed,prompt,width,height,logged_ts) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (pid, "success", t0, time.time(), render_s, vid["filename"],
                     vid.get("subfolder", ""), str(full),
                     str((ltx.get("model") or {}).get("name") or ""), seed,
                     f"[T2V {seconds}s{'' if nsfw else ' SFW'}] " + prompt, w, h, time.time()),
                )
                con.commit(); con.close()
            except Exception:
                pass
            with _t2v_lock:
                _t2v_state.update(running=False, phase="done",
                                  result={"prompt_id": pid, "file": vid["filename"],
                                          "src": f"/api/ltx/history/file?pid={pid}",
                                          "render_s": round(render_s)})
            try:
                from prompt_factory.ltx import progress as ltx_prog

                ltx_prog.finish()
            except Exception:
                pass
            try:
                BOARD.log(f"t2v done: {vid['filename']} ({render_s:.0f}s)")
            except Exception:
                pass
        except Exception as e:
            try:
                from prompt_factory.ltx import progress as ltx_prog

                ltx_prog.finish(error=str(e)[:200])
            except Exception:
                pass
            with _t2v_lock:
                _t2v_state.update(running=False, phase="error", error=str(e)[:400])

    # ── Video queue: t2v + i2v share ONE GPU — jobs line up and run in
    # submit order instead of rejecting while something is rendering.
    # Persists to disk so a reboot (esp. a guard reboot) can resume. ───
    _vidq_lock = threading.Lock()
    _vidq: list[dict] = []
    # "lanes" holds the instance ids that already have a worker thread. One
    # lane per render box = both boxes render at the same time.
    _vidq_state: dict = {"started": False, "n": 0, "lanes": set()}
    _vidq_meta = {"paused": False, "resume_at": None, "pause_reason": ""}
    from prompt_factory import comfy_autostart as _autostart
    from prompt_factory.queue import drives as _drives
    from prompt_factory import instances as _instances
    from prompt_factory.queue import ahead as _ahead
    from prompt_factory.queue import engine_back as _engine_back

    def _drive_note(msg: str) -> None:
        from prompt_factory import events as _ev

        _ev.log("drive", msg)

    _drive_watch = _drives.DriveWatch(_drive_note)
    _drive_need = {"at": 0.0, "letters": []}

    def _drive_gone() -> str:
        """'D:' while a drive that renders need is missing, else ''."""
        if time.monotonic() - _drive_need["at"] > 10 or not _drive_need["at"]:
            try:
                _drive_need["letters"] = _drives.letters(load_config(cfg_holder["path"]))
            except Exception:  # noqa: BLE001
                pass                    # settings being saved right now: keep the last answer
            _drive_need["at"] = time.monotonic()
        return _drive_watch.missing(_drive_need["letters"])

    def _line_meta(meta: dict) -> dict:
        """The line's state as the apps show it: waiting for a drive looks like a pause with that reason."""
        gone = "" if meta.get("paused") else _drive_gone()
        if gone:
            meta.update(paused=True, resume_at=None,
                        pause_reason=f"drive {gone} is not there, the line starts again when it is back")
        return meta

    _engine_heal = {"t": 0.0}   # when the queue last tried to start a downed engine

    def _own_comfy(c: dict | None = None) -> str:
        return str(((c or cfg()).get("paths") or {}).get("comfy_url") or "http://127.0.0.1:7823").rstrip("/")

    def _engine_start() -> None:
        """Start this PC's own ComfyUI: the installer's one, else the task the Restart button runs."""
        _engine_heal["t"] = time.time()
        state = _autostart.state(_own_comfy())
        if state == "dead":
            _autostart.restart(cfg())
        if state:
            return
        from prompt_factory.llm import client as _llmc

        _llmc._restart_engine(Path(__file__).resolve().parents[2])

    def _engine_note(msg: str) -> None:
        from prompt_factory import events as _ev

        _ev.log("engine", msg)

    _engine_watch = _engine_back.EngineBack(
        lambda: (_engine_heal.update(t=time.time()), _autostart.restart(cfg())), _engine_note,
        lambda: _autostart.state(_own_comfy()))
    # FORGE_QUEUE_FILE lets the tests keep their own queue: an app that loads the
    # live file re-saves it (paused), which is not something a test may do.
    import os as _os_q

    _VIDQ_PATH = (Path(_os_q.environ["FORGE_QUEUE_FILE"]) if _os_q.environ.get("FORGE_QUEUE_FILE")
                  else Path(__file__).resolve().parents[2] / "data" / "video_queue.json")
    # The queue lives in data/video_queue.db (one row per job; only changes are
    # written). The old video_queue.json is moved in at the first start.
    from prompt_factory.queue.store import JobDict as _JobDict
    from prompt_factory.queue.store import QueueStore as _QueueStore

    _vidq_store = _QueueStore(_VIDQ_PATH)

    # ── Batch stats ledger. The SERVER records who rendered what — the page
    # cannot be trusted to count (F5, background-tab throttling, snapshot
    # trimming all lose records). One file per Quick Conjure batch; the
    # run-done popup reads it back. Last 20 batches kept. ────────────────
    _batch_lock = threading.Lock()
    # FORGE_BATCH_DIR: tests keep their own ledger folder. A test run used to
    # push the real ledgers out of the "last 20" and delete them.
    _BATCH_DIR = (Path(_os_q.environ["FORGE_BATCH_DIR"]) if _os_q.environ.get("FORGE_BATCH_DIR")
                  else Path(__file__).resolve().parents[2] / "data" / "batch_stats")

    def _batch_path(bid: str) -> Path:
        return _BATCH_DIR / f"{bid}.json"

    def _batch_init(bid: str, ids: list[str]) -> None:
        """Open a batch's ledger at submit time. created = first item queued."""
        try:
            with _batch_lock:
                _BATCH_DIR.mkdir(parents=True, exist_ok=True)
                _batch_path(bid).write_text(
                    json.dumps({"batch": bid, "created": time.time(),
                                "ids": list(ids), "records": []}, indent=1),
                    encoding="utf-8",
                )
                old = sorted(_BATCH_DIR.glob("qb_*.json"),
                             key=lambda p: p.stat().st_mtime, reverse=True)
                for p in old[20:]:
                    p.unlink()
        except Exception:
            pass

    def _batch_record(job: dict) -> None:
        """One finished job → one ledger line: which box, when, ok or not."""
        bid = str(job.get("batch") or "")
        if not bid:
            return
        try:
            from prompt_factory import instances as _inst
            inst = _inst.by_id(cfg(), str(job.get("instance") or "")) or {}
            res = job.get("result") if isinstance(job.get("result"), dict) else {}
            rec = {
                "job": job.get("id"),
                "worker_id": job.get("instance"),
                # the Settings name — what the popup shows, never a hostname
                "worker": inst.get("name") or str(job.get("instance") or "?"),
                "ok": job.get("status") == "done",
                # a solo job can hold several images; balanced jobs hold one
                "images": int(res.get("generated") or 0)
                or (1 if job.get("status") == "done" else 0),
                "started": job.get("started"),
                "ended": job.get("ended"),
                "run_id": res.get("run_id"),
            }
            with _batch_lock:
                p = _batch_path(bid)
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                except Exception:
                    data = {"batch": bid, "created": job.get("submitted"),
                            "ids": [], "records": []}
                data["records"].append(rec)
                _BATCH_DIR.mkdir(parents=True, exist_ok=True)
                p.write_text(json.dumps(data, indent=1, ensure_ascii=False),
                             encoding="utf-8")
        except Exception:
            pass

    # ── Cancelled jobs are KEPT, never just dropped ───────────────────────
    # The line only remembers the last 20 finished entries, so a cancelled job
    # used to vanish for good. Now each one is written to
    # data/cancelled_jobs/<day it was cancelled>/<id>.json, with its full
    # settings and its prompt, so it can be put back in the line later.
    # FORGE_CANCELLED_DIR lets the tests keep their own folder.
    _CANC_DIR = (Path(_os_q.environ["FORGE_CANCELLED_DIR"]) if _os_q.environ.get("FORGE_CANCELLED_DIR")
                 else Path(__file__).resolve().parents[2] / "data" / "cancelled_jobs")

    def _archive_cancelled_locked() -> None:
        """Save every cancelled job that is not saved yet. Caller holds _vidq_lock."""
        for j in _vidq:
            if j.get("status") != "cancelled" or j.get("_archived"):
                continue
            try:
                when = j.get("finished") or time.time()
                p = dict(j.get("params") or {})
                if "body" in p and hasattr(p["body"], "model_dump"):
                    p["body"] = p["body"].model_dump()
                rec = {k: v for k, v in j.items() if k not in ("params", "_archived")}
                rec["params"] = p
                rec["cancelled_at"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(when))
                jp = p.get("jobs_path")
                if jp and Path(jp).is_file():
                    rec["jobs_yaml"] = Path(jp).read_text(encoding="utf-8")
                day_dir = _CANC_DIR / time.strftime("%Y-%m-%d", time.localtime(when))
                day_dir.mkdir(parents=True, exist_ok=True)
                (day_dir / f"{j['id']}.json").write_text(
                    json.dumps(rec, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
                j["_archived"] = True
            except Exception:
                pass          # a failed copy must never break the queue

    def _vidq_row(j: dict) -> dict:
        """One job as plain JSON data (its settings object turned into a dict)."""
        r = {k: v for k, v in j.items() if k != "params"}
        p = j.get("params") or {}
        if "body" in p:
            b = p["body"]
            ser = dict(p)
            ser["body"] = b.model_dump() if hasattr(b, "model_dump") else b
            r["params"] = ser
        else:
            r["params"] = p
        return r

    def _vidq_save_locked() -> None:
        """Persist queue + pause meta. Caller holds _vidq_lock.

        Only what changed is written (queue/store.py): one row per new,
        changed, removed or moved job - not the whole queue every time."""
        _archive_cancelled_locked()
        try:
            _vidq_store.save(_vidq, _vidq_meta, _vidq_state["n"], _vidq_row)
        except Exception as e:  # noqa: BLE001 - never break the queue; say it in the log
            print(f"[queue] save failed: {e}", flush=True)
        # Every queue change passes through here: tell open pages and the
        # desktop app at once (GET /api/push/stream) instead of them polling.
        try:
            from prompt_factory import push as _push

            _push.publish("queue")
        except Exception:  # noqa: BLE001
            pass

    def _vidq_load() -> None:
        """Restore the queue at startup. Interrupted 'running' jobs re-queue.
        A restart with pending jobs → paused until the user clicks Resume."""
        try:
            data = _vidq_store.load()          # moves an old video_queue.json in, the first time
        except Exception as e:  # noqa: BLE001
            print(f"[queue] could not load the saved queue: {e}", flush=True)
            return
        if not data:
            return
        with _vidq_lock:
            _vidq_state["n"] = int(data.get("n") or 0)
            for r in data.get("jobs") or []:
                p = r.get("params") or {}
                if isinstance(p.get("body"), dict):
                    cls = {"i2v": LtxRunBody, "img": RunBody}.get(r.get("kind"))
                    if cls is None:
                        continue
                    try:
                        p = {**p, "body": cls(**p["body"])}
                    except Exception:
                        continue
                r["params"] = p
                if r.get("status") == "running":
                    r["status"] = "queued"  # killed mid-render — goes again
                    r["error"] = None
                _vidq.append(r)
            # What is on disk now; from here on only changes are written.
            _vidq_store.baseline(_vidq, data.get("meta") or {}, _vidq_state["n"])
            pending = any(j["status"] == "queued" for j in _vidq)
            if pending:
                _vidq_meta["paused"] = True
                _vidq_meta["resume_at"] = None
                _vidq_meta["pause_reason"] = "restart — click Resume to continue"
                if not _vidq_state["started"]:
                    _vidq_state["started"] = True
                    _vidq_ensure_lanes_locked()
                _vidq_save_locked()

    # Which feature a job kind needs. A box is only ever given work it ticked.
    _KIND_FEATURE = {
        "img": "images",
        "edit": "images",   # instruction-based edit runs on an image box
        "merge": "images",  # 5-into-1 combine is the same engine, same lane
        "t2v": "video",
        "i2v": "video",
        "ltx": "video",
        "vprompt": "",      # prep only, no GPU render — any lane will do
        # Growing a video runs the upscale model on a render box, so it must
        # take its turn in the same line as everything else. Running it beside
        # a render meant two things fighting over one GPU, and whichever freed
        # VRAM first killed the other.
        "grow": "upscale",
        "pgrow": "upscale",     # a still picture grown 2x / 4x — same line, same reason
    }

    def _lane_for(kind: str, instance: str | None) -> str:
        """Resolve a job to a render box, refusing boxes that cannot do it.

        This is what keeps video off a box that only ticked images.
        """
        from prompt_factory import instances as _inst

        c = cfg()
        default_id = _inst.default_instance(c)["id"]
        feat = _KIND_FEATURE.get(kind, "")
        if not feat:
            return str(instance or default_id)
        # The CivitAI box: only the owner's own picture jobs.
        allowed = {i["id"] for i in _inst.for_feature(c, feat)
                   if not i.get("paid") or (kind == "img" and _scope.is_owner())}
        if instance == "auto":
            # Balanced: stays unassigned until a live lane claims it.
            return "auto"
        if instance and instance in allowed:
            return str(instance)
        if default_id in allowed:
            return default_id
        return next(iter(allowed), default_id)

    def _lane_of(job: dict) -> str:
        from prompt_factory import instances as _inst

        return str(job.get("instance") or _inst.default_instance(cfg())["id"])

    def _vidq_lanes() -> list[str]:
        """Every worker thread there should be: one per box, and for the CivitAI
        box one per job at once ("civitai", "civitai#2", "civitai#3" ...)."""
        from prompt_factory import box_state as _bs
        from prompt_factory import instances as _inst

        # This PC's own box has a second worker, but one Gate (queue/ahead.py).
        c = cfg()
        return [i["id"] if n == 0 else f"{i['id']}#{n + 1}"
                for i in _inst.load(c) if i["enabled"]
                for n in range(_bs.slots(i) + (1 if _is_own_comfy(i, c) else 0))]

    def _vidq_ensure_lanes_locked() -> None:
        """Start a worker per box. Caller holds _vidq_lock.

        Idempotent — lanes already running are skipped, so this is safe to call
        on every enqueue.
        """
        lanes = set(_vidq_lanes())
        # any lane a queued job needs, even if that box was since disabled.
        # NEVER "auto": that is not a box, it is the unclaimed pool — a worker
        # named auto ran balanced jobs unclaimed, on the default box's config,
        # skipping the per-box name translation and the cooldown.
        lanes |= {_lane_of(j) for j in _vidq
                  if j["status"] in ("queued", "running") and _lane_of(j) != "auto"}
        for lane in lanes:
            if lane in _vidq_state["lanes"]:
                continue
            _vidq_state["lanes"].add(lane)
            threading.Thread(
                target=_vidq_loop, args=(lane,), daemon=True, name=f"pf-vidq-{lane}"
            ).start()
        _vidq_state["started"] = True

    def _vidq_hold_if_asked(hold: bool) -> None:
        """Queue-and-hold: line the job up without starting it.

        Used by every "Add to queue" button. The point is that the user is still
        prepping — writing or transmuting the next prompt — and Qwen needs the
        GPU free to do that. ▶ Run queue releases the line.

        Never interrupts work already under way: if something is running, the
        queue is left alone.
        """
        if not hold:
            return
        with _vidq_lock:
            running = any(j["status"] == "running" for j in _vidq)
            if not running and not _vidq_meta["paused"]:
                _vidq_meta.update(
                    paused=True,
                    resume_at=None,
                    pause_reason="held — press ▶ Run queue to start",
                )
                _vidq_save_locked()

    # ── Session stats: one report per queue drain, not per batch ─────────
    # The old per-batch popup showed only the LAST batch. This tracks the
    # whole working session instead, exactly as the user specified:
    #   * first image queued with no session open  -> stamp the START time
    #   * each finished image                       -> +1 count, credit its
    #                                                  worker, move the END time
    #   * a finish that leaves the queue empty      -> that END time is final,
    #                                                  the session is CLOSED
    # duration = end - start, count = images, per-worker = who did how many.
    # The popup reads the closed session once, then acks it to zero out.
    #
    # One session PER PERSON. A person's time is the time THEIR pictures spent
    # rendering (the spans below), never the time they spent waiting behind
    # somebody else's jobs.
    _sess_lock = threading.Lock()
    _sess_by: dict[str, dict] = {}

    def _sess_new(seq: int = 0) -> dict:
        return {
            "spans": [],        # [(started, ended)] of this person's finished jobs
            "count": 0,         # images completed this session
            "failed": 0,
            "by_worker": {},    # settings-name -> image count
            "closed": False,    # their queue drained -> ready to report
            "seq": seq,         # bumps each close, so the popup fires once
            "mvp": None,        # rel path of the session's biggest webp (its face)
        }

    def _sess_rec(uid: str) -> dict:
        """The person's session. Caller holds _sess_lock."""
        rec = _sess_by.get(uid)
        if rec is None:
            rec = _sess_by[uid] = _sess_new()
        return rec

    def _sess_busy_secs(spans: list) -> float | None:
        """Wall time covered by the spans (two boxes working at once count once)."""
        if not spans:
            return None
        total, cs, ce = 0.0, None, None
        for a, b in sorted(spans):
            if ce is None or a > ce:
                if ce is not None:
                    total += ce - cs
                cs, ce = a, b
            else:
                ce = max(ce, b)
        return total + (ce - cs)

    def _sess_pick_mvp(start: float, end: float) -> str | None:
        """The session's 'MVP' image = the largest webp made in its window.

        Bigger file ≈ more detail/content, and it's a plain os.stat — no
        decode. Only files touched between start and end are considered, so
        the scan is tiny (this session's output, not the whole gallery)."""
        try:
            root = gallery_svc.outputs_root(cfg())
        except Exception:
            return None
        best_size, best_path = -1, None
        lo, hi = start - 2, end + 3
        try:
            for dp, _dn, fns in os.walk(root):
                low = dp.lower()
                if "detailed_tmp" in low or "\\json" in low or "/json" in low:
                    continue
                for fn in fns:
                    if not fn.lower().endswith(".webp") or ".pre_face." in fn.lower():
                        continue
                    fp = os.path.join(dp, fn)
                    try:
                        st = os.stat(fp)
                    except OSError:
                        continue
                    if lo <= st.st_mtime <= hi and st.st_size > best_size:
                        best_size, best_path = st.st_size, fp
        except Exception:
            return None
        if not best_path:
            return None
        try:
            return str(Path(best_path).resolve().relative_to(root)).replace("\\", "/")
        except ValueError:
            return best_path

    def _sess_is_image(job: dict) -> bool:
        return job.get("kind") == "img"

    def _sess_on_enqueue(job: dict) -> None:
        if not _sess_is_image(job):
            return
        uid = job.get("owner") or "owner"
        with _sess_lock:
            rec = _sess_rec(uid)
            if rec["closed"]:       # an old report nobody opened: begin a new one
                _sess_by[uid] = _sess_new(rec["seq"])

    def _sess_images_left_locked(uid: str) -> bool:
        return any(_sess_is_image(j) and (j.get("owner") or "owner") == uid
                   and j["status"] in ("queued", "running") for j in _vidq)

    def _sess_on_done(job: dict) -> None:
        if not _sess_is_image(job):
            return
        from prompt_factory import instances as _inst
        inst = _inst.by_id(cfg(), str(job.get("instance") or "")) or {}
        worker = inst.get("name") or str(job.get("instance") or "?")
        res = job.get("result") if isinstance(job.get("result"), dict) else {}
        made = int(res.get("generated") or 0)
        ok = job.get("status") == "done"
        if ok and made <= 0:
            made = 1
        uid = job.get("owner") or "owner"
        ended = job.get("ended") or time.time()
        started = job.get("started") or ended
        with _sess_lock:
            rec = _sess_rec(uid)
            rec["spans"].append((started, ended))
            if ok:
                rec["count"] += made
                rec["by_worker"][worker] = rec["by_worker"].get(worker, 0) + made
            else:
                rec["failed"] += 1
            with _vidq_lock:
                drained = not _sess_images_left_locked(uid)
            if drained and not rec["closed"]:
                rec["closed"] = True
                rec["seq"] += 1
                rec["mvp"] = _sess_pick_mvp(
                    min(a for a, _b in rec["spans"]), max(b for _a, b in rec["spans"]))

    def _user_floor_locked() -> int:
        """First slot a normal user's job may take: right behind whatever is
        running or finished, and behind every job still waiting for the owner."""
        floor = 0
        for k, x in enumerate(_vidq):
            if x["status"] != "queued" or (x.get("owner") or "owner") == "owner":
                floor = k + 1
        return floor

    def _vidq_add(
        kind: str, label: str, params: dict, *, front: bool = False,
        instance: str | None = None, jailed: bool = False,
        rush: bool = False, after: str | None = None,
    ) -> tuple[dict, int]:
        with _vidq_lock:
            _vidq_state["n"] += 1
            job = _JobDict({         # notes its own changes: a save writes only those
                "id": f"vj{_vidq_state['n']}",
                "kind": kind,
                # Which render box runs this. Empty = the default box.
                "instance": _lane_for(kind, instance),
                "label": (label or "")[:120],
                # "jailed" = born in jail: never waits in the line, so no worker can grab it
                "status": "jailed" if jailed else "queued",
                "submitted": time.time(),
                "started": None,
                "finished": None,
                "error": None,
                "result": None,
                "params": params,
                # whose folder the pictures go in, and who may see / cancel it
                "owner": _scope.SCOPE_UID.get() or _scope.current_uid(),
            })
            if jailed:
                job["jailed_at"] = time.time()
            if rush and not jailed:
                # Rush Conjuration: the NEXT waiting job, behind what is rendering.
                # A rushed batch keeps its order: each one goes right behind
                # `after`, the job rushed just before it.
                from prompt_factory.queue import rush as _rush

                floor = _user_floor_locked() if job["owner"] != "owner" else 0
                idx = _rush.rush_index(_vidq, after=after, floor=floor)
                _vidq.insert(idx, job)
                ahead = sum(
                    1 for x in _vidq[:idx] if x["status"] in ("queued", "running")
                )
            elif front:
                # "cut in line" — become the NEXT job (right after the running
                # one, ahead of everything else already queued).
                idx = 0
                for k, x in enumerate(_vidq):
                    if x["status"] == "running":
                        idx = k + 1
                    elif x["status"] in ("done", "error", "cancelled"):
                        idx = k + 1
                if job["owner"] != "owner":
                    idx = max(idx, _user_floor_locked())
                _vidq.insert(idx, job)
                ahead = sum(
                    1 for x in _vidq[:idx] if x["status"] in ("queued", "running")
                )
            else:
                ahead = sum(
                    1 for x in _vidq
                    if x["status"] in ("queued", "running")
                    and _lane_of(x) == _lane_of(job)
                )
                if job["owner"] == "owner":
                    # The owner's work goes ahead of other people's waiting jobs.
                    # It still waits behind the owner's own earlier jobs and
                    # never bumps what is rendering.
                    at = next((k for k, x in enumerate(_vidq)
                               if x["status"] == "queued"
                               and (x.get("owner") or "owner") != "owner"), len(_vidq))
                    _vidq.insert(at, job)
                else:
                    _vidq.append(job)
            _vidq_ensure_lanes_locked()
            _vidq_save_locked()
        # Session start is stamped OUTSIDE _vidq_lock: _sess_on_done takes
        # _sess_lock then _vidq_lock, so taking them the other way here would
        # deadlock. Enqueue only ever touches _sess_lock.
        # A jailed job is not in the line yet; its session starts when it is released.
        if not jailed:
            _sess_on_enqueue(job)
        return job, ahead

    # ── Which box can take which job ──────────────────────────────────────
    # Any number of boxes. A job on the shared line goes to the first box that
    # is switched on, awake, and HAS the model (each box may call it something
    # else). Network calls happen in _box_ask, never while the line is locked.
    from prompt_factory.civitai_box import marks as _marks

    _box_lists: dict[str, Any] = {"at": 0.0, "boxes": {}, "tables": {}}
    _box_lists_lock = threading.Lock()
    _box_seen: dict[str, float] = {}        # box -> last time it answered
    _lane_health: dict[str, float] = {}     # box -> last time it looked dead
    _can_memo: dict[tuple, bool] = {}       # (box, model, LoRAs) -> has them all
    _paid_bad: dict[str, dict[str, int]] = {}   # box -> failures in a row, per kind

    # Model families a box cannot run at all, even from the shared line.
    # For example {"<box id>": {"krea2"}}. Empty = every box may try everything.
    _SHARED_BLOCK: dict[str, set[str]] = {}

    def _inst_all() -> list[dict]:
        from prompt_factory import instances as _inst

        return _inst.load(cfg())

    def _box_now(box: str) -> dict | None:
        from prompt_factory import instances as _inst

        return _inst.by_id(cfg(), box)

    def _box_off(inst: dict | None) -> bool:
        """Unticked on the Queue page. A box hidden in Settings still finishes
        the jobs that were given to it, as before."""
        from prompt_factory import box_state as _bs

        if not inst:
            return False
        if inst.get("paid"):
            return not _bs.is_on(inst)
        return (_bs.load().get(inst["id"]) or {}).get("on") is False

    def _box_models_now(fresh: bool = False) -> dict[str, dict[str, list[str]]]:
        """{box: {type: [names]}} for every box that is switched on and awake."""
        from concurrent.futures import ThreadPoolExecutor

        from prompt_factory import box_state as _bs
        from prompt_factory import instances as _inst
        from prompt_factory.remote import parity as _par

        with _box_lists_lock:
            if time.time() - _box_lists["at"] < (5 if fresh else 120):
                return _box_lists["boxes"]
            rows = [i for i in _inst_all() if i.get("url") and _bs.is_on(i)]

            def _one(i: dict) -> tuple[str, dict | None]:
                return i["id"], (_par.box_models(i["url"], timeout=25) if _inst.alive(i, timeout=3.0) else None)

            with ThreadPoolExecutor(max_workers=max(1, min(8, len(rows)))) as ex:
                got = {k: v for k, v in ex.map(_one, rows) if v is not None}
            _box_lists.update(at=time.time(), boxes=got, tables={
                t: _match_boxes(got, t)["matched"] for t in ("checkpoints", "diffusion_models", "loras")})
            _can_memo.clear()
            return got

    def _match_boxes(live: dict, mtype: str) -> dict:
        from prompt_factory.remote import identity as _ident

        paid = {i["id"] for i in _inst_all() if i.get("paid")}
        return _ident.match_names({b: live[b].get(mtype, []) for b in live}, exact_only=paid)

    def _name_on(box: str, name: str, kinds: tuple[str, ...]) -> str | None:
        """What this box calls a model, or None when it does not have it."""
        want = str(name or "").replace("\\", "/")
        for t in kinds:
            for e in _box_lists["tables"].get(t) or []:
                if box in e["per_box"] and (
                        want == e["key"].replace("\\", "/")
                        or want in {v.replace("\\", "/") for v in e["per_box"].values()}):
                    return e["per_box"][box]
        base = want.rsplit("/", 1)[-1].lower()
        for t in kinds:
            for n in (_box_lists["boxes"].get(box) or {}).get(t) or []:
                file = n.rsplit("/", 1)[-1].lower()
                if base in (file, file.rsplit(".", 1)[0]):      # the LoRA list gives names without ".safetensors"
                    return n
        return None

    _MODEL_KINDS = ("checkpoints", "diffusion_models")

    def _split_weight(entry: str) -> tuple[str, str]:
        """ "name::0.8" -> ("name", "::0.8") """
        name, sep, w = str(entry).rpartition("::")
        if sep and w.replace(".", "", 1).replace("-", "", 1).isdigit():
            return name, sep + w
        return str(entry), ""

    def _body_for_box(body: Any, box: str) -> Any:
        """A copy of the job's settings in this box's own spelling.

        The dropdown holds the LOCAL spelling; the render must use whatever
        THIS box calls the same model. This is the whole reason names never
        need renaming on disk. The job itself keeps the names you picked, so it
        can still go to any other box.
        """
        _box_models_now()
        one = body.model_copy(deep=True)
        ck = getattr(one, "checkpoint", None)
        if ck:
            one.checkpoint = _name_on(box, ck, _MODEL_KINDS) or ck
        for field in ("lora_names", "extra_lora_names"):
            loras = getattr(one, field, None) or []
            if loras:
                parts = [_split_weight(x) for x in loras]
                setattr(one, field, [(_name_on(box, n, ("loras",)) or n) + w for n, w in parts])
        fck = getattr(one, "face_checkpoint", None)
        if fck:
            one.face_checkpoint = _name_on(box, fck, _MODEL_KINDS) or fck
        return one

    def _box_known(box: str) -> bool:
        """Did this box answer a moment ago, and is its model list loaded?"""
        now = time.time()
        return (now - _box_seen.get(box, 0) < 20 and box in _box_lists["boxes"]
                and now - _box_lists["at"] < 600)

    def _is_own_comfy(inst: dict | None, c: dict | None = None) -> bool:
        """This PC's own ComfyUI: the only one The Forge can start."""
        return bool(inst) and not inst.get("paid") and not inst.get("agent") and (
            str(inst.get("url") or "").rstrip("/") == _own_comfy(c))

    def _box_ask(box: str) -> None:
        """Is the box awake, and what can it make? A box that does not answer
        sits out for 30 s instead of eating every queued job."""
        from prompt_factory import instances as _inst

        inst = _box_now(box)
        try:
            if inst and _inst.alive(inst, timeout=3.0):
                if box not in _box_models_now():
                    _box_lists["at"] = 0.0          # it woke up after the last look
                    _box_models_now()
                if box in _box_lists["boxes"]:
                    _box_seen[box] = time.time()
                    if _is_own_comfy(inst):
                        _engine_watch.answered()
                    return
            elif _is_own_comfy(inst) and time.time() - _engine_heal["t"] > 300 and _engine_watch.no_answer():
                return                              # started again: ask it at once
        except Exception:
            pass
        _lane_health[box] = time.time()

    def _family_of(body: Any) -> str:
        fam = str(getattr(body, "image_profile", None) or "").strip().lower()
        return fam or str(_qgi_profile(str(getattr(body, "checkpoint", None) or "")) or "")

    def _paid_refuses(inst: dict, job: dict) -> str:
        """Why the CivitAI box cannot make this job, or "" when it can."""
        from prompt_factory.detail.face_redraw import load_face_redraw_state

        if (job.get("owner") or "owner") != "owner":
            return "only the owner's jobs go to CivitAI"
        body = (job.get("params") or {}).get("body")
        if body is None or _family_of(body) != "krea2":
            return "only Krea 2 jobs go to CivitAI"
        if getattr(body, "init_image", None):
            return "CivitAI cannot start from another picture here"
        if max(1, int(body.images_per_job or 1)) * max(1, int(body.jobs_per_round or 1)) * max(1, int(body.rounds or 1)) != 1:
            return "CivitAI takes jobs with one picture"
        redraw = body.face_redraw
        if redraw is None:
            redraw = bool(load_face_redraw_state(cfg()).get("enabled"))
        if redraw:
            return "CivitAI cannot repaint faces"
        return ""

    def _not_here(body: Any) -> bool:
        """Does this job need a model that was only added by link? Then no box of mine has it."""
        from prompt_factory.civitai_box import added as _added
        from prompt_factory.civitai_box import book as _book

        want = [("diffusion_models", getattr(body, "checkpoint", None) or "")]
        for f in ("lora_names", "extra_lora_names"):
            want += [("loras", _split_weight(x)[0]) for x in getattr(body, f, None) or []]
        return any(n and _added.get(k, n) and not _book.find(k, n, cfg()) for k, n in want)

    def _lane_can(inst: dict | None, job: dict) -> bool:
        """May this box take this job from the shared line? Quick: the line can
        hold 20,000 jobs and is locked while this runs."""
        if not inst or not inst.get("enabled") or job.get("kind") != "img":
            return False                     # only images balance for now
        box = inst["id"]
        if box in (job.get("not_on") or ()):
            return False                     # this box gave the job back for good
        body = (job.get("params") or {}).get("body")
        if box not in _box_lists["boxes"] or body is None:
            return True                      # not asked yet: the caller asks first
        ck = getattr(body, "checkpoint", None) or ""
        loras = tuple(getattr(body, "extra_lora_names", None) or ())
        key = (box, ck, loras, getattr(body, "image_profile", None))
        ok = _can_memo.get(key)
        if ok is None:
            ok = _family_of(body) not in _SHARED_BLOCK.get(box, ())
            names = ([(ck, _MODEL_KINDS)] if ck else []) + [(_split_weight(x)[0], ("loras",)) for x in loras]
            for name, kinds in names:
                if ok and not _name_on(box, name, kinds):
                    # A box that costs money must HAVE it. For the others only a
                    # model that another box is known to have is a reason to
                    # leave the job: an unknown name is tried, as before.
                    ok = not inst.get("paid") and not any(
                        _name_on(b, name, kinds) for b in _box_lists["boxes"] if b != box)
            if inst.get("paid") and not ck:
                ok = False
            if ok and not inst.get("paid") and _not_here(body):
                ok = False                   # it waits for the CivitAI box, also when that is off
            _can_memo[key] = ok
        return ok and not (inst.get("paid") and _paid_refuses(inst, job))

    _PAID_LIMIT = {"blurred": 5, "refused": 5, "retry": 3}

    def _paid_failed(inst: dict, job: dict, msg: str) -> bool:
        """A picture on the CivitAI box failed. The job goes back to the TOP of
        the line; a box that cannot work (no Buzz) or keeps failing switches
        itself off, with the reason on the Queue page. True = it is back in line."""
        from prompt_factory import box_state as _bs
        from prompt_factory import events as _ev
        from prompt_factory import instances as _inst
        from prompt_factory.queue.rush import rush_index as _ri

        box = inst["id"]
        kind, text = _marks.read(msg)
        off = ""
        back = False
        lost = kind in ("blurred", "refused") and _not_here((job.get("params") or {}).get("body"))
        with _vidq_lock:
            if kind == "stop":
                off = text
            else:
                row = _paid_bad.setdefault(box, {})
                row[kind] = row.get(kind, 0) + 1
                if row[kind] >= _PAID_LIMIT[kind]:
                    off = f"{row[kind]} jobs in a row failed. The last one: {text}"
            if off and _bs.is_on(inst):
                _bs.switch(box, False, off)
            job.pop("board", None)
            if lost and job["status"] == "running":
                # CivitAI will not make it, and no box here has the model.
                job.update(status="error", ended=time.time(), error=f"{text}. This PC does not have the model."[:300])
            elif job["status"] == "running":    # not when you cancelled it meanwhile
                back = True
                job.update(status="queued", started=None, error=None, finished=None)
                if kind in ("blurred", "refused"):
                    # CivitAI will not make this one. This PC does, and the job
                    # never goes back there, also not after a Rebalance.
                    job.update(instance=_inst.default_instance(cfg())["id"], balanced=False,
                               not_on=sorted({*(job.get("not_on") or ()), box}))
                else:
                    job.update(instance="auto", balanced=True)
                if job in _vidq:
                    _vidq.remove(job)
                    _vidq.insert(_ri(_vidq), job)
            _vidq_save_locked()
        if job["status"] == "error":
            _batch_record(job)
            _sess_on_done(job)
        try:
            _ev.log("civitai", f"{job['id']}: {kind} — {text}" + (" — box switched off" if off else ""),
                    job=job["id"])
        except Exception:
            pass
        return back

    def _lane_cooldown(lane: str) -> None:
        """A box's house rule: rest after every N images. Config-driven, so it
        applies to any box that declares one."""
        from prompt_factory import instances as _inst

        inst = _inst.by_id(cfg(), lane)
        every = int((inst or {}).get("cooldown_every") or 0)
        secs = int((inst or {}).get("cooldown_secs") or 0)
        if every <= 0 or secs <= 0:
            return
        n = _vidq_state.setdefault("_lane_done", {}).setdefault(lane, 0) + 1
        _vidq_state["_lane_done"][lane] = n
        if n % every == 0:
            try:
                from prompt_factory import events as _ev
                _ev.log("balance", f"{lane} cooling down {secs}s after {every} jobs")
            except Exception:
                pass
            time.sleep(secs)

    _gates: dict[str, Any] = {}         # box -> who may use its ComfyUI (queue/ahead.py)
    _turns: dict[str, Any] = {}         # job id -> its Turn

    def _vidq_next_locked(lane: str, me: dict | None) -> dict | None:
        """The next job for this box: its own first, else one from the shared
        line. Caller holds _vidq_lock. Changes nothing."""
        job = next((j for j in _vidq if j["status"] == "queued" and _lane_of(j) == lane), None)
        if job is None and time.time() - _lane_health.get(lane, 0) >= 30:
            job = next((j for j in _vidq if j["status"] == "queued" and j.get("instance") == "auto"
                        and _lane_can(me, j)), None)
        return job

    def _vidq_ahead_locked(lane: str, me: dict | None, others: list[dict], skip: str) -> dict | None:
        """The job to make ready while `others` still run on this box, or None."""
        turns = [_turns.get(o["id"]) for o in others]
        if any(t is None or not t.one for t in turns):
            return None
        busy = [t.job for t in turns if t.state != "drawn"]
        if len(busy) > 1 or any((_live.percent_of(o["id"]) or 0.0) < _ahead.READY_AT for o in busy):
            return None
        job = _vidq_next_locked(lane, me)
        if job is not None and job.get("instance") == "auto" and lane not in _box_lists["boxes"]:
            return None                             # which models this box has is not known yet
        if (job is None or job["id"] == skip or _vidq_job_images(job) != 1
                or not _ahead.may_follow(job, others[-1])):
            return None
        return job

    def _vidq_drawn(job: dict) -> None:
        """ComfyUI is done with this job, it is only saved now: the row in the
        Queue says "saving", not "rendering"."""
        _live.drawn()
        with _vidq_lock:
            job["saving"] = True
        from prompt_factory import push as _push

        _push.publish("queue")

    def _vidq_claim_ahead(lane: str, turn: Any, sig: str) -> bool:
        """ComfyUI is free. Is this job still the next one? Then it starts now."""
        me, job = _box_now(lane), turn.job
        if _box_off(me) or _drive_gone() or not _ahead.is_on():
            return False
        with _vidq_lock:
            if (_vidq_meta["paused"] or _vidq_next_locked(lane, me) is not job
                    or _ahead.signature(job) != sig):
                return False
            if job.get("instance") == "auto":
                job["instance"] = lane
                job["balanced"] = True
            job["status"] = "running"
            job["started"] = time.time()
            job.pop("saving", None)
            _turns[job["id"]] = turn
            _vidq_save_locked()
        _live_start(job, lane)
        return True

    def _vidq_loop(lane: str = "") -> None:
        """One worker per render box (the CivitAI box has one per job at once,
        this PC's box has two: one draws, the other saves or makes ready).
        Serves only jobs assigned to its box, so boxes run in parallel instead
        of taking turns."""
        from prompt_factory import box_state as _bs

        worker, lane = lane, _bs.base_id(lane)      # "civitai#2" works for box "civitai"
        slot = int(worker.partition("#")[2] or 1)
        turn: Any = None
        skip = ""                                   # could not be made ready: it goes the normal way
        while True:
            if turn is not None:                    # all of the last job is over, also what came after it
                turn.end()
                with _vidq_lock:
                    turn.job.pop("saving", None)
                if _turns.get(turn.job["id"]) is turn:
                    del _turns[turn.job["id"]]
                turn = None
            _c = cfg()
            me = _instances.by_id(_c, lane)
            paid = bool((me or {}).get("paid"))
            pair = _is_own_comfy(me, _c)         # this box has two workers
            if slot > _bs.slots(me) + (1 if pair and _ahead.is_on() else 0):     # fewer jobs at once than before
                time.sleep(3.0)
                continue
            if _drive_gone():                       # nothing to save to: every job would fail
                time.sleep(2.0)
                continue
            with _vidq_lock:
                paused = _vidq_meta["paused"]
                resume_at = _vidq_meta["resume_at"]
            # vprompt jobs are PREP (writing motion prompts) — they run even
            # while the queue is held, since the GPU is free during prep and the
            # user wants the prompt now, not after the batch is released.
            only_vprompt = False
            switched_off = _box_off(me)             # an unticked box is held like a paused line
            if paid and (switched_off or (paused and slot > 1)):
                time.sleep(2.0)                     # it only makes pictures: nothing to prepare
                continue
            if paused or switched_off:
                if paused and resume_at and time.time() >= resume_at:
                    with _vidq_lock:
                        _vidq_meta.update(paused=False, resume_at=None, pause_reason="")
                        _vidq_save_locked()
                    if switched_off:
                        continue
                else:
                    with _vidq_lock:
                        has_vp = any(
                            j["status"] == "queued" and j["kind"] == "vprompt"
                            and _lane_of(j) == lane
                            for j in _vidq
                        )
                    if not has_vp:
                        time.sleep(2.0)
                        continue
                    only_vprompt = True
            job = None
            ask_first = False
            ahead = False
            with _vidq_lock:
                others = [j for j in _vidq if j["status"] == "running" and _lane_of(j) == lane] if pair else []
                if others:
                    # The other worker is busy. A picture may be made ready, nothing more.
                    if _ahead.is_on() and not only_vprompt:
                        job = _vidq_ahead_locked(lane, me, others, skip)
                        ahead = job is not None
                elif pair and slot > 1:
                    pass                    # nothing runs: the first worker begins (and wakes ComfyUI, once)
                elif only_vprompt:
                    job = next(
                        (j for j in _vidq
                         if j["status"] == "queued" and j["kind"] == "vprompt"
                         and _lane_of(j) == lane),
                        None,
                    )
                else:
                    job = next(
                        (j for j in _vidq
                         if j["status"] == "queued" and _lane_of(j) == lane),
                        None,
                    )
                    if job is None:
                        # Nothing of my own — claim a balanced job. The claim
                        # happens under the lock, so two lanes can never take
                        # the same one (that is the double-render guard).
                        if time.time() - _lane_health.get(lane, 0) >= 30:
                            job = next(
                                (j for j in _vidq
                                 if j["status"] == "queued"
                                 and j.get("instance") == "auto"
                                 and _lane_can(me, j)),
                                None,
                            )
                        if job is not None and not _box_known(lane):
                            # Is the box awake, and which models does it have?
                            # That takes a network call, so never under the lock.
                            job, ask_first = None, True
                        if job is not None:
                            job["instance"] = lane
                            job["balanced"] = True
                if job and not ahead:
                    job["status"] = "running"
                    job["started"] = time.time()
                    job.pop("saving", None)
                    if paid:
                        job["board"] = worker
                    _vidq_save_locked()
                # Finished entries are trimmed to the last 20, but FAILED ones are
                # kept (up to 500): they are the only record of what still has to
                # be made, and trimming them is how 100 failed jobs vanished.
                _archive_cancelled_locked()      # a cancelled job is saved before the line forgets it
                done = [j for j in _vidq if j["status"] in ("done", "cancelled")]
                for j in done[:-20]:
                    _vidq.remove(j)
                failed = [j for j in _vidq if j["status"] == "error"]
                for j in failed[:-500]:
                    _vidq.remove(j)
            if ask_first:
                _box_ask(lane)
                continue
            if not job:
                # A long line with nothing for this box: look less often.
                time.sleep(1.0 if len(_vidq) < 3000 else 3.0)
                continue
            # Work in the job owner's folder (cfg() reads this). Owner / old
            # rows with no owner keep the normal outputs folder.
            _o = job.get("owner") or "owner"
            _scope.SCOPE_UID.set(None if _o == "owner" else _o)
            given_back = False
            # A model file or node pack this job finds missing is offered for
            # download (missing_deps); the job goes back in the line once it is in place.
            from prompt_factory import missing_deps as _md

            _md.current_job.set(job["id"])
            _md_hits: list = []
            _md.job_hits.set(_md_hits)
            if pair:
                _sig = _ahead.signature(job) if ahead else ""
                turn = _ahead.Turn(
                    _gates.setdefault(lane, _ahead.Gate()), job,
                    one=job["kind"] == "img" and _vidq_job_images(job) == 1
                    and not int(me.get("cooldown_every") or 0),
                    claim=(lambda t, s=_sig: _vidq_claim_ahead(lane, t, s)) if ahead else None,
                    drawn=lambda j=job: _vidq_drawn(j))
                if not ahead:
                    turn.start()
                    _turns[job["id"]] = turn
            try:
                if not ahead:
                    _live_start(job, worker if paid else _lane_of(job))
                if job["kind"] == "t2v":
                    p = job["params"]
                    _t2v_worker(
                        p["prompt"], p["seconds"], p["w"], p["h"],
                        p["seed"], p["smooth"], p["nsfw"],
                    )
                    with _t2v_lock:
                        err = _t2v_state.get("error")
                        res = _t2v_state.get("result")
                    if err:
                        raise RuntimeError(err)
                    job["result"] = res
                elif job["kind"] == "story":
                    job["result"] = _execute_story(job["params"], job)
                elif job["kind"] == "img":
                    run_body = job["params"]["body"]
                    if paid:
                        no = _paid_refuses(me, job)
                        if no:
                            raise RuntimeError(_marks.mark("refused", no))
                    if job.get("balanced") or paid or (ahead and job.get("instance") == "auto"):
                        run_body = _body_for_box(run_body, lane)
                    _res = _execute_img(
                        run_body,
                        jobs_path_override=job["params"].get("jobs_path"),
                        instance=worker if paid else lane if ahead else _lane_of(job),
                        turn=turn,
                    )
                    if turn is not None and turn.waiting:
                        skip = job["id"]            # it ended before it asked for ComfyUI: not made
                        raise _ahead.NotNow(skip)
                    job["result"] = _res
                    if paid:
                        _paid_bad.pop(lane, None)       # it works again
                    # Every picture failed because something is missing: that is a
                    # failed job (it is retried once the file is in place), not "done".
                    _r = job["result"] or {}
                    if _md_hits and not int(_r.get("generated") or 0) and int(_r.get("failed") or 0):
                        raise RuntimeError(_md.summary_for(_md_hits))
                elif job["kind"] == "grow":
                    job["result"] = _execute_grow(job["params"], job)
                elif job["kind"] == "pgrow":
                    job["result"] = _execute_pgrow(job["params"], job)
                elif job["kind"] == "vprompt":
                    job["result"] = _execute_vprompt(job["params"])
                elif job["kind"] == "edit":
                    job["result"] = _execute_edit(job["params"], job)
                elif job["kind"] == "merge":
                    job["result"] = _execute_merge(job["params"], job)
                else:
                    job["result"] = _execute_i2v(job["params"]["body"])
                job["status"] = "done"
                job["ended"] = time.time()   # batch stats: the clock stops here
                _batch_record(job)
                _sess_on_done(job)
            except _ahead.NotNow:
                given_back = True                   # it never left the line: nothing to undo
                continue
            except Exception as e:
                msg = str(e)
                if turn is not None and turn.waiting:
                    # Only making it ready went wrong. The job is untouched, and
                    # ComfyUI (it draws another picture now) must be left alone.
                    given_back = True
                    skip = job["id"]
                    print(f"[ahead] {skip} goes the normal way: {msg[:200]}", flush=True)
                    continue
                # CivitAI box: what went wrong THERE is handled there. A fault in
                # the job itself is an error here, as on any other box.
                if paid and job["kind"] == "img" and (
                        "[civitai:" in msg or job["status"] != "running" or any(
                            t in msg.lower() for t in ("reachable", "timed out", "timeout", "connection",
                                                       "already running"))):
                    given_back = _paid_failed(me, job, msg)
                    continue
                # The drive left while this job was running. Not the job's
                # fault: it keeps its place and runs again when the drive is
                # back. A paid job is not repeated by itself, that costs money.
                if not paid and job["status"] == "running":
                    back = bool(_drive_gone())
                    if not back and _drives.is_drive_fault(e) and job.get("_drive_tries", 0) < 3:
                        job["_drive_tries"] = job.get("_drive_tries", 0) + 1     # it left and is here again
                        back = True
                    if back:
                        job.update(status="queued", started=None, error=None)
                        continue
                # A balanced job whose box died mid-render goes BACK IN THE
                # LINE for the other box — that is the whole point of
                # balancing. Only connectivity-shaped failures qualify; a bad
                # prompt would just fail again elsewhere.
                _conn = any(t in msg.lower() for t in (
                    "connection", "timed out", "timeout", "refused", "offline",
                    "unreachable", "10061", "10060", "reset by peer"))
                if job.get("balanced") and _conn and job.get("_hops", 0) < 3:
                    job["_hops"] = job.get("_hops", 0) + 1
                    job["status"] = "queued"
                    job["instance"] = "auto"
                    job["error"] = None
                    _lane_health[lane] = time.time()   # bench this box briefly
                    try:
                        from prompt_factory import events as _ev
                        _ev.log("balance", f"{lane} died mid-job — {job['id']} "
                                f"thrown back for the other box", job=job["id"])
                    except Exception:
                        pass
                    with _vidq_lock:
                        _vidq_save_locked()
                    continue
                # The engine itself is DOWN. Failing the job here is what wiped a
                # whole queue on 2026-11-09: ComfyUI crashed at 08:28 and every
                # waiting job failed in 10 s each — 117 of them in 20 minutes —
                # and the list then forgot them. A down engine is not the job's
                # fault: keep it at the front of the line, try to bring the
                # engine back, and wait. The wait is long (about 2 hours) but
                # not endless, so a genuinely dead box still ends in an error.
                if ("not reachable" in msg.lower()
                        and job.get("kind") in ("img", "edit", "merge", "grow", "pgrow")
                        and job.get("_down_waits", 0) < 480):
                    job["_down_waits"] = job.get("_down_waits", 0) + 1
                    job["status"] = "queued"
                    job["error"] = None
                    if job["_down_waits"] == 1:
                        try:
                            from prompt_factory import events as _ev
                            _ev.log("engine", f"{job['id']}: engine unreachable — "
                                    "holding the line and waiting for it", job=job["id"])
                        except Exception:
                            pass
                    # Local engine only: start it again (at most every 5 min).
                    if _own_comfy() in msg and time.time() - _engine_heal["t"] > 300:
                        try:
                            _engine_start()
                        except Exception:
                            pass
                    with _vidq_lock:
                        _vidq_save_locked()
                    time.sleep(15)
                    continue
                # Board collision is a timing problem, never the user's problem:
                # put the job back in the line instead of failing it.
                if "already running" in msg and job.get("_retries", 0) < 20:
                    job["_retries"] = job.get("_retries", 0) + 1
                    job["status"] = "queued"
                    job["error"] = None
                    time.sleep(5)
                    with _vidq_lock:
                        _vidq_save_locked()
                    continue
                job["status"] = "error"
                job["ended"] = time.time()
                job["error"] = msg[:300]
                _batch_record(job)
                _sess_on_done(job)
                # A bare message like "list index out of range" says nothing
                # about WHERE it broke. Keep the full trace on disk so the
                # next failure can actually be found.
                try:
                    import traceback as _tb

                    p = Path(__file__).resolve().parents[2] / "data" / "job_errors.log"
                    p.parent.mkdir(parents=True, exist_ok=True)
                    with p.open("a", encoding="utf-8") as fh:
                        fh.write(
                            f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} "
                            f"{job.get('id')} kind={job.get('kind')} "
                            f"box={job.get('instance')} =====\n"
                            + _tb.format_exc()
                        )
                except Exception:
                    pass
            finally:
                _live.stop(job["status"] == "done")
                # A job put back in the line has NOT finished - stamping it
                # would make the UI show it as complete while it waits.
                # (given_back: another box may have started it already.)
                if job["status"] != "queued" and not given_back:
                    job["finished"] = time.time()
                with _vidq_lock:
                    _vidq_save_locked()
            if job["status"] == "done":
                if job.get("balanced"):
                    _lane_cooldown(lane)
                # A video job is what leaves the driver in the state that makes
                # later renders come out rainbow. Bounce it here, while the GPU
                # is idle, rather than mid-render.
                if job["kind"] in ("t2v", "i2v", "ltx", "story"):
                    try:
                        from prompt_factory import events as _ev
                        from prompt_factory.gen_progress import BOARD
                        from prompt_factory.vram.gpu_reset import reset_gpu

                        # These messages used to go to lambda m: None, so a
                        # bounce that failed left no trace anywhere. Now every
                        # step is written down and shown.
                        def _bounce_log(m: str, _job=job) -> None:
                            _ev.log("gpu", m, job=_job.get("id"))
                            try:
                                BOARD.log(f"GPU: {m}")
                            except Exception:  # noqa: BLE001
                                pass
                            gl = _job.setdefault("gpu_log", [])
                            gl.append(m)
                            del gl[:-20]          # keep the last 20 lines

                        ran = reset_gpu(cfg(), _bounce_log, reason="after video")
                        if not ran:
                            _ev.log("gpu", "bounce skipped — turned off in The Vault",
                                    job=job.get("id"))
                    except Exception as e:  # noqa: BLE001
                        try:
                            from prompt_factory import events as _ev2
                            _ev2.log("gpu", f"bounce FAILED: {e}", job=job.get("id"))
                        except Exception:  # noqa: BLE001
                            pass

    # restore any persisted queue
    _vidq_load()

    def _vidq_job_images(j: dict) -> int:
        """How many pictures ONE row will produce.

        A queue row is a job, not a picture. "Queue 4" with Balance off is a
        single row that renders four — so the list could only ever say 1 and
        you had no way to know. The count lives in the job's stored body,
        which the API strips, so derive it here and send it.

        The body is a RunBody object in memory but a plain dict once the queue
        has been reloaded from disk, so read it both ways.
        """
        if j.get("kind") != "img":
            return 1                     # a clip/edit job is one output
        b = (j.get("params") or {}).get("body")
        if b is None:
            return 1

        def g(name: str) -> int:
            v = b.get(name) if isinstance(b, dict) else getattr(b, name, None)
            try:
                return max(1, int(v))
            except (TypeError, ValueError):
                return 1

        return g("images_per_job") * g("jobs_per_round") * g("rounds")

    @app.get("/api/engine/mode")
    def api_engine_mode(profile: str = "", instance: str = ""):
        """Would rendering `profile` force an engine restart, and is it busy?

        Krea 2 needs ComfyUI launched with different memory flags than every
        other profile, and changing them means recycling :7823 — which kills
        whatever is mid-render. The Conjure button asks this first so the user
        gets a warning instead of a pile of failed jobs.

        Only the local engine is service-managed, so a remote instance
        can never be restarted by us and never needs the warning.
        """
        import urllib.request as _u

        from prompt_factory.vram import engine_mode as em

        out = {
            "profile": profile,
            "live": None,
            "want": em.mode_for_profile(profile),
            "restart_needed": False,
            "busy": False,
            "running": 0,
            "pending": 0,
            "local": True,
        }
        try:
            c = cfg_for_instance(instance)
            url = str((c.get("paths") or {}).get("comfy_url") or "")
            out["local"] = f":{em.IMAGE_PORT}" in url and (
                "127.0.0.1" in url or "localhost" in url
            )
            if not out["local"]:
                return out

            out["live"] = em.running_mode()
            out["restart_needed"] = bool(
                out["live"] and out["live"] != out["want"]
            )
            if not out["restart_needed"]:
                return out

            # Only ask Comfy what it is doing once we know a restart looms.
            try:
                with _u.urlopen(f"{url.rstrip('/')}/queue", timeout=4) as r:
                    q = json.loads(r.read())
                out["running"] = len(q.get("queue_running") or [])
                out["pending"] = len(q.get("queue_pending") or [])
            except Exception:
                pass
            # _vidq rows are plain dicts, not objects — see api_video_queue.
            with _vidq_lock:
                live_jobs = sum(
                    1 for j in _vidq
                    if str(j.get("status") or "") in ("running", "queued")
                )
            out["running"] += live_jobs
            out["busy"] = bool(out["running"] or out["pending"])
        except Exception as e:  # noqa: BLE001
            out["error"] = str(e)
        return out

    def _mine(job: dict) -> bool:
        """Owner sees every job; everyone else only their own."""
        return _scope.is_owner() or (job.get("owner") or "owner") == _scope.current_uid()

    def _live_start(job: dict, lane: str | None) -> None:
        """The Queue tab follows this picture job from now on."""
        try:
            p = job.get("params") or {}
            b = p.get("body") if job["kind"] == "img" else {}
            get = b.get if isinstance(b, dict) else (lambda k: getattr(b, k, None))
            w, h, total = int(get("width") or 0), int(get("height") or 0), 1
            if job["kind"] == "img":
                total = max(1, int(get("rounds") or 1)) * max(1, int(get("jobs_per_round") or 1)) * max(1, int(get("images_per_job") or 1))
            elif job["kind"] in ("edit", "merge"):
                total = max(1, int(p.get("qty") or 1)) * (max(1, len(p.get("paths") or [])) if job["kind"] == "edit" else 1)
            if not (w and h) and p.get("paths"):
                from PIL import Image as _Image

                with _Image.open(p["paths"][0]) as im:      # reads only the head of the file
                    w, h = im.size
            _live.start(job["id"], lane=str(lane or ""), kind=job["kind"], label=str(job.get("label") or ""), w=w, h=h, total=total)
        except Exception:  # noqa: BLE001 - a missing card must never stop a render
            pass

    def _my_running_lane() -> str | None:
        with _vidq_lock:
            for j in _vidq:
                if j.get("status") == "running" and j.get("kind") == "img" and _mine(j):
                    return _lane_of(j)
        return None

    @app.get("/api/video/queue")
    def api_video_queue():
        with _vidq_lock:
            jobs = []
            for j in _vidq:
                if not _mine(j):
                    continue
                row = {k: v for k, v in j.items() if k != "params"}
                row["images"] = _vidq_job_images(j)
                jobs.append(row)
            meta = _line_meta(dict(_vidq_meta))
            # Pictures still to come, not rows. A running job is counted whole:
            # per-image progress is not tracked, and over-reporting by a few is
            # better than a number that silently undercounts the work left.
            meta["images_waiting"] = sum(
                _vidq_job_images(j) for j in _vidq
                if j.get("status") == "queued" and _mine(j))
            meta["images_running"] = sum(
                _vidq_job_images(j) for j in _vidq
                if j.get("status") == "running" and _mine(j))
            if not _scope.is_owner():
                # Say how busy the box is without saying what anyone is making.
                meta["others_waiting"] = sum(
                    1 for j in _vidq if j.get("status") == "queued" and not _mine(j))
                meta["others_running"] = sum(
                    1 for j in _vidq if j.get("status") == "running" and not _mine(j))
        meta["resume_in"] = (
            max(0, int(meta["resume_at"] - time.time())) if meta.get("resume_at") else None
        )
        # Jail: how many are parked, the idle minutes, and the countdown once the line is idle.
        with _vidq_lock:
            meta["jailed"] = sum(1 for j in _vidq if j.get("status") == "jailed" and _mine(j))
        meta["jail_minutes"] = _jail_minutes()
        _idle = _jail_state.get("idle_since")
        meta["jail_release_in"] = (
            max(0, int(_idle + _jail_minutes() * 60 - time.time()))
            if (_idle and meta["jailed"]) else None)
        # id -> display name, so chips can say which box is doing the work
        from prompt_factory import instances as _inst

        lanes = {i["id"]: i["name"] for i in _inst.load(cfg())}
        if not _scope.is_owner():
            lanes = {}
        return {"jobs": jobs, "meta": meta, "lanes": lanes, "multi": len(lanes) > 1,
                "boxes": _box_rows()}

    @app.get("/api/video/queue/{job_id}/prompt")
    def api_video_queue_prompt(job_id: str):
        """The positive prompt of one queue row. Only that, nothing else."""
        with _vidq_lock:
            job = next((j for j in _vidq if j["id"] == job_id), None)
            if not job or not _mine(job):
                raise HTTPException(404, "job not found")
            params = dict(job.get("params") or {})
            label = str(job.get("label") or "")
        texts: list[str] = []
        p = params.get("prompt")
        if isinstance(p, str) and p.strip():
            texts.append(p.strip())
        jp = params.get("jobs_path")
        if not texts and jp:
            try:
                from prompt_factory.queue.jobs import load_jobs as _lj

                for card in _lj(jp)[:20]:
                    t = str(card.get("positive_override") or card.get("positive") or "").strip()
                    if t:
                        texts.append(t)
            except Exception:
                pass
        if not texts:
            b = params.get("body")
            vp = b.get("vision_prompts") if isinstance(b, dict) else getattr(b, "vision_prompts", None)
            if isinstance(vp, dict):
                texts = [str(v).strip() for v in vp.values() if str(v).strip()]
        if not texts and label:
            texts = [label]
        return {"id": job_id, "prompt": "\n\n".join(texts), "found": bool(texts)}

    @app.post("/api/video/queue/resume")
    def api_video_queue_resume():
        with _vidq_lock:
            _vidq_meta.update(paused=False, resume_at=None, pause_reason="")
            _vidq_save_locked()
        return {"ok": True, "resumed": True}

    @app.post("/api/video/queue/pause")
    def api_video_queue_pause(body: dict | None = None):
        """Hold the line. A job already rendering finishes — this only stops
        the NEXT one starting. Until now there was no way back to the held
        state except a restart, so the Queue tab could resume but never hold.
        """
        reason = str((body or {}).get("reason") or "").strip() or "held by you"
        with _vidq_lock:
            _vidq_meta.update(paused=True, resume_at=None, pause_reason=reason)
            _vidq_save_locked()
            waiting = sum(1 for j in _vidq if j["status"] == "queued")
            running = sum(1 for j in _vidq if j["status"] == "running")
        return {"ok": True, "paused": True, "waiting": waiting,
                "still_running": running}

    @app.get("/api/video/queue/state")
    def api_video_queue_state():
        """Just the line's state — what the Queue tab's status pill needs."""
        with _vidq_lock:
            waiting = sum(1 for j in _vidq if j["status"] == "queued")
            running = sum(1 for j in _vidq if j["status"] == "running")
            failed = sum(1 for j in _vidq if j["status"] == "error")
            jailed = sum(1 for j in _vidq if j["status"] == "jailed")
            meta = _line_meta(dict(_vidq_meta))
        return {"paused": bool(meta.get("paused")),
                "pause_reason": meta.get("pause_reason") or "",
                "resume_at": meta.get("resume_at"),
                "waiting": waiting, "running": running, "failed": failed,
                "jailed": jailed}

    @app.get("/api/video/queue/job/{job_id}")
    def api_video_queue_job(job_id: str):
        """ONE row of the line (no params), so a page can follow its own job
        without reading all 18,000 rows. 404 when it aged out or is not yours."""
        with _vidq_lock:
            job = next((j for j in _vidq if j["id"] == job_id), None)
            if not job or not _mine(job):
                raise HTTPException(404, "job not found")
            row = {k: v for k, v in job.items() if k != "params"}
            row["images"] = _vidq_job_images(job)
            if row.get("status") == "queued":
                place = 0
                for j in _vidq:
                    if j.get("status") == "queued" and _mine(j):
                        place += 1
                    if j is job:
                        break
                row["place"] = place
        return row

    @app.get("/api/video/queue/page")
    def api_video_queue_page(status: str = "", offset: int = 0, limit: int = 100):
        """One page of the line, plus the counts and meta the Queue tab needs.

        The full list (/api/video/queue) is ~5 MB at 18,000 rows and holds the
        server for seconds per call. The desktop app draws 100 rows at a time,
        so it asks for those rows only. `status` = comma list (default
        running,queued,error); rows come running-first, then in line order.
        """
        from prompt_factory.queue import paging as _pg

        statuses = _pg.parse_statuses(status)
        with _vidq_lock:
            out = _pg.page(_vidq, statuses=statuses, offset=offset, limit=limit,
                           mine=_mine, images_of=_vidq_job_images)
            meta = _line_meta(dict(_vidq_meta))
            if not _scope.is_owner():
                # Say how busy the box is without saying what anyone is making.
                meta["others_waiting"] = sum(
                    1 for j in _vidq if j.get("status") == "queued" and not _mine(j))
                meta["others_running"] = sum(
                    1 for j in _vidq if j.get("status") == "running" and not _mine(j))
        meta["images_waiting"] = out.pop("images_waiting")
        meta["images_running"] = out.pop("images_running")
        meta["jailed"] = out["counts"].get("jailed", 0)
        meta["resume_in"] = (
            max(0, int(meta["resume_at"] - time.time())) if meta.get("resume_at") else None
        )
        meta["jail_minutes"] = _jail_minutes()
        _idle = _jail_state.get("idle_since")
        meta["jail_release_in"] = (
            max(0, int(_idle + _jail_minutes() * 60 - time.time()))
            if (_idle and meta["jailed"]) else None)
        from prompt_factory import instances as _inst

        lanes = {i["id"]: i["name"] for i in _inst.load(cfg())} if _scope.is_owner() else {}
        out.update(meta=meta, lanes=lanes, multi=len(lanes) > 1, boxes=_box_rows())
        return out

    @app.post("/api/video/queue/{job_id}/remove")
    def api_video_queue_remove(job_id: str):
        with _vidq_lock:
            job = next((j for j in _vidq if j["id"] == job_id), None)
            if not job or not _mine(job):
                raise HTTPException(404, "job not found")
            if job["status"] == "running":
                raise HTTPException(409, "use Cancel for the running job")
            if job["status"] in ("queued", "jailed"):
                job["status"] = "cancelled"
                job["finished"] = time.time()
            else:
                _vidq.remove(job)  # dismiss a finished/errored entry
            _vidq_save_locked()
        return {"ok": True, "removed": job_id}

    # ── Jail: jobs parked OUT of the line ─────────────────────────────────
    # A jailed job keeps its place in the saved queue but has status "jailed",
    # so every "== queued" check (the runner, the counts, the ETA) skips it.
    # When the line has been empty for N minutes (default 30) the watcher below
    # puts every jailed job back to "queued", in its old order.
    _JAIL_PATH = _VIDQ_PATH.parent / "jail.json"
    _jail_state: dict[str, Any] = {"idle_since": None}

    def _jail_minutes() -> int:
        try:
            m = int(json.loads(_JAIL_PATH.read_text(encoding="utf-8")).get("minutes", 30))
        except Exception:
            m = 30
        return max(1, min(m, 24 * 60))

    def _jail_release(ids: set | None, mine_only: bool = True) -> list[dict]:
        """Put jailed jobs back in the line (ids=None → all of them)."""
        out: list[dict] = []
        with _vidq_lock:
            for j in _vidq:
                if j["status"] != "jailed":
                    continue
                if ids is not None and j["id"] not in ids:
                    continue
                if mine_only and not _mine(j):
                    continue
                j["status"] = "queued"
                j.pop("jailed_at", None)
                out.append(j)
            if out:
                _vidq_ensure_lanes_locked()
                _vidq_save_locked()
        # outside _vidq_lock: _sess_on_enqueue takes _sess_lock (see _vidq_add)
        for j in out:
            try:
                _sess_on_enqueue(j)
            except Exception:
                pass
        _jail_state["idle_since"] = None
        return out

    @app.post("/api/video/queue/jail")
    def api_video_queue_jail(body: dict | None = None):
        """Move waiting jobs into jail. body: {"ids": [...]} or {"all": true}."""
        body = body or {}
        want_all = bool(body.get("all"))
        ids = {str(i) for i in (body.get("ids") or [])}
        if not want_all and not ids:
            raise HTTPException(400, "pick some jobs, or send all=true")
        moved: list[str] = []
        now = time.time()
        with _vidq_lock:
            for j in _vidq:
                if j["status"] != "queued" or not _mine(j):
                    continue
                if not want_all and j["id"] not in ids:
                    continue
                j["status"] = "jailed"
                j["jailed_at"] = now
                moved.append(j["id"])
            if moved:
                _vidq_save_locked()
        _jail_state["idle_since"] = None
        return {"ok": True, "jailed": moved, "count": len(moved)}

    @app.post("/api/video/queue/jail/release")
    def api_video_queue_jail_release(body: dict | None = None):
        """Take jobs out of jail now. body: {"ids": [...]} or {"all": true}."""
        body = body or {}
        want_all = bool(body.get("all"))
        ids = {str(i) for i in (body.get("ids") or [])}
        if not want_all and not ids:
            raise HTTPException(400, "pick some jobs, or send all=true")
        out = _jail_release(None if want_all else ids)
        return {"ok": True, "released": [j["id"] for j in out], "count": len(out)}

    @app.post("/api/video/jail/settings")
    def api_video_jail_settings(body: dict):
        try:
            m = int(body.get("minutes"))
        except (TypeError, ValueError):
            raise HTTPException(400, "minutes must be a number")
        m = max(1, min(m, 24 * 60))
        _JAIL_PATH.parent.mkdir(parents=True, exist_ok=True)
        _JAIL_PATH.write_text(json.dumps({"minutes": m}), encoding="utf-8")
        _jail_state["idle_since"] = None
        return {"ok": True, "minutes": m}

    def _jail_watch() -> None:
        """Every 15 s: if jail holds jobs and the line has been completely idle
        (nothing waiting, nothing running, not paused) for the set minutes,
        release them all."""
        while True:
            time.sleep(15)
            try:
                with _vidq_lock:
                    jailed = any(j["status"] == "jailed" for j in _vidq)
                    busy = (any(j["status"] in ("queued", "running") for j in _vidq)
                            or bool(_vidq_meta.get("paused")))
                if not jailed or busy:
                    _jail_state["idle_since"] = None
                    continue
                now = time.time()
                if _jail_state["idle_since"] is None:
                    _jail_state["idle_since"] = now
                    continue
                if now - _jail_state["idle_since"] >= _jail_minutes() * 60:
                    out = _jail_release(None, mine_only=False)
                    try:
                        from prompt_factory import events as _ev
                        _ev.log("jail", f"line idle {_jail_minutes()} min: released {len(out)} jailed jobs")
                    except Exception:
                        pass
            except Exception:
                pass

    @app.post("/api/video/queue/{job_id}/retry")
    def api_video_queue_retry(job_id: str):
        """Clone a failed/cancelled job back onto the front of the line."""
        with _vidq_lock:
            job = next((j for j in _vidq if j["id"] == job_id), None)
            if not job or not _mine(job):
                raise HTTPException(404, "job not found")
            if job["status"] not in ("error", "cancelled"):
                raise HTTPException(409, f"job is {job['status']} — nothing to retry")
            _vidq_state["n"] += 1
            clone = _JobDict({
                **{k: v for k, v in job.items() if k != "params"},
                "id": f"vj{_vidq_state['n']}",
                "status": "queued",
                "submitted": time.time(),
                "started": None, "finished": None,
                "error": None, "result": None,
                "params": job["params"],
            })
            _vidq.remove(job)  # the failed entry is replaced by its retry
            # Next in line: right behind whatever is running or finished, never
            # ahead of the running job.
            at = _vidq_front_floor()
            if (job.get("owner") or "owner") != "owner":
                at = max(at, _user_floor_locked())
            _vidq.insert(at, clone)
            # Retry means "run it". A held or restart-paused line would leave the
            # clone sitting there until some NEW job was queued, so release it
            # (except while storage is being moved) and make sure a worker exists
            # for the job's box.
            _vidq_ensure_lanes_locked()
            resumed = False
            if _vidq_meta["paused"] and _vidq_meta.get("pause_reason") != "storage is being moved":
                _vidq_meta.update(paused=False, resume_at=None, pause_reason="")
                resumed = True
            _vidq_save_locked()
        return {"ok": True, "retried_as": clone["id"], "resumed": resumed}

    def _retry_after_missing(ids: list[str]) -> int:
        """missing_deps: what these jobs lacked is in place now, so they run again
        (same as Retry: a fresh copy at the front of the line, in the same order)."""
        want = set(ids)
        with _vidq_lock:
            old = [j for j in _vidq if j["id"] in want and j["status"] == "error"]
            clones = []
            for job in old:
                _vidq_state["n"] += 1
                clones.append(_JobDict({
                    **{k: v for k, v in job.items() if k != "params"},
                    "id": f"vj{_vidq_state['n']}", "status": "queued", "submitted": time.time(),
                    "started": None, "finished": None, "error": None, "result": None,
                    "params": job["params"],
                }))
                _vidq.remove(job)
            if clones:
                mine = [c for c in clones if (c.get("owner") or "owner") == "owner"]
                others = [c for c in clones if (c.get("owner") or "owner") != "owner"]
                at = _vidq_front_floor()
                _vidq[at:at] = mine
                if others:          # other people's jobs never jump ahead of the owner's
                    at = max(_vidq_front_floor(), _user_floor_locked())
                    _vidq[at:at] = others
                _vidq_ensure_lanes_locked()
                if _vidq_meta["paused"] and _vidq_meta.get("pause_reason") != "storage is being moved":
                    _vidq_meta.update(paused=False, resume_at=None, pause_reason="")
                _vidq_save_locked()
        return len(clones)

    from prompt_factory import missing_deps as _missing_deps

    _missing_deps.set_retry_hook(_retry_after_missing)

    # ── Cancelled jobs, saved by date (see _archive_cancelled_locked) ─────
    def _canc_records() -> list[dict]:
        out: list[dict] = []
        if not _CANC_DIR.is_dir():
            return out
        for dd in sorted((d for d in _CANC_DIR.iterdir() if d.is_dir()), key=lambda d: d.name, reverse=True):
            for f in sorted(dd.glob("vj*.json"), key=lambda x: x.stat().st_mtime):
                try:
                    rec = json.loads(f.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if not _mine(rec):
                    continue
                rec["_date"] = dd.name
                rec["_file"] = str(f)
                out.append(rec)
        return out

    def _canc_prompt(rec: dict) -> str:
        import yaml as _y

        try:
            return str(_y.safe_load(rec.get("jobs_yaml") or "")["jobs"][0].get("positive_override") or "")
        except Exception:
            return ""

    @app.get("/api/video/queue/cancelled")
    def api_video_queue_cancelled():
        """Every cancelled job that was saved, newest day first."""
        days: dict[str, list[dict]] = {}
        for rec in _canc_records():
            txt = _canc_prompt(rec)
            body = (rec.get("params") or {}).get("body") or {}
            days.setdefault(rec["_date"], []).append({
                "id": rec.get("id"),
                "kind": rec.get("kind"),
                "label": rec.get("label"),
                "cancelled_at": rec.get("cancelled_at"),
                "prompt": txt[:260],
                "checkpoint": body.get("checkpoint"),
                "loras": body.get("extra_lora_names") or [],
                "inline_lora": "<lora:" in txt.lower(),
                "requeued_as": rec.get("requeued_as"),
                "restorable": rec.get("kind") == "img",
            })
        return {"dates": [{"date": d, "count": len(v), "items": v} for d, v in days.items()],
                "folder": str(_CANC_DIR)}

    @app.post("/api/video/queue/cancelled/requeue")
    def api_video_queue_cancelled_requeue(body: dict[str, Any] | None = None):
        """Put saved cancelled jobs back in the line, at the END, in their old
        order. Pass {"ids": [...]} and/or {"date": "YYYY-MM-DD"}. A job already
        put back is skipped unless "again": true. This never starts the line."""
        import time as _tm

        body = body or {}
        ids = {str(x) for x in (body.get("ids") or [])}
        date = str(body.get("date") or "")
        again = bool(body.get("again"))
        recs = [r for r in _canc_records() if r.get("id") in ids or (date and r["_date"] == date)]
        recs.sort(key=lambda r: r.get("submitted") or 0)
        made: list[str] = []
        skipped: list[dict] = []
        for rec in recs:
            rid = rec.get("id")
            if rec.get("requeued_as") and not again:
                skipped.append({"id": rid, "why": f"already put back as {rec['requeued_as']}"})
                continue
            if rec.get("kind") != "img":
                skipped.append({"id": rid, "why": f"a {rec.get('kind')} job cannot be put back from here"})
                continue
            params = dict(rec.get("params") or {})
            try:
                params["body"] = RunBody(**(params.get("body") or {}))
            except Exception as e:  # noqa: BLE001
                skipped.append({"id": rid, "why": f"settings unreadable: {str(e)[:80]}"})
                continue
            jp = params.get("jobs_path")
            if jp and not Path(jp).is_file():
                if not rec.get("jobs_yaml"):
                    skipped.append({"id": rid, "why": "its prompt file is gone"})
                    continue
                Path(jp).parent.mkdir(parents=True, exist_ok=True)
                Path(jp).write_text(rec["jobs_yaml"], encoding="utf-8")
            job, _ahead = _vidq_add("img", rec.get("label") or "", params, instance=rec.get("instance"))
            if rec.get("batch"):
                job["batch"] = rec["batch"]
            made.append(job["id"])
            try:
                keep = {k: v for k, v in rec.items() if k not in ("_date", "_file")}
                keep["requeued_as"] = job["id"]
                keep["requeued_at"] = _tm.strftime("%Y-%m-%d %H:%M:%S")
                Path(rec["_file"]).write_text(
                    json.dumps(keep, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
            except Exception:
                pass
        with _vidq_lock:
            _vidq_save_locked()
        return {"ok": True, "requeued": made, "skipped": skipped}

    @app.post("/api/video/queue/retry-all")
    def api_video_queue_retry_all():
        """Re-queue every FAILED job of mine, keeping their order, right behind
        whatever is running. Cancelled jobs were stopped on purpose: left alone."""
        with _vidq_lock:
            failed = [j for j in _vidq if j["status"] == "error" and _mine(j)]
            if not failed:
                return {"ok": True, "retried": 0, "resumed": False, "ids": []}
            clones = []
            for job in failed:
                _vidq_state["n"] += 1
                clones.append(_JobDict({
                    **{k: v for k, v in job.items() if k != "params"},
                    "id": f"vj{_vidq_state['n']}",
                    "status": "queued",
                    "submitted": time.time(),
                    "started": None, "finished": None,
                    "error": None, "result": None,
                    "params": job["params"],
                }))
                _vidq.remove(job)
            at = _vidq_front_floor()
            if not _scope.is_owner():
                at = max(at, _user_floor_locked())
            for n, c in enumerate(clones):
                _vidq.insert(at + n, c)
            _vidq_ensure_lanes_locked()
            resumed = False
            if _vidq_meta["paused"] and _vidq_meta.get("pause_reason") != "storage is being moved":
                _vidq_meta.update(paused=False, resume_at=None, pause_reason="")
                resumed = True
            _vidq_save_locked()
        return {"ok": True, "retried": len(clones), "resumed": resumed,
                "ids": [c["id"] for c in clones]}

    def _vidq_front_floor() -> int:
        """Lowest slot a waiting job may take: right behind the running job, and behind any finished row that sits
        AHEAD of the first waiting job.

        Cancelled and finished rows left BEHIND waiting jobs must not count. They used to: cancel a batch and every
        waiting job above those dead rows became unmovable, so "move to position 1" landed far down the line."""
        floor = 0
        seen_waiting = False
        for k, x in enumerate(_vidq):
            st = x["status"]
            if st == "queued":
                seen_waiting = True
            elif st in ("running", "done", "error", "cancelled") and (st == "running" or not seen_waiting):
                floor = k + 1
        return floor

    @app.post("/api/video/queue/reorder")
    def api_video_queue_reorder(body: dict):
        """Drag-and-drop reorder. body: {job_id, before_id} — move job_id to
        sit right BEFORE before_id (null = to the end of the queued block).
        The running job (#1) is immovable: nothing can be placed ahead of it."""
        job_id = str(body.get("job_id") or "")
        before_id = body.get("before_id")
        is_owner = _scope.is_owner()
        with _vidq_lock:
            job = next((j for j in _vidq if j["id"] == job_id), None)
            if not job or not _mine(job):
                raise HTTPException(404, "job not found")
            if job["status"] != "queued":
                raise HTTPException(409, "only queued jobs can be reordered")
            if body.get("position") is not None:
                # "position": the number in the WAITING line. 1 = first in line,
                # right behind whatever is rendering. It never bumps the running
                # job: only waiting jobs are counted, and the floor below keeps
                # a waiting job behind everything running or finished.
                try:
                    want = max(1, int(body["position"]))
                except (TypeError, ValueError):
                    raise HTTPException(400, "position must be a number")
                # The number counts the rows THIS person can see: their own.
                others = [x for x in _vidq if x["status"] == "queued" and x is not job
                          and (is_owner or _mine(x))]
                before_id = others[want - 1]["id"] if want <= len(others) else None
            # lowest index a queued job may occupy = right after running/finished
            floor = _vidq_front_floor()
            _vidq.remove(job)
            end = len(_vidq)
            if not is_owner:
                # A user's bump only moves them inside their own block: never
                # above an owner job, never past another person's row.
                floor = max(floor, _user_floor_locked())
                mine_at = [k for k, x in enumerate(_vidq)
                           if x["status"] == "queued" and _mine(x)]
                end = (mine_at[-1] + 1) if mine_at else floor
            if before_id:
                tgt = next((k for k, x in enumerate(_vidq) if x["id"] == before_id), None)
                if tgt is not None and not is_owner and not _mine(_vidq[tgt]):
                    tgt = None
                dest = tgt if tgt is not None else end
            else:
                dest = end
            dest = max(floor, min(dest, len(_vidq)))
            _vidq.insert(dest, job)
            _vidq_save_locked()
            order = [j["id"] for j in _vidq]
        return {"ok": True, "order": order}

    @app.post("/api/video/queue/rebalance")
    def api_video_queue_rebalance(body: dict | None = None):
        """Put the waiting image jobs back on the shared lane.

        A job queued while the Render box picker names one machine is PINNED
        to it: the other box will not touch it however idle it sits, and you
        end up watching one GPU work while the other does nothing. This unpins
        whatever is still waiting, so the next box to come free takes the next
        picture.

        Only ``img`` jobs move. ``_lane_can`` refuses every other kind, so a
        video job set to "auto" would sit waiting for a claim that never
        comes — worse off than the pin it started with.

        ``balanced`` is set alongside, because that is the flag that makes the
        claiming lane translate the model name to its own copy. Without it a
        job can land on a box that spells the checkpoint differently and fail.

        body: {"keep": N} leaves the first N waiting jobs where they are.
        The RUNNING job is never touched — it is already on a GPU.
        """
        try:
            keep = max(0, int((body or {}).get("keep") or 0))
        except (TypeError, ValueError):
            keep = 0
        moved: list[str] = []
        skipped: list[str] = []
        already = 0
        with _vidq_lock:
            waiting = [j for j in _vidq if j.get("status") == "queued"]
            for j in waiting[keep:]:
                if j.get("kind") != "img":
                    skipped.append(j["id"])       # cannot balance, leave pinned
                    continue
                if j.get("instance") == "auto":
                    already += 1
                    continue
                j["instance"] = "auto"
                j["balanced"] = True
                moved.append(j["id"])
            if moved:
                _vidq_save_locked()
        return {"ok": True, "moved": moved, "skipped": skipped,
                "count": len(moved), "already_shared": already,
                "kept": keep}

    @app.post("/api/ltx/t2v")
    def api_ltx_t2v(body: LtxT2VBody):
        prompt = (body.prompt or "").strip()
        if not prompt:
            raise HTTPException(400, "prompt required")
        w, h = 384, 576
        if body.size:
            try:
                w, h = (int(x) for x in str(body.size).lower().split("x", 1))
            except ValueError:
                pass
        seconds = max(1, min(10, int(body.seconds or 5)))
        seed = int(body.seed) if body.seed is not None else int(time.time()) % 2147483647
        job, ahead = _vidq_add(
            "t2v",
            prompt,
            {"prompt": prompt, "seconds": seconds, "w": w, "h": h,
             "seed": seed, "smooth": bool(body.smooth), "nsfw": bool(body.nsfw)},
        )
        _vidq_hold_if_asked(bool(body.hold))
        return {"ok": True, "queued": True, "job_id": job["id"], "position": ahead,
                "seed": seed, "size": f"{w}x{h}", "seconds": seconds, "nsfw": bool(body.nsfw)}

    @app.get("/api/ltx/progress")
    def api_ltx_progress():
        """Segmented live progress for the current video gen (i2v or t2v)."""
        from prompt_factory.ltx import progress as ltx_prog

        return ltx_prog.snapshot()

    @app.get("/api/ltx/t2v/status")
    def api_ltx_t2v_status():
        with _t2v_lock:
            st = dict(_t2v_state)
        if st["running"] and st["started"]:
            st["elapsed"] = int(time.time() - st["started"])
        return st

    @app.get("/api/ltx/history")
    def api_ltx_history(limit: int = 200):
        import os

        rows = []
        for r in _ltx_hist_rows(limit):
            exists = bool(r.get("out_path")) and os.path.isfile(r["out_path"])
            rows.append({
                "prompt_id": r["prompt_id"],
                "file": r.get("out_file"),
                "exists": exists,
                "render_s": r.get("render_s"),
                "finished_ts": r.get("finished_ts"),
                "size": (f"{r.get('width')}x{r.get('height')}" if r.get("width") else None),
                "fps": r.get("fps"),
                "frames": r.get("frames"),
                "size_mb": r.get("size_mb"),
                "seed": r.get("seed"),
                "prompt": r.get("prompt"),
                "src": f"/api/ltx/history/file?pid={r['prompt_id']}" if exists else None,
                # The real file, so the UI can offer Open location / Copy path
                # without a second round trip.
                "path": r.get("out_path") if exists else None,
            })
        return {"count": len(rows), "items": rows}

    def _hist_path(pid: str) -> Path | None:
        import os
        import sqlite3

        if not os.path.isfile(_LTX_HISTORY_DB):
            return None
        con = sqlite3.connect(_LTX_HISTORY_DB)
        try:
            row = con.execute("SELECT out_path FROM jobs WHERE prompt_id=?", (pid,)).fetchone()
        finally:
            con.close()
        if not row or not row[0]:
            return None
        p = Path(row[0]).resolve()
        # security: only serve files under the known LTX output dir
        try:
            p.relative_to(Path(_LTX_OUTPUT_BASE).resolve())
        except ValueError:
            return None
        return p if p.is_file() else None

    @app.get("/api/ltx/history/file")
    def api_ltx_history_file(pid: str, download: int = 0):
        p = _hist_path(pid)
        if not p:
            raise HTTPException(404, "video not found")
        headers = {}
        if download:
            headers["Content-Disposition"] = f'attachment; filename="{p.name}"'
        return FileResponse(str(p), media_type="video/mp4", headers=headers)

    @app.post("/api/ltx/history/remove")
    def api_ltx_history_remove(body: dict):
        import sqlite3

        pid = str(body.get("prompt_id") or "")
        if not pid:
            raise HTTPException(400, "prompt_id required")
        con = sqlite3.connect(_LTX_HISTORY_DB)
        try:
            _ltx_hist_tombstone(con, pid)
            con.execute("DELETE FROM jobs WHERE prompt_id=?", (pid,))
            con.commit()
        finally:
            con.close()
        return {"ok": True, "removed": pid}

    def _ltx_pf_copies(pid: str) -> list[Path]:
        """The copies PF keeps beside the engine's own file.

        A finished LTX job leaves TWO sets on disk: the raw mp4 the engine
        wrote under ComfyUI\\output, and a pretty-named copy under
        outputs\\ltx_*\\ltx\\ (mp4 + webp + json). The history database only
        knows the first, so deleting used to leave the second behind forever.
        The json sidecar carries comfy_prompt_id, which ties them together.
        """
        import json as _json

        out: list[Path] = []
        root = Path(cfg()["paths"]["outputs"])
        if not root.is_dir():
            return out
        for side in root.glob("ltx_*/ltx/*.json"):
            try:
                data = _json.loads(side.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if str(data.get("comfy_prompt_id") or "") != pid:
                continue
            for suffix in (".json", ".mp4", ".webp", ".webm", ".mkv"):
                twin = side.with_suffix(suffix)
                if twin.is_file():
                    out.append(twin)
        return out

    @app.post("/api/ltx/history/delete")
    def api_ltx_history_delete(body: dict):
        import sqlite3

        pid = str(body.get("prompt_id") or "")
        if not pid:
            raise HTTPException(400, "prompt_id required")
        p = _hist_path(pid)
        deleted_file = False
        if p:
            deleted_file = _bin_file(p)
        # ...and the copies PF made, or "deleted" videos stay on disk.
        also = []
        for extra in _ltx_pf_copies(pid):
            if _bin_file(extra):
                also.append(str(extra))
        con = sqlite3.connect(_LTX_HISTORY_DB)
        try:
            _ltx_hist_tombstone(con, pid)
            con.execute("DELETE FROM jobs WHERE prompt_id=?", (pid,))
            con.commit()
        finally:
            con.close()
        return {"ok": True, "prompt_id": pid, "file_deleted": deleted_file,
                "copies_deleted": also}

    # ── Monster Lab: grow a finished video ───────────────────────────
    # Growing runs the upscale model on a render box, so it goes in the SAME
    # queue as every render and waits its turn. It used to have a queue of its
    # own; that meant a grow and a render could hold the GPU at the same time,
    # and whichever freed VRAM first killed the other.
    from prompt_factory.upscale.video import probe as _grow_probe
    from prompt_factory.upscale.video import target_size as _grow_target

    def _grow_source(entry: dict) -> Path:
        """A grow request names either a history prompt_id or a file path."""
        pid = str(entry.get("prompt_id") or "").strip()
        if pid:
            p = _hist_path(pid)
            if not p:
                raise HTTPException(404, f"video not found for {pid}")
            return p
        raw = str(entry.get("path") or "").strip()
        if not raw:
            raise HTTPException(400, "prompt_id or path required")
        p = Path(raw)
        if not p.is_file():
            alt = Path(cfg().get("paths", {}).get("outputs", "outputs")) / raw
            if not alt.is_file():
                raise HTTPException(404, f"no such file: {raw}")
            p = alt
        return p.resolve()

    # How long one frame-pixel of upscaling takes on this box. Seeded from a
    # measured run and then corrected by every job that finishes, so the
    # progress bar's estimate gets better instead of staying a guess.
    _GROW_RATE_PATH = Path(__file__).resolve().parents[2] / "data" / "grow_rate.json"
    _GROW_RATE_SEED = 6.0e-5

    def _grow_rate() -> float:
        try:
            d = json.loads(_GROW_RATE_PATH.read_text(encoding="utf-8"))
            r = float(d.get("secs_per_frame_pixel") or 0)
            return r if r > 0 else _GROW_RATE_SEED
        except (OSError, ValueError, TypeError):
            return _GROW_RATE_SEED

    def _grow_rate_learn(seconds: float, frames: int, src_pixels: int) -> None:
        """Fold one finished job into the running estimate.

        A rolling average, not a replacement: one odd run (a cold model load,
        the GPU busy with a game) should nudge the number, not redefine it.
        """
        if seconds <= 0 or frames <= 0 or src_pixels <= 0:
            return
        observed = seconds / float(frames * src_pixels)
        # Ignore anything wildly off — that is a stall or a crash, not a rate.
        if not (1e-6 < observed < 1e-2):
            return
        try:
            d = json.loads(_GROW_RATE_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        prev = float(d.get("secs_per_frame_pixel") or 0) or _GROW_RATE_SEED
        n = int(d.get("samples") or 0)
        # Weighted mean, capped so the last few runs still matter most.
        w = min(n, 9)
        blended = (prev * w + observed) / (w + 1)
        try:
            _GROW_RATE_PATH.parent.mkdir(parents=True, exist_ok=True)
            _GROW_RATE_PATH.write_text(json.dumps({
                "secs_per_frame_pixel": blended,
                "samples": n + 1,
                "last": {"seconds": round(seconds), "frames": frames,
                         "pixels": src_pixels, "observed": observed},
            }, indent=1), encoding="utf-8")
        except OSError:
            pass

    def _execute_grow(params: dict, job: dict) -> dict:
        """One grow job, run by the shared queue worker."""
        from prompt_factory.upscale.video import probe, upscale_video

        logs: list[str] = job.setdefault("grow_log", [])

        def log(m: str) -> None:
            logs.append(m)
            del logs[:-40]

        started = time.time()
        try:
            info = probe(params["source"])
        except Exception:  # noqa: BLE001
            info = {}
        res = upscale_video(
            cfg_for_instance(_lane_of(job)),
            params["source"], params.get("dest"),
            mode=params.get("mode") or "match", log=log,
        )
        _grow_rate_learn(
            time.time() - started,
            int(info.get("frames") or 0),
            int(info.get("width") or 0) * int(info.get("height") or 0),
        )
        return res

    def _execute_pgrow(params: dict, job: dict) -> dict:
        """One still picture grown 2x or 4x, run by the shared queue worker.

        It used to run at once from /api/detail/upscale, beside whatever was
        rendering. Now it waits its turn in the same line as every render."""
        lane = _lane_of(job)
        c = cfg_for_instance(lane) if lane else cfg()
        logs: list[str] = job.setdefault("grow_log", [])
        logs.append(f"growing {float(params['scale']):g}x")
        res = detail_svc.run_upscale(
            c, run_id=params.get("run_id") or "upscales",
            source_path=params["source"], scale=float(params["scale"]),
        )
        logs.append("done")
        return res

    # ── Animated WebP: the other half of the video output ────────────
    # LTX writes animated .webp beside its .mp4, and a webp is not in the
    # history database. Video tabs can opt in to seeing them.
    def _grow_webp_roots() -> list[Path]:
        c = cfg()
        roots = [Path(_LTX_OUTPUT_BASE), Path(c["paths"]["outputs"])]
        return [r for r in roots if r.is_dir()]

    def _is_animated_webp(p: Path) -> bool:
        """True only for a moving webp. Reads the header, not the whole file —
        the outputs folder holds thousands of STILL webp images."""
        try:
            with p.open("rb") as fh:
                head = fh.read(4096)
        except OSError:
            return False
        return head[:4] == b"RIFF" and b"WEBP" in head[:16] and b"ANMF" in head

    def _repair_extensions(apply: bool = True) -> dict[str, Any]:
        """Ask every output file what it really is, and fix wrong names.

        Reads the first bytes of each file and compares that to its extension.
        Anything it cannot identify is left completely alone, so this can run
        unattended without risk. Runs itself at start-up.
        """
        import os

        from prompt_factory.filetypes import wrong_extension

        root = Path(cfg()["paths"]["outputs"])
        planned, renamed, errors = [], [], []
        if not root.is_dir():
            return {"ok": True, "checked": 0, "planned": [], "renamed": [], "errors": []}

        checked = 0
        for dirpath, dirnames, files in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in ("__pycache__",)]
            for name in files:
                p = Path(dirpath) / name
                checked += 1
                try:
                    fixed = wrong_extension(p)
                except Exception:  # noqa: BLE001
                    continue
                if not fixed:
                    continue
                target = p.with_suffix(fixed)
                k = 1
                while target.exists() and target != p:
                    target = p.with_name(f"{p.stem}_{k}{fixed}")
                    k += 1
                planned.append({"from": str(p), "to": str(target)})
                if apply:
                    try:
                        p.rename(target)
                        # Keep the json sidecar next to its file.
                        side = p.with_suffix(".json")
                        if side.is_file() and side != target.with_suffix(".json"):
                            try:
                                side.rename(target.with_suffix(".json"))
                            except OSError:
                                pass
                        renamed.append({"from": str(p), "to": str(target)})
                    except OSError as e:
                        errors.append(f"{p.name}: {e}")
        return {"ok": True, "checked": checked, "planned": planned,
                "renamed": renamed, "errors": errors, "applied": apply}

    @app.post("/api/ltx/preflight/upscale")
    def api_ltx_preflight_upscale(body: dict):
        """Sharpen a still BEFORE it becomes a video.

        LTX inherits whatever the source still gives it, and eyes only a few
        pixels wide stay mush no matter how big the video is grown afterwards.
        Fixing the source is one cheap pass instead of repairing 118 frames.

        Returns both pictures so the browser can show them side by side and let
        the user decide which one actually looks better.
        """
        from urllib.parse import quote

        raw = str((body or {}).get("path") or "").strip()
        if not raw:
            raise HTTPException(400, "path required")
        src = Path(raw)
        if not src.is_file():
            alt = Path(cfg()["paths"]["outputs"]) / raw
            if not alt.is_file():
                raise HTTPException(404, f"no such still: {raw}")
            src = alt
        src = src.resolve()

        from PIL import Image

        with Image.open(src) as im:
            ow, oh = im.size

        scale = float((body or {}).get("scale") or 2.0)
        model = (body or {}).get("model_name") or None
        run_id = str((body or {}).get("run_id") or "preflight")
        try:
            res = detail_svc.run_upscale(
                cfg(), run_id=run_id, source_path=str(src),
                scale=scale, model_name=model,
            )
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, f"upscale failed: {e}") from e

        out = Path(str(res.get("out") or ""))
        if not out.is_file():
            raise HTTPException(500, "the upscale produced no file")
        with Image.open(out) as im2:
            nw, nh = im2.size

        return {
            "ok": True,
            "original": {"path": str(src), "w": ow, "h": oh,
                         "url": "/api/file?path=" + quote(str(src))},
            "upscaled": {"path": str(out), "w": nw, "h": nh,
                         "url": "/api/file?path=" + quote(str(out))},
            "model": res.get("model"), "scale": scale,
        }

    # ── Remote boxes: SSH bootstrap + model parity ────────────────────
    @app.get("/api/remote/ssh/status")
    def api_remote_ssh_status(instance: str):
        """Where SSH stands for one box: works / needs setup / impossible."""
        from prompt_factory import instances as _inst
        from prompt_factory.remote import ssh as _ssh

        inst = _inst.by_id(cfg(), instance)
        if not inst:
            raise HTTPException(404, "no such box")
        host = _ssh.host_of(inst)
        res = _ssh.test(host)
        return {"instance": instance, "host": host,
                "client": _ssh.have_client(), "key": _ssh.key_exists(), **res}

    @app.post("/api/remote/ssh/setup")
    def api_remote_ssh_setup(body: dict):
        """The AUTOMATIC tier: piggyback on existing access to install our key.

        Falls back cleanly: when it cannot (no existing access), the answer
        says so and the UI moves to guided mode. Never asks for a password.
        """
        from prompt_factory import instances as _inst
        from prompt_factory.remote import ssh as _ssh

        inst = _inst.by_id(cfg(), str(body.get("instance") or ""))
        if not inst:
            raise HTTPException(404, "no such box")
        host = _ssh.host_of(inst)
        res = _ssh.try_auto_install(host)
        res["fallback_to_guided"] = not res["ok"]
        return res

    @app.get("/api/remote/ssh/guided")
    def api_remote_ssh_guided(instance: str):
        """The commands the user copies, with the real public key baked in."""
        from prompt_factory import instances as _inst
        from prompt_factory.remote import ssh as _ssh

        inst = _inst.by_id(cfg(), instance)
        if not inst:
            raise HTTPException(404, "no such box")
        return _ssh.guided_commands(_ssh.host_of(inst))

    @app.post("/api/remote/ssh/verify")
    def api_remote_ssh_verify(body: dict):
        """Read the pasted output AND run the live test — both, always."""
        from prompt_factory import instances as _inst
        from prompt_factory.remote import ssh as _ssh

        inst = _inst.by_id(cfg(), str(body.get("instance") or ""))
        if not inst:
            raise HTTPException(404, "no such box")
        return _ssh.parse_paste(_ssh.host_of(inst), str(body.get("pasted") or ""))

    @app.get("/api/instances/matched")
    def api_instances_matched(types: str = "checkpoints,loras"):
        """Models paired across every enabled box by best-guess name matching.

        One entry per MODEL: per_box carries each box's real spelling, and the
        dispatcher sends each box its own. Fuzzy pairs keep their score so the
        UI can show what was guessed.
        """
        want = [t.strip() for t in types.split(",") if t.strip()]
        live = _box_models_now(fresh=True)
        out = {}
        for mtype in want:
            out[mtype] = _match_boxes(live, mtype)
            if mtype == "checkpoints":
                # Krea 2 files sit in another folder than checkpoints. They join
                # the list when the CivitAI box shares the work.
                paid = {i["id"] for i in _inst_all() if i.get("paid")}
                more = _match_boxes(live, "diffusion_models")["matched"]
                have = {e["key"] for e in out[mtype]["matched"]}
                out[mtype]["matched"] += [e for e in more if paid & set(e["per_box"]) and e["key"] not in have]
        return {"boxes": list(live), "types": out}

    @app.post("/api/instances/matched/pair")
    def api_instances_matched_pair(body: dict):
        """Manually pair (per_box given) or unpair (empty per_box) two names."""
        from prompt_factory.remote import identity as _ident

        key = str(body.get("key") or "").strip()
        if not key:
            raise HTTPException(400, "key required")
        _ident.save_alias(key, dict(body.get("per_box") or {}))
        return {"ok": True}

    @app.get("/api/instances/parity")
    def api_instances_parity():
        """What every enabled box shares, split by model type.

        Case-different spellings of the same file are reported as mismatches
        with each box's spelling, so they get fixed instead of failing on one
        box at render time.
        """
        from prompt_factory import instances as _inst
        from prompt_factory.remote import parity as _par

        boxes = {}
        for inst in _inst.load(cfg()):
            if inst.get("enabled") and inst.get("url") and not inst.get("paid"):
                boxes[inst["id"]] = _par.box_models(inst["url"])
        return _par.compare(boxes)

    @app.get("/api/events")
    def api_events(limit: int = 200, kind: str = ""):
        """What the machine did to itself — VRAM frees, GPU bounces, recycles."""
        from prompt_factory import events as _ev

        return {"items": _ev.recent(limit=limit, kind=kind)}

    @app.post("/api/events/clear")
    def api_events_clear():
        from prompt_factory import events as _ev

        return {"ok": True, "removed": _ev.clear()}

    @app.post("/api/gallery/repair-extensions")
    def api_gallery_repair_extensions(body: dict | None = None):
        """Run the repair now. Applies by default — the point is that it fixes
        things, not that it asks."""
        body = body or {}
        return _repair_extensions(apply=bool(body.get("apply", True)))

    def _repair_new_files(since: float) -> tuple[int, float]:
        """Check only files that appeared or changed after `since`.

        Returns (fixed, newest timestamp seen). A full sweep runs once at boot;
        after that this is all that is needed, so the watcher stays cheap even
        with thousands of outputs — it stats files and only opens the new ones.
        """
        import os

        from prompt_factory.filetypes import wrong_extension

        root = Path(cfg()["paths"]["outputs"])
        if not root.is_dir():
            return 0, since
        fixed = 0
        newest = since
        for dirpath, dirnames, files in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in ("__pycache__",)]
            for name in files:
                p = Path(dirpath) / name
                try:
                    mtime = p.stat().st_mtime
                except OSError:
                    continue
                if mtime <= since:
                    continue
                newest = max(newest, mtime)
                # A file still being written has no reliable header yet; it
                # gets picked up on the next pass once it settles.
                if time.time() - mtime < 3:
                    newest = since
                    continue
                try:
                    want = wrong_extension(p)
                except Exception:  # noqa: BLE001
                    continue
                if not want:
                    continue
                target = p.with_suffix(want)
                k = 1
                while target.exists() and target != p:
                    target = p.with_name(f"{p.stem}_{k}{want}")
                    k += 1
                try:
                    p.rename(target)
                    side = p.with_suffix(".json")
                    if side.is_file():
                        try:
                            side.rename(target.with_suffix(".json"))
                        except OSError:
                            pass
                    fixed += 1
                    print(f"[filetypes] {p.name} -> {target.name}", flush=True)
                except OSError:
                    pass
        return fixed, newest

    def _filetype_watcher() -> None:
        """Sweep once at boot, then keep watching for new files.

        No watcher library is installed, so this polls. It is deliberately
        cheap: a full read happens only at start-up, and after that only files
        with a newer timestamp are opened at all. Never raises — a rename
        problem must not take Forge down.
        """
        try:
            res = _repair_extensions(apply=True)
            n = len(res.get("renamed") or [])
            print(f"[filetypes] start-up sweep: checked {res.get('checked')} files"
                  + (f", fixed {n}" if n else ", all names correct"), flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"[filetypes] start-up sweep skipped: {e}", flush=True)
        since = time.time()
        while True:
            time.sleep(20)
            try:
                _fixed, since = _repair_new_files(since)
            except Exception:  # noqa: BLE001
                pass

    threading.Thread(target=_filetype_watcher, daemon=True,
                     name="pf-filetype-repair").start()

    def _sacguard_startup() -> None:
        """One startup check: if Windows is blocking our files, put the FACT
        in The Record so the story is on the machine, not just in a banner."""
        try:
            from prompt_factory import sacguard
            from prompt_factory import events as _ev

            v = sacguard.check()
            if v.get("status") == "blocking":
                _ev.log("system", "Windows App Control is blocking the app's "
                        "files — generation cannot run on this PC "
                        f"({len(v.get('blocks') or [])} block event(s) in the "
                        "last 24h; see the CodeIntegrity event log)")
        except Exception:
            pass

    threading.Thread(target=_sacguard_startup, daemon=True,
                     name="pf-sacguard").start()

    def _engine_sleep() -> None:
        from prompt_factory.llm.client import engine_sleep_loop

        engine_sleep_loop(lambda m: print(f"[engine] {m}", flush=True))

    import sys as _sys_es

    if "pytest" not in _sys_es.modules:         # tests must never restart the real engine
        threading.Thread(target=_engine_sleep, daemon=True, name="pf-engine-sleep").start()

    _ONDISK_VIDEO_EXTS = (".mp4", ".webm", ".mkv", ".mov")

    @app.get("/api/video/webp")
    def api_video_webp(limit: int = 200, webp: int = 1, video: int = 1):
        """Moving pictures found on DISK rather than in the history database.

        Two kinds live out here and neither has a history row:
          * animated webp — LTX writes them beside its mp4
          * mp4/webm/mkv/mov that no job logged — grown videos, direct engine
            runs, and anything you dropped in yourself

        Without this a grown video existed on disk and appeared nowhere at all.
        """
        import os
        import sqlite3
        from urllib.parse import quote

        # Anything already in the history is shown by the history list; listing
        # it here too would double every row.
        known: set[str] = set()
        try:
            con = sqlite3.connect(_LTX_HISTORY_DB)
            try:
                for (op,) in con.execute("SELECT out_path FROM jobs"):
                    if op:
                        known.add(str(Path(op).resolve()).lower())
            finally:
                con.close()
        except Exception:  # noqa: BLE001
            pass

        found: list[tuple[float, Path]] = []
        for root in _grow_webp_roots():
            for dirpath, dirnames, files in os.walk(root):
                # Never walk into the still-image runs; nothing moves in there.
                dirnames[:] = [d for d in dirnames if d not in ("detailed_tmp", "temp")]
                for name in files:
                    p = Path(dirpath) / name
                    low = name.lower()
                    try:
                        if low.endswith(".webp"):
                            if webp and _is_animated_webp(p):
                                found.append((p.stat().st_mtime, p))
                        elif video and low.endswith(_ONDISK_VIDEO_EXTS):
                            if str(p.resolve()).lower() in known:
                                continue
                            # Skip the scratch a grow job makes: its own temp
                            # folder (pf_grow_xxxx) and the engine's per-pass
                            # chunks (output\pf_grow\..._p000_00001.mp4).
                            low_path = str(p).lower()
                            if "pf_grow_" in low_path or "/pf_grow/" in low_path.replace("\\", "/"):
                                continue
                            found.append((p.stat().st_mtime, p))
                    except OSError:
                        continue
        found.sort(key=lambda t: -t[0])
        rows = []
        for mtime, p in found[: max(1, min(1000, limit))]:
            try:
                info = _grow_probe(p)
                size = f"{info['width']}x{info['height']}"
                frames, fps = info["frames"], info["fps"]
            except Exception:  # noqa: BLE001
                size, frames, fps = None, None, None
            rows.append({
                "prompt_id": None,
                "path": str(p),
                "file": p.name,
                "exists": True,
                "webp": p.suffix.lower() == ".webp",
                "size": size, "frames": frames, "fps": fps,
                "finished_ts": mtime,
                "src": "/api/video/webp/file?path=" + quote(str(p)),
            })
        return {"count": len(rows), "items": rows}

    @app.post("/api/video/webp/delete")
    def api_video_webp_delete(body: dict):
        """Destroy a video file that has no history row of its own.

        Animated webp and direct-engine files are found on disk, not in the
        database, so the history delete cannot reach them. Restricted to the
        output folders, same as serving them.
        """
        raw = str((body or {}).get("path") or "").strip()
        if not raw:
            raise HTTPException(400, "path required")
        p = Path(raw).resolve()
        if not any(_is_within(p, r) for r in _grow_webp_roots()):
            raise HTTPException(403, "outside the output folders")
        if not p.is_file():
            raise HTTPException(404, "not found")
        gone = []
        # The clip goes to the pool; its .json/.pid bookkeeping twins are
        # regenerable scraps and are simply removed.
        if _bin_file(p):
            gone.append(str(p))
        for twin in (p.with_suffix(".json"), p.with_suffix(".pid")):
            if twin.is_file():
                try:
                    twin.unlink()
                    gone.append(str(twin))
                except OSError:
                    pass
        return {"ok": True, "deleted": gone}

    @app.get("/api/video/webp/file")
    def api_video_webp_file(path: str, download: int = 0):
        p = Path(path).resolve()
        if not any(_is_within(p, r) for r in _grow_webp_roots()):
            raise HTTPException(403, "outside the output folders")
        if not p.is_file():
            raise HTTPException(404, "not found")
        headers = {}
        if download:
            headers["Content-Disposition"] = f'attachment; filename="{p.name}"'
        return FileResponse(str(p), media_type="image/webp", headers=headers)

    _GROW_VIDEO_EXTS = {".mp4", ".webm", ".mkv", ".mov", ".gif", ".webp"}

    @app.post("/api/upscale/video/upload")
    async def api_upscale_video_upload(files: list[UploadFile] = File(...)):
        """Take videos that are not in the library and park them where a grow
        job can reach them. Nothing is queued here — the browser decides that."""
        import re

        if not files:
            raise HTTPException(400, "no files")
        dest_dir = Path(cfg()["paths"]["outputs"]) / "_imports" / "grow"
        dest_dir.mkdir(parents=True, exist_ok=True)
        items, errors = [], []
        for uf in files:
            raw = uf.filename or "video.mp4"
            base = Path(raw.replace("\\", "/")).name
            ext = Path(base).suffix.lower()
            # A file with no extension, or an odd one, is NOT rejected here.
            # It is saved and then read: if the reader can open it, it is a
            # video we can grow. Judging by the name alone threw away good
            # files and let bad ones through.
            if ext and ext not in _GROW_VIDEO_EXTS:
                errors.append(f"{base}: not a video PF can grow")
                continue
            safe = re.sub(r"[^\w.\-]+", "_", base, flags=re.UNICODE) or "video"
            name, n = safe, 1
            while (dest_dir / name).exists():
                name = f"{Path(safe).stem}_{n}{ext}"
                n += 1
            data = await uf.read()
            if not data:
                errors.append(f"{base}: empty file")
                continue
            dest = dest_dir / name
            dest.write_bytes(data)
            try:
                info = _grow_probe(dest)
            except Exception as e:  # noqa: BLE001
                dest.unlink(missing_ok=True)
                errors.append(f"{base}: cannot read it ({e})")
                continue
            # It read fine, so give it the extension it actually deserves.
            from prompt_factory.filetypes import wrong_extension

            fixed = wrong_extension(dest)
            if fixed:
                better = dest.with_suffix(fixed)
                k = 1
                while better.exists():
                    better = dest.with_name(f"{dest.stem}_{k}{fixed}")
                    k += 1
                try:
                    dest.rename(better)
                    dest, name = better, better.name
                except OSError:
                    pass
            items.append({
                "path": str(dest), "filename": name,
                "size": f"{info['width']}x{info['height']}",
                "frames": info["frames"], "fps": info["fps"],
            })
        return {"ok": True, "items": items, "errors": errors}

    @app.post("/api/upscale/video/add")
    def api_upscale_video_add(body: dict):
        """Queue one or many videos to grow. Bad ones are reported, not fatal."""
        mode = str(body.get("mode") or "match")
        items = body.get("items")
        if not isinstance(items, list) or not items:
            raise HTTPException(400, "items required")
        added, errors = [], []
        for entry in items:
            if not isinstance(entry, dict):
                continue
            name = entry.get("label") or entry.get("prompt_id") or "?"
            try:
                src = _grow_source(entry)
                info = _grow_probe(src)
                tw, th = _grow_target(info["width"], info["height"], mode)
                if (tw, th) == (info["width"], info["height"]):
                    raise ValueError(f"already {tw}x{th}")
                j, _pos = _vidq_add(
                    "grow",
                    f"⬆ {src.name} {info['width']}x{info['height']} → {tw}x{th}",
                    {"source": str(src), "dest": None, "mode": mode,
                     "from": f"{info['width']}x{info['height']}", "to": f"{tw}x{th}"},
                    instance=entry.get("instance") or None,
                )
                added.append(j)
            except HTTPException as e:
                errors.append(f"{name}: {e.detail}")
            except Exception as e:  # noqa: BLE001
                errors.append(f"{name}: {e}")
        _vidq_hold_if_asked(bool(body.get("hold")))
        return {"ok": True, "added": [
            {"id": j["id"], "label": j["label"], "status": j["status"]} for j in added
        ], "errors": errors}

    @app.post("/api/upscale/image/add")
    def api_upscale_image_add(body: dict):
        """Queue still pictures to grow 2x or 4x. They join the ONE shared line."""
        items = body.get("items")
        if not isinstance(items, list) or not items:
            raise HTTPException(400, "items required")
        try:
            scale = float(body.get("scale") or 2)
        except (TypeError, ValueError):
            scale = 0.0
        if scale not in (2.0, 4.0):
            raise HTTPException(400, "scale must be 2 or 4")
        is_owner = (_scope.SCOPE_UID.get() or _scope.current_uid()) == "owner"
        out_root = Path(cfg()["paths"]["outputs"])
        added, errors = [], []
        for entry in items:
            if not isinstance(entry, dict):
                continue
            raw = str(entry.get("path") or "")
            try:
                src = Path(raw)
                if not src.is_file():
                    src = out_root / raw
                if not src.is_file():
                    raise ValueError("file not found")
                if src.suffix.lower() not in (".png", ".webp", ".jpg", ".jpeg", ".bmp"):
                    raise ValueError("not a picture")
                if not is_owner:
                    try:
                        src.resolve().relative_to(out_root.resolve())
                    except ValueError:
                        raise ValueError("not your picture") from None
                size_from = size_to = None
                try:
                    from PIL import Image as _PI

                    with _PI.open(src) as im:
                        w, h = im.size
                    size_from = f"{w}x{h}"
                    size_to = f"{int(w * scale)}x{int(h * scale)}"
                except Exception:  # noqa: BLE001
                    pass
                j, _pos = _vidq_add(
                    "pgrow",
                    f"🖼 {src.name} {scale:g}x",
                    {"source": str(src), "run_id": str(entry.get("run_id") or "upscales"),
                     "scale": scale, "mode": f"{scale:g}x",
                     "from": size_from, "to": size_to},
                    instance=entry.get("instance") or None,
                )
                added.append(j)
            except Exception as e:  # noqa: BLE001
                errors.append(f"{Path(raw).name or raw}: {e}")
        _vidq_hold_if_asked(bool(body.get("hold")))
        return {"ok": True, "added": [
            {"id": j["id"], "label": j["label"], "status": j["status"]} for j in added
        ], "errors": errors}

    @app.get("/api/upscale/video/queue")
    def api_upscale_video_queue():
        """The grow jobs only, read out of the one shared queue."""
        with _vidq_lock:
            jobs = [dict(j) for j in _vidq if j.get("kind") in ("grow", "pgrow")]
            paused = bool(_vidq_meta.get("paused"))
        out = []
        for j in jobs:
            p = j.get("params") or {}
            out.append({
                "id": j["id"],
                "label": j.get("label") or j["id"],
                "status": j.get("status"),
                "from": p.get("from"), "to": p.get("to"), "mode": p.get("mode"),
                "kind": j.get("kind"), "source": p.get("source"),
                "run_id": p.get("run_id"), "scale": p.get("scale"),
                "error": j.get("error"),
                "out": (j.get("result") or {}).get("out"),
                "log": j.get("grow_log") or [],
            })
        running = next((j for j in out if j["status"] == "running"), None)
        return {
            "jobs": out,
            "queued": sum(1 for j in out if j["status"] == "queued"),
            "running": running["id"] if running else None,
            "busy": bool(running),
            "paused": paused,
            # Learned from finished jobs, so the progress bar's estimate
            # improves instead of staying a hard-coded guess.
            "secs_per_frame_pixel": _grow_rate(),
        }

    @app.post("/api/upscale/video/cancel")
    def api_upscale_video_cancel(body: dict):
        jid = str(body.get("id") or "")
        if not jid:
            raise HTTPException(400, "id required")
        return api_video_queue_remove(jid)

    @app.post("/api/upscale/video/clear")
    def api_upscale_video_clear():
        """Drop finished grow rows. Never touches anything still to run."""
        with _vidq_lock:
            before = len(_vidq)
            keep = [j for j in _vidq
                    if j.get("kind") not in ("grow", "pgrow")
                    or j.get("status") in ("queued", "running")]
            _vidq[:] = keep
            _vidq_save_locked()
        return {"ok": True, "removed": before - len(keep)}

    @app.get("/api/upscale/video/plan")
    def api_upscale_video_plan(prompt_id: str = "", path: str = "", mode: str = "match"):
        """What a given video would become — used to label the buttons."""
        src = _grow_source({"prompt_id": prompt_id, "path": path})
        info = _grow_probe(src)
        tw, th = _grow_target(info["width"], info["height"], mode)
        return {"from": f"{info['width']}x{info['height']}", "to": f"{tw}x{th}",
                "frames": info["frames"], "fps": info["fps"]}

    def _is_within(child: Path, parent: Path) -> bool:
        try:
            child.resolve().relative_to(parent.resolve())
            return True
        except ValueError:
            return False

    def _ltx_folder_item(p: Path, folder: str) -> dict[str, Any]:
        """Item for a still living in a saved folder — served live (no copy)."""
        p = p.resolve()
        from urllib.parse import quote

        return {
            "path": str(p),
            # Live-serve via the whitelisted folder endpoint (not /api/file).
            "src_url": "/api/ltx/folder-file?path=" + quote(str(p)),
            "filename": p.name,
            "display_name": p.stem,
            "bucket": "folder",
            "run_id": "",
            "meta": {},
            "external": True,
            "saved_folder": folder,
        }

    def _ltx_folder_items(c: dict, folders: list[str] | None = None) -> list[dict[str, Any]]:
        folders = folders if folders is not None else _ltx_saved_folders(c)
        items: list[dict[str, Any]] = []
        max_total = 1000
        for folder in folders:
            root = Path(folder)
            if not root.is_dir():
                continue
            for f in _collect_image_files(root, recursive=True):
                items.append(_ltx_folder_item(f, folder))
                if len(items) >= max_total:
                    return items
        return items

    # Subfolder listing is cached briefly so building the Run dropdown does not
    # re-walk a (possibly network) share on every interaction.
    _subfolder_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}

    def _ltx_subfolders(folder: str, max_dirs: int = 300) -> list[dict[str, Any]]:
        import os
        import time as _t

        now = _t.time()
        hit = _subfolder_cache.get(folder)
        if hit and now - hit[0] < 60:
            return hit[1]
        root = Path(folder)
        result: list[dict[str, Any]] = []
        if root.is_dir():
            root_res = root.resolve()
            subs: dict[str, dict[str, Any]] = {}
            try:
                for dirpath, _dirnames, filenames in os.walk(root):
                    n = sum(
                        1 for fn in filenames if Path(fn).suffix.lower() in _LTX_IMAGE_EXTS
                    )
                    if not n:
                        continue
                    try:
                        rel = Path(dirpath).resolve().relative_to(root_res).as_posix()
                    except ValueError:
                        continue
                    if rel and rel != ".":
                        try:
                            mt = os.stat(dirpath).st_mtime
                        except OSError:
                            mt = 0.0
                        subs[rel] = {"rel": rel, "count": n, "mtime": mt}
                    if len(subs) >= max_dirs:
                        break
            except Exception:
                pass
            # Default order: newest folder first.
            result = sorted(
                subs.values(), key=lambda d: d.get("mtime", 0.0), reverse=True
            )
        _subfolder_cache[folder] = (now, result)
        return result

    @app.get("/api/ltx/folders")
    def api_ltx_folders_list(with_images: bool = False):
        c = cfg()
        folders = _ltx_saved_folders(c)
        return {
            "folders": [
                {
                    "path": f,
                    "exists": Path(f).is_dir(),
                    "subfolders": _ltx_subfolders(f),
                }
                for f in folders
            ],
            # Images are heavy for a big share — only include when asked.
            "items": _ltx_folder_items(c, folders) if with_images else [],
        }

    @app.post("/api/ltx/folders/add")
    def api_ltx_folders_add(body: LtxFolderBody):
        c = cfg()
        raw = (body.path or "").strip().strip('"')
        if not raw:
            raise HTTPException(400, "path required")
        src = Path(raw)
        if not src.is_dir():
            raise HTTPException(400, f"not a folder: {raw}")
        resolved = str(src.resolve())
        folders = _ltx_saved_folders(c)
        if resolved not in folders and raw not in folders:
            folders.append(resolved)
            _persist_ltx_folders(c, folders)
        items = _ltx_folder_items(c, [resolved])
        return {
            "ok": True,
            "added": resolved,
            "folders": [{"path": f, "exists": Path(f).is_dir()} for f in folders],
            "items": items,
            "count": len(items),
        }

    def _mtime_desc(files: list[Path]) -> list[Path]:
        """Sort newest-first; files that can't be stat'd sink to the bottom."""
        def key(f: Path) -> float:
            try:
                return f.stat().st_mtime
            except OSError:
                return 0.0

        return sorted(files, key=key, reverse=True)

    @app.get("/api/ltx/folder-images")
    def api_ltx_folder_images(path: str, sub: list[str] = Query(default=[])):
        """Images for ONE saved folder (whitelisted), newest-first.

        Repeat ``sub`` (relative posix paths) to union several subfolders
        (non-recursive each); omit it for all images in the folder (recursive).
        """
        c = cfg()
        folders = _ltx_saved_folders(c)
        p = str(Path(path).resolve())
        match = None
        for f in folders:
            if f == path or str(Path(f).resolve()) == p:
                match = f
                break
        if match is None:
            raise HTTPException(403, "not a saved folder")
        root = Path(match)
        root_res = root.resolve()
        files: list[Path] = []
        subs = [s for s in (sub or []) if s]
        if subs:
            for s in subs:
                target = (root / s).resolve()
                try:
                    target.relative_to(root_res)
                except ValueError:
                    continue  # skip anything escaping the saved folder
                if target.is_dir():
                    files.extend(_collect_image_files(target, recursive=False))
        else:
            files = _collect_image_files(root, recursive=True)
        files = _mtime_desc(files)[:1000]
        items = [_ltx_folder_item(f, match) for f in files]
        return {"items": items, "count": len(items), "folder": match, "subs": subs}

    @app.get("/api/ltx/lora-config")
    def api_ltx_lora_config():
        """Current LTX LoRA toggles/strengths for the UI panel."""
        c = cfg()
        loras = ((c.get("ltx") or {}).get("loras")) or {}
        enh = []
        for e in loras.get("enhancers") or []:
            enh.append(
                {
                    "name": e.get("name") or e.get("file") or "?",
                    "comfy_ref": e.get("comfy_ref") or e.get("file"),
                    "strength": float(e.get("strength", 1.0)),
                    "enabled": e.get("enabled", True) is not False,
                }
            )
        dl = loras.get("distilled_lora") or {}
        return {
            "enhancers": enh,
            "distilled_lora": {
                "name": "distilled-lora-384 (few-step)",
                "comfy_name": dl.get("comfy_name"),
                "strength": float(dl.get("strength", 0.5)),
                "enabled": bool(dl.get("enabled", False)),
            },
            "use_lora_db": bool(loras.get("use_lora_db", False)),
        }

    @app.post("/api/ltx/lora-config")
    def api_ltx_lora_config_save(body: LtxLoraConfigBody):
        """Persist LoRA toggles/strengths. Config is read per-run, so changes
        apply to the next generation with no restart."""
        import yaml as _yaml

        c = cfg()
        path = c.get("_config_path") or (Path(c["_root"]) / "config.yaml")
        data = _yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        loras = data.setdefault("ltx", {}).setdefault("loras", {})
        if body.enhancers is not None:
            by_name = {str(x.get("name")): x for x in body.enhancers}
            for e in loras.get("enhancers") or []:
                u = by_name.get(str(e.get("name")))
                if not u:
                    continue
                if "enabled" in u:
                    e["enabled"] = bool(u["enabled"])
                if u.get("strength") is not None:
                    e["strength"] = float(u["strength"])
        if body.distilled_lora is not None:
            dl = loras.setdefault("distilled_lora", {})
            if "enabled" in body.distilled_lora:
                dl["enabled"] = bool(body.distilled_lora["enabled"])
            if body.distilled_lora.get("strength") is not None:
                dl["strength"] = float(body.distilled_lora["strength"])
        if body.use_lora_db is not None:
            loras["use_lora_db"] = bool(body.use_lora_db)
        Path(path).write_text(
            _yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8"
        )
        return {"ok": True}

    @app.get("/api/ltx/folder-tree")
    def api_ltx_folder_tree(path: str):
        """One saved folder's images grouped by subfolder (whitelisted).

        Returns groups sorted by subfolder path; root-level images use "" as the
        subfolder key. Powers the collapsible subfolder view in the LTX tab.
        """
        c = cfg()
        folders = _ltx_saved_folders(c)
        p = str(Path(path).resolve())
        match = None
        for f in folders:
            if f == path or str(Path(f).resolve()) == p:
                match = f
                break
        if match is None:
            raise HTTPException(403, "not a saved folder")
        root = Path(match)
        root_res = root.resolve()
        groups: dict[str, list[dict[str, Any]]] = {}
        for f in _collect_image_files(root, recursive=True):
            try:
                rel = f.resolve().relative_to(root_res)
                sub = rel.parent.as_posix()
            except ValueError:
                sub = ""
            if sub == ".":
                sub = ""
            groups.setdefault(sub, []).append(_ltx_folder_item(f, match))
        out = [
            {"subfolder": k, "count": len(v), "images": v}
            for k, v in sorted(groups.items())
        ]
        return {
            "folder": match,
            "groups": out,
            "count": sum(len(v) for v in groups.values()),
        }

    @app.post("/api/ltx/folders/pick")
    def api_ltx_folders_pick():
        """Open a native folder chooser ON THE PF HOST — OS-agnostic (tkinter).

        Runs the dialog in a separate process so tkinter owns its own main
        thread (safe from the uvicorn worker thread) and works the same on
        Windows / macOS / Linux desktops. Returns the chosen absolute path
        (empty if the user cancelled). Frontend falls back to a typed path if
        this fails (e.g. headless host without a display).
        """
        import os as _os
        import subprocess as _sp
        import sys as _sys

        picker = (
            "import tkinter as tk\n"
            "from tkinter import filedialog\n"
            "import sys\n"
            "r=tk.Tk(); r.withdraw()\n"
            "try:\n"
            "    r.attributes('-topmost', True)\n"
            "except Exception:\n"
            "    pass\n"
            "p=filedialog.askdirectory(title='Select an LTX source folder')\n"
            "sys.stdout.write(p or '')\n"
        )
        kwargs: dict[str, Any] = {"capture_output": True, "text": True, "timeout": 300}
        if _os.name == "nt":
            kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW (hide console flash)
        try:
            res = _sp.run([_sys.executable, "-c", picker], **kwargs)
        except Exception as e:
            raise HTTPException(500, f"folder picker unavailable: {e}") from e
        path = (res.stdout or "").strip()
        return {"ok": bool(path), "path": path}

    @app.post("/api/ltx/folders/remove")
    def api_ltx_folders_remove(body: LtxFolderBody):
        c = cfg()
        raw = (body.path or "").strip().strip('"')
        folders = _ltx_saved_folders(c)
        target = str(Path(raw).resolve()) if raw else raw
        new_folders = [f for f in folders if f != raw and f != target]
        if len(new_folders) != len(folders):
            _persist_ltx_folders(c, new_folders)
        return {
            "ok": True,
            "removed": raw,
            "folders": [{"path": f, "exists": Path(f).is_dir()} for f in new_folders],
        }

    @app.get("/api/ltx/folder-file")
    def api_ltx_folder_file(path: str):
        """Serve an image that lives under one of the saved LTX source folders.

        Whitelisted: the requested path must resolve inside a saved folder.
        Lets permanent folders preview live without copying into outputs/.
        """
        c = cfg()
        folders = [Path(f) for f in _ltx_saved_folders(c)]
        p = Path(path).resolve()
        if not any(_is_within(p, f) for f in folders):
            raise HTTPException(403, "path not in a saved folder")
        if not p.is_file() or p.suffix.lower() not in _LTX_IMAGE_EXTS:
            raise HTTPException(404, "not found")
        media = {
            ".webp": "image/webp",
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".bmp": "image/bmp",
            ".gif": "image/gif",
            ".tif": "image/tiff",
            ".tiff": "image/tiff",
        }.get(p.suffix.lower())
        return FileResponse(p, media_type=media, content_disposition_type="inline")

    # ── Model needs: "your new Anima model needs these files" (owner only) ──
    @app.get("/api/requirements/offers")
    def requirements_offers():
        from prompt_factory import requirement_offers as ro
        from prompt_factory.downloads.keys import get_civitai_key

        from prompt_factory import missing_deps

        c = cfg()
        return {"offers": missing_deps.current() + ro.current(c), "civitai_key": bool(get_civitai_key(c)[0])}

    @app.get("/api/requirements/offers/{offer_id}")
    def requirements_offer_status(offer_id: str):
        from prompt_factory import missing_deps

        o = missing_deps.get(offer_id)
        if o is None:
            raise HTTPException(404, "This offer is gone.")
        return o

    @app.get("/api/requirements/check")
    def requirements_check(checkpoint: str = ""):
        from prompt_factory import requirement_offers as ro
        from prompt_factory.downloads.keys import get_civitai_key

        c = cfg()
        return {**ro.check_checkpoint(c, checkpoint), "civitai_key": bool(get_civitai_key(c)[0])}

    @app.post("/api/requirements/offers/{offer_id}/download")
    def requirements_download(offer_id: str):
        from prompt_factory import missing_deps
        from prompt_factory import requirement_offers as ro

        if missing_deps.get(offer_id) is not None:
            return missing_deps.accept(offer_id)
        return ro.accept(cfg(), offer_id)

    @app.post("/api/requirements/offers/{offer_id}/dismiss")
    def requirements_dismiss(offer_id: str):
        from prompt_factory import missing_deps
        from prompt_factory import requirement_offers as ro

        if missing_deps.get(offer_id) is not None:
            return missing_deps.dismiss(offer_id)
        return ro.dismiss(offer_id)

    # ── Update The Forge from GitHub (owner only: no access rule opens it) ──
    @app.get("/api/forge/update/check")
    def forge_update_check():
        from prompt_factory import self_update

        try:
            return self_update.check(cfg())
        except Exception as e:  # noqa: BLE001 - shown on the page
            return {"ok": False, "error": f"Could not ask GitHub: {e}"}

    @app.post("/api/forge/update/run")
    def forge_update_run():
        from prompt_factory import self_update

        return self_update.start(cfg())

    @app.get("/api/forge/update/status")
    def forge_update_status():
        from prompt_factory import self_update

        return self_update.status()

    # ── Self-restart (system-agnostic) ────────────────────────────────────────
    @app.post("/api/restart")
    def api_restart():
        """Restart Prompt Factory in place, cross-platform.

        Spawns a detached watcher that waits for this process to release the
        port, then relaunches the exact same command in a fresh console. This
        process then exits. Works on Windows and POSIX regardless of how PF was
        started (console, hidden, service wrapper).
        """
        import os as _os
        import subprocess as _sp
        import sys as _sys
        import threading as _th

        c = cfg()
        serve = c.get("serve") or {}
        port = int(serve.get("port", 7860))
        root = str(c.get("_root") or ROOT)

        # Rebuild the launch command for this exact server.
        if getattr(_sys, "frozen", False):
            relaunch = [_sys.executable] + _sys.argv[1:]
        else:
            relaunch = [_sys.executable, "-m", "prompt_factory"] + (
                _sys.argv[1:] or ["serve"]
            )

        # Watcher: wait until the port is free, then relaunch (new console on
        # Windows so logs stay visible; new session on POSIX).
        watcher_code = (
            "import socket,subprocess,sys,time,os\n"
            "port=int(sys.argv[1]); cwd=sys.argv[2]; cmd=sys.argv[3:]\n"
            "def busy():\n"
            "    s=socket.socket(socket.AF_INET,socket.SOCK_STREAM); s.settimeout(0.5)\n"
            "    try:\n"
            "        s.connect(('127.0.0.1',port)); return True\n"
            "    except OSError:\n"
            "        return False\n"
            "    finally:\n"
            "        s.close()\n"
            "for _ in range(240):\n"
            "    if not busy(): break\n"
            "    time.sleep(0.5)\n"
            "time.sleep(1.0)\n"
            "if os.name=='nt':\n"
            "    # hidden (CREATE_NO_WINDOW): no window to close by mistake; output in data/forge.log\n"
            "    log=open(os.path.join(cwd,'data','forge.log'),'ab')\n"
            "    subprocess.Popen(cmd, cwd=cwd, stdout=log, stderr=log, stdin=subprocess.DEVNULL, creationflags=0x08000000)\n"
            "else:\n"
            "    subprocess.Popen(cmd, cwd=cwd, start_new_session=True)\n"
        )
        watcher_args = [_sys.executable, "-c", watcher_code, str(port), root] + relaunch
        kwargs: dict[str, Any] = {
            "cwd": root,
            "stdin": _sp.DEVNULL,
            "stdout": _sp.DEVNULL,
            "stderr": _sp.DEVNULL,
        }
        if _os.name == "nt":
            # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP (do NOT add CREATE_NO_WINDOW —
            # it is incompatible with DETACHED_PROCESS).
            kwargs["creationflags"] = 0x00000008 | 0x00000200
        else:
            kwargs["start_new_session"] = True
            kwargs["close_fds"] = True
        try:
            _sp.Popen(watcher_args, **kwargs)
        except Exception as e:
            raise HTTPException(500, f"failed to spawn restart watcher: {e}") from e

        def _die():
            import time as _t

            _t.sleep(0.7)
            _os._exit(0)

        _th.Thread(target=_die, daemon=True).start()
        return {"ok": True, "port": port, "message": "Restarting The Forge…"}

    @app.post("/api/engine/restart")
    def api_engine_restart():
        """Restart ComfyUI. The service cannot be stopped without admin rights,
        so this starts the elevated one-shot task "Restart ComfyUI" (made once
        by setup-restart-comfy-task.ps1) and waits for it to say it is done."""
        import os as _os
        import subprocess as _sp
        import time as _t

        if _os.name != "nt":
            raise HTTPException(501, "Restart Comfy only works on the Windows box")
        done = Path(cfg().get("_root") or ROOT) / "data" / "comfy_restart.done"
        done.unlink(missing_ok=True)
        r = _sp.run(["schtasks", "/run", "/tn", "Restart ComfyUI"], capture_output=True,
                    text=True, timeout=20, creationflags=0x08000000)
        if r.returncode != 0:
            raise HTTPException(
                409, "Restart Comfy is not set up on the Forge PC yet. Nothing is wrong with this device. "
                "Someone must run setup-restart-comfy-task.ps1 ONCE, as administrator, on the Forge PC.")
        end = _t.time() + 150
        while _t.time() < end:
            if done.exists():
                return {"ok": True}
            _t.sleep(1)
        raise HTTPException(504, "ComfyUI did not report back in time")

    @app.post("/api/ltx/vision-prompt")
    def api_ltx_vision_prompt(body: LtxVisionBody):
        """Enqueue Qwen motion-prompt writing as a FRONT-jumping queue job so
        Qwen never loads VRAM concurrently with a render (which was choking VRAM
        and failing jobs). Poll /api/video/queue for the job's result."""
        if not body.paths:
            raise HTTPException(400, "paths required")
        n = len(body.paths)
        job, ahead = _vidq_add(
            "vprompt",
            f"✍ Qwen prompt × {n} still(s)",
            {
                "paths": list(body.paths),
                "refresh": bool(body.refresh),
                "dry_run": bool(body.dry_run),
                "previous": dict(body.previous_prompts or {}),
                "guidance": (body.guidance or "").strip(),
            },
            front=True,  # jumps the line — prompt in minutes, not after the batch
        )
        return {"ok": True, "queued": True, "job_id": job["id"], "position": ahead,
                "count": n}

    # ── STORYBOARD ────────────────────────────────────────────────────────

    @app.post("/api/storyboard/write")
    def api_storyboard_write(body: StoryWriteBody):
        """Stage 1: Qwen proposes the plot + scene prompts. Renders nothing."""
        from prompt_factory import storyboard as sb

        if not (body.idea or "").strip() and not body.image_path:
            raise HTTPException(400, "give me an idea, an image, or both")
        try:
            return sb.write_story(
                cfg(), body.idea,
                image_path=body.image_path,
                scenes=max(1, min(12, int(body.scenes))),
                seconds=max(2, min(10, int(body.seconds))),
                nsfw=bool(body.nsfw),
                previous_plot=body.previous_plot,
            )
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"the writer failed: {e}") from e

    @app.get("/api/storyboard/stories")
    def api_storyboard_stories():
        from prompt_factory import storyboard as sb

        return {"stories": sb.list_stories(cfg())[:40]}

    @app.post("/api/storyboard/cancel")
    def api_storyboard_cancel(body: dict):
        """Stop a story: drop its queue jobs and mark the folder cancelled.

        Finished clips are KEPT — the loop skips any clip that already exists,
        so a cancelled story can be started again and picks up where it was.
        """
        from prompt_factory import storyboard as sb

        sid = str(body.get("story_id") or "").strip()
        if not sid:
            raise HTTPException(400, "story_id required")

        removed = []
        with _vidq_lock:
            doomed = [
                j for j in _vidq
                if j["status"] in ("queued", "running")
                and (
                    (j["kind"] == "story" and (j.get("params") or {}).get("story_id") == sid)
                    or sid in str(j.get("label") or "")
                )
            ]
        for j in doomed:
            if j["status"] == "running":
                # Interrupt whatever it has in flight on the video box.
                try:
                    from prompt_factory.comfy.client import ComfyClient

                    c = cfg()
                    ComfyClient((c.get("ltx") or {}).get("comfy_url")).interrupt()
                except Exception:
                    pass
            with _vidq_lock:
                if j in _vidq:
                    j["status"] = "cancelled"
                    j["finished"] = time.time()
                    _vidq_save_locked()
            removed.append(j["id"])

        # Also stop the scene-1 image job if it is still waiting.
        folder = sb.stories_root(cfg()) / sid
        state = sb.load_state(folder)
        img_job = state.get("img_job")
        if img_job:
            with _vidq_lock:
                for j in _vidq:
                    if j["id"] == img_job and j["status"] in ("queued", "running"):
                        j["status"] = "cancelled"
                        j["finished"] = time.time()
                        _vidq_save_locked()
                        removed.append(img_job)

        if state:
            state["status"] = "cancelled"
            state["step"] = "cancelled"
            sb.save_state(folder, state)
        return {"ok": True, "story_id": sid, "cancelled_jobs": removed}

    @app.get("/api/storyboard/progress")
    def api_storyboard_progress(story_id: str = Query(...)):
        """What one story has actually produced so far.

        Reports files that EXIST on disk rather than what the job thinks it did,
        so the tab can show each still and clip the moment it lands.
        """
        from prompt_factory import storyboard as sb
        from prompt_factory.config import outputs_dir

        c = cfg()
        root = sb.stories_root(c)
        folder = (root / story_id).resolve()
        if not str(folder).startswith(str(root.resolve())) or not folder.is_dir():
            raise HTTPException(404, "no such story")

        state = sb.load_state(folder)
        prompts = state.get("prompts") or []
        evolved = state.get("evolved") or {}

        # outputs_dir can come back relative ("outputs"), which makes
        # relative_to blow up on an absolute file. Resolve both ends first.
        out_root = outputs_dir(c)
        if not out_root.is_absolute():
            out_root = (Path(c.get("_root") or ".") / out_root)
        out_root = out_root.resolve()

        def rel(p: Path) -> str | None:
            if not p.is_file():
                return None
            try:
                return str(p.resolve().relative_to(out_root)).replace("\\", "/")
            except ValueError:
                return None

        still = folder / "scene1_still.png"
        scenes = []
        for i in range(1, len(prompts) + 1):
            clip = folder / f"clip_{i:02d}.mp4"
            scenes.append({
                "n": i,
                "prompt": prompts[i - 1],
                "evolved": evolved.get(str(i)),
                "clip": rel(clip),
                "frame": rel(folder / f"frame_{i:02d}.png"),
                "done": clip.is_file(),
            })
        movie = folder / "movie.mp4"
        return {
            "id": story_id,
            "status": state.get("status"),
            "step": state.get("step"),
            "scene": state.get("scene"),
            "still": rel(still),
            "scenes": scenes,
            "movie": rel(movie),
            "done_count": sum(1 for s in scenes if s["done"]),
        }

    @app.post("/api/storyboard/delete")
    def api_storyboard_delete(body: dict):
        """Bin a story folder: its prompts, stills, clips and movie."""
        import shutil as _sh

        from prompt_factory import storyboard as sb

        sid = str(body.get("story_id") or "").strip()
        if not sid or "/" in sid or "\\" in sid or sid.startswith("."):
            raise HTTPException(400, "bad story_id")
        root = sb.stories_root(cfg())
        folder = (root / sid).resolve()
        # Never let a crafted id walk out of the storyboard folder.
        if not str(folder).startswith(str(root.resolve())) or not folder.is_dir():
            raise HTTPException(404, "no such story")
        # The engine wrote its own copy of every clip before PF pulled it in.
        # Binning the story folder alone left those behind on disk forever.
        engine = []
        for pid in sb.engine_prompt_ids(folder):
            for extra in _ltx_pf_copies(pid):
                if _bin_file(extra):
                    engine.append(str(extra))
            raw = _hist_path(pid)
            if raw and _bin_file(raw):
                engine.append(str(raw))
        _sh.rmtree(folder, ignore_errors=True)
        return {"ok": True, "deleted": sid, "engine_copies_deleted": engine}

    @app.post("/api/storyboard/start")
    def api_storyboard_start(body: StoryStartBody):
        """Stage 2: queue the whole movie. One img job (if no image was
        provided) + one story job that chains the clips and stitches."""
        from prompt_factory import storyboard as sb

        prompts = [p.strip() for p in body.prompts if p.strip()]
        if not body.plot.strip() or not prompts:
            raise HTTPException(400, "plot and prompts are required — review stage first")

        c = cfg()
        story_id = time.strftime("story_%Y%m%d_%H%M%S")
        folder = sb.stories_root(c) / story_id
        state = {
            "id": story_id,
            "status": "queued",
            "plot": body.plot.strip(),
            "prompts": prompts,
            "seconds": max(2, min(10, int(body.seconds))),
            "nsfw": bool(body.nsfw),
            "upscale": (body.upscale or "").strip(),
            "scene": 0,
            "step": "queued",
            "created": time.time(),
        }

        img_job_id = None
        if body.image_path and Path(body.image_path).is_file():
            state["start_image"] = body.image_path
        else:
            # Scene 1's still renders as an ordinary image job on the image
            # box. Its motion prompt doubles as the image prompt — it already
            # describes the subject, setting and light.
            r = api_quickgen(QuickGenBody(
                positive=prompts[0],
                negative=sb.STORY_NEGATIVE,
                count=1,
                instance=body.image_instance,
                hold=True,
                checkpoint=body.checkpoint,
                lora_names=list(body.extra_lora_names or []),
                face_redraw=body.face_redraw,
                face_checkpoint=body.face_checkpoint,
                face_prompt=body.face_prompt,
                face_strength=body.face_strength,
            ))
            img_job_id = r.get("job_id")
            state["img_job"] = img_job_id
        sb.save_state(folder, state)

        job, ahead = _vidq_add(
            "story", f"🎬 {story_id}: {len(prompts)} scenes",
            {"story_id": story_id, "video_instance": body.video_instance},
            instance=body.video_instance,
        )
        _vidq_hold_if_asked(bool(body.hold))
        return {"ok": True, "queued": True, "story_id": story_id,
                "job_id": job["id"], "img_job_id": img_job_id, "position": ahead}

    def _story_wait_for_still(state: dict, folder: Path, log) -> Path:
        """Mode B: wait for the scene-1 image job, then hand back its file."""
        from PIL import Image

        from prompt_factory import storyboard as sb

        dest = folder / "scene1_still.png"
        if dest.is_file():
            return dest
        src = state.get("start_image")
        if not src:
            jid = state.get("img_job")
            deadline = time.time() + 7200
            run_id = None
            while time.time() < deadline:
                with _vidq_lock:
                    j = next((x for x in _vidq if x["id"] == jid), None)
                if j is None:
                    raise RuntimeError("the scene-1 image job vanished")
                if j["status"] == "done":
                    run_id = (j.get("result") or {}).get("run_id")
                    break
                if j["status"] in ("error", "failed", "cancelled"):
                    raise RuntimeError(f"scene-1 image job {j['status']}: {j.get('error')}")
                log("waiting for the scene-1 still…")
                time.sleep(5)
            if not run_id:
                raise RuntimeError("scene-1 image job never finished")
            from prompt_factory.config import outputs_dir

            hits = sorted((outputs_dir(cfg()) / run_id).rglob("*.webp"))
            hits = [h for h in hits if ".pre_face." not in h.name]
            if not hits:
                raise RuntimeError(f"no image found under outputs/{run_id}")
            src = str(hits[0])
        img = Image.open(src).convert("RGB")
        img.save(dest)                                  # Comfy can't load webp
        try:
            img.save(dest.with_suffix(".webp"), "WEBP", quality=95, method=6)
        except Exception:
            pass                                        # gallery twin is cosmetic
        return dest

    def _execute_story(params: dict, job: dict) -> dict:
        """The chained loop: still → clip → last frame → evolve → next clip
        → … → stitch. Resumable: finished clips are never re-rendered."""
        from prompt_factory import storyboard as sb

        c = cfg()
        vid_iid = params.get("video_instance")
        c_vid = cfg_for_instance(vid_iid) if vid_iid else c

        folder = sb.stories_root(c) / params["story_id"]
        state = sb.load_state(folder)
        prompts: list[str] = state["prompts"]
        seconds = int(state.get("seconds") or 10)
        log = lambda m: None  # queue jobs have no live console; state carries progress

        def mark(scene: int, step: str) -> None:
            state["scene"], state["step"], state["status"] = scene, step, "running"
            sb.save_state(folder, state)

        mark(1, "still")
        still = _story_wait_for_still(state, folder, log)

        # NO GROW STEP. Upscaling video was proven not to work well on this
        # box, so a storyboard must render at its final size from the start
        # rather than being enlarged afterwards. The old code grew each clip
        # with the 4x model before joining; that step is gone, and with it the
        # extra VRAM cycle and the quality loss it cost.
        #
        # The size itself comes from the validated template picked in
        # storyboard.pick_validated_template(). Those files are never edited
        # in place, so rendering LARGER means adding a new validated template
        # at that size - not stretching an existing one.

        # Two lists on purpose. raw_clips are the native-size renders and stay
        # the chain: the next scene's starting frame always comes from a small
        # clip, exactly as before. clips are what actually gets joined, grown
        # or not.
        raw_clips: list[Path] = []
        clips: list[Path] = []          # same files now; no grown variants
        frame = still
        for i, reviewed in enumerate(prompts, start=1):
            clip = folder / f"clip_{i:02d}.mp4"
            if clip.is_file():
                raw_clips.append(clip)
                clips.append(clip)
                continue
            if i > 1:
                frame = folder / f"frame_{i - 1:02d}.png"
                if not frame.is_file():
                    sb.extract_last_frame(raw_clips[-1], frame)
                mark(i, "evolve")
                prompt = sb.evolve_prompt(c, frame, reviewed, state["plot"], i)
                state.setdefault("evolved", {})[str(i)] = prompt
            else:
                prompt = reviewed
            mark(i, "clip")
            sb.render_story_clip(
                c_vid, still=frame, prompt=prompt,
                seed=(hash(params["story_id"]) & 0x7FFFFFFF) + i,
                seconds=seconds, dest=clip, log=log,
                nsfw=bool(state.get("nsfw")),
            )
            raw_clips.append(clip)
            # Drop the video model between scenes. A bad decode contaminates
            # the loaded model and every later clip inherits it as rainbow
            # garbage - that is the documented failure mode on this box.
            sb.free_video_model(c_vid, log)
            clips.append(clip)

        mark(len(prompts), "stitch")
        movie = sb.stitch(clips, folder / "movie.mp4", log)
        # An animated-webp preview beside it, so every gallery can show it.
        try:
            import shutil as _sh
            import subprocess as _sp

            ff = _sh.which("ffmpeg") or "ffmpeg"
            _sp.run([ff, "-y", "-i", str(movie), "-vf", "fps=12,scale=480:-2",
                     "-loop", "0", str(folder / "movie_preview.webp")],
                    capture_output=True, timeout=1800)
        except Exception:
            pass
        state.update(status="done", step="done", movie=str(movie))
        sb.save_state(folder, state)
        return {"ok": True, "movie": str(movie), "scenes": len(clips)}

    @app.post("/api/ltx/cancel")
    def api_ltx_cancel(request: Request):
        """Cancel a running LTX gen (i2v or t2v): interrupt + clear queue on
        the VIDEO ComfyUI (:7999) — not the image backend."""
        import requests as _rq

        _cancel_audit("ltx/cancel", request)

        c = cfg()
        url = str((c.get("ltx") or {}).get("comfy_url") or "http://127.0.0.1:7999").rstrip("/")
        out: dict[str, Any] = {"ok": True, "interrupted": False, "queue_cleared": False}
        try:
            _rq.post(f"{url}/interrupt", timeout=5)
            out["interrupted"] = True
        except Exception as e:
            out["interrupt_error"] = str(e)
        try:
            _rq.post(f"{url}/queue", json={"clear": True}, timeout=5)
            out["queue_cleared"] = True
        except Exception as e:
            out["queue_error"] = str(e)
        return out

    def _execute_vprompt(params: dict) -> dict:
        """Write Qwen motion prompt(s) for stills — runs as a QUEUE job so Qwen
        only loads VRAM when the GPU is free (jumps the line so you get the
        prompt in minutes, not after the whole batch)."""
        from pathlib import Path as _P

        from prompt_factory.ltx.pipeline import (
            _load_source_meta,
            build_vision_motion_prompt,
        )

        c = cfg()
        prev_map = params.get("previous") or {}
        out = []
        for p in params.get("paths") or []:
            src = _P(p)
            if not src.is_file():
                out.append({"source": p, "error": "missing", "vision_prompt": ""})
                continue
            try:
                meta = _load_source_meta(src)
                prompt = build_vision_motion_prompt(
                    c, src, meta,
                    dry_run=bool(params.get("dry_run")),
                    refresh=bool(params.get("refresh")),
                    previous_prompt=prev_map.get(p) or prev_map.get(str(src)),
                    guidance=params.get("guidance") or None,
                )
                out.append({"source": str(src), "vision_prompt": prompt,
                            "refreshed": bool(params.get("refresh")), "error": None})
            except Exception as e:  # noqa: BLE001
                out.append({"source": p, "vision_prompt": "", "error": str(e)})
        # free Qwen from VRAM right after so the next video job has full room
        try:
            from prompt_factory.vram.efficiency import free_prompt_llms

            free_prompt_llms(c, lambda m: None)
        except Exception:
            pass
        return {"prompts": out, "count": len(out)}

    def _execute_i2v(body: LtxRunBody) -> dict:
        """Run one i2v batch (called by the video-queue worker)."""
        from prompt_factory.comfy.discover import ensure_comfy_url
        from prompt_factory.ltx.pipeline import run_ltx_batch

        c = cfg()
        # Per-run overrides from the UI. Deep-copy so we never mutate the
        # shared/cached config dict.
        if (
            body.length
            or body.seconds
            or body.size
            or body.smooth is not None
            or body.nsfw is not None
        ):
            import copy as _copy

            c = _copy.deepcopy(c)
            if body.nsfw is not None:
                c.setdefault("ltx", {})["variant"] = "nsfw" if body.nsfw else "sfw"
            i2v = c.setdefault("ltx", {}).setdefault("i2v", {})
            if body.length:
                i2v["length"] = int(body.length)
                # legacy radio sent frames; map to seconds for validated path
                if int(body.length) >= 100:
                    i2v["duration_sec"] = 8 if int(body.length) >= 190 else 5
            if body.seconds:
                i2v["duration_sec"] = max(1, min(10, int(body.seconds)))
            if body.size:
                try:
                    w, h = (int(x) for x in str(body.size).lower().split("x", 1))
                    # LTX needs multiples of 32; the template takes width and
                    # height as plain parameters, so any valid size works. The
                    # old whitelist silently DROPPED anything bigger and fell
                    # back to the config size, which is why a full-size request
                    # appeared to do nothing. 1536 is the sane upper bound for
                    # a 32GB box — beyond that it will OOM rather than fail.
                    if 256 <= w <= 1536 and 256 <= h <= 1536 and w % 32 == 0 and h % 32 == 0:
                        i2v["width"], i2v["height"] = w, h
                    else:
                        raise ValueError(f"bad LTX size {w}x{h}")
                except ValueError:
                    pass
            if body.smooth is not None:
                i2v["temporal_x2"] = bool(body.smooth)
        try:
            heal = ensure_comfy_url(c, persist=True)
            if heal.get("url"):
                c.setdefault("paths", {})["comfy_url"] = heal["url"]
        except Exception:
            pass
        if not body.paths:
            raise HTTPException(400, "paths required (still images)")
        # Validate sources exist (external or gallery)
        missing = [p for p in body.paths if not Path(p).is_file()]
        if missing:
            raise HTTPException(
                400,
                f"source file(s) missing: {missing[:3]}{'…' if len(missing) > 3 else ''}",
            )
        conn = ensure_db(db_path(c), c.get("asset_categories"))
        try:
            result = run_ltx_batch(
                c,
                sources=body.paths,
                run_id=body.run_id,
                dry_run=body.dry_run,
                conn=conn,
                extra_lora_names=body.extra_lora_names or None,
                vision_prompts=body.vision_prompts or None,
            )
        finally:
            conn.close()
        return result

    # ── Instruction-based image editing (Qwen-Image-Edit 2511) ──────
    def _execute_merge(params: dict, job: dict) -> dict:
        """Combine several pictures into ONE. Separate from _execute_edit,
        which makes one output per input; this makes one output, full stop."""
        from prompt_factory.edit.merge import run_merge

        c = cfg_for_instance(_lane_of(job)) if _lane_of(job) else cfg()
        paths = list(params.get("paths") or [])

        def _say(m: str) -> None:
            gl = job.setdefault("edit_log", [])
            gl.append(m)
            del gl[:-40]

        from prompt_factory.gen_progress import board_for as _bf

        board = _bf(_lane_of(job) or "")

        def _prev(blob: bytes, mime: str) -> None:
            try:
                board.set_preview_bytes(blob, mime)
            except Exception:
                pass

        def _cancelled() -> bool:
            return bool(job.get("cancel")) or board.cancel_requested()

        qty = max(1, min(int(params.get("qty") or 1), 8))
        base_seed = int(params.get("seed") or 0)
        results, errors = [], []
        for k in range(qty):
            if _cancelled():
                _say("cancelled")
                break
            try:
                results.append(run_merge(
                    c,
                    image_paths=paths,
                    instruction=str(params.get("instruction") or ""),
                    negative=str(params.get("negative") or ""),
                    seed=(base_seed + k) if base_seed else 0,
                    steps=params.get("steps"),
                    cfg_scale=params.get("cfg"),
                    denoise=params.get("denoise"),
                    log=_say,
                    on_preview_bytes=_prev,
                    should_cancel=_cancelled,
                ))
            except Exception as e:  # noqa: BLE001
                errors.append(str(e))
                _say(f"FAILED: {e}")
        if not results and errors:
            raise RuntimeError("; ".join(errors)[:300])
        return {"ok": True, "merged": len(results), "failed": len(errors),
                "results": results, "errors": errors}

    def _execute_edit(params: dict, job: dict) -> dict:
        """Run one queued edit job. Several images = one job, one at a time."""
        from prompt_factory.edit.service import run_edit

        c = cfg_for_instance(_lane_of(job)) if _lane_of(job) else cfg()
        paths = list(params.get("paths") or [])
        results, errors = [], []

        def _say(m: str) -> None:
            gl = job.setdefault("edit_log", [])
            gl.append(m)
            del gl[:-40]

        # Live preview goes to this box's own board, so the UI can watch the
        # picture form — same place image renders publish theirs.
        from prompt_factory.gen_progress import board_for as _bf

        board = _bf(_lane_of(job) or "")

        def _prev(blob: bytes, mime: str) -> None:
            try:
                board.set_preview_bytes(blob, mime)
            except Exception:
                pass

        def _cancelled() -> bool:
            return bool(job.get("cancel")) or board.cancel_requested()

        # qty: N variations per picture, each with its own seed roll
        qty = max(1, min(int(params.get("qty") or 1), 16))
        base_seed = int(params.get("seed") or 0)
        n = 0
        for src in paths:
            for k in range(qty):
                if _cancelled():
                    _say("cancelled")
                    break
                n += 1
                try:
                    seed = base_seed
                    if seed:
                        seed += n - 1        # never repeat one roll in a batch
                    results.append(run_edit(
                        c,
                        image_path=src,
                        instruction=str(params.get("instruction") or ""),
                        negative=str(params.get("negative") or ""),
                        seed=seed,
                        steps=params.get("steps"),
                        cfg_scale=params.get("cfg"),
                        denoise=params.get("denoise"),
                        log=_say,
                        on_preview_bytes=_prev,
                        should_cancel=_cancelled,
                    ))
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{Path(src).name}: {e}")
                    _say(f"FAILED {Path(src).name}: {e}")
            if _cancelled():
                break
        if not results and errors:
            raise RuntimeError("; ".join(errors)[:300])
        return {"ok": True, "edited": len(results), "failed": len(errors),
                "results": results, "errors": errors}

    @app.post("/api/edit/upload")
    async def api_edit_upload(files: list[UploadFile] = File(...)):
        """Upload picture(s) to edit — parity with SwarmUI's tile, which is
        upload-first. Lands in outputs/_imports/edit so the gallery and the
        /api/file server can both reach it."""
        import re as _re

        if not files:
            raise HTTPException(400, "no files")
        c = cfg()
        root = Path(c["paths"]["outputs"])
        if not root.is_absolute():
            root = Path(c.get("_root") or ROOT) / root
        dest_dir = (root / "_imports" / "edit").resolve()
        dest_dir.mkdir(parents=True, exist_ok=True)
        oks = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
        items, used = [], set()
        for uf in files:
            base = Path((uf.filename or "image.png").replace("\\", "/")).name
            ext = Path(base).suffix.lower()
            if ext not in oks:
                continue
            safe = _re.sub(r"[^\w.\-]+", "_", base) or f"img{ext}"
            name, n = safe, 1
            while name.lower() in used or (dest_dir / name).exists():
                name = f"{Path(safe).stem}_{n}{ext}"
                n += 1
            used.add(name.lower())
            data = await uf.read()
            if not data:
                continue
            dest = dest_dir / name
            dest.write_bytes(data)
            items.append({"path": str(dest), "rel_path": str(dest.relative_to(root)).replace("\\", "/"),
                          "display_name": dest.stem, "filename": dest.name,
                          "bucket": "import"})
        if not items:
            raise HTTPException(400, "no supported images (png/jpg/webp/bmp/tif)")
        return {"items": items, "count": len(items), "dir": str(dest_dir)}

    @app.post("/api/edit/cancel-all")
    def api_edit_cancel_all(request: Request):
        """Stop every edit. Queued ones leave the line; a running one is
        interrupted on its own box and told to stop between variations."""
        from prompt_factory.comfy.client import ComfyClient as _CC
        from prompt_factory.gen_progress import board_for as _bf

        _cancel_audit("edit/cancel-all", request)
        dropped, stopped = [], []
        with _vidq_lock:
            for j in _vidq:
                if j.get("kind") != "edit":
                    continue
                if j["status"] == "queued":
                    j["status"] = "cancelled"
                    j["finished"] = time.time()
                    dropped.append(j["id"])
                elif j["status"] == "running":
                    j["cancel"] = True          # stops between variations
                    stopped.append((j["id"], _lane_of(j)))
            _vidq_save_locked()
        for jid, lane in stopped:
            try:
                _bf(lane).request_cancel()
            except Exception:
                pass
            try:
                c_i = cfg_for_instance(lane)
                _CC((c_i.get("paths") or {}).get("comfy_url")).interrupt()
            except Exception:
                pass
        return {"ok": True, "cancelled": dropped,
                "interrupted": [j for j, _ in stopped]}

    @app.get("/api/edit/defaults")
    def api_edit_defaults():
        """What the Repair Bay edit panel shows, plus whether it can run."""
        from prompt_factory.comfy.client import ComfyClient as _CC
        from prompt_factory.edit.service import edit_defaults

        d = edit_defaults(cfg())
        url = (cfg().get("paths") or {}).get("comfy_url", "")
        ready, missing = True, []
        try:
            oi = _CC(url).object_info("UnetLoaderGGUF")
            names = oi["UnetLoaderGGUF"]["input"]["required"]["unet_name"][0]
            if d["unet_name"] not in names:
                ready = False
                missing.append(d["unet_name"])
        except Exception as e:  # noqa: BLE001
            ready = False
            missing.append(f"engine unreachable: {e}")
        d["ready"] = ready
        d["missing"] = missing
        return d

    @app.post("/api/merge/run")
    def api_merge_run(body: dict):
        """Queue a MERGE: 2-5 pictures in, one picture out."""
        from prompt_factory.comfy.graphs.qwen_merge5 import MAX_IMAGES

        paths = [str(p) for p in (body.get("paths") or []) if str(p).strip()]
        if len(paths) < 2:
            raise HTTPException(400, "pick at least two pictures to combine")
        if len(paths) > MAX_IMAGES:
            raise HTTPException(400, f"at most {MAX_IMAGES} pictures")
        missing = [p for p in paths if not Path(p).is_file()]
        if missing:
            raise HTTPException(400, f"file(s) missing: {missing[:3]}")
        instruction = str(body.get("instruction") or "").strip()
        if not instruction:
            raise HTTPException(400, "say what to build from them")
        params = {
            "paths": paths,
            "instruction": instruction,
            "negative": str(body.get("negative") or ""),
            "seed": int(body.get("seed") or 0),
            "qty": max(1, min(int(body.get("qty") or 1), 8)),
            "steps": body.get("steps"),
            "cfg": body.get("cfg"),
            "denoise": body.get("denoise"),
        }
        label = f"✨ merge {len(paths)} -> 1: " + instruction[:40]
        job, ahead = _vidq_add("merge", label, params,
                               instance=body.get("instance") or None)
        return {"ok": True, "queued": True, "job_id": job["id"],
                "position": ahead, "count": len(paths)}

    @app.post("/api/edit/run")
    def api_edit_run(body: dict):
        """Queue an edit. Same line as every other render, so no GPU clashes."""
        paths = [str(p) for p in (body.get("paths") or []) if str(p).strip()]
        if not paths:
            raise HTTPException(400, "pick at least one image to edit")
        missing = [p for p in paths if not Path(p).is_file()]
        if missing:
            raise HTTPException(400, f"file(s) missing: {missing[:3]}")
        instruction = str(body.get("instruction") or "").strip()
        if not instruction:
            raise HTTPException(400, "say what to change")
        params = {
            "paths": paths,
            "instruction": instruction,
            "negative": str(body.get("negative") or ""),
            "seed": int(body.get("seed") or 0),
            "qty": max(1, min(int(body.get("qty") or 1), 16)),
            "steps": body.get("steps"),
            "cfg": body.get("cfg"),
            "denoise": body.get("denoise"),
        }
        qty = params["qty"]
        label = (f"✏ {len(paths)}x{qty} " if qty > 1
                 else f"✏ {len(paths)} image(s): ") + instruction[:40]
        job, ahead = _vidq_add("edit", label, params,
                               instance=body.get("instance") or None)
        return {"ok": True, "queued": True, "job_id": job["id"],
                "position": ahead, "count": len(paths)}

    @app.post("/api/ltx/run")
    def api_ltx_run(body: LtxRunBody):
        """Enqueue an i2v batch on the shared video queue (returns immediately)."""
        if not body.paths:
            raise HTTPException(400, "paths required (still images)")
        missing = [p for p in body.paths if not Path(p).is_file()]
        if missing:
            raise HTTPException(
                400,
                f"source file(s) missing: {missing[:3]}{'…' if len(missing) > 3 else ''}",
            )
        job, ahead = _vidq_add(
            "i2v", f"{len(body.paths)} still(s) → video", {"body": body}
        )
        # Visible on the queue snapshot (params are stripped there), so the
        # UI can tell a small preview from a full-size render and offer the
        # "go big" rerun only where it makes sense.
        job["size"] = str(body.size or "")
        _vidq_hold_if_asked(bool(body.hold))
        return {"ok": True, "queued": True, "job_id": job["id"], "position": ahead,
                "count": len(body.paths)}

    @app.post("/api/video/queue/{job_id}/rerun-size")
    def api_video_rerun_size(job_id: str, body: dict):
        """The small preview looked good — rerun the SAME clip bigger.

        Full re-render at the new size (same still, same prompt, same seed
        family), never an upscale: upscaling video was proven a dead end."""
        size = str((body or {}).get("size") or "").strip().lower()
        if not re.fullmatch(r"\d{3,4}x\d{3,4}", size):
            raise HTTPException(400, "size must look like 832x1216")
        with _vidq_lock:
            src = next((j for j in _vidq if j["id"] == job_id), None)
            if not src:
                raise HTTPException(404, "job not found (it may have aged out)")
            if src.get("kind") != "i2v":
                raise HTTPException(409, "only video (i2v) jobs can be rerun")
            old = (src.get("params") or {}).get("body")
            if old is None:
                raise HTTPException(409, "job carries no parameters to rerun")
        clone = old.model_copy(deep=True) if hasattr(old, "model_copy") else None
        if clone is None:
            raise HTTPException(409, "job parameters unreadable")
        clone.size = size
        clone.hold = False
        job, ahead = _vidq_add(
            "i2v", f"⤴ {size} rerun of {job_id}", {"body": clone}
        )
        job["size"] = size
        return {"ok": True, "queued": True, "job_id": job["id"],
                "position": ahead, "size": size}

    # ── System resources (outline §7) ─────────────────────────
    @app.get("/api/resources")
    def api_resources():
        from prompt_factory.resources import sample_resources
        from prompt_factory.vram import policy_for_vram

        snap = sample_resources()
        d = snap.to_dict()
        d["efficiency"] = policy_for_vram(float(snap.vram_total_gb or 0)).to_dict()
        return d

    @app.get("/api/resources/stream")
    def api_resources_stream():
        """SSE stream of resource samples (outline §7)."""
        import time as _time

        from fastapi.responses import StreamingResponse
        from prompt_factory.resources import sample_resources
        from prompt_factory.vram import policy_for_vram

        def gen():
            while True:
                snap = sample_resources()
                d = snap.to_dict()
                d["efficiency"] = policy_for_vram(float(snap.vram_total_gb or 0)).to_dict()
                yield f"data: {json.dumps(d)}\n\n"
                _time.sleep(2.0)

        return StreamingResponse(gen(), media_type="text/event-stream")

    # ── Profiles + VRAM tiers (outline §1–3) ──────────────────
    @app.get("/api/profiles")
    def api_profiles():
        from prompt_factory.profiles import list_anim_for_vram, list_image_for_vram
        from prompt_factory.resources import sample_resources
        from prompt_factory.vram import policy_for_vram, tier_for_vram

        c = cfg()
        snap = sample_resources()
        vram = float(snap.vram_total_gb or 0)
        tier = tier_for_vram(vram)
        gen = c.get("generation") or {}
        return {
            "vram_gb": vram,
            "vram_tier": tier,
            "efficiency": policy_for_vram(vram).to_dict(),
            "image": list_image_for_vram(vram),
            "anim": list_anim_for_vram(vram),
            "resources": snap.to_dict(),
            # So the UI restores Anima/etc. after refresh / resource poll rebuilds
            "generation": {
                "image_profile": gen.get("image_profile") or "illustrious",
                "checkpoint": gen.get("checkpoint"),
            },
        }

    @app.post("/api/vram/free")
    def api_vram_free():
        from prompt_factory.vram import comfy_free_memory

        c = cfg()
        return comfy_free_memory(c["paths"].get("comfy_url", "http://127.0.0.1:8188"))

    # ── Preflight (missing CLIP/VAE before Run) ───────────────
    @app.post("/api/preflight")
    def api_preflight(body: PreflightBody):
        """Check profile deps; optionally self-heal (copy local / queue public downloads)."""
        from prompt_factory.preflight import run_preflight

        return run_preflight(
            cfg(),
            profile_id=body.profile or "illustrious",
            checkpoint=body.checkpoint,
            self_heal=bool(body.self_heal),
        )

    @app.post("/api/preflight/fix")
    def api_preflight_fix(body: PreflightFixBody):
        """Copy local file into place or enqueue download for a missing asset."""
        from prompt_factory.preflight import enqueue_download, fix_local_copy

        action = (body.action or "copy").lower()
        asset = body.asset or {}
        if action == "copy":
            return fix_local_copy(cfg(), asset)
        if action == "download":
            return enqueue_download(cfg(), asset)
        raise HTTPException(400, f"unknown action: {action}")

    # ── Downloads tab (outline §4) — Civicomfy/Donut guided ───
    @app.get("/api/downloads/keys")
    def api_downloads_keys_get():
        from prompt_factory.downloads import load_download_keys

        # Force re-discovery of keys on disk (LoRA Manager, HF token file, …)
        return load_download_keys(cfg()).to_dict()

    @app.put("/api/downloads/keys")
    def api_downloads_keys_put(body: DownloadKeysBody):
        from prompt_factory.downloads import save_download_keys

        return save_download_keys(
            civitai_api_key=body.civitai_api_key,
            hf_token=body.hf_token,
        ).to_dict()

    @app.post("/api/downloads/civitai/search")
    def api_civitai_search(body: CivitaiSearchBody):
        from prompt_factory.downloads import CivitaiClient, get_civitai_key, load_download_keys

        # Search is public — key only improves gated/NSFW visibility when present
        key, _ = get_civitai_key(cfg())
        client = CivitaiClient(key)
        result = client.search(
            body.query,
            types=body.types or None,
            base_models=body.base_models or None,
            family=body.family,
            sort=body.sort,
            limit=body.limit,
            page=body.page,
            nsfw=body.nsfw,
        )
        if result.get("error"):
            raise HTTPException(502, f"CivitAI: {result.get('error')} {result.get('details') or ''}")
        return result

    @app.post("/api/downloads/civitai/by-hash")
    def api_civitai_by_hash(body: CivitaiHashBody):
        from prompt_factory.downloads import CivitaiClient, get_civitai_key

        # hash lookup is public — key passed along when present
        key, _ = get_civitai_key(cfg())
        client = CivitaiClient(key)
        result = client.by_hash(body.file_hash)
        if result.get("error"):
            raise HTTPException(502, f"CivitAI: {result.get('error')}")
        return result

    @app.get("/api/downloads/type-map")
    def api_downloads_type_map():
        from prompt_factory.downloads import TYPE_TO_SUBDIR, download_manager
        from prompt_factory.resources import sample_resources
        from prompt_factory.vram import tier_for_vram

        c = cfg()
        vram = float(sample_resources().vram_total_gb or 0)
        tier = tier_for_vram(vram)
        # VRAM-aware download planning (outline §4)
        plan = {
            "vram_gb": vram,
            "tier": tier,
            "recommend": {
                "illustrious": "fp16/bf16 full ckpt OK" if vram >= 8 else "prefer lighter / lower res",
                "anima": "AIO or unet+qwen+vae" if vram >= 8 else "greyed / low-res only",
                "fluxkrea2": (
                    "fp8 unet or Q8 GGUF" if vram >= 12 else "needs ≥12 GB — greyed"
                ),
                "ltx": "Q4_K_M dragonleap GGUF",
            },
        }
        return {
            "type_to_subdir": TYPE_TO_SUBDIR,
            "notes": (
                "Guided by Civicomfy MODEL_TYPE_DIRS + Donut CivitAI type field. "
                "Family folders (illustrious/anima/flux/LTX-2.3) applied when base_model known."
            ),
            "download_root": str(download_manager.models_root_from_cfg(c)),
            "download_root_hint": (c.get("downloads") or {}).get("models_root")
            or (c.get("paths") or {}).get("model_roots", [None])[0],
            "max_concurrent": 2,
            "vram_plan": plan,
        }

    @app.get("/api/downloads/jobs")
    def api_downloads_jobs():
        from prompt_factory import lora_upload as _lu
        from prompt_factory.downloads import download_manager

        # Uploads from this computer show here too, with a progress bar, next to the downloads.
        return {"jobs": _lu.job_rows() + download_manager.list_jobs()}

    @app.get("/api/downloads/jobs/{job_id}")
    def api_downloads_job(job_id: str):
        from prompt_factory.downloads import download_manager

        j = download_manager.get_job(job_id)
        if not j:
            raise HTTPException(404, "job not found")
        return j

    @app.post("/api/downloads/enqueue")
    def api_downloads_enqueue(body: DownloadEnqueueBody):
        from prompt_factory.downloads import (
            download_manager,
            get_civitai_key,
            get_hf_token,
            load_download_keys,
        )

        c = cfg()
        root = download_manager.models_root_from_cfg(c)
        civ, _ = get_civitai_key(c)
        hf, _ = get_hf_token(c)

        # Capture the CivitAI display name into the Registry (never overwrites manual)
        if body.friendly_name and body.filename:
            try:
                from prompt_factory import model_names

                model_names.set_name(
                    body.filename, body.friendly_name, source="civitai"
                )
            except Exception:
                pass

        # Download-time key check: error clearly instead of gating the whole tab
        src = (body.source or "url").lower()
        if src == "civitai" and not civ:
            raise HTTPException(
                403,
                "CivitAI API key missing — seal it in Keys to the Kingdom first "
                "(CivitAI requires a key for downloads).",
            )
        if src == "huggingface" and not hf:
            raise HTTPException(
                403,
                "HuggingFace token missing — seal it in Keys to the Kingdom first "
                "(needed for gated/private repos; public files may work but the "
                "token avoids rate limits).",
            )

        url = body.url or ""
        filename = body.filename
        subdir = body.subdir or "other"
        # A Krea 2 model only loads from diffusion_models/. Fix the folder here even
        # if the page (or an older search result) sent checkpoints/ or the Flux folder.
        from prompt_factory.downloads import krea2 as _krea2

        subdir = _krea2.route_subdir(
            subdir, filename=filename or Path(body.repo_file or body.url or "").name,
            family=body.family, model_type=body.model_type, repo_id=body.repo_id)
        source = (body.source or "url").lower()

        # A remote target must be reachable BEFORE queueing, or the failure
        # arrives minutes later with no context. The check names the fix.
        # Skipped for "all boxes": there, a box that cannot take the file is
        # reported and stepped over, never a reason to cancel the whole send.
        box = (body.box or "").strip()
        if box and not body.all_boxes:
            from prompt_factory import instances as _inst

            inst_t = _inst.by_id(c, box)
            if not inst_t:
                raise HTTPException(404, f"no such box: {box}")
            why = download_manager.delivery_problem(c, inst_t)
            if why:
                raise HTTPException(502, f"{inst_t['name']} {why}")

        if source == "huggingface":
            if not body.repo_id or not body.repo_file:
                raise HTTPException(400, "repo_id and repo_file required for huggingface")
            filename = filename or Path(body.repo_file).name
            url = url or f"https://huggingface.co/{body.repo_id}/resolve/main/{body.repo_file}"
            args = dict(
                url=url,
                filename=filename,
                subdir=subdir,
                models_root=root,
                source="huggingface",
                hf_token=hf,
                family=body.family,
                model_type=body.model_type,
                repo_id=body.repo_id,
                repo_file=body.repo_file,
                force=body.force,
            )
        else:
            if not url:
                raise HTTPException(400, "url required")
            filename = filename or download_manager.guess_filename_from_url(url)
            args = dict(
                url=url,
                filename=filename,
                subdir=subdir,
                models_root=root,
                source=source if source in ("civitai", "url") else "url",
                api_key=civ if source == "civitai" else None,
                family=body.family,
                model_type=body.model_type,
                force=body.force,
            )

        if body.all_boxes:
            fanned = download_manager.enqueue_everywhere(cfg=c, **args)
            if body.refresh_after and any(
                    j["status"] == "done" for j in fanned["jobs"]):
                fanned["refresh"] = download_manager.post_download_refresh(c)
            return fanned

        job = download_manager.enqueue(**args, box=box)
        result = job.to_dict()
        # If already done (existed), refresh immediately
        if job.status == "done" and body.refresh_after:
            result["refresh"] = download_manager.post_download_refresh(c)
        return result

    @app.post("/api/downloads/jobs/{job_id}/pause")
    def api_downloads_pause(job_id: str):
        from prompt_factory.downloads import download_manager

        ok = download_manager.pause_job(job_id)
        if not ok:
            raise HTTPException(404, "job not found or not pausable")
        return {"ok": True, "job": download_manager.get_job(job_id)}

    @app.post("/api/downloads/jobs/{job_id}/resume")
    def api_downloads_resume(job_id: str):
        from prompt_factory.downloads import download_manager, get_civitai_key, get_hf_token

        c = cfg()
        j = download_manager.get_job(job_id)
        if not j:
            raise HTTPException(404, "job not found")
        civ, _ = get_civitai_key(c)
        hf, _ = get_hf_token(c)
        ok = download_manager.resume_job(
            job_id,
            api_key=civ if j.get("source") == "civitai" else None,
            hf_token=hf if j.get("source") == "huggingface" else None,
        )
        if not ok:
            raise HTTPException(409, "job not resumable")
        return {"ok": True, "job": download_manager.get_job(job_id)}

    @app.post("/api/downloads/jobs/{job_id}/cancel")
    def api_downloads_cancel(job_id: str):
        from prompt_factory.downloads import download_manager

        if job_id.startswith("up-"):                   # an upload: forget it and delete the half-sent file
            from prompt_factory import lora_upload as _lu

            _lu.abort(job_id[3:])
            return {"ok": True, "id": job_id}
        ok = download_manager.cancel_job(job_id)
        if not ok:
            raise HTTPException(400, "cannot cancel")
        return {"ok": True, "id": job_id}

    # ── Summon from this PC (owner only: not in access.py) ─────────────────
    @app.post("/api/downloads/local")
    def api_downloads_local(body: dict):
        """MOVE model files the user already downloaded into the right models
        folder (read from the file: checkpoint, LoRA + family, VAE, ...). A
        folder: every model file directly in it. dry_run=true only says what
        would happen. Each move is a job in the download list."""
        from prompt_factory.downloads import download_manager
        from prompt_factory.downloads import local as _local

        c = cfg()
        root = download_manager.models_root_from_cfg(c)
        mtype = str(body.get("type") or "auto")
        if mtype not in {t for t, _ in _local.TYPES}:
            raise HTTPException(400, f"unknown type: {mtype}")
        p = _local.plan(str(body.get("path") or ""), root, mtype)
        if not p["ok"]:
            raise HTTPException(400, p["error"])
        if body.get("dry_run"):
            return p
        jobs = []
        for it in p["items"]:
            if it.get("skip"):
                continue
            job = download_manager.enqueue(
                url=it["path"], filename=it["filename"], subdir=it["subdir"], models_root=root,
                source="local", model_type=it["type"], family=it.get("family") or None,
                meta={"local": True, "from": it["path"]})
            it["job"] = job.id
            jobs.append(job.to_dict())
        return {**p, "queued": len(jobs), "jobs": jobs}

    @app.get("/api/downloads/local/types")
    def api_downloads_local_types():
        from prompt_factory.downloads import local as _local

        return {"types": [{"id": t, "label": lbl} for t, lbl in _local.TYPES]}

    @app.post("/api/downloads/local/pick")
    def api_downloads_local_pick(body: dict | None = None):
        """Open a file (or folder) chooser ON THE FORGE PC, like the LTX folder
        picker (tkinter in its own process). Starts in the Downloads folder."""
        import os as _os
        import subprocess as _sp
        import sys as _sys

        folder = bool((body or {}).get("folder"))
        start = str(Path.home() / "Downloads")
        picker = (
            "import tkinter as tk, sys, os\n"
            "from tkinter import filedialog\n"
            "r=tk.Tk(); r.withdraw()\n"
            "try:\n"
            "    r.attributes('-topmost', True)\n"
            "except Exception:\n"
            "    pass\n"
            f"start={start!r}\n"
            "start=start if os.path.isdir(start) else os.path.expanduser('~')\n"
            + ("p=filedialog.askdirectory(title='Folder with model files', initialdir=start)\n" if folder else
               "p=filedialog.askopenfilename(title='Model file to summon', initialdir=start, filetypes=["
               "('Model files','*.safetensors *.gguf *.ckpt *.pt *.pth *.bin *.onnx *.sft'),('All files','*.*')])\n")
            + "sys.stdout.write(p or '')\n"
        )
        kwargs: dict[str, Any] = {"capture_output": True, "text": True, "timeout": 600}
        if _os.name == "nt":
            kwargs["creationflags"] = 0x08000000
        try:
            res = _sp.run([_sys.executable, "-c", picker], **kwargs)
        except Exception as e:
            raise HTTPException(500, f"file chooser unavailable: {e}") from e
        path = (res.stdout or "").strip()
        if not path and res.returncode != 0:
            raise HTTPException(500, "file chooser unavailable on this PC: type the path instead")
        return {"ok": bool(path), "path": path}

    @app.post("/api/downloads/refresh")
    def api_downloads_refresh():
        from prompt_factory.downloads import download_manager

        return download_manager.post_download_refresh(cfg())

    # ── Upload LoRAs from this computer ───────────────────────────────
    # Pieces of 8 MB so a dropped link costs one piece, not the file. Owner only (access.py). See lora_upload.py
    # for everything that is checked and why.
    def _lora_fail(e):
        return JSONResponse({"detail": e.message, **e.extra}, status_code=e.status)

    @app.post("/api/loras/upload/start")
    def api_lora_upload_start(body: dict):
        from prompt_factory import lora_upload as lu

        try:
            return lu.start(
                cfg(), name=str(body.get("name") or ""), size=body.get("size") or 0,
                family=str(body.get("family") or "auto"), overwrite=bool(body.get("overwrite")),
                friendly=str(body.get("friendly") or "")[:120], triggers=str(body.get("triggers") or "")[:500])
        except lu.LoraError as e:
            return _lora_fail(e)

    @app.get("/api/loras/upload/{uid}")
    def api_lora_upload_status(uid: str):
        from prompt_factory import lora_upload as lu

        try:
            return lu.status(uid)
        except lu.LoraError as e:
            return _lora_fail(e)

    @app.put("/api/loras/upload/{uid}")
    async def api_lora_upload_chunk(uid: str, request: Request, offset: int = 0):
        """One piece, streamed straight to disk. Disk work runs in a thread: a stalled USB drive must not freeze
        the whole server's event loop."""
        from anyio import to_thread

        from prompt_factory import lora_upload as lu

        try:
            sess = lu.get_session(uid)
            received = await to_thread.run_sync(lu.part_size, sess)
            if offset != received:
                return JSONResponse({"detail": "wrong place in the file", "received": received}, status_code=409)
            lu.loras_dir(cfg())                        # the drive is still there?
            fh = await to_thread.run_sync(lu.open_part, sess)
            got = 0
            try:
                async for piece in request.stream():
                    if not piece:
                        continue
                    got += len(piece)
                    if got > lu.MAX_CHUNK or received + got > sess["size"]:
                        raise lu.LoraError("More data than expected.", 413, received=received)
                    await to_thread.run_sync(fh.write, piece)
            finally:
                await to_thread.run_sync(lu.sync_close, fh)
            return {"received": received + got, "size": sess["size"]}
        except lu.LoraError as e:
            return _lora_fail(e)
        except OSError as e:
            return JSONResponse({"detail": f"The drive reported an error: {e}. Check it, then retry.",
                                 "received": await to_thread.run_sync(lu.part_size, sess)}, status_code=503)

    @app.post("/api/loras/upload/{uid}/finish")
    def api_lora_upload_finish(uid: str):
        from prompt_factory import lora_upload as lu

        try:
            return lu.finish_async(cfg(), uid)         # returns at once; ask GET /api/loras/upload/<id> how it is going
        except lu.LoraError as e:
            return _lora_fail(e)

    @app.delete("/api/loras/upload/{uid}")
    def api_lora_upload_abort(uid: str):
        from prompt_factory import lora_upload as lu

        lu.abort(uid)
        return {"ok": True}

    @app.get("/api/loras/library")
    def api_lora_library():
        from prompt_factory import lora_upload as lu

        try:
            return lu.library(cfg())
        except lu.LoraError as e:
            return _lora_fail(e)

    @app.post("/api/loras/library/family")
    def api_lora_library_family(body: dict):
        from prompt_factory import lora_upload as lu

        try:
            lu.set_family_for(cfg(), str(body.get("rel") or ""), str(body.get("family") or ""))
            return {"ok": True}
        except lu.LoraError as e:
            return _lora_fail(e)

    @app.post("/api/loras/library/remove")
    def api_lora_library_remove(body: dict):
        from prompt_factory import lora_upload as lu

        try:
            moved = lu.remove(cfg(), str(body.get("rel") or ""))
            from prompt_factory.downloads import manager as _dm

            return {"ok": True, "moved_to": moved, "refresh": _dm.post_download_refresh(cfg())}
        except lu.LoraError as e:
            return _lora_fail(e)

    @app.post("/api/downloads/hf/search")
    def api_hf_search(body: HfSearchBody):
        from prompt_factory.downloads import get_hf_token, hf_api, load_download_keys

        status = load_download_keys(cfg())
        if not status.tab_unlocked:
            raise HTTPException(403, "Downloads tab locked")
        tok, _ = get_hf_token(cfg())
        r = hf_api.search_models(body.query, token=tok, limit=body.limit)
        if r.get("error"):
            raise HTTPException(502, f"HF: {r.get('error')} {r.get('details') or ''}")
        return r

    @app.post("/api/downloads/hf/files")
    def api_hf_files(body: HfFilesBody):
        from prompt_factory.downloads import get_hf_token, hf_api, load_download_keys

        status = load_download_keys(cfg())
        if not status.tab_unlocked:
            raise HTTPException(403, "Downloads tab locked")
        tok, _ = get_hf_token(cfg())
        r = hf_api.list_repo_files(body.repo_id, token=tok)
        if r.get("error"):
            raise HTTPException(502, f"HF: {r.get('error')} {r.get('details') or ''}")
        return r

    @app.post("/api/downloads/civitai/resolve")
    def api_civitai_resolve(body: CivitaiResolveBody):
        """Paste a CivitAI model/version URL → resolved download card (SwarmUI-style)."""
        from prompt_factory.downloads import CivitaiClient, get_civitai_key
        from prompt_factory.downloads.family import family_for_base_model

        key, _ = get_civitai_key(cfg())
        client = CivitaiClient(key)
        mid, vid = CivitaiClient.parse_civitai_url(body.url)
        if not mid and not vid:
            raise HTTPException(400, "Could not parse a model id from that URL")
        ver: dict = {}
        model: dict = {}
        if vid:
            ver = client.version_info(vid)
            if ver.get("error"):
                raise HTTPException(502, f"CivitAI: {ver.get('error')}")
            model = ver.get("model") or {}
            mid = mid or ver.get("modelId")
        if not ver and mid:
            info = client.model_info(mid)
            if info.get("error"):
                raise HTTPException(502, f"CivitAI: {info.get('error')}")
            model = {"name": info.get("name"), "type": info.get("type")}
            versions = info.get("modelVersions") or []
            ver = versions[0] if versions else {}
        base = ver.get("baseModel") or ""
        fam = family_for_base_model(base)
        name = model.get("name") or ver.get("name") or "?"
        if "anima" in str(name).lower():
            fam = "anima"
        mtype = model.get("type") or "Other"
        files = ver.get("files") or []
        primary = next((f for f in files if f.get("primary")), files[0] if files else {})
        images = ver.get("images") or []
        thumb = images[0].get("url") if images and isinstance(images[0], dict) else ""
        return {
            "name": name,
            "version_name": ver.get("name"),
            "type": mtype,
            "base_model": base,
            "family": fam,
            "filename": primary.get("name"),
            "size_kb": primary.get("sizeKB") or 0,
            "download_url": primary.get("downloadUrl"),
            "subdir": CivitaiClient.subdir_for(mtype, fam),
            "thumbnail": thumb or "",
            "page": f"https://civitai.com/models/{mid}"
            + (f"?modelVersionId={ver.get('id')}" if ver.get("id") else ""),
        }

    # ── Settings tab (The Vault) ────────────────────────
    # Editable path/url fields: dotted config.yaml key → label. Whitelist only —
    # serve.host/port stay read-only (break those and you can't reach the UI).
    from prompt_factory import small_model as _small_model

    _SETTINGS_FIELDS: list[tuple[str, str, str]] = [
        ("paths.models_root", "Models root", "Shared model library root (checkpoints/, loras/, …)"),
        ("paths.comfy_url", "Image ComfyUI URL", "SwarmUI's ComfyUI backend used for image gen"),
        ("paths.outputs", "Outputs folder", "Where finished images land (relative = under PF root)"),
        ("downloads.models_root", "Download root", "Model downloader target root (blank = models root)"),
        ("ltx.comfy_url", "LTX ComfyUI URL", "Standalone ComfyUI used for LTX video"),
        ("ltx.comfy_dir", "LTX ComfyUI folder", "Install folder of the standalone ComfyUI"),
        ("llm.base_url", "LLM (Ollama) URL", "Ollama endpoint used by the prompt brain"),
        ("llm.model", "LLM model", "Ollama model tag for evolve / vision"),
        ("vram.gpu_reset.enabled", "Bounce GPU driver",
         "true/false. Resets the display driver instead of rebooting the PC. "
         "ComfyUI is recycled with it, because a reset kills its GPU context."),
        ("vram.gpu_reset.after_video", "  └ after video gens",
         "true/false. Bounce once a video job finishes - that is what leaves "
         "the driver in the state that makes later renders come out rainbow."),
        ("vram.gpu_reset.after_vram_free", "  └ after Free VRAM",
         "true/false. Bounce as part of the manual Free VRAM action."),
        (_small_model.SETTING, "Krea 2 memory",
         "low = the model stays small and the graphics card reads the prompt. full = the largest form."),
    ]

    def _cfg_get_dotted(data: dict, dotted: str):
        cur: Any = data
        for part in dotted.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return None
            cur = cur[part]
        return cur

    def _cfg_set_dotted(data: dict, dotted: str, value: Any) -> None:
        parts = dotted.split(".")
        cur = data
        for part in parts[:-1]:
            nxt = cur.get(part)
            if not isinstance(nxt, dict):
                nxt = {}
                cur[part] = nxt
            cur = nxt
        cur[parts[-1]] = value

    @app.get("/api/settings/system")
    def api_settings_system():
        from prompt_factory.downloads import download_manager, load_download_keys

        c = cfg()
        path = c.get("_config_path") or (Path(c["_root"]) / "config.yaml")
        gen = c.get("generation") or {}
        fields = []
        for dotted, label, hint in _SETTINGS_FIELDS:
            fields.append(
                {
                    "key": dotted,
                    "label": label,
                    "hint": hint,
                    "value": "" if _cfg_get_dotted(c, dotted) is None else str(_cfg_get_dotted(c, dotted)),
                }
            )
            if dotted == _small_model.SETTING:      # a list to pick from, not a text box
                fields[-1].update(value=_small_model.choice(c), choices=_small_model.CHOICES)
        swarm_models = next(iter(_swarm_roots()), Path())
        info = [
            ("Config file", str(path)),
            ("PF root", str(c.get("_root") or "")),
            ("Keys file", "data/download_keys.json"),
            ("Database", str((c.get("paths") or {}).get("db") or "")),
            ("Serve", f"{(c.get('serve') or {}).get('host')}:{(c.get('serve') or {}).get('port')}"),
            ("Image profile", str(gen.get("image_profile") or "")),
            ("Checkpoint", str(gen.get("checkpoint") or "")),
            ("VAE / CLIP", f"{gen.get('vae_name') or ''} · {gen.get('clip_name') or ''}"),
            ("LTX model", str(((c.get("ltx") or {}).get("model") or {}).get("abs_path") or "")),
            ("SwarmUI models", str(swarm_models) + ("" if swarm_models.is_dir() else " (not found)")),
            ("Download root (resolved)", str(download_manager.models_root_from_cfg(c))),
        ]
        keys = load_download_keys(c).to_dict()
        return {"fields": fields, "info": info, "keys": keys, "restart_required": False}

    @app.put("/api/settings/system")
    def api_settings_system_put(body: SettingsPathsBody):
        import shutil
        import yaml as _yaml

        c = cfg()
        path = Path(c.get("_config_path") or (Path(c["_root"]) / "config.yaml"))
        allowed = {f[0] for f in _SETTINGS_FIELDS}
        updates = {k: v for k, v in (body.values or {}).items() if k in allowed}
        if not updates:
            raise HTTPException(400, "no editable fields in payload")
        if _small_model.SETTING in updates:
            updates[_small_model.SETTING] = str(updates[_small_model.SETTING]).strip().lower()
            if updates[_small_model.SETTING] not in {v for v, _ in _small_model.CHOICES}:
                raise HTTPException(400, "Krea 2 memory is low or full")
        # rolling backup before every save so Ctrl-Z is always possible
        try:
            shutil.copy2(path, path.with_name(path.name + ".bak-settings"))
        except Exception:
            pass
        data = _yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        changed = []
        for dotted, val in updates.items():
            v: Any = val.strip()
            if dotted == "downloads.models_root" and not v:
                # blank clears the override → falls back to models root
                dl = data.get("downloads") or {}
                if "models_root" in dl:
                    dl.pop("models_root", None)
                    data["downloads"] = dl
                    changed.append(dotted)
                continue
            # Boolean settings arrive as text from the form.
            if dotted.startswith("vram.gpu_reset."):
                v = str(v).strip().lower() in ("1", "true", "yes", "on")
                if bool(_cfg_get_dotted(data, dotted)) != v:
                    _cfg_set_dotted(data, dotted, v)
                    changed.append(dotted)
                continue
            old = _cfg_get_dotted(data, dotted)
            if str(old or "") != v:
                _cfg_set_dotted(data, dotted, v)
                changed.append(dotted)
        if changed:
            path.write_text(
                _yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
                encoding="utf-8",
            )
        return {"ok": True, "changed": changed,
                "restart_required": any(k != _small_model.SETTING for k in changed)}

    # ── The Registry: friendly checkpoint names ────────────────
    @app.get("/api/checkpoints/names")
    def api_registry_get():
        from prompt_factory import model_names

        return {"names": model_names.load_names(), "auto": model_names.auto_status()}

    @app.put("/api/checkpoints/names")
    def api_registry_put(body: RegistryNameBody):
        from prompt_factory import model_names

        file = body.file
        moved = None
        fam = (body.family or "").strip().lower()
        if fam:
            # The folder decides what ComfyUI can load, so a model pinned to a
            # family goes to that family's folder.
            try:
                plan = model_names.plan_move(file, fam)
            except ValueError as e:
                raise HTTPException(409, str(e))
            if plan:
                base = Path(file.replace(chr(92), "/")).name.lower()
                with _vidq_lock:
                    in_line = any(
                        j.get("status") in ("queued", "running")
                        and base in json.dumps(j, default=str).lower()
                        for j in _vidq)
                if in_line:
                    raise HTTPException(
                        409, "A job in the line uses this model. Move it when the line is empty.")
                try:
                    new_name = model_names.do_move(plan, file)
                except OSError as e:
                    raise HTTPException(
                        409, f"The file is in use or locked, so it was not moved ({e}). "
                             "Try again when nothing is rendering.")
                moved = {"from": str(plan["src"]), "to": str(plan["dest"]), "new_name": new_name}
                # keep the default model working if it was the one that moved
                try:
                    from prompt_factory.generation_settings import set_generation_in_yaml

                    c = cfg()
                    cur = str((c.get("generation") or {}).get("checkpoint") or "")
                    if cur and cur.replace(chr(92), "/").lower() == file.replace(chr(92), "/").lower():
                        set_generation_in_yaml(
                            c.get("_config_path") or (Path(c["_root"]) / "config.yaml"),
                            {"checkpoint": new_name})
                except Exception:
                    pass
                file = new_name
        entry = model_names.set_name(file, body.friendly, source="manual")
        if body.family is not None:
            entry = model_names.set_family(file, body.family)
        return {"ok": True, "file": file, "entry": entry, "moved": moved}

    @app.post("/api/checkpoints/names/auto")
    def api_registry_auto(body: RegistryAutoBody):
        from prompt_factory import model_names
        from prompt_factory.downloads import get_civitai_key

        files = body.files
        if not files:
            # default: every checkpoint comfy knows about, all profiles
            from prompt_factory.generation_settings import list_checkpoints

            files = (list_checkpoints(cfg(), filter_mode="all") or {}).get("checkpoints") or []
        key, _ = get_civitai_key(cfg())
        started = model_names.start_auto_name(list(files), key, force=body.force)
        return {"ok": True, "started": started, "auto": model_names.auto_status()}

    @app.get("/api/checkpoints/names/auto/status")
    def api_registry_auto_status():
        from prompt_factory import model_names

        return model_names.auto_status()

    @app.get("/api/settings/keys/reveal")
    def api_settings_keys_reveal():
        """Raw key values for the eye toggle. Local single-user app — the keys
        already live in plaintext files on this machine."""
        from prompt_factory.downloads import get_civitai_key, get_hf_token

        c = cfg()
        civ, civ_src = get_civitai_key(c)
        hf, hf_src = get_hf_token(c)
        return {
            "civitai": civ or "",
            "civitai_source": civ_src,
            "hf": hf or "",
            "hf_source": hf_src,
        }

    # ── Moving storage (pictures, models ...): owner only ──────────────
    class _StorageHooks(_storage.Hooks):
        """What a move needs from this running app: hold the queue, check nothing
        is rendering, stop / start ComfyUI, drop caches."""

        def __init__(self) -> None:
            self._was_paused = False
            self._old_reason = ""

        def busy(self, key: str) -> str | None:
            with _vidq_lock:
                if any(j.get("status") == "running" for j in _vidq):
                    return "A render is running. Wait for it to finish (or cancel it) and try again."
            if _storage.TARGETS[key].needs_engine:
                from prompt_factory.vram import engine_mode as _em

                if _em._port_alive(_em.IMAGE_PORT) and _em.engine_busy():
                    return "ComfyUI is busy with a render. Try again when it is idle."
            return None

        def begin(self) -> None:
            with _vidq_lock:
                self._was_paused = bool(_vidq_meta.get("paused"))
                self._old_reason = str(_vidq_meta.get("pause_reason") or "")
                _vidq_meta.update(paused=True, resume_at=None,
                                  pause_reason="storage is being moved")
                _vidq_save_locked()

        def end(self) -> None:
            with _vidq_lock:
                if self._was_paused:
                    _vidq_meta.update(paused=True, resume_at=None, pause_reason=self._old_reason)
                else:
                    _vidq_meta.update(paused=False, resume_at=None, pause_reason="")
                _vidq_save_locked()

        def engine_stop(self) -> None:
            _storage.engine_stop()

        def engine_start(self) -> None:
            _storage.engine_start()

        def after_switch(self, cfg_new: dict, key: str) -> None:
            gallery_svc.forget_cached()
            gallery_svc.forget_listing()
            if key in ("outputs", "galleries"):
                _scope.ensure_owner_link(cfg_new)

    from prompt_factory.web import storage_routes as _storage_routes

    _storage_routes.register(
        app,
        base_cfg=lambda: load_config(cfg_holder["path"]),
        mover=_storage.Mover(_StorageHooks()),
    )

    def _warm_lists() -> None:
        import time as _t

        _t.sleep(25)                    # let the Forge finish starting first
        try:
            from prompt_factory import instances as _im

            boxes = [i for i in _im.for_feature(cfg(), "images") if i.get("id")]
        except Exception:
            return
        for b in boxes:
            iid = str(b.get("id"))
            jobs = [
                (f"generation|all|{iid}", lambda iid=iid: _generation_compute("all", iid), None),
            ]
            for prof in ("krea2", "anima"):
                is_local = iid in ("", "local")
                jobs.append((
                    f"loras|{prof}|{iid}",
                    lambda iid=iid, prof=prof: _loras_local_compute(prof, iid),
                    (lambda new, old, is_local=is_local: (new or {}).get("source") == "backend" or (old is None and is_local)),
                ))
            for key, fn, ok in jobs:
                try:
                    _LISTS.get(key, fn, valid=ok, fresh=True)
                except Exception:
                    pass
                _t.sleep(2)

    threading.Thread(target=_warm_lists, name="warm-lists", daemon=True).start()
    threading.Thread(target=_jail_watch, name="jail-watch", daemon=True).start()

    # Cancelled jobs are kept for 7 days only. Day folders in data/cancelled_jobs
    # are named YYYY-MM-DD; any folder older than 7 days is deleted (at start,
    # then once an hour). A folder that is not a date is never touched.
    def _canc_prune_loop() -> None:
        import shutil as _sh
        while True:
            try:
                cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - 7 * 86400))
                if _CANC_DIR.is_dir():
                    for d in list(_CANC_DIR.iterdir()):
                        if d.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d.name) and d.name < cutoff:
                            _sh.rmtree(d, ignore_errors=True)
                            events.log("cancelled-prune", f"deleted cancelled jobs from {d.name}")
            except Exception:
                pass
            time.sleep(3600)

    threading.Thread(target=_canc_prune_loop, name="canc-prune", daemon=True).start()

    return app


def run_server(host: str = "127.0.0.1", port: int = 7860, config_path: str | None = None):
    import uvicorn

    app = create_app(config_path)
    try:
        # CivitAI as a render box: added once, switched off until you tick it.
        from prompt_factory.civitai_box import keeper
        from prompt_factory.config import DEFAULT_CONFIG, load_config

        keeper.add_once(load_config(config_path), config_path or DEFAULT_CONFIG)
        keeper.watch(lambda: load_config(config_path), config_path)
    except Exception as e:  # noqa: BLE001
        print("CivitAI box:", e)
    uvicorn.run(app, host=host, port=port)
