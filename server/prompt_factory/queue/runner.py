"""Run a generation round: 10 jobs × 4 images → HQ WebP + meta JSON."""
from __future__ import annotations

import json
import re
import shutil
import tempfile
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from prompt_factory import small_model
from prompt_factory.character.pack import load_pack, require_locked
from prompt_factory.comfy.client import ComfyClient, ComfyError
from prompt_factory.comfy.prompt_parse import parse_loras
from prompt_factory.comfy.graphs import build_profile_workflow
from prompt_factory.export.webp import delete_comfy_temp_image, embed_webp_meta, webp_from_cfg
from prompt_factory.gallery.naming import build_run_slot_filename
from prompt_factory.queue.jobs import load_jobs, save_jobs
from prompt_factory.stitch.stitcher import AiExtra, MutableFields, stitch_prompt

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _instance_id_for(cfg: dict) -> str:
    """Which render box this cfg points at.

    The queue hands each worker a config whose paths.comfy_url is already
    aimed at its own box, so matching on that URL identifies the box without
    having to thread an extra argument through every call.
    """
    try:
        from prompt_factory import instances as _inst

        url = str((cfg.get("paths") or {}).get("comfy_url") or "").rstrip("/")
        for i in _inst.load(cfg):
            if i["url"].rstrip("/") == url:
                return i["id"]
        return _inst.default_instance(cfg)["id"]
    except Exception:
        return ""


def _instance_name_for(cfg: dict) -> str:
    """The user's own name for the box (from Settings) — not a hostname."""
    try:
        from prompt_factory import instances as _inst

        url = str((cfg.get("paths") or {}).get("comfy_url") or "").rstrip("/")
        for i in _inst.load(cfg):
            if i["url"].rstrip("/") == url:
                return i["name"]
        return _inst.default_instance(cfg)["name"]
    except Exception:
        return ""


@dataclass
class ImageResult:
    job_id: str
    seed_index: int
    seed: int
    path: Path
    skipped: bool = False


@dataclass
class RoundReport:
    run_id: str
    round_num: int
    generated: int = 0
    skipped: int = 0
    failed: int = 0
    images: list[ImageResult] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    dry_run: bool = False
    batch_name: str | None = None

    def summary(self) -> str:
        bn = f" batch={self.batch_name}" if self.batch_name else ""
        return (
            f"run={self.run_id} round={self.round_num}{bn} "
            f"generated={self.generated} skipped={self.skipped} "
            f"failed={self.failed} dry_run={self.dry_run}"
        )


def _resolve_extra_loras(
    cfg: dict[str, Any],
    names: list[str] | None,
) -> list[AiExtra]:
    """Resolve dropdown LoRA names to AiExtra entries (DB or path heuristics)."""
    if not names:
        return []
    from prompt_factory.civitai_box import added

    out: list[AiExtra] = []
    try:
        from prompt_factory.config import db_path as _db_path
        from prompt_factory.db.connection import ensure_db

        conn = ensure_db(_db_path(cfg), cfg.get("asset_categories"))
    except Exception:
        conn = None
    for raw in names:
        nm = str(raw or "").strip()
        if not nm:
            continue
        # Dropdown rows send "ref::weight" — split the user's weight off
        w_override = None
        if "::" in nm:
            nm, _, _w = nm.rpartition("::")
            try:
                w_override = float(_w)
            except ValueError:
                nm = f"{nm}::{_w}"  # not a weight — restore
        stem = Path(nm).stem
        hit = None
        # A LoRA added with a CivitAI link keeps its exact name: a file here
        # with a similar name is another LoRA.
        if conn is not None and not added.get("loras", nm):
            hit = conn.execute(
                """
                SELECT name, rel_path, comfy_ref, default_weight, triggers
                FROM assets
                WHERE kind='lora' AND active=1
                  AND (
                    lower(name)=lower(?)
                    OR lower(comfy_ref) LIKE lower(?)
                    OR lower(rel_path) LIKE lower(?)
                  )
                LIMIT 1
                """,
                (stem, f"%{stem}%", f"%{stem}%"),
            ).fetchone()
        if hit:
            ref = hit["comfy_ref"] or hit["rel_path"] or stem
            out.append(
                AiExtra(
                    kind="lora",
                    rel_path=str(ref).replace("\\", "/"),
                    weight=w_override if w_override is not None else float(hit["default_weight"] or 1.0),
                    name=str(hit["name"] or stem),
                    triggers=str(hit["triggers"] or ""),
                )
            )
        else:
            # Dropdown now passes the backend's own comfy ref (SwarmUI Models/Lora
            # is flat, so most refs are bare filenames) — use it verbatim when it
            # already looks like a file; only wrap truly bare names.
            if nm.lower().endswith((".safetensors", ".pt", ".ckpt", ".gguf")) or "/" in nm or "\\" in nm:
                ref = nm
            else:
                ref = f"{stem}.safetensors"
            out.append(
                AiExtra(
                    kind="lora",
                    rel_path=ref.replace("\\", "/"),
                    weight=w_override if w_override is not None else 1.0,
                    name=stem,
                )
            )
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
    return out


_RUN_ID_LOCK = threading.Lock()
_RUN_ID_LAST: dict[str, object] = {"stamp": "", "n": 0}


def _new_run_id() -> str:
    """A run id no two jobs can share, however close together they start.

    Second resolution was not enough. Splitting a batch launches its jobs at
    once, so two of them stamped the SAME id, wrote the SAME slot filename,
    and whichever finished second silently overwrote the first — both
    reporting "generated=1" while only one picture existed on disk.

    Milliseconds alone were not enough either: the render lanes are threads,
    and two can easily enter the same millisecond. So a counter guarantees the
    rest. The ids still sort in the order they were made, and every date
    parser here searches for the YYYYMMDD part rather than matching the whole
    string, so the added suffix is harmless.
    """
    with _RUN_ID_LOCK:
        stamp = datetime.now().strftime("run_%Y%m%d_%H%M%S_%f")[:-3]
        if stamp == _RUN_ID_LAST["stamp"]:
            _RUN_ID_LAST["n"] = int(_RUN_ID_LAST["n"]) + 1
            return f"{stamp}-{_RUN_ID_LAST['n']:03d}"
        _RUN_ID_LAST["stamp"] = stamp
        _RUN_ID_LAST["n"] = 0
        return stamp


def run_round(
    cfg: dict[str, Any],
    *,
    jobs_path: str | Path,
    round_num: int = 0,
    round_index: int | None = None,
    run_id: str | None = None,
    dry_run: bool = False,
    resume: bool = True,
    checkpoint: str | None = None,
    batch_name: str | None = None,
    extra_lora_names: list[str] | None = None,
    image_profile: str | None = None,
    # Per-run output folder name. None = fall back to the character pack, as
    # always. "" = no character folder, drop straight into the day. A name =
    # that folder, snapped onto an existing one if it differs only by case.
    character_name: str | None = None,
    progress: Callable[[str], None] | None = None,
) -> RoundReport:
    """
    Generate one round for all jobs in jobs YAML.

    Requires character pack LOCKED.
    Writes: outputs/{run_id}/rXX/jYY/{run_id}_{round}_{job}_{image}.webp + .json
    e.g. run_20260808_221723_1_1_1.webp  (round 1, job 1, image 1 — all 1-based)
    """
    # Capture progress under a different name first.
    # Bug (was): log = progress; def f(): log(); log = f  → infinite recursion
    # because the inner `log` resolves at call-time to f itself.
    _outer_progress = progress or (lambda m: None)

    def log(msg: str) -> None:
        _outer_progress(msg)

    # Optional structured board (Web UI progress bars / counters).
    # One board PER RENDER BOX: the queues are independent, so their progress
    # displays must be too, or a second box's job collides with the first.
    try:
        from prompt_factory.gen_progress import board_for as _board_for

        _BOARD = cfg.get("_seat") or _board_for(str(cfg.get("_lane") or ""))
    except Exception:
        _BOARD = None  # type: ignore

    # Set only by the line, for this PC's own ComfyUI (queue/ahead.py).
    _turn = cfg.get("_turn")

    def _engine_is_free() -> None:
        """The picture is drawn. Is that all this job needs from ComfyUI? Then
        the next job may start now, and this one is saved meanwhile."""
        if _turn is None or force_unload:
            return
        try:
            from prompt_factory.detail.face_redraw import load_face_redraw_state

            if load_face_redraw_state(cfg).get("enabled"):
                return                      # ComfyUI still has to repaint the face
        except Exception:                   # noqa: BLE001 - not sure: keep it
            return
        _turn.drawn()

    char_path = Path(cfg["paths"]["character_file"])
    if not char_path.is_file():
        from prompt_factory.first_run import ensure_character_file

        ensure_character_file(cfg)
    pack = load_pack(char_path)
    require_locked(pack)

    from prompt_factory.queue.jobs import ensure_jobs_count

    batch_cfg = cfg.get("batch") or {}
    n_jobs = max(1, min(int(batch_cfg.get("jobs_per_round", 10)), 64))
    n_imgs = max(1, min(int(batch_cfg.get("images_per_job", 4)), 32))
    # Multi-gen: one Comfy queue per job with EmptyLatentImage.batch_size (max 10)
    multi_gen = bool(batch_cfg.get("multi_gen"))
    if multi_gen:
        n_imgs = min(n_imgs, 10)
    # Always pad jobs.yaml to N so "4 jobs" really processes j01..j04
    jobs = ensure_jobs_count(jobs_path, n_jobs)[:n_jobs]

    run_id = (run_id or "").strip() or _new_run_id()
    # Free VRAM held by prompt-writing LLMs (Gemma / Ollama muse) before image
    # generation — evolve may have just loaded them and they'd starve Comfy.
    # A job on the CivitAI box uses nothing of this PC, so nothing here is freed,
    # unloaded or restarted for it.
    _paid = bool(cfg.get("_paid"))

    def _give_back() -> bool:
        """CivitAI box: a failed picture goes back in the line (the queue decides
        where), so the failure must leave this function instead of being noted."""
        return _paid and not (_BOARD is not None and _BOARD.cancel_requested())

    if not dry_run and not _paid:
        try:
            from prompt_factory.vram.efficiency import free_prompt_llms

            free_prompt_llms(cfg, log)
        except Exception as e:
            log(f"free_prompt_llms warn: {e}")

    if _BOARD is not None:
        try:
            _BOARD.set_run_id(run_id)
            # Prefer caller-provided multi-round index; else keep board's current index
            ridx = 0 if round_index is None else int(round_index)
            if round_index is None:
                try:
                    ridx = int(_BOARD.snapshot().get("round_index") or 0)
                except Exception:
                    ridx = 0
            _BOARD.set_round(round_num, ridx)
        except Exception:
            pass
    # Always absolute under project root — avoids wrong relative skips (e.g. outputs/j02 orphans)
    out_base = Path(cfg["paths"]["outputs"])
    if not out_base.is_absolute():
        root = Path(cfg.get("_root") or Path(jobs_path).resolve().parent.parent)
        out_base = (root / out_base).resolve()
    else:
        out_base = out_base.resolve()
    # Day-first layout: outputs/<YYYY-MM-DD>/<Character>/ with every sidecar
    # in that folder's json/. One folder per run meant hundreds of folders
    # holding a single image each, which is unusable to browse.
    from prompt_factory import layout as _layout

    _day = _layout.date_from_name(run_id) or datetime.now().strftime("%Y-%m-%d")
    if character_name is None:
        _who = _layout.safe_name(pack.get("display_name"))
    else:
        # Explicitly given by the caller: "" really does mean "no folder".
        _who = _layout.resolve_character_name(out_base, character_name)
    out_root = _layout.character_dir(out_base, _day, _who).resolve()
    (out_root / _layout.JSON_DIRNAME).mkdir(parents=True, exist_ok=True)
    out_root.mkdir(parents=True, exist_ok=True)
    log(
        f"batch plan: {len(jobs)} job(s) × {n_imgs} image(s) = {len(jobs) * n_imgs} "
        f"→ {out_root} (resume={resume}"
        f"{', multi_gen=ON ≤10/prompt' if multi_gen else ', multi_gen=off'})"
    )
    log("jobs: " + ", ".join(str(j.get("id")) for j in jobs))

    gen = cfg.get("generation") or {}
    profile_id = (
        (image_profile or "").strip()
        or (gen.get("image_profile") or "illustrious")
    ).lower()

    checkpoint = (
        (checkpoint or "").strip()
        or (gen.get("checkpoint") or "").strip()
        or ""
    )

    # Safety: Anima ckpt + Illustrious profile → CLIP is None and every job fails.
    # Infer architecture from filename and correct before building the graph.
    ck_low = checkpoint.lower().replace("\\", "/")
    looks_anima = (
        "anima" in ck_low
        and "illustrious" not in ck_low
        and "illust" not in ck_low
    )
    # Krea 2 (K2) is tested BEFORE Flux on purpose. K2 is its own
    # architecture, but its filenames collide with FLUX.1 Krea dev on the bare
    # word "krea" — the official release is literally krea2_turbo_fp8. Without
    # this, a K2 checkpoint gets dragged onto the Flux graph and every job
    # fails with a DualCLIPLoader it has no encoders for.
    looks_krea2 = any(
        x in ck_low for x in ("krea2", "krea_2", "krea-2", "kroma", "chimera")
    )
    looks_flux = (not looks_krea2) and any(x in ck_low for x in ("flux", "krea"))
    if looks_anima and profile_id != "anima":
        log(
            f"WARN: checkpoint looks Anima ({checkpoint}) but profile={profile_id} "
            "— switching graph to anima (avoids CLIP=None on SDXL loader)"
        )
        profile_id = "anima"
    elif looks_krea2 and profile_id not in ("krea2", "k2", "kroma", "chimera"):
        log(
            f"WARN: checkpoint looks Krea 2 ({checkpoint}) but profile={profile_id} "
            "— switching graph to krea2 (K2 DiT, single Qwen3-VL encoder)"
        )
        profile_id = "krea2"
    elif looks_flux and profile_id not in ("fluxkrea2", "flux", "krea", "flux_krea"):
        log(
            f"WARN: checkpoint looks Flux ({checkpoint}) but profile={profile_id} "
            "— switching graph to fluxkrea2"
        )
        profile_id = "fluxkrea2"

    # Profile defaults (Anima / Flux / Illustrious)
    profile_defaults: dict[str, Any] = {}
    try:
        from prompt_factory.profiles import get_image_profile

        prof = get_image_profile(profile_id) or {}
        profile_defaults = dict(prof.get("defaults") or {})
    except Exception:
        profile_defaults = {}

    if not checkpoint:
        checkpoint = str(
            profile_defaults.get("checkpoint") or "illustrious/illustrij_v21.safetensors"
        )
    width = int(gen.get("width") or profile_defaults.get("width") or 832)
    height = int(gen.get("height") or profile_defaults.get("height") or 1216)
    steps = int(gen.get("steps") or profile_defaults.get("steps") or 28)
    cfg_scale = float(
        gen.get("cfg") if gen.get("cfg") is not None else profile_defaults.get("cfg", 5.5)
    )
    sampler = gen.get("sampler_name") or profile_defaults.get("sampler_name") or "euler_ancestral"
    scheduler = gen.get("scheduler") or profile_defaults.get("scheduler") or "normal"
    log(f"image_profile={profile_id} model={checkpoint} {width}x{height} steps={steps} cfg={cfg_scale} "
        f"sampler={sampler} scheduler={scheduler}")

    limits = cfg.get("ai_limits") or {}
    max_loras = int(limits.get("max_loras", 2))
    max_emb = int(limits.get("max_embeddings", 1))

    batch_name = (batch_name or "").strip() or None
    report = RoundReport(
        run_id=run_id, round_num=round_num, dry_run=dry_run, batch_name=batch_name
    )
    client: ComfyClient | None = None
    # Global sequential index for named batch files across jobs (01, 02, …)
    batch_seq = 0
    # Diversity: avoid same FFrince emb / action LoRA on every job
    used_ffrince: set[str] = set()
    used_action_loras: set[str] = set()

    if not dry_run:
        client = ComfyClient(cfg["paths"].get("comfy_url", "http://127.0.0.1:8188"))
        client.civitai_mode = (cfg.get("generation") or {}).get("civitai_mode")
        if not client.alive():
            raise ComfyError(
                f"ComfyUI not reachable at {client.base_url}. "
                "Start Comfy first, or use --dry-run."
            )

    forced_extras = _resolve_extra_loras(cfg, extra_lora_names)
    if forced_extras:
        log(
            "extra LoRA(s) from UI: "
            + ", ".join(e.name or e.rel_path for e in forced_extras)
        )

    # Seeds are truly RANDOM per job per run — full valid range (Comfy seeds
    # are u64; we draw below 2**63 to leave headroom for the +image/+round
    # offsets). The exact seed of every image is recorded in its sidecar JSON
    # and embedded EXIF. generation.seed_mode: "fixed" restores the old
    # deterministic 1000/1100 bases.
    import random as _random

    _sysrand = _random.SystemRandom()

    # Batch the face-redraw pass: generate EVERY image on the gen checkpoint,
    # then redraw them all on the redraw checkpoint. 2 model swaps per round
    # instead of 2 per image. detail.face_redraw_batch: false = old inline way.
    _batch_redraw = bool((cfg.get("detail") or {}).get("face_redraw_batch", True))
    _pending_redraws: list[dict[str, Any]] = []

    def _redraw_now_or_later(**kw) -> dict[str, Any]:
        """Queue the redraw for the end-of-round pass (default), or run it
        inline when detail.face_redraw_batch is false."""
        from prompt_factory.detail.face_redraw import run_face_redraw_on_image

        if _batch_redraw:
            _pending_redraws.append(kw)
            return {"ok": True, "skipped": True, "reason": "deferred_to_batch"}
        st = kw["fr_state"]
        return run_face_redraw_on_image(
            cfg,
            image_path=kw["webp_path"],
            run_id=run_id,
            state=st,
            positive_hint=str(
                (st.get("extra_prompt") or "").strip()
                or "detailed face, sharp eyes, intricate details"
            ),
            negative_hint=kw["negative_text"],
            seed=kw["seed"],
            loras=kw["loras"],
            log=log,
        )

    def _drain_redraws() -> None:
        """One checkpoint swap: redraw every image generated this round."""
        if not _pending_redraws:
            return
        from prompt_factory.detail.face_redraw import run_face_redraw_on_image

        n = len(_pending_redraws)
        log(f"---- face redraw pass: {n} image(s), single checkpoint swap ----")
        if _BOARD is not None:
            try:
                _BOARD.set_phase("face_redraw", f"Face redraw pass (0/{n})...")
            except Exception:
                pass
        for k, pr in enumerate(_pending_redraws, 1):
            if _BOARD is not None and _BOARD.cancel_requested():
                log("face redraw pass cancelled by user")
                break
            st = pr["fr_state"]
            wp = pr["webp_path"]
            try:
                fr = run_face_redraw_on_image(
                    cfg,
                    image_path=wp,
                    run_id=run_id,
                    state=st,
                    positive_hint=str(
                        (st.get("extra_prompt") or "").strip()
                        or "detailed face, sharp eyes, intricate details"
                    ),
                    negative_hint=pr["negative_text"],
                    seed=pr["seed"],
                    loras=pr["loras"],
                    log=log,
                )
            except Exception as e:  # noqa: BLE001
                fr = {"ok": False, "error": str(e)[:280]}
            meta = pr["meta"]
            meta["face_redraw"] = fr
            applied = bool(fr.get("ok") and not fr.get("skipped"))
            meta["preview_is_face_redraw"] = applied
            try:
                embed_webp_meta(wp, meta, cfg)
                pr["meta_path"].write_text(
                    json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8"
                )
            except Exception:
                pass
            if _BOARD is not None:
                try:
                    if applied:
                        _BOARD.bump_finished_version(wp)
                        if wp.is_file():
                            _BOARD.set_preview_bytes(wp.read_bytes(), "image/webp")
                    _BOARD.set_phase("face_redraw", f"Face redraw pass ({k}/{n})...")
                except Exception:
                    pass
        _pending_redraws.clear()

    for job_idx, job in enumerate(jobs):
        job_id = job["id"]
        job_num = job_idx + 1  # 1-based for filenames (j01 → 1)
        seed_base = int(job.get("seed_base", 1000))
        if (gen.get("seed_mode") or "round_offset") != "fixed":
            seed_base = _sysrand.randint(0, 2**63 - 1)
        mut = MutableFields.from_dict(job.get("mutable"))
        ai_extras = [
            AiExtra(
                kind=str(e.get("kind", "lora")),
                rel_path=str(e.get("rel_path") or e.get("comfy_ref") or ""),
                weight=float(e.get("weight") or e.get("default_weight") or 0.7),
                name=str(e.get("name") or ""),
            )
            for e in (job.get("ai_extras") or [])
            if e.get("rel_path") or e.get("comfy_ref")
        ]
        # UI optional LoRA first (counts toward max_loras with AI extras)
        if forced_extras:
            existing = {
                (e.name or Path(e.rel_path).stem).lower() for e in ai_extras
            }
            for fe in forced_extras:
                key = (fe.name or Path(fe.rel_path).stem).lower()
                if key not in existing:
                    ai_extras.insert(0, fe)
                    existing.add(key)
        # NSFW: per-job nearest FFrince emb + matching action LoRA from pose/action
        # Anima TE is qwen+t5xxl — SDXL embeddings (FFrince/Lazy/Wai) crash CLIPTextEncode
        from prompt_factory.nsfw.ffrince import (
            inject_ffrince_for_nsfw,
            strip_incompatible_lora_tags,
            checkpoint_base_family,
            lora_compatible_with_family,
        )
        from prompt_factory.scene.taxonomy import load_guidance_state
        from prompt_factory.db.connection import ensure_db
        from prompt_factory.config import db_path as _db_path

        rating_mode = (load_guidance_state().get("rating") or "").lower()
        # Only pose/action-like hints — not the full multi-category dump
        scene_hints = []
        for h in (job.get("scene_guidance_used") or {}).get("hints") or []:
            hl = str(h).lower()
            if "action" in hl or "pose" in hl:
                scene_hints.append(str(h))
        try:
            _conn = ensure_db(_db_path(cfg), cfg.get("asset_categories"))
        except Exception:
            _conn = None
        ckpt_family = checkpoint_base_family(checkpoint, profile_id=profile_id)
        is_anima = (profile_id or "").lower() == "anima" or ckpt_family == "anima"
        ff_notes: list[str] = []
        if is_anima:
            dropped_emb = [e for e in ai_extras if (e.kind or "").lower() in ("embedding", "embed", "ti")]
            ai_extras = [
                e for e in ai_extras if (e.kind or "").lower() not in ("embedding", "embed", "ti")
            ]
            if dropped_emb:
                names = ", ".join((e.name or e.rel_path) for e in dropped_emb[:6])
                ff_notes.append(f"anima: dropped {len(dropped_emb)} SDXL embedding(s): {names}")
            # FFrince emb/action LoRAs are Illustrious-family — skip for Anima
            log(f"{job_id} anima profile: skip FFrince/Illustrious embedding inject")
        else:
            ai_extras, ff_notes = inject_ffrince_for_nsfw(
                cfg,
                ai_extras,
                mut.as_dict(),
                rating_mode=rating_mode,
                scene_hints=scene_hints,
                conn=_conn,
                max_action_loras=min(1, max_loras),
                checkpoint=checkpoint,
                base_model=ckpt_family,
                used_embeddings=used_ffrince,
                used_loras=used_action_loras,
            )
        if _conn is not None:
            try:
                _conn.close()
            except Exception:
                pass
        for n in ff_notes:
            log(f"{job_id} {n}")

        emb_cap = 0 if is_anima else max_emb
        stitched = stitch_prompt(
            pack,
            mut,
            ai_extras=ai_extras,
            max_loras=max_loras,
            max_embeddings=emb_cap,
        )
        # User/AI-edited full prompt from Jobs UI wins over auto-stitch
        positive_text = (
            str(job.get("positive_override") or job.get("positive") or "").strip()
            or stitched.positive
        )
        negative_text = (
            str(job.get("negative_override") or job.get("negative") or "").strip()
            or stitched.negative
        )
        # Master negative file fills empty job negatives at generate time
        if not negative_text:
            try:
                mnp = Path(cfg.get("_root") or ".") / "data" / "master_negative.txt"
                if mnp.is_file():
                    negative_text = mnp.read_text(encoding="utf-8").strip()
            except Exception:
                pass
        # UI-picked extra LoRAs must survive positive_override: evolve's full
        # prompt bypasses the stitcher, which is where ai_extras normally
        # become <lora:> tags — without this the dropdown picks silently
        # never reached the graph.
        if forced_extras:
            _low = positive_text.lower()
            for fe in forced_extras:
                _ref = (fe.rel_path or "").replace("\\", "/")
                if not _ref:
                    continue
                _stem = Path(_ref).stem
                if _stem.lower() not in _low:
                    positive_text += f", <lora:{_ref}:{float(fe.weight):g}>"
                else:
                    # The prompt already carries an inline tag for this LoRA
                    # (it rides along with copied prompts). The chip is the
                    # explicit, current pick — its weight WINS. Before this,
                    # an inline :0.1 silently beat a chip at -0.4.
                    _pat = re.compile(
                        r"<lora:([^:>]*" + re.escape(_stem) + r"[^:>]*?)(?::-?[0-9.]+)?>",
                        re.IGNORECASE,
                    )
                    positive_text = _pat.sub(
                        lambda m, _w=float(fe.weight): f"<lora:{m.group(1)}:{_w:g}>",
                        positive_text,
                    )
        # Never leave Anima (etc.) LoRA tags in an Illustrious prompt
        positive_text, stripped = strip_incompatible_lora_tags(positive_text, ckpt_family)
        for s in stripped:
            log(f"{job_id} stripped incompatible lora tag: {s}")
            ff_notes.append(f"stripped lora tag (≠{ckpt_family}): {s}")
        # All <lora:> from prompt → LoraLoader; filter again by family
        loras = [
            x
            for x in parse_loras(positive_text)
            if lora_compatible_with_family(x.name, ckpt_family)
        ]
        if not loras:
            log(f"WARN {job_id}: no LoRAs parsed from prompt (check enhancers / override)")
        else:
            log(
                f"{job_id} stack: {len(loras)} LoRA(s) [{ckpt_family}] from "
                f"{'override' if job.get('positive_override') or job.get('positive') else 'stitch'}"
            )

        # Sanitize id so Path never treats it as absolute / escapes run folder
        safe_id = str(job_id or "j00").strip().replace("\\", "/").split("/")[-1]
        if not safe_id or safe_id in (".", "..") or ":" in safe_id:
            safe_id = f"j{jobs.index(job) + 1:02d}" if job in jobs else "j00"
        job_id = safe_id
        # Images from every job of every run land straight in the character's
        # day folder — no per-run/per-job subfolders. Filenames already carry
        # the run id and slot, so they stay unique.
        job_dir = out_root
        job_dir.mkdir(parents=True, exist_ok=True)
        log(
            f"── job {job_id} ({n_imgs} image(s)"
            f"{' · multi-gen 1 pass' if multi_gen else ''}) → {job_dir}"
        )

        def _in_this_run(p: Path) -> bool:
            try:
                p.resolve().relative_to(out_root)
                return p.is_file()
            except Exception:
                return False

        def _seed_for(i: int) -> int:
            seed = seed_base + i
            if (gen.get("seed_mode") or "round_offset") != "fixed":
                seed = seed_base + i + int(round_num) * 10_000
            return seed

        def _paths_for(i: int) -> tuple[int, str, Path, Path, Path]:
            img_num = i + 1
            slot_file = build_run_slot_filename(
                run_id,
                round_num=round_num,
                job_num=job_num,
                image_num=img_num,
                ext="webp",
                batch_name=batch_name,
            )
            wp = job_dir / slot_file
            # sidecar goes in the day/character json/ folder, not beside it
            mp = job_dir / _layout.JSON_DIRNAME / f"{Path(slot_file).stem}.json"
            mp.parent.mkdir(parents=True, exist_ok=True)
            dm = job_dir / f"{Path(slot_file).stem}.dryrun.txt"
            return img_num, slot_file, wp, mp, dm

        def _base_meta(i: int, seed: int, slot_file: str) -> dict[str, Any]:
            img_num = i + 1
            return {
                "run_id": run_id,
                "round": round_num,
                "round_1based": int(round_num) + 1,
                "job_num": job_num,
                "image_num": img_num,
                "slot": f"{int(round_num) + 1}_{job_num}_{img_num}",
                "batch_name": batch_name,
                "job_id": job_id,
                "seed_index": i,
                "seed": seed,
                "checkpoint": checkpoint,
                # Which render box made this. Lets the gallery filter by box
                # and tells you where a picture actually came from. "worker" is
                # the box's Settings name — what the stats popup shows.
                "instance": _instance_id_for(cfg),
                "worker": _instance_name_for(cfg),
                "character_revision": pack.get("revision"),
                "character_state": pack.get("state"),
                # The folder this file really landed in. An explicit per-run
                # name wins over the pack, so the gallery filter and the
                # folder tree can never disagree.
                "character_name": (
                    _who if character_name is not None else pack.get("display_name")
                ),
                "display_name": Path(slot_file).stem,
                "gallery_filename": slot_file,
                "category": (mut.nsfw_level or "sfw").upper()
                if (mut.nsfw_level or "sfw").lower() != "sfw"
                else "SFW",
                "setting": mut.setting,
                "action": mut.action,
                "positive": positive_text,
                "negative": negative_text,
                "prompt_override_used": bool(
                    job.get("positive_override") or job.get("positive")
                ),
                "mutable": mut.as_dict(),
                "loras": [{"name": x.name, "weight": x.weight} for x in loras],
                "embeddings_positive": list(stitched.positive_embeddings),
                "embeddings_negative": list(stitched.negative_embeddings),
                "ffrince_notes": ff_notes,
                "stack_note": (
                    "LoRAs via LoraLoader; embeddings via embedding: tokens; "
                    "NSFW prioritizes FFrince concept embeddings for actions"
                ),
                "width": width,
                "height": height,
                "steps": steps,
                "cfg": cfg_scale,
                # For the CivitAI "parameters" block (export/civitai_meta.py).
                "sampler": sampler,
                "scheduler": scheduler,
                "created_at": _now(),
                "format": "webp",
                "multi_gen": multi_gen,
            }

        # ── Multi-gen: one Comfy pass per job (batch_size = N, max 10) ──
        if multi_gen and not dry_run:
            pending: list[tuple[int, int, str, Path, Path]] = []
            for i in range(n_imgs):
                seed = _seed_for(i)
                img_num, slot_file, webp_path, meta_path, _dm = _paths_for(i)
                batch_seq += 1
                if resume and _in_this_run(webp_path):
                    report.skipped += 1
                    report.images.append(
                        ImageResult(job_id, i, seed, webp_path, skipped=True)
                    )
                    if _BOARD is not None:
                        try:
                            _BOARD.image_skip()
                        except Exception:
                            pass
                    log(f"skip {job_id} image {img_num} (exists: {webp_path.name})")
                    continue
                pending.append((i, seed, slot_file, webp_path, meta_path))

            if not pending:
                continue

            assert client is not None
            bsz = len(pending)
            seed0 = pending[0][1]
            prefix = f"pf/{run_id}/r{round_num:02d}/{job_id}_b{bsz}"
            tiled_vae = bool((cfg.get("vram") or {}).get("force_tiled_vae", False))
            force_unload = bool((cfg.get("vram") or {}).get("force_model_unload", False))
            try:
                from prompt_factory.resources import sample_resources
                from prompt_factory.vram import policy_for_vram

                # (the CivitAI box uses no graphics card of this PC)
                pol = None if _paid else policy_for_vram(float(sample_resources().vram_total_gb or 0))
                if pol and pol.force_tiled_vae:
                    tiled_vae = True
                if pol and pol.force_model_unload:
                    force_unload = True
            except Exception:
                pass
            profile_opts = {
                k: v
                for k, v in {
                    "clip_name": gen.get("clip_name") or profile_defaults.get("clip_name"),
                    "vae_name": gen.get("vae_name") or profile_defaults.get("vae_name"),
                    "unet_name": gen.get("unet_name") or profile_defaults.get("unet_name"),
                    "clip_l": gen.get("clip_l") or profile_defaults.get("clip_l"),
                    "t5xxl": gen.get("t5xxl") or profile_defaults.get("t5xxl"),
                    "guidance": gen.get("guidance")
                    if gen.get("guidance") is not None
                    else profile_defaults.get("guidance"),
                    "use_gguf": gen.get("use_gguf")
                    if gen.get("use_gguf") is not None
                    else profile_defaults.get("use_gguf"),
                    "weight_dtype": gen.get("weight_dtype")
                    or profile_defaults.get("weight_dtype")
                    or small_model.weight_dtype(profile_id, checkpoint, cfg, paid=_paid),
                    "clip_device": gen.get("clip_device")
                    or small_model.clip_device(profile_id, gen.get("clip_name") or profile_defaults.get("clip_name"),
                                               cfg, loras, client, paid=_paid),
                }.items()
                if v is not None
            }
            try:
                if _turn is not None:
                    _turn.start()
                if _BOARD is not None and _BOARD.cancel_requested():
                    raise ComfyError("cancelled by user")
                if _BOARD is not None:
                    try:
                        snap = _BOARD.snapshot()
                        idx = (
                            int(snap.get("processed_images") or 0) + 1
                            if snap.get("total_images")
                            else report.generated + report.failed + report.skipped + 1
                        )
                        _BOARD.set_current(
                            job_id=job_id,
                            seed_index=pending[0][0],
                            index=idx,
                            phase="generate",
                        )
                    except Exception:
                        pass
                log(
                    f"queue {job_id} multi-gen batch_size={bsz} profile={profile_id} "
                    f"seed0={seed0} tiled_vae={tiled_vae}"
                )
                # Some profiles need the engine launched with different memory
                # flags (krea2 streams, everything else stays resident). No-op
                # unless the mode actually has to change.
                try:
                    from prompt_factory.vram.engine_mode import ensure_for_profile

                    if not _paid:
                        ensure_for_profile(profile_id, log)
                except Exception as e:  # noqa: BLE001
                    log(f"engine mode check failed (continuing): {e}")
                workflow = build_profile_workflow(
                    profile_id,
                    model=checkpoint,
                    positive=positive_text,
                    negative=negative_text,
                    seed=seed0,
                    width=width,
                    height=height,
                    steps=steps,
                    cfg=cfg_scale,
                    sampler_name=sampler,
                    scheduler=scheduler,
                    loras=loras,
                    filename_prefix=prefix,
                    tiled_vae=tiled_vae,
                    profile_opts=profile_opts,
                    batch_size=bsz,
                )

                def _on_preview_bytes(blob: bytes, mime: str) -> None:
                    if _BOARD is not None:
                        try:
                            _BOARD.set_preview_bytes(blob, mime)
                        except Exception:
                            pass

                if _BOARD is not None:
                    try:
                        client.start_progress_listen(on_preview_bytes=_on_preview_bytes)
                    except Exception:
                        pass
                try:
                    # Image to image (the 🖼 Img2Img tab): start from a picture.
                    if gen.get("init_image"):
                        from prompt_factory.comfy.img2img import apply_init_image
                        workflow = apply_init_image(
                            workflow, client=client, image_path=str(gen["init_image"]),
                            denoise=float(gen["denoise"]) if gen.get("denoise") is not None else 0.6,
                            width=width, height=height,
                        )
                    pid = client.queue_prompt(workflow)
                    if _BOARD is not None:
                        try:
                            _BOARD.set_comfy_prompt(pid)
                        except Exception:
                            pass
                    client.set_progress_prompt_id(pid)
                    hist = client.wait_history(
                        pid,
                        timeout=float(gen.get("timeout", 900)) * max(1, bsz // 2 + 1),
                        poll=0.25,
                        on_progress=None,
                        on_preview=None,
                        already_listening=True,
                        should_cancel=(
                            (lambda: _BOARD.cancel_requested())
                            if _BOARD is not None
                            else None
                        ),
                    )
                finally:
                    try:
                        client.stop_progress_listen()
                    except Exception:
                        pass

                if _BOARD is not None:
                    try:
                        _BOARD.set_phase("save", f"Saving {bsz} WebP(s)…")
                    except Exception:
                        pass
                imgs = client.collect_output_images(hist)
                if not imgs:
                    raise ComfyError("no images in history outputs (multi-gen)")
                if len(imgs) < bsz:
                    log(
                        f"WARN {job_id}: multi-gen expected {bsz} images, "
                        f"got {len(imgs)} — saving what we have"
                    )

                with tempfile.TemporaryDirectory(prefix="pf_img_") as td:
                    td_path = Path(td)
                    for k, (i, seed, slot_file, webp_path, meta_path) in enumerate(
                        pending
                    ):
                        meta = _base_meta(i, seed, slot_file)
                        meta["batch_index"] = batch_seq
                        meta["multi_gen_batch_size"] = bsz
                        meta["comfy_prompt_id"] = pid
                        if k >= len(imgs):
                            report.failed += 1
                            report.errors.append(
                                f"{job_id}/{i:02d}: missing batch output #{k}"
                            )
                            meta["error"] = f"missing batch output #{k}"
                            embed_webp_meta(webp_path, meta, cfg)
                            meta_path.write_text(
                                json.dumps(meta, indent=2, ensure_ascii=False),
                                encoding="utf-8",
                            )
                            if _BOARD is not None:
                                try:
                                    _BOARD.image_fail(
                                        f"{job_id}/{i:02d}: missing batch output"
                                    )
                                except Exception:
                                    pass
                            continue
                        img_info = imgs[k]
                        try:
                            raw_name = img_info["filename"]
                            tmp = td_path / f"{k}_{raw_name}"
                            client.download_image(
                                filename=raw_name,
                                subfolder=img_info.get("subfolder", ""),
                                folder_type=img_info.get("type", "output"),
                                dest=tmp,
                            )
                            webp_from_cfg(tmp, webp_path, cfg)
                            try:
                                delete_comfy_temp_image(cfg, img_info)
                            except Exception:
                                pass
                            face_applied = False
                            try:
                                from prompt_factory.detail.face_redraw import (
                                    load_face_redraw_state,
                                    run_face_redraw_on_image,
                                )

                                fr_state = load_face_redraw_state(cfg)
                                if fr_state.get("enabled"):
                                    fr = _redraw_now_or_later(
                                        webp_path=webp_path,
                                        meta=meta,
                                        meta_path=meta_path,
                                        fr_state=fr_state,
                                        negative_text=negative_text,
                                        seed=seed,
                                        loras=loras,
                                    )
                                    meta["face_redraw"] = fr
                                    if fr.get("ok") and not fr.get("skipped"):
                                        face_applied = True
                                        if _BOARD is not None and webp_path.is_file():
                                            try:
                                                _BOARD.set_preview_bytes(
                                                    webp_path.read_bytes(),
                                                    "image/webp",
                                                )
                                            except Exception:
                                                pass
                            except Exception as fr_exc:  # noqa: BLE001
                                meta["face_redraw"] = {
                                    "ok": False,
                                    "error": str(fr_exc)[:280],
                                }
                            meta["source_filename"] = img_info["filename"]
                            meta["webp_path"] = str(webp_path)
                            meta["tiled_vae"] = tiled_vae
                            meta["image_profile"] = profile_id
                            meta["preview_is_face_redraw"] = face_applied
                            embed_webp_meta(webp_path, meta, cfg)
                            meta_path.write_text(
                                json.dumps(meta, indent=2, ensure_ascii=False),
                                encoding="utf-8",
                            )
                            report.generated += 1
                            report.images.append(
                                ImageResult(job_id, i, seed, webp_path)
                            )
                            if _BOARD is not None:
                                try:
                                    outputs_base = Path(
                                        cfg["paths"]["outputs"]
                                    ).resolve()
                                    try:
                                        rel = str(
                                            webp_path.resolve().relative_to(
                                                outputs_base
                                            )
                                        )
                                    except Exception:
                                        rel = str(webp_path)
                                    _BOARD.image_ok(
                                        path=str(webp_path),
                                        rel_path=rel.replace("\\", "/"),
                                        job_id=job_id,
                                        seed_index=i,
                                        face_redraw=face_applied,
                                    )
                                except Exception:
                                    try:
                                        _BOARD.image_ok(face_redraw=face_applied)
                                    except Exception:
                                        pass
                            log(
                                f"ok WebP {webp_path.name} "
                                f"(multi-gen {k + 1}/{bsz}"
                                f"{' · face' if face_applied else ''})"
                            )
                        except Exception as exc:  # noqa: BLE001
                            report.failed += 1
                            report.errors.append(f"{job_id}/{i:02d}: {exc}")
                            log(f"FAIL {job_id}/{i:02d}: {exc}")
                            meta["error"] = str(exc)
                            embed_webp_meta(webp_path, meta, cfg)
                            meta_path.write_text(
                                json.dumps(meta, indent=2, ensure_ascii=False),
                                encoding="utf-8",
                            )
                            if _BOARD is not None:
                                try:
                                    _BOARD.image_fail(f"{job_id}/{i:02d}: {exc}")
                                except Exception:
                                    pass

                if force_unload:
                    try:
                        from prompt_factory.vram import comfy_free_memory

                        comfy_free_memory(
                            cfg["paths"].get("comfy_url", "http://127.0.0.1:8188")
                        )
                    except Exception:
                        pass
            except Exception as exc:  # noqa: BLE001
                if _give_back():
                    raise
                report.failed += len(pending)
                report.errors.append(f"{job_id} multi-gen: {exc}")
                log(f"FAIL {job_id} multi-gen: {exc}")
                if _BOARD is not None:
                    try:
                        _BOARD.image_fail(f"{job_id} multi-gen: {exc}")
                    except Exception:
                        pass
            continue  # next job

        for i in range(n_imgs):
            # Distinct seeds per round so r01… don't clone r00 when prompts are similar.
            # seed_mode "fixed" disables the offset (debug / exact resume).
            seed = _seed_for(i)

            batch_seq += 1
            img_num, slot_file, webp_path, meta_path, dry_marker = _paths_for(i)
            pretty_file = slot_file

            # Resume ONLY the exact unique slot file under this round folder.
            existing = None
            if resume:
                if _in_this_run(webp_path):
                    existing = webp_path
                elif dry_run and _in_this_run(dry_marker):
                    existing = dry_marker
            if existing is not None:
                report.skipped += 1
                report.images.append(
                    ImageResult(job_id, i, seed, existing, skipped=True)
                )
                if _BOARD is not None:
                    try:
                        _BOARD.image_skip()
                    except Exception:
                        pass
                log(
                    f"skip {job_id} image {img_num} "
                    f"(exists: {existing.name})"
                )
                continue

            meta = _base_meta(i, seed, slot_file)
            meta["batch_index"] = batch_seq

            if dry_run:
                embed_webp_meta(webp_path, meta, cfg)
                meta_path.write_text(
                    json.dumps(meta, indent=2, ensure_ascii=False),
                    encoding="utf-8",
                )
                dry_marker.write_text(positive_text[:2000], encoding="utf-8")
                # Placeholder WebP so Gallery/Detail trial works without Comfy
                try:
                    from PIL import Image

                    img = Image.new("RGB", (width // 4 or 128, height // 4 or 192), (32, 36, 48))
                    webp_from_cfg(
                        img,
                        webp_path,
                        cfg,
                    )
                except Exception:
                    pass
                report.generated += 1
                report.images.append(ImageResult(job_id, i, seed, webp_path))
                if _BOARD is not None:
                    try:
                        # NEVER reassign out_root — that breaks later jobs (orphan skip bug)
                        outputs_base = Path(cfg["paths"]["outputs"]).resolve()
                        try:
                            rel = str(webp_path.resolve().relative_to(outputs_base))
                        except Exception:
                            rel = str(webp_path)
                        _BOARD.image_ok(
                            path=str(webp_path),
                            rel_path=rel.replace("\\", "/"),
                            job_id=job_id,
                            seed_index=i,
                        )
                    except Exception:
                        try:
                            _BOARD.image_ok()
                        except Exception:
                            pass
                log(f"dry-run {job_id}/{i:02d} seed={seed}")
                continue

            assert client is not None
            prefix = f"pf/{run_id}/r{round_num:02d}/{job_id}_{i:02d}"
            # Outline §5 — tiled VAE / unload policy from VRAM tier
            tiled_vae = bool((cfg.get("vram") or {}).get("force_tiled_vae", False))
            force_unload = bool((cfg.get("vram") or {}).get("force_model_unload", False))
            try:
                from prompt_factory.resources import sample_resources
                from prompt_factory.vram import policy_for_vram

                # (the CivitAI box uses no graphics card of this PC)
                pol = None if _paid else policy_for_vram(float(sample_resources().vram_total_gb or 0))
                if pol and pol.force_tiled_vae:
                    tiled_vae = True
                if pol and pol.force_model_unload:
                    force_unload = True
            except Exception:
                pass
            profile_opts = {
                k: v
                for k, v in {
                    "clip_name": gen.get("clip_name") or profile_defaults.get("clip_name"),
                    "vae_name": gen.get("vae_name") or profile_defaults.get("vae_name"),
                    "unet_name": gen.get("unet_name") or profile_defaults.get("unet_name"),
                    "clip_l": gen.get("clip_l") or profile_defaults.get("clip_l"),
                    "t5xxl": gen.get("t5xxl") or profile_defaults.get("t5xxl"),
                    "guidance": gen.get("guidance")
                    if gen.get("guidance") is not None
                    else profile_defaults.get("guidance"),
                    "use_gguf": gen.get("use_gguf")
                    if gen.get("use_gguf") is not None
                    else profile_defaults.get("use_gguf"),
                    "weight_dtype": gen.get("weight_dtype")
                    or profile_defaults.get("weight_dtype")
                    or small_model.weight_dtype(profile_id, checkpoint, cfg, paid=_paid),
                    "clip_device": gen.get("clip_device")
                    or small_model.clip_device(profile_id, gen.get("clip_name") or profile_defaults.get("clip_name"),
                                               cfg, loras, client, paid=_paid),
                }.items()
                if v is not None
            }
            # See the note at the other build site: put the image engine in
            # the memory mode this profile needs before we hand it a graph.
            try:
                from prompt_factory.vram.engine_mode import ensure_for_profile

                if not _paid:
                    ensure_for_profile(profile_id, log)
            except Exception as e:  # noqa: BLE001
                log(f"engine mode check failed (continuing): {e}")
            workflow = build_profile_workflow(
                profile_id,
                model=checkpoint,
                positive=positive_text,
                negative=negative_text,
                seed=seed,
                width=width,
                height=height,
                steps=steps,
                cfg=cfg_scale,
                sampler_name=sampler,
                scheduler=scheduler,
                loras=loras,
                filename_prefix=prefix,
                tiled_vae=tiled_vae,
                profile_opts=profile_opts,
            )
            try:
                # Everything slow is done. From here on the job uses ComfyUI.
                if _turn is not None:
                    _turn.start()
                if _BOARD is not None and _BOARD.cancel_requested():
                    raise ComfyError("cancelled by user")
                if _BOARD is not None:
                    try:
                        snap = _BOARD.snapshot()
                        # Prefer global batch index (multi-round); else this-round count
                        if snap.get("total_images"):
                            idx = int(snap.get("processed_images") or 0) + 1
                        else:
                            idx = report.generated + report.failed + report.skipped + 1
                        _BOARD.set_current(
                            job_id=job_id,
                            seed_index=i,
                            index=idx,
                            phase="generate",
                        )
                    except Exception:
                        pass
                log(
                    f"queue {job_id}/{i:02d} profile={profile_id} seed={seed} "
                    f"tiled_vae={tiled_vae} ..."
                )

                # Open Comfy WS *before* queue so every latent step preview is received
                def _on_preview_bytes(blob: bytes, mime: str) -> None:
                    if _BOARD is not None:
                        try:
                            _BOARD.set_preview_bytes(blob, mime)
                        except Exception:
                            pass

                if _BOARD is not None:
                    try:
                        client.start_progress_listen(on_preview_bytes=_on_preview_bytes)
                    except Exception:
                        pass
                try:
                    # Image to image (the 🖼 Img2Img tab): start from a picture.
                    if gen.get("init_image"):
                        from prompt_factory.comfy.img2img import apply_init_image
                        workflow = apply_init_image(
                            workflow, client=client, image_path=str(gen["init_image"]),
                            denoise=float(gen["denoise"]) if gen.get("denoise") is not None else 0.6,
                            width=width, height=height,
                        )
                    pid = client.queue_prompt(workflow)
                    if _BOARD is not None:
                        try:
                            _BOARD.set_comfy_prompt(pid)
                        except Exception:
                            pass
                    client.set_progress_prompt_id(pid)

                    hist = client.wait_history(
                        pid,
                        timeout=float(gen.get("timeout", 900)),
                        poll=0.25,
                        on_progress=None,
                        on_preview=None,
                        already_listening=True,
                        should_cancel=(
                            (lambda: _BOARD.cancel_requested())
                            if _BOARD is not None
                            else None
                        ),
                    )
                finally:
                    try:
                        client.stop_progress_listen()
                    except Exception:
                        pass
                _engine_is_free()
                if _BOARD is not None:
                    try:
                        _BOARD.set_phase("save", "Saving WebP…")
                    except Exception:
                        pass
                imgs = client.collect_output_images(hist)
                if not imgs:
                    raise ComfyError("no images in history outputs")
                img_info = imgs[0]
                with tempfile.TemporaryDirectory(prefix="pf_img_") as td:
                    # Comfy SaveImage always emits PNG; we convert → HQ WebP only.
                    raw_name = img_info["filename"]
                    tmp = Path(td) / raw_name
                    client.download_image(
                        filename=raw_name,
                        subfolder=img_info.get("subfolder", ""),
                        folder_type=img_info.get("type", "output"),
                        dest=tmp,
                    )
                    webp_from_cfg(tmp, webp_path, cfg)
                    # Drop Comfy's intermediate PNG under output/pf/... when configured
                    deleted = delete_comfy_temp_image(cfg, img_info)
                # Optional Swarm-style YOLO face redraw (post-pass).
                # Final preview uses POST-redraw file when redraw applies;
                # otherwise the plain gen WebP (no redraw / skip / fail).
                face_applied = False
                try:
                    from prompt_factory.detail.face_redraw import (
                        load_face_redraw_state,
                        run_face_redraw_on_image,
                    )

                    fr_state = load_face_redraw_state(cfg)
                    if fr_state.get("enabled"):
                        if _BOARD is not None:
                            try:
                                _BOARD.set_phase("face_redraw", "Face redraw (YOLO)…")
                            except Exception:
                                pass
                        fr = _redraw_now_or_later(
                            webp_path=webp_path,
                            meta=meta,
                            meta_path=meta_path,
                            fr_state=fr_state,
                            negative_text=negative_text,
                            seed=seed,
                            loras=loras,
                        )
                        meta["face_redraw"] = fr
                        if fr.get("ok") and not fr.get("skipped"):
                            face_applied = True
                            log(f"face redraw applied ({fr.get('boxes')} box(es))")
                            # Left live preview → post-redraw still (not latent pre)
                            if _BOARD is not None and webp_path.is_file():
                                try:
                                    _BOARD.set_preview_bytes(
                                        webp_path.read_bytes(),
                                        "image/webp",
                                    )
                                except Exception:
                                    pass
                        elif fr.get("skipped"):
                            log(f"face redraw skipped: {fr.get('reason')}")
                        elif not fr.get("ok"):
                            err = str(fr.get("error") or "unknown")
                            if "VAE is invalid" in err:
                                err = (
                                    "VAE missing on redraw graph (Anima needs Qwen VAE) — "
                                    "restart PF after the profile-aware redraw fix"
                                )
                            elif len(err) > 280:
                                err = err[:280] + "…"
                            log(f"face redraw warn: {err}")
                except Exception as fr_exc:  # noqa: BLE001
                    err = str(fr_exc)
                    if "VAE is invalid" in err:
                        err = "VAE invalid for face-redraw (restart PF after Anima redraw fix)"
                    elif len(err) > 280:
                        err = err[:280] + "…"
                    log(f"face redraw error: {err}")
                    meta["face_redraw"] = {"ok": False, "error": err}
                if force_unload:
                    try:
                        from prompt_factory.vram import comfy_free_memory

                        comfy_free_memory(cfg["paths"].get("comfy_url", "http://127.0.0.1:8188"))
                    except Exception:
                        pass
                # webp_path is final on-disk still: post-face when applied, else gen-only
                meta["comfy_prompt_id"] = pid
                meta["source_filename"] = img_info["filename"]
                meta["format"] = "webp"
                meta["webp_path"] = str(webp_path)
                meta["tiled_vae"] = tiled_vae
                meta["image_profile"] = profile_id
                meta["preview_is_face_redraw"] = face_applied
                if face_applied:
                    meta["pre_face_backup"] = str(
                        webp_path.with_suffix(webp_path.suffix + ".pre_face.webp")
                    )
                embed_webp_meta(webp_path, meta, cfg)
                meta_path.write_text(
                    json.dumps(meta, indent=2, ensure_ascii=False),
                    encoding="utf-8",
                )
                report.generated += 1
                report.images.append(ImageResult(job_id, i, seed, webp_path))
                if _BOARD is not None:
                    try:
                        # NEVER reassign out_root — that broke j02+ (paths became outputs/j02 orphans)
                        outputs_base = Path(cfg["paths"]["outputs"]).resolve()
                        try:
                            rel = str(webp_path.resolve().relative_to(outputs_base))
                        except Exception:
                            rel = str(webp_path)
                        # Finished pane always shows FINAL file (post-redraw if any)
                        _BOARD.image_ok(
                            path=str(webp_path),
                            rel_path=rel.replace("\\", "/"),
                            job_id=job_id,
                            seed_index=i,
                            face_redraw=face_applied,
                        )
                    except Exception:
                        try:
                            _BOARD.image_ok(face_redraw=face_applied)
                        except Exception:
                            pass
                extra = " (removed Comfy PNG)" if deleted else ""
                if face_applied:
                    extra += " · preview=post-face-redraw"
                log(f"ok WebP {webp_path}{extra}")
            except Exception as exc:  # noqa: BLE001
                if _give_back():
                    raise
                report.failed += 1
                report.errors.append(f"{job_id}/{i:02d}: {exc}")
                log(f"FAIL {job_id}/{i:02d}: {exc}")
                if _BOARD is not None:
                    try:
                        _BOARD.image_fail(f"{job_id}/{i:02d}: {exc}")
                    except Exception:
                        pass
                meta["error"] = str(exc)
                meta["image_profile"] = profile_id
                embed_webp_meta(webp_path, meta, cfg)
                meta_path.write_text(
                    json.dumps(meta, indent=2, ensure_ascii=False),
                    encoding="utf-8",
                )

    # Round complete → allow character unlock
    state_path = Path(cfg["paths"]["outputs"]) / run_id / "run_state.json"
    state = {
        "run_id": run_id,
        "last_completed_round": round_num,
        "character_revision": pack.get("revision"),
        "character_unlock_allowed": True,
        "updated_at": _now(),
        "report": report.summary(),
    }
    if state_path.is_file():
        try:
            prev = json.loads(state_path.read_text(encoding="utf-8"))
            state = {**prev, **state}
        except Exception:
            pass
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")

    # Persist jobs (may have been evolved earlier)
    save_jobs(jobs_path, jobs)

    # Outline §5 — free VRAM after generate stage (mandatory below threshold)
    # (never when the next job is already drawn: it would lose its model)
    if not dry_run and not _paid and not (_turn is not None and _turn.state == "drawn"):
        try:
            from prompt_factory.resources import sample_resources
            from prompt_factory.vram import comfy_free_memory, should_force_unload

            vram = float(sample_resources().vram_total_gb or 0)
            if should_force_unload(vram) or bool((cfg.get("vram") or {}).get("force_model_unload")):
                comfy_free_memory(cfg["paths"].get("comfy_url", "http://127.0.0.1:8188"))
                log("VRAM free after generate stage")
        except Exception as e:
            log(f"VRAM free warn: {e}")

    _drain_redraws()
    log(report.summary())
    log("Character unlock allowed (character unlock).")
    return report


def evolve_jobs_with_llm(
    cfg: dict[str, Any],
    jobs_path: str | Path,
    *,
    conn=None,
    ensure_server: bool = True,
    progress: Callable[[str], None] | None = None,
    master_prompt: str | None = None,
    master_negative: str | None = None,
    jobs_count: int | None = None,
    extra_instruction: str | None = None,
    variety_salt: int = 0,
    avoid_scenes_seed: list[str] | None = None,
) -> list[dict[str, Any]]:
    """
    For each job, call Gemma (llama-server) to edit mutable scene fields.

    If ``master_prompt`` is set (user's master text), Gemma uses it as a
    **locked read-only base** and writes only per-job positives into jobs.yaml
    (positive_override — what Comfy receives). MASTER itself is never modified
    or written back to disk by this function.

    ``extra_instruction`` is optional free-text direction for this evolve only
    (mood, weather, emphasis). Applied to job outputs; never written into master.

    ``master_negative`` is applied to every job's negative_override (anti-underage
    defaults from published community sources when provided by the UI/API).
    Also never written to master_negative.txt here.

    ``jobs_count`` (or config batch.jobs_per_round) pads jobs.yaml to j01..jN
    and evolves **every** slot in that range — not only jobs already on disk.

    Auto-starts llama-server when ensure_server=True.
    On failure, keeps previous mutable for that job.
    """
    from prompt_factory.llm.client import (
        edit_mutable_fields,
        evolve_full_prompt_from_master,
        preload_model,
    )
    from prompt_factory.llm.apply_edit import (
        build_candidate_shortlist,
        mutable_from_llm,
        resolve_ai_extras_from_llm,
    )
    from prompt_factory.llm.server import is_alive, start_server
    from prompt_factory.db.connection import ensure_db
    from prompt_factory.config import db_path
    from prompt_factory.queue.jobs import ensure_jobs_count

    log = progress or (lambda m: None)
    # Match Generate "Jobs" field: pad j01..jN then evolve ALL of them
    n_jobs = jobs_count
    if n_jobs is None:
        n_jobs = int((cfg.get("batch") or {}).get("jobs_per_round", 10))
    n_jobs = max(1, min(int(n_jobs), 64))
    all_on_disk = ensure_jobs_count(jobs_path, n_jobs)
    rest_jobs = [dict(j) for j in all_on_disk[n_jobs:]]
    jobs = [dict(j) for j in all_on_disk[:n_jobs]]
    log(f"evolve target: {len(jobs)} job(s) j01..j{len(jobs):02d}")
    llm = cfg.get("llm") or {}
    if conn is None:
        conn = ensure_db(db_path(cfg), cfg.get("asset_categories"))

    if ensure_server and not is_alive(cfg):
        log("Starting llama-server (Gemma E4B)…")
        st = start_server(cfg)
        log(f"llama-server: {st}")
        if not st.get("ok"):
            raise RuntimeError(f"Cannot start llama-server: {st}")

    if not is_alive(cfg):
        raise RuntimeError(
            "llama-server not reachable at "
            f"{llm.get('base_url')}. Run scripts/start_llama_server.ps1"
        )

    # Candidates must match the ACTIVE image profile — offering Illustrious
    # (SDXL) LoRAs/embeddings to an Anima (Qwen-Image) run is incompatible.
    _prof = str(
        (cfg.get("generation") or {}).get("image_profile")
        or (cfg.get("generation") or {}).get("profile")
        or "illustrious"
    ).lower()
    if _prof in ("anima", "qwen", "qwen-image"):
        candidates = []  # no anima-family loras/embeddings installed; SDXL never mixes
    else:
        candidates = build_candidate_shortlist(conn, base_model=_prof or "illustrious", limit=8)
    sampling = dict(llm.get("sampling") or {})
    master = (master_prompt or "").strip()
    use_master = bool(master)
    master_neg = (master_negative or "").strip()
    # Empty box means empty. Only a caller that passed nothing at all (None)
    # inherits the last saved direction; "" is the user clearing the field and
    # must stay cleared, or every later run keeps obeying an old instruction.
    if extra_instruction is not None:
        extra = str(extra_instruction).strip()
    else:
        extra = ""
        try:    # nothing passed at all — fall back to the last saved direction
            ep = Path(cfg.get("_root") or ".") / "data" / "evolve_extra.txt"
            if ep.is_file():
                extra = ep.read_text(encoding="utf-8").strip()
        except Exception:
            pass
    # "About her" — the user's own notes on her personality and vibe (data/evolve_about.txt, set on The Mountain).
    about = ""
    try:
        ap = Path(cfg.get("_root") or ".") / "data" / "evolve_about.txt"
        if ap.is_file():
            about = ap.read_text(encoding="utf-8").strip()
    except Exception:
        pass
    # "Required tags" — added by code at the very END of every The Mountain prompt, after the writer is done.
    required_tags = ""
    try:
        rp = Path(cfg.get("_root") or ".") / "data" / "required_tags.txt"
        if rp.is_file():
            required_tags = rp.read_text(encoding="utf-8").strip()
    except Exception:
        pass
    # "Strip phrases" — the user's own list of instruction words to cut out of every scene after the writer is done.
    strip_phrases = ""
    try:
        sp = Path(cfg.get("_root") or ".") / "data" / "strip_phrases.txt"
        if sp.is_file():
            strip_phrases = sp.read_text(encoding="utf-8")
    except Exception:
        pass
    if not master_neg:
        # Fall back to saved file if present
        try:
            mnp = Path(cfg.get("_root") or ".") / "data" / "master_negative.txt"
            if mnp.is_file():
                master_neg = mnp.read_text(encoding="utf-8").strip()
        except Exception:
            pass
    sampling["max_tokens"] = (
        max(int(llm.get("max_tokens", 400) or 400), 1200)
        if use_master
        else llm.get("max_tokens", 400)
    )
    ok = fail = 0
    failed_ids: list[str] = []
    if use_master:
        log(
            f"master LOCKED ({len(master)} chars, neg {len(master_neg)} chars"
            + (f", extra {len(extra)} chars" if extra else "")
            + ") → derive job positives only (master file untouched)"
        )
    elif extra:
        log(f"evolve extra direction ({len(extra)} chars) for field evolve")

    # Scene category guidance (SFW/NSFW + cats/subs) for alternate images
    from prompt_factory.scene.taxonomy import (
        apply_rating_to_mutable,
        build_llm_guidance,
        load_guidance_state,
    )
    from prompt_factory.nsfw.ffrince import (
        ffrince_candidates_for_llm,
        inject_ffrince_for_nsfw,
    )

    gstate = load_guidance_state()
    # cfg can override file
    sg_cfg = cfg.get("scene_guidance") or {}
    rating = str(sg_cfg.get("rating") or gstate.get("rating") or "sfw").lower()
    selected_cats = list(
        sg_cfg.get("selected_categories")
        if sg_cfg.get("selected_categories") is not None
        else gstate.get("selected_categories")
        or []
    )
    selected_subs = dict(
        sg_cfg.get("selected_subcategories")
        if sg_cfg.get("selected_subcategories") is not None
        else gstate.get("selected_subcategories")
        or {}
    )
    force_level = bool(
        sg_cfg.get("force_nsfw_level", gstate.get("force_nsfw_level", True))
    )
    log(
        f"scene guidance rating={rating} cats={selected_cats or 'ALL'} "
        f"subs={sum(len(v) for v in selected_subs.values())} forced_palette=on"
    )

    from prompt_factory.scene.taxonomy import apply_assignment_to_mutable

    used_ff: set[str] = set()
    used_al: set[str] = set()
    # Anti-repeat pressure. Seeded with the scenes ALREADY on the cards so
    # pressing Evolve again produces new material instead of re-rolling the
    # same ideas; then grows with each job written this pass.
    prev_scenes: list[str] = [
        str(j.get("scene") or "").strip() for j in jobs if str(j.get("scene") or "").strip()
    ][-6:]
    # Cross-round variety: earlier rounds' scenes are avoided too, so a chained
    # evolve-all can't reproduce a previous round (the round-1 == round-0 bug).
    if avoid_scenes_seed:
        prev_scenes = ([s for s in avoid_scenes_seed if s][-8:] + prev_scenes)[-12:]
    if prev_scenes:
        log(f"avoiding {len(prev_scenes)} scene(s) from these + earlier rounds")

    # Cancel must be honoured DURING evolve too — otherwise "Cancel" sits dead
    # while the LLM grinds through every remaining job card.
    try:
        from prompt_factory.gen_progress import BOARD as _EV_BOARD
    except Exception:
        _EV_BOARD = None  # type: ignore
    # …but a STALE flag from a previous run's Cancel (only begin() clears it)
    # must not insta-kill a standalone Evolve: with no run in flight, any
    # set cancel flag is leftover — clear it. A live mid-run cancel (evolve-
    # between-rounds) still breaks the loop below as intended.
    if _EV_BOARD is not None:
        try:
            if not _EV_BOARD.is_running() and _EV_BOARD.cancel_requested():
                _EV_BOARD.clear_cancel()
                log("cleared stale cancel flag left by a previous run's Cancel")
        except Exception:
            pass

    # Load the brain BEFORE the first card, not with it. Otherwise the first
    # card pays the whole cold-load time (minutes, for a 35B model), times out,
    # and silently keeps its old prompt — "everything transmuted except j01".
    _call_timeout = float(llm.get("timeout", 120) or 120)
    _warm = preload_model(
        llm.get("base_url", "http://127.0.0.1:11434/v1"),
        llm.get("model", "local"),
        timeout=float(llm.get("preload_timeout", 900) or 900),
    )
    if _warm["ok"]:
        log(f"brain ready in {_warm['seconds']}s — every card now starts warm")
    else:
        log(f"could not pre-load the brain ({_warm['error']}) — the first card may be slow")

    for ji, job in enumerate(jobs):
        if _EV_BOARD is not None and _EV_BOARD.cancel_requested():
            log(f"evolve cancelled by user at job {ji + 1}/{len(jobs)}")
            break
        job_id = str(job.get("id") or f"j{ji + 1:02d}")
        job["id"] = job_id
        log(f"—— evolve {job_id} ({ji + 1}/{len(jobs)}) ——")
        cur = MutableFields.from_dict(job.get("mutable"))
        # Per-job seed + index so assignments rotate across selected subcats.
        # variety_salt (round number) makes each round's j01 draw a DIFFERENT
        # guidance seed — otherwise a chained round reproduces its parent.
        job_seed = hash((job_id, rating, str(selected_cats), ji, variety_salt)) & 0xFFFFFFFF
        guidance = build_llm_guidance(
            rating=rating,
            selected_categories=selected_cats or None,
            selected_subcategories=selected_subs or None,
            seed=job_seed,
            job_index=ji,
            force_all_selected=True,
        )
        # Scene-guidance CHECKBOXES drive the Illustrious tag palette only.
        # Anima (natural-language) evolves freestyle: Qwen invents each scene,
        # no forced REQUIRED assignment from the checkbox panel.
        _prof_now = str(
            (cfg.get("generation") or {}).get("image_profile")
            or (cfg.get("generation") or {}).get("profile")
            or ""
        ).lower()
        _checkbox_palette = _prof_now not in ("anima", "qwen", "qwen-image")
        required = (guidance.get("required_assignment") or {}) if _checkbox_palette else {}
        # The Mountain "keep my outfit on N% of jobs": those jobs get NO alternate outfit and keep the Master's clothes.
        import random as _random

        try:
            _pct = float(sg_cfg.get("default_outfit_pct", gstate.get("default_outfit_pct", 25)))
        except (TypeError, ValueError):
            _pct = 25.0
        keep_default_outfit = _random.random() * 100.0 < max(0.0, min(100.0, _pct))
        if keep_default_outfit:
            required = {k: v for k, v in required.items() if k != "outfit"}
            log(f"{job_id} keeps the Master outfit ({_pct:g}% of jobs do)")
        if required:
            # Force diversity BEFORE LLM so towel/bedroom collapse is impossible
            forced = apply_assignment_to_mutable(cur.as_dict(), required, as_tags=True)
            cur = MutableFields.from_dict(forced)
            log(
                f"{job_id} forced palette: "
                + ", ".join(f"{k}={v}" for k, v in required.items())
            )
        else:
            log(f"{job_id} anima freestyle: no checkbox palette (rating={rating})")

        # NSFW: put FFrince embeddings first in LLM candidate list
        # Skip for Anima — SDXL embeds crash Anima dual TE (qwen+t5xxl)
        gen_cfg = cfg.get("generation") or {}
        evolve_ckpt = str(gen_cfg.get("checkpoint") or "")
        evolve_profile = str(
            gen_cfg.get("image_profile") or gen_cfg.get("profile") or ""
        ).lower()
        evolve_is_anima = (
            evolve_profile == "anima"
            or "anima" in evolve_ckpt.lower().replace("\\", "/")
        )
        job_candidates = list(candidates)
        if (
            not evolve_is_anima
            and (
                rating in ("nsfw", "both")
                or (cur.nsfw_level or "").lower() == "nsfw"
            )
        ):
            ff_cands = ffrince_candidates_for_llm(
                cfg, mutable=cur.as_dict(), limit=10
            )
            # de-dupe by name
            seen = {str(c.get("name") or "").lower() for c in ff_cands}
            rest = [
                c
                for c in job_candidates
                if str(c.get("name") or "").lower() not in seen
            ]
            job_candidates = ff_cands + rest
        try:
            # Allow LLM to rewrite all scene fields (polish tags) while REQUIRED is set
            max_ch = int(llm.get("max_category_changes", 3))
            if required:
                max_ch = max(max_ch, 8)
            prefer_emb = (
                "none — Anima cannot use SDXL embeddings"
                if evolve_is_anima
                else "FFrince NSFW concept embeddings for matching actions"
            )
            if use_master:
                # Full-prompt path: locked master → per-job positive only (never writes master)
                log(f"{job_id} calling Gemma (locked master → job positive only)…")
                # Each job must avoid its OWN current scene too — otherwise a job
                # not in the rolling last-6 window (esp. j01) just regenerates
                # what it already had ("first prompt not transmuting").
                own_scene = str(job.get("scene") or "").strip()
                job_avoid = (prev_scenes + ([own_scene] if own_scene else [])) or None
                obj = evolve_full_prompt_from_master(
                    base_url=llm.get("base_url", "http://127.0.0.1:8080/v1"),
                    model=llm.get("model", "local"),
                    master_prompt=master,
                    required_assignment=required,
                    rating=rating,
                    profile=evolve_profile or "anima",
                    job_id=job_id,
                    job_index=ji,
                    scene_guidance=guidance if _checkbox_palette else None,
                    extra_instruction=extra or None,
                    sampling=sampling,
                    avoid_scenes=job_avoid,
                    timeout=_call_timeout,
                    keep_default_outfit=keep_default_outfit,
                    about=about,
                    required_tags=required_tags,
                    strip_phrases=strip_phrases,
                )
                if isinstance(obj, dict) and obj.get("scene"):
                    prev_scenes.append(str(obj["scene"]))
                    # persist so the NEXT Evolve press knows to avoid it
                    job["scene"] = str(obj["scene"])
                # Strip any accidental master-like keys from LLM JSON
                if isinstance(obj, dict):
                    obj.pop("master", None)
                    obj.pop("master_prompt", None)
                    obj.pop("MASTER", None)
                positive = str(obj.get("positive") or obj.get("prompt") or "").strip()
                if not positive:
                    raise ValueError("LLM returned empty positive")
                llm_neg = str(obj.get("negative") or "").strip()
                # Master negative always wins / is required for anti-underage
                if master_neg:
                    negative = master_neg
                    if llm_neg and llm_neg.lower() not in master_neg.lower():
                        # Append non-overlapping LLM quality negs after master
                        negative = master_neg.rstrip(", ") + ", " + llm_neg
                else:
                    negative = llm_neg
                # Fill Comfy-bound job text fields ONLY — never master_prompt.txt
                job["positive"] = positive
                job["positive_override"] = positive
                if negative:
                    job["negative"] = negative
                    job["negative_override"] = negative
                else:
                    job.pop("negative_override", None)
                # Keep mutable in sync for job card headers / FFrince hints
                mut = mutable_from_llm(obj, cur).as_dict()
                # The writer may have swapped a clashing outfit for one that fits the place: the card shows that one.
                req_used = dict(required)
                if (not keep_default_outfit and req_used.get("outfit") and isinstance(obj, dict)
                        and str(obj.get("outfit") or "").strip()):
                    req_used["outfit"] = str(obj["outfit"]).strip()
                mut = apply_assignment_to_mutable(mut, req_used, as_tags=True)
                mut = apply_rating_to_mutable(mut, rating, force=force_level)
                if keep_default_outfit:
                    mut["outfit"] = "master_default"  # card header: this job wears the Master's own outfit
                job["mutable"] = mut
                job["ai_extras"] = []  # full prompt is self-contained
                job["scene_guidance_used"] = {
                    "rating": rating,
                    "hints": (guidance.get("flat_hints") or [])[:24],
                    "required_assignment": required,
                    "from_master": True,
                    "master_locked": True,
                }
                # Drop stale failure spam from earlier runs
                job["warnings"] = [
                    f"job positive from locked master ({len(positive)} chars)"
                ]
                ok += 1
                log(f"evolved {job_id} job positive only ({len(positive)} chars; master locked)")
                continue

            obj = edit_mutable_fields(
                base_url=llm.get("base_url", "http://127.0.0.1:8080/v1"),
                model=llm.get("model", "local"),
                current=cur,
                candidates=job_candidates,
                policy={
                    "nsfw_mode": rating if rating != "both" else cur.nsfw_level,
                    "rating_mode": rating,
                    "prefer_embeddings": prefer_emb,
                    "required_assignment": required,
                    "diversity": "each job uses a different location/action/outfit/pose",
                },
                sampling=sampling,
                max_changes=max_ch,
                scene_guidance=guidance,
                extra_instruction=extra or None,
                timeout=_call_timeout,
            )
            mut = mutable_from_llm(obj, cur).as_dict()
            # Re-apply assignment so LLM cannot drop required palette choices
            mut = apply_assignment_to_mutable(mut, required, as_tags=True)
            mut = apply_rating_to_mutable(mut, rating, force=force_level)
            job["mutable"] = mut
            job["scene_guidance_used"] = {
                "rating": rating,
                "hints": (guidance.get("flat_hints") or [])[:24],
                "required_assignment": required,
            }
            max_emb_evolve = 0 if evolve_is_anima else int(
                (cfg.get("ai_limits") or {}).get("max_embeddings", 1)
            )
            extras, warns = resolve_ai_extras_from_llm(
                conn,
                obj,
                max_loras=int((cfg.get("ai_limits") or {}).get("max_loras", 2)),
                max_embeddings=max_emb_evolve,
            )
            action_hints = [
                h
                for h in (guidance.get("flat_hints") or [])
                if "action" in str(h).lower() or "pose" in str(h).lower()
            ]
            if evolve_is_anima:
                extras = [
                    e
                    for e in extras
                    if (e.kind or "").lower() not in ("embedding", "embed", "ti")
                ]
                warns.append("anima evolve: skipped FFrince/SDXL embeddings")
            else:
                extras, ff_notes = inject_ffrince_for_nsfw(
                    cfg,
                    extras,
                    mut,
                    rating_mode=rating,
                    scene_hints=action_hints,
                    conn=conn,
                    max_action_loras=1,
                    checkpoint=evolve_ckpt or None,
                    used_embeddings=used_ff,
                    used_loras=used_al,
                )
                warns.extend(ff_notes)
            job["ai_extras"] = [
                {
                    "kind": e.kind,
                    "rel_path": e.rel_path,
                    "weight": e.weight,
                    "name": e.name,
                    **({"triggers": e.triggers} if e.triggers else {}),
                }
                for e in extras
            ]
            if warns:
                job.setdefault("warnings", []).extend(warns)
            ok += 1
            log(f"evolved {job_id}")
        except Exception as exc:  # noqa: BLE001
            fail += 1
            failed_ids.append(job_id)
            job.setdefault("warnings", []).append(f"llm_edit_failed: {exc}")
            log(f"evolve FAIL {job_id}: {exc}")

    # Write evolved JOBS only (jobs.yaml). Master prompt files are never touched.
    save_jobs(jobs_path, jobs + rest_jobs)
    log(
        f"evolve done ok={ok} fail={fail} of {len(jobs)} "
        f"(wrote jobs only; master remains locked)"
    )
    if failed_ids:
        # A failed card silently keeps its OLD prompt. Left as a count in a
        # log nobody reads, that looks like "it only transmuted some of them"
        # with no clue which. Name them.
        log(f"!! NOT TRANSMUTED: {', '.join(failed_ids)} — these kept their old "
            f"prompt. Press Transmute again to retry just the misses.")
    return jobs


def run_rounds(
    cfg: dict[str, Any],
    *,
    jobs_path: str | Path,
    start_round: int = 0,
    num_rounds: int = 1,
    run_id: str | None = None,
    dry_run: bool = False,
    evolve_between: bool | None = None,
    checkpoint: str | None = None,
    batch_name: str | None = None,
    extra_lora_names: list[str] | None = None,
    image_profile: str | None = None,
    character_name: str | None = None,
    progress: Callable[[str], None] | None = None,
    resume: bool = True,
) -> list[RoundReport]:
    """
    Run multiple full generation sets.

    Each round = jobs_per_round × images_per_job (e.g. 4 jobs × 2 images).
    ``num_rounds=2`` → that set twice → total 4×2×2 images under
    ``outputs/{run_id}/r00`` then ``r01``.

    When ``evolve_between`` is True, Gemma rewrites job prompts at the
    **start of every round after the first** (after round N finishes, evolve,
    then start round N+1). Round 0 uses whatever is already in jobs.yaml.
    """
    log = progress or (lambda m: None)
    llm = cfg.get("llm") or {}
    if evolve_between is None:
        evolve_between = bool(llm.get("auto_evolve_between_rounds", True))

    from datetime import datetime

    num_rounds = max(1, int(num_rounds))
    start_round = int(start_round)
    n_jobs = max(1, min(int((cfg.get("batch") or {}).get("jobs_per_round", 10)), 64))
    n_imgs = max(1, min(int((cfg.get("batch") or {}).get("images_per_job", 4)), 32))
    per_round = n_jobs * n_imgs
    total = per_round * num_rounds

    run_id = run_id or _new_run_id()
    reports: list[RoundReport] = []

    log(
        f"===== MULTI-ROUND PLAN ===== "
        f"{n_jobs} jobs × {n_imgs} images × {num_rounds} rounds "
        f"= {total} total · evolve_between={bool(evolve_between)} · run={run_id}"
    )

    try:
        from prompt_factory.gen_progress import BOARD as _BOARD
    except Exception:
        _BOARD = None  # type: ignore

    def _evolve_for_next_round(round_just_finished: int, next_round: int) -> None:
        log(
            f"===== EVOLVE (Gemma) between r{round_just_finished:02d} → r{next_round:02d} "
            f"({n_jobs} job prompts) ====="
        )
        if _BOARD is not None:
            try:
                _BOARD.set_phase(
                    "evolve",
                    f"Evolving job prompts for round {next_round}…",
                )
            except Exception:
                try:
                    _BOARD.log(f"evolve for round {next_round}…")
                except Exception:
                    pass
        # Free Comfy VRAM before loading LLM if possible
        try:
            if not dry_run:
                ComfyClient(
                    cfg["paths"].get("comfy_url", "http://127.0.0.1:8188")
                ).free_memory(True)
        except Exception:
            pass
        master = None
        master_neg = None
        extra = None
        try:
            root = Path(cfg.get("_root") or ".")
            mp = root / "data" / "master_prompt.txt"
            if mp.is_file():
                master = mp.read_text(encoding="utf-8").strip() or None
            mnp = root / "data" / "master_negative.txt"
            if mnp.is_file():
                master_neg = mnp.read_text(encoding="utf-8").strip() or None
            ep = root / "data" / "evolve_extra.txt"
            if ep.is_file():
                extra = ep.read_text(encoding="utf-8").strip() or None
        except Exception:
            master = None
            master_neg = None
            extra = None
        evolve_jobs_with_llm(
            cfg,
            jobs_path,
            ensure_server=True,
            progress=progress,
            master_prompt=master,
            master_negative=master_neg,
            jobs_count=n_jobs,
            extra_instruction=extra,
        )
        log(f"evolve done — jobs.yaml ready for round {next_round}")

    # Round tab files live next to the jobs file (data/jobs.yaml →
    # data/rounds/round_XX.yaml; a queue SNAPSHOT dir mirrors that layout, so
    # snapshotted runs read their own frozen tabs).
    _jobs_dir = Path(jobs_path).resolve().parent

    def _round_tab(idx: int) -> Path:
        return _jobs_dir / "rounds" / f"round_{idx:02d}.yaml"

    for i in range(num_rounds):
        # Cancel stops the WHOLE run, not just the round in flight.
        if _BOARD is not None and _BOARD.cancel_requested():
            log(f"cancelled by user — stopping before round {start_round + i}")
            break
        rnum = start_round + i
        # Round tabs: a pre-evolved round file FREEZES this round's prompts —
        # what you saw in the tab is exactly what renders. Live evolve only
        # happens as a fallback when no tab was prepared.
        round_path = _round_tab(i)
        use_jobs_path = jobs_path
        if i > 0 and Path(round_path).is_file():
            use_jobs_path = round_path
            log(f"round {rnum}: using transmuted tab {Path(round_path).name} (frozen)")
        elif evolve_between and i > 0:
            log(f"round {rnum}: no transmuted tab — live transmute fallback")
            _evolve_for_next_round(start_round + i - 1, rnum)
            if _BOARD is not None and _BOARD.cancel_requested():
                log("cancelled by user during evolve — stopping run")
                break

        log(
            f"===== ROUND {rnum} ({i + 1}/{num_rounds}) · "
            f"{n_jobs}×{n_imgs} = {per_round} images ====="
        )
        if _BOARD is not None:
            try:
                _BOARD.set_round(rnum, i)
            except Exception:
                pass

        rep = run_round(
            cfg,
            jobs_path=use_jobs_path,
            round_num=rnum,
            round_index=i,
            run_id=run_id,
            dry_run=dry_run,
            resume=resume,
            checkpoint=checkpoint,
            batch_name=batch_name,
            extra_lora_names=extra_lora_names,
            image_profile=image_profile,
            character_name=character_name,
            progress=progress,
        )
        # Auto-retry: failed slots get ONE more attempt before the round is
        # accepted (resume=True regenerates only the missing images). A user
        # cancel is respected — no retry after a deliberate stop.
        if (
            rep.failed
            and not dry_run
            and not (_BOARD is not None and _BOARD.cancel_requested())
        ):
            log(
                f"round {rnum}: {rep.failed} image(s) failed — auto-retrying the "
                f"missing slots once"
            )
            rep2 = run_round(
                cfg,
                jobs_path=use_jobs_path,
                round_num=rnum,
                round_index=i,
                run_id=run_id,
                dry_run=dry_run,
                resume=True,
                checkpoint=checkpoint,
                batch_name=batch_name,
                extra_lora_names=extra_lora_names,
                image_profile=image_profile,
                character_name=character_name,
                progress=progress,
            )
            log(
                f"round {rnum} retry: recovered {rep2.generated}, "
                f"still failed {rep2.failed}"
            )
            rep.generated += rep2.generated
            rep.failed = rep2.failed
            rep.images.extend(rep2.images)
        reports.append(rep)
        log(
            f"===== ROUND {rnum} done: gen={rep.generated} skip={rep.skipped} "
            f"fail={rep.failed} ====="
        )
        if _BOARD is not None and _BOARD.cancel_requested():
            log("cancelled by user — no further rounds")
            break

    return reports
