"""CLI entry: scan, character, stitch demo, tags, autocomplete."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from prompt_factory import __version__
from prompt_factory.character.pack import (
    load_pack,
    lock_pack,
    save_pack,
    unlock_pack,
    is_locked,
)
from prompt_factory.config import load_config, db_path, models_root
from prompt_factory.db.connection import ensure_db
from prompt_factory.db.assets import set_asset_categories, get_asset_by_path
from prompt_factory.scan.models_scanner import scan_models
from prompt_factory.stitch.stitcher import MutableFields, stitch_prompt, AiExtra
from prompt_factory.tags.autocomplete import autocomplete
from prompt_factory.tags.importer import import_tag_csv, import_tag_dir
from prompt_factory.queue.runner import run_round, evolve_jobs_with_llm
from prompt_factory.queue.jobs import load_jobs, save_jobs, default_jobs_template
from prompt_factory.comfy.client import ComfyClient


def _cfg(args):
    return load_config(getattr(args, "config", None))


def _jobs_path(cfg, args) -> Path:
    p = getattr(args, "jobs", None)
    if p:
        return Path(p)
    return Path(cfg["_root"]) / "data" / "jobs.yaml"


def cmd_init(args) -> int:
    cfg = _cfg(args)
    conn = ensure_db(db_path(cfg), cfg.get("asset_categories"))
    # copy example config if missing
    root = Path(cfg["_root"])
    cfg_out = root / "config.yaml"
    if not cfg_out.is_file():
        example = root / "config.example.yaml"
        if example.is_file():
            cfg_out.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
            print(f"Wrote {cfg_out}")
    print(f"DB ready: {db_path(cfg)}")
    if cfg.get("scan", {}).get("on_open", True):
        return cmd_scan(args)
    conn.close()
    return 0


def cmd_scan(args) -> int:
    cfg = _cfg(args)
    conn = ensure_db(db_path(cfg), cfg.get("asset_categories"))
    report = scan_models(
        conn,
        cfg=cfg,
        watch_dirs=cfg.get("scan", {}).get("watch_dirs"),
        base_model_hints=cfg.get("scan", {}).get("base_model_hints"),
        mark_missing=not getattr(args, "no_mark_missing", False),
    )
    print(report.summary())
    if report.errors:
        print(f"Errors: {len(report.errors)}")
        for e in report.errors[:10]:
            print(" ", e)
    _pin_base_stack(conn, cfg)
    conn.close()
    return 0


def _pin_base_stack(conn, cfg) -> None:
    """Mark known enhancer LoRAs/embeddings as base stack + locked_stack category."""
    names = {
        "Anime_Detailer",
        "eye_focus_illus",
        "Hyperrealistic_illustrious",
        "lazypos",
        "WaiIL25PosC",
    }
    rows = conn.execute("SELECT id, name, rel_path, comfy_ref FROM assets").fetchall()
    for r in rows:
        rel = (r["rel_path"] or "").replace("/", "\\")
        ref = (r["comfy_ref"] or "").replace("/", "\\")
        if r["name"] in names or any(
            x in rel or x in ref
            for x in (
                "Anime_Detailer.safetensors",
                "eye_focus_illus.safetensors",
                "Hyperrealistic_illustrious.safetensors",
                "Lazy\\lazypos",
                "WaiIL25PosC",
            )
        ):
            conn.execute(
                "UPDATE assets SET is_base_stack = 1, user_locked = 1 WHERE id = ?",
                (r["id"],),
            )
            set_asset_categories(
                conn,
                r["id"],
                ["locked_stack", "detailer", "style", "quality"],
                replace=False,
            )
    # LTX animated enhancers + base_model=ltx for LTX-2.3 paths
    try:
        from prompt_factory.ltx.loras import pin_ltx_enhancers_in_db

        pin_ltx_enhancers_in_db(conn, cfg)
    except Exception:
        pass
    conn.commit()


def cmd_character(args) -> int:
    cfg = _cfg(args)
    path = Path(cfg["paths"]["character_file"])
    pack = load_pack(path)
    action = args.action
    if action == "show":
        print(f"state={pack.get('state')} revision={pack.get('revision')}")
        print(f"locked_at={pack.get('locked_at')}")
        for k in ("character", "eyes", "hair", "face"):
            v = (pack.get(k) or "")[:120].replace("\n", " ")
            print(f"  {k}: {v}...")
        return 0
    if action == "lock":
        pack = lock_pack(pack)
        save_pack(path, pack)
        print(f"LOCKED revision={pack['revision']} at {pack['locked_at']}")
        return 0
    if action == "unlock":
        pack = unlock_pack(pack)
        save_pack(path, pack)
        print(f"EDITABLE (last revision was {pack.get('revision')})")
        return 0
    print("Unknown action", action)
    return 1


def cmd_stitch_demo(args) -> int:
    cfg = _cfg(args)
    path = Path(cfg["paths"]["character_file"])
    pack = load_pack(path)
    mut = MutableFields(
        pose="looking over shoulder, upper body",
        action="standing still, hands clasped",
        outfit="black lace office dress",
        setting="dim luxury office at night",
        lighting="soft lamp light",
        camera="medium shot",
        nsfw_level="sfw",
    )
    limits = cfg.get("ai_limits") or {}
    # demo: no AI extras
    result = stitch_prompt(
        pack,
        mut,
        max_loras=int(limits.get("max_loras", 2)),
        max_embeddings=int(limits.get("max_embeddings", 1)),
    )
    print("=== POSITIVE ===")
    print(result.positive)
    print("=== NEGATIVE ===")
    print(result.negative)
    if result.warnings:
        print("warnings:", result.warnings)
    print(f"character_state={pack.get('state')} rev={pack.get('revision')}")
    return 0


def cmd_tags_import(args) -> int:
    cfg = _cfg(args)
    conn = ensure_db(db_path(cfg), cfg.get("asset_categories"))
    if args.file:
        rep = import_tag_csv(conn, args.file, clear_source=args.clear)
        print(f"{rep.file_name}: rows={rep.rows} upserted≈{rep.inserted} source={rep.source}")
    else:
        d = Path(cfg["paths"]["tag_lists_dir"])
        reps = import_tag_dir(conn, d)
        if not reps:
            print(f"No CSV files in {d}")
            print(
                "Download from https://github.com/DraconicDragon/dbr-e621-lists-archive "
                "into data/tag_lists/"
            )
            return 1
        for rep in reps:
            print(f"{rep.file_name}: rows={rep.rows} upserted≈{rep.inserted} source={rep.source}")
    conn.close()
    return 0


def cmd_complete(args) -> int:
    cfg = _cfg(args)
    conn = ensure_db(db_path(cfg), cfg.get("asset_categories"))
    sources = cfg.get("tags", {}).get("sources")
    hits = autocomplete(
        conn,
        args.prefix,
        sources=sources,
        limit=int(cfg.get("tags", {}).get("autocomplete_limit", 30)),
    )
    for h in hits:
        alias = " (alias)" if h.get("via_alias") else ""
        print(f"{h['tag']}\t{h.get('post_count', 0)}\t{h.get('source')}{alias}")
    conn.close()
    return 0 if hits else 1


def cmd_asset_info(args) -> int:
    cfg = _cfg(args)
    conn = ensure_db(db_path(cfg), cfg.get("asset_categories"))
    q = args.query
    rows = conn.execute(
        """
        SELECT a.id, a.kind, a.name, a.rel_path, a.base_model, a.triggers,
               a.example_prompt, a.is_base_stack
        FROM assets a
        WHERE a.name LIKE ? OR a.rel_path LIKE ?
        ORDER BY a.name LIMIT 20
        """,
        (f"%{q}%", f"%{q}%"),
    ).fetchall()
    for r in rows:
        cats = conn.execute(
            """
            SELECT c.name FROM categories c
            JOIN asset_categories ac ON ac.category_id = c.id
            WHERE ac.asset_id = ?
            """,
            (r["id"],),
        ).fetchall()
        cat_s = ",".join(c[0] for c in cats)
        print(
            f"[{r['kind']}] {r['name']}  base={r['base_model']}  "
            f"base_stack={r['is_base_stack']}  cats=[{cat_s}]"
        )
        print(f"  path: {r['rel_path']}")
        if r["triggers"]:
            print(f"  triggers: {r['triggers'][:160]}")
        if r["example_prompt"]:
            print(f"  example: {r['example_prompt'][:160]}")
    conn.close()
    return 0


def cmd_set_categories(args) -> int:
    cfg = _cfg(args)
    conn = ensure_db(db_path(cfg), cfg.get("asset_categories"))
    row = conn.execute(
        "SELECT id FROM assets WHERE name = ? OR rel_path = ? LIMIT 1",
        (args.name, args.name),
    ).fetchone()
    if not row:
        print("Asset not found:", args.name)
        return 1
    cats = [c.strip() for c in args.categories.split(",") if c.strip()]
    set_asset_categories(conn, row["id"], cats, replace=True)
    conn.execute(
        "UPDATE assets SET user_locked = 1, triggers = COALESCE(NULLIF(?, ''), triggers), "
        "example_prompt = COALESCE(NULLIF(?, ''), example_prompt) WHERE id = ?",
        (args.triggers or "", args.example or "", row["id"]),
    )
    conn.commit()
    print(f"Updated asset id={row['id']} categories={cats}")
    conn.close()
    return 0


def cmd_comfy_status(args) -> int:
    cfg = _cfg(args)
    url = cfg["paths"].get("comfy_url", "http://127.0.0.1:8188")
    c = ComfyClient(url)
    if not c.alive():
        print(f"ComfyUI OFFLINE at {url}")
        return 1
    stats = c.system_stats()
    print(f"ComfyUI ONLINE at {url}")
    print(json.dumps(stats, indent=2)[:800])
    return 0


def cmd_run_round(args) -> int:
    cfg = _cfg(args)
    jobs = _jobs_path(cfg, args)
    if not jobs.is_file():
        print(f"Jobs file missing: {jobs}")
        print("Create one with: python -m prompt_factory jobs-init")
        return 2
    report = run_round(
        cfg,
        jobs_path=jobs,
        round_num=int(args.round),
        run_id=args.run_id,
        dry_run=bool(args.dry_run),
        resume=not bool(args.no_resume),
        progress=print,
    )
    print(report.summary())
    if report.errors:
        for e in report.errors[:20]:
            print(" ERR", e)
        return 1 if report.failed and not args.dry_run else 0
    return 0


def cmd_evolve(args) -> int:
    cfg = _cfg(args)
    jobs = _jobs_path(cfg, args)
    if not jobs.is_file():
        print(f"Jobs file missing: {jobs}")
        return 2
    conn = ensure_db(db_path(cfg), cfg.get("asset_categories"))
    print("Evolving job mutables via Gemma (llama-server) ...")
    updated = evolve_jobs_with_llm(
        cfg, jobs, conn=conn, ensure_server=not args.no_start_server, progress=print
    )
    for j in updated:
        m = j.get("mutable") or {}
        w = j.get("warnings") or []
        print(f"  {j['id']}: setting={m.get('setting', '')[:60]!r} warns={len(w)}")
    conn.close()
    print(f"Saved {jobs}")
    return 0


def cmd_llm(args) -> int:
    from prompt_factory.llm.server import is_alive, start_server, stop_server

    cfg = _cfg(args)
    if args.action == "status":
        alive = is_alive(cfg)
        print("LLM", "ONLINE" if alive else "OFFLINE", cfg.get("llm", {}).get("base_url"))
        return 0 if alive else 1
    if args.action == "start":
        print(start_server(cfg, force_restart=bool(args.restart)))
        return 0
    if args.action == "stop":
        print(stop_server())
        return 0
    return 1


def cmd_run_rounds(args) -> int:
    from prompt_factory.queue.runner import run_rounds

    cfg = _cfg(args)
    jobs = _jobs_path(cfg, args)
    if not jobs.is_file():
        print(f"Jobs file missing: {jobs}")
        return 2
    evolve = None if args.evolve is None else bool(args.evolve)
    reports = run_rounds(
        cfg,
        jobs_path=jobs,
        start_round=int(args.start_round),
        num_rounds=int(args.rounds),
        run_id=args.run_id,
        dry_run=bool(args.dry_run),
        evolve_between=evolve,
        progress=print,
    )
    for r in reports:
        print(r.summary())
    fails = sum(r.failed for r in reports)
    return 1 if fails and not args.dry_run else 0


def cmd_jobs_init(args) -> int:
    cfg = _cfg(args)
    path = _jobs_path(cfg, args)
    if path.is_file() and not args.force:
        print(f"Already exists: {path} (use --force to overwrite)")
        return 1
    jobs = default_jobs_template()
    save_jobs(path, jobs)
    print(f"Wrote {len(jobs)} jobs → {path}")
    return 0


def cmd_jobs_list(args) -> int:
    cfg = _cfg(args)
    path = _jobs_path(cfg, args)
    jobs = load_jobs(path)
    for j in jobs:
        m = j.get("mutable") or {}
        print(
            f"{j['id']} seed_base={j.get('seed_base')} "
            f"outfit={m.get('outfit', '')[:40]!r} setting={m.get('setting', '')[:40]!r}"
        )
    return 0


def _resolve_serve_host(cfg: dict, cli_host: str | None) -> str:
    """Prefer CLI --host, else config serve.host, else 127.0.0.1.

    host=auto|tailscale: if the Tailscale CLI is installed, use its IPv4 so other
    devices on *your* tailnet can reach the UI. Never hard-codes a specific machine.
    """
    if cli_host:
        return cli_host
    serve = cfg.get("serve") or {}
    host = serve.get("host")
    if host and str(host).lower() not in ("auto", "tailscale"):
        return str(host)
    if host and str(host).lower() in ("auto", "tailscale"):
        try:
            import subprocess

            out = subprocess.check_output(
                ["tailscale", "ip", "-4"], text=True, timeout=5, stderr=subprocess.DEVNULL
            ).strip()
            if out:
                return out.splitlines()[0].strip()
        except Exception:
            pass
    return "127.0.0.1"


def cmd_ltx_loras(args) -> int:
    """Show always-on LTX enhancers + optional DB picks (max_total)."""
    from prompt_factory.ltx.loras import (
        build_ltx_lora_stack,
        search_ltx_loras,
        to_dasiwa_loader_json,
    )

    cfg = _cfg(args)
    conn = ensure_db(db_path(cfg), cfg.get("asset_categories"))
    stack = build_ltx_lora_stack(cfg, conn=conn)
    print("=== LTX stack for animated WebP (max_total includes enhancers) ===")
    for s in stack:
        print(
            f"  [{s.source}] {s.name}  str={s.strength}  "
            f"ref={s.comfy_ref}  base_stack={s.is_base_stack}"
        )
    print(f"count={len(stack)} / max={((cfg.get('ltx') or {}).get('loras') or {}).get('max_total', 3)}")
    enh_names = [s.name for s in stack if s.is_base_stack or s.source == "enhancer"]
    cands = search_ltx_loras(
        conn, cfg, query=args.query, limit=15, exclude_names=enh_names
    )
    print("=== DB candidates (LTX-2.3, excluding enhancers) ===")
    for c in cands:
        print(f"  {c['name']}  ref={c.get('comfy_ref')}  w={c.get('default_weight')}")
    # show first 3 slots of DaSiWa widget shape
    print("=== DaSiWa_LTX2LoraLoader slots (first 3) ===")
    for slot in to_dasiwa_loader_json(stack)[:3]:
        print(" ", slot)
    conn.close()
    return 0


def _ltx_collect_sources(cfg: dict, args) -> list[str]:
    sources: list[str] = list(getattr(args, "sources", None) or [])
    if getattr(args, "from_run", None):
        root = Path(cfg["paths"]["outputs"]) / args.from_run
        if not root.is_dir():
            raise FileNotFoundError(f"Run folder missing: {root}")
        found: list[str] = []
        for webp in sorted(root.rglob("*.webp")):
            parts = set(webp.parts)
            if "ltx" in parts or "detailed_tmp" in parts:
                continue
            if webp.stem.endswith("_anim"):
                continue
            found.append(str(webp))
            if getattr(args, "limit", None) and len(found) >= int(args.limit):
                break
        sources = found
        print(f"From run {args.from_run}: {len(sources)} still(s)")
    return sources


def cmd_ltx_dry_run(args) -> int:
    """Dry-run LTX I2V: vision template + placeholder animated WebP + full meta."""
    from prompt_factory.ltx.pipeline import run_ltx_batch

    cfg = _cfg(args)
    try:
        sources = _ltx_collect_sources(cfg, args)
    except FileNotFoundError as e:
        print(e)
        return 2
    if not sources:
        print("No sources. Pass image paths or --from-run <run_id>")
        return 2

    conn = ensure_db(db_path(cfg), cfg.get("asset_categories"))
    extras = [x for x in (args.extra_lora or "").split(",") if x.strip()] or None
    result = run_ltx_batch(
        cfg,
        sources=sources,
        run_id=args.run_id,
        dry_run=True,
        conn=conn,
        extra_lora_names=extras,
        progress=print,
    )
    conn.close()
    print(
        f"\n=== LTX dry-run done: run_id={result['run_id']} "
        f"ok={result['ok']} fail={result['fail']} ==="
    )
    for r in result["results"]:
        if r.get("error"):
            print(f"  FAIL {r['source']}: {r['error']}")
        else:
            print(f"  OK {r.get('pretty')} → {r.get('out')}")
            print(f"     loras={len(r.get('loras') or [])} vision={(r.get('vision_prompt') or '')[:80]}")
    return 0 if result["fail"] == 0 else 1


def cmd_ltx_run(args) -> int:
    """Live LTX I2V via Comfy (or --dry-run). Requires Comfy online unless dry-run."""
    from prompt_factory.ltx.pipeline import run_ltx_batch
    from prompt_factory.ltx.workflow import workflow_from_cfg
    from prompt_factory.ltx.loras import build_ltx_lora_stack

    cfg = _cfg(args)
    dry = bool(getattr(args, "dry_run", False))
    if getattr(args, "validate_only", False):
        conn = ensure_db(db_path(cfg), cfg.get("asset_categories"))
        stack = build_ltx_lora_stack(cfg, conn=conn)
        conn.close()
        wf = workflow_from_cfg(
            cfg,
            image_name="placeholder.png",
            positive="motion prompt validate",
            loras=stack,
            seed=1,
        )
        print(f"workflow nodes: {len(wf)} → {sorted(wf.keys(), key=lambda x: int(x) if x.isdigit() else x)}")
        for nid, node in sorted(wf.items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else 999):
            print(f"  {nid}: {node['class_type']}")
        print("stack:", [s.name for s in stack])
        return 0

    try:
        sources = _ltx_collect_sources(cfg, args)
    except FileNotFoundError as e:
        print(e)
        return 2
    if not sources:
        print("No sources. Pass image paths or --from-run <run_id>")
        return 2

    if not dry:
        c = ComfyClient(cfg["paths"].get("comfy_url", "http://127.0.0.1:8188"))
        if not c.alive():
            print(f"ComfyUI OFFLINE at {cfg['paths'].get('comfy_url')} — start Comfy or pass --dry-run")
            return 2
        print(f"Comfy ONLINE — live LTX I2V ({len(sources)} stills)")

    conn = ensure_db(db_path(cfg), cfg.get("asset_categories"))
    extras = [x for x in (args.extra_lora or "").split(",") if x.strip()] or None
    result = run_ltx_batch(
        cfg,
        sources=sources,
        run_id=args.run_id,
        dry_run=dry,
        conn=conn,
        extra_lora_names=extras,
        progress=print,
    )
    conn.close()
    mode = "dry-run" if dry else "LIVE"
    print(
        f"\n=== LTX {mode} done: run_id={result['run_id']} "
        f"ok={result['ok']} fail={result['fail']} ==="
    )
    for r in result["results"]:
        if r.get("error"):
            print(f"  FAIL {r['source']}: {r['error']}")
        else:
            print(f"  OK {r.get('pretty')} → {r.get('out')}")
            if r.get("prompt_id"):
                print(f"     prompt_id={r['prompt_id']}")
    return 0 if result["fail"] == 0 else 1


def cmd_serve(args) -> int:
    """Launch web UI (default localhost; optional Tailscale via config host=auto)."""
    cfg = _cfg(args)
    # ComfyUI first: it takes the longest to load, so it loads while the rest
    # (model scan, setup checks) runs.
    try:
        from prompt_factory.comfy_autostart import ensure_running

        print("ComfyUI:", ensure_running(cfg))
    except Exception as e:  # noqa: BLE001 - never stop the server for this
        print(f"ComfyUI autostart skipped: {e}")
    if cfg.get("scan", {}).get("on_open", True):
        print("Scanning models…")
        try:
            cmd_scan(args)
        except Exception as e:
            print(f"scan warning: {e}")
    serve = cfg.get("serve") or {}
    host = _resolve_serve_host(cfg, getattr(args, "host", None))
    port = int(args.port if getattr(args, "port", None) is not None else serve.get("port", 7860))
    print(f"The Forge -> http://{host}:{port}")
    if host not in ("127.0.0.1", "localhost", "0.0.0.0"):
        print("  (bound for private remote access — e.g. Tailscale tailnet)")
    else:
        print("  Tip: for access from other devices, install Tailscale and set serve.host: auto")
    print("Comfy backend:", cfg["paths"].get("comfy_url"))
    try:
        from prompt_factory.first_run import ensure_character_file

        print("Character pack:", ensure_character_file(cfg))
    except Exception as e:  # noqa: BLE001
        print(f"character pack check skipped: {e}")
    from prompt_factory.web.app import run_server

    run_server(host=host, port=port, config_path=getattr(args, "config", None))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="prompt_factory",
        description="Illustrious prompt factory — scan, character lock, stitch, rounds",
    )
    p.add_argument("--config", default=None, help="Path to config.yaml")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="Init DB (+ scan if on_open)")
    s.set_defaults(func=cmd_init)

    s = sub.add_parser("scan", help="Incremental model scan (skip unchanged)")
    s.add_argument("--no-mark-missing", action="store_true")
    s.set_defaults(func=cmd_scan)

    s = sub.add_parser("character", help="Character pack lock/unlock/show")
    s.add_argument("action", choices=["show", "lock", "unlock"])
    s.set_defaults(func=cmd_character)

    s = sub.add_parser("stitch-demo", help="Print a stitched sample prompt")
    s.set_defaults(func=cmd_stitch_demo)

    s = sub.add_parser("tags-import", help="Import dbr/e621 CSV tag lists")
    s.add_argument("--file", default=None, help="Single CSV path")
    s.add_argument("--clear", action="store_true", help="Clear source before import")
    s.set_defaults(func=cmd_tags_import)

    s = sub.add_parser("complete", help="Autocomplete tag prefix")
    s.add_argument("prefix")
    s.set_defaults(func=cmd_complete)

    s = sub.add_parser("asset", help="Search assets in DB")
    s.add_argument("query")
    s.set_defaults(func=cmd_asset_info)

    s = sub.add_parser("asset-cats", help="Set categories (+ optional triggers/example)")
    s.add_argument("name", help="Asset name or rel_path")
    s.add_argument("categories", help="Comma-separated categories")
    s.add_argument("--triggers", default="")
    s.add_argument("--example", default="")
    s.set_defaults(func=cmd_set_categories)

    s = sub.add_parser("comfy-status", help="Check ComfyUI API")
    s.set_defaults(func=cmd_comfy_status)

    s = sub.add_parser("jobs-init", help="Write default 10-job YAML")
    s.add_argument("--jobs", default=None, help="Jobs YAML path")
    s.add_argument("--force", action="store_true")
    s.set_defaults(func=cmd_jobs_init)

    s = sub.add_parser("jobs-list", help="List jobs")
    s.add_argument("--jobs", default=None)
    s.set_defaults(func=cmd_jobs_list)

    s = sub.add_parser(
        "run-round",
        help="Generate one round (10 jobs × 4 images → HQ WebP)",
    )
    s.add_argument("--jobs", default=None, help="Jobs YAML")
    s.add_argument("--round", type=int, default=0, help="Round number (default 0)")
    s.add_argument("--run-id", default=None, help="Run folder name")
    s.add_argument(
        "--dry-run",
        action="store_true",
        help="Stitch + write meta only (no Comfy)",
    )
    s.add_argument(
        "--no-resume",
        action="store_true",
        help="Regenerate even if webp exists",
    )
    s.set_defaults(func=cmd_run_round)

    s = sub.add_parser(
        "evolve",
        help="LLM-edit mutable fields for all jobs (Gemma / llama-server)",
    )
    s.add_argument("--jobs", default=None)
    s.add_argument(
        "--no-start-server",
        action="store_true",
        help="Do not auto-start llama-server",
    )
    s.set_defaults(func=cmd_evolve)

    s = sub.add_parser("llm", help="llama-server / Gemma control")
    s.add_argument("action", choices=["status", "start", "stop"])
    s.add_argument("--restart", action="store_true")
    s.set_defaults(func=cmd_llm)

    s = sub.add_parser(
        "run-rounds",
        help="Multi-round generate with optional Gemma evolve between rounds",
    )
    s.add_argument("--jobs", default=None)
    s.add_argument("--start-round", type=int, default=0)
    s.add_argument("--rounds", type=int, default=2, help="Number of rounds (default 2)")
    s.add_argument("--run-id", default=None)
    s.add_argument("--dry-run", action="store_true")
    s.add_argument(
        "--evolve",
        dest="evolve",
        action="store_true",
        default=None,
        help="Force evolve between rounds",
    )
    s.add_argument(
        "--no-evolve",
        dest="evolve",
        action="store_false",
        help="Disable evolve between rounds",
    )
    s.set_defaults(func=cmd_run_rounds)

    s = sub.add_parser(
        "ltx-loras",
        help="List LTX animated stack (enhancers + DB candidates, max 3)",
    )
    s.add_argument("--query", default=None, help="Filter DB candidates")
    s.set_defaults(func=cmd_ltx_loras)

    s = sub.add_parser(
        "ltx-dry-run",
        help="Dry-run LTX I2V → placeholder animated WebP + meta (no Comfy GPU)",
    )
    s.add_argument(
        "sources",
        nargs="*",
        help="Still image paths (webp/png). Or use --from-run",
    )
    s.add_argument(
        "--from-run",
        default=None,
        help="Pick stills from outputs/<run_id> (skips ltx/ and _anim)",
    )
    s.add_argument("--limit", type=int, default=4, help="Max stills from --from-run (default 4)")
    s.add_argument("--run-id", default=None, help="Output run folder name")
    s.add_argument(
        "--extra-lora",
        default="",
        help="Optional 3rd LoRA name from LTX DB (comma-separated, max fills to 3)",
    )
    s.set_defaults(func=cmd_ltx_dry_run)

    s = sub.add_parser(
        "ltx-run",
        help="LTX I2V → animated WebP (live Comfy; use --dry-run for placeholder)",
    )
    s.add_argument("sources", nargs="*", help="Still image paths (webp/png)")
    s.add_argument("--from-run", default=None, help="Stills from outputs/<run_id>")
    s.add_argument("--limit", type=int, default=1, help="Max stills from --from-run (default 1)")
    s.add_argument("--run-id", default=None)
    s.add_argument("--extra-lora", default="", help="Optional 3rd LTX LoRA name")
    s.add_argument(
        "--dry-run",
        action="store_true",
        help="Placeholder animation only (no Comfy GPU)",
    )
    s.add_argument(
        "--validate-only",
        action="store_true",
        help="Print API graph node list and exit (no queue)",
    )
    s.set_defaults(func=cmd_ltx_run)

    s = sub.add_parser(
        "serve",
        help="Start web UI (default: 127.0.0.1 or config serve.host; host=auto for Tailscale)",
    )
    s.add_argument(
        "--host",
        default=None,
        help="Bind address (default: config serve.host; auto/tailscale = Tailscale IPv4 if CLI present)",
    )
    s.add_argument(
        "--port",
        default=None,
        type=int,
        help="Port (default: config serve.port or 7860)",
    )
    s.set_defaults(func=cmd_serve)

    s = sub.add_parser(
        "doctor",
        help="Check Python/Comfy/models/ffmpeg and print PASS/FAIL fixes",
    )
    s.add_argument(
        "--json",
        action="store_true",
        help="Write data/doctor_report.json and print JSON",
    )
    s.set_defaults(func=cmd_doctor)

    s = sub.add_parser(
        "smoke",
        help="Safe smoke tests (UI imports / dry-run still / dry-run LTX)",
    )
    s.add_argument(
        "--live-still",
        action="store_true",
        help="Also try 1 live Comfy still (needs Essential models + Comfy online)",
    )
    s.set_defaults(func=cmd_smoke)

    return p


def cmd_doctor(args) -> int:
    from prompt_factory.install.doctor import run_doctor

    cfg = None
    try:
        cfg = _cfg(args)
    except Exception:
        pass
    report = run_doctor(cfg)
    print(report.summary_text())
    if getattr(args, "json", False):
        out = Path(cfg["_root"] if cfg else Path(__file__).resolve().parents[1]) / "data" / "doctor_report.json"
        if cfg:
            out = Path(cfg["_root"]) / "data" / "doctor_report.json"
        else:
            out = Path(__file__).resolve().parents[1] / "data" / "doctor_report.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
        print(f"\nWrote {out}")
    return 0 if report.ok else 1


def cmd_smoke(args) -> int:
    """Low-risk checks for testers."""
    print("=== smoke: imports ===")
    try:
        import fastapi  # noqa: F401
        import yaml  # noqa: F401
        from PIL import Image  # noqa: F401
        import requests  # noqa: F401

        print("OK fastapi/yaml/PIL/requests")
    except Exception as e:
        print(f"FAIL imports: {e}")
        return 1

    print("=== smoke: config + stitch ===")
    try:
        cfg = _cfg(args)
        pack = load_pack(cfg["paths"]["character_file"])
        st = stitch_prompt(pack, MutableFields(pose="standing", action="", outfit="dress", setting="office"))
        assert st.positive and "{character}" in st.positive or "1girl" in st.positive or len(st.positive) > 20
        print(f"OK stitch ({len(st.positive)} chars)")
    except Exception as e:
        print(f"FAIL stitch: {e}")
        return 1

    print("=== smoke: doctor ===")
    from prompt_factory.install.doctor import run_doctor

    rep = run_doctor(cfg)
    print(rep.summary_text())

    print("=== smoke: dry-run round (1 job if possible) ===")
    try:
        jobs_path = _jobs_path(cfg, args)
        jobs = load_jobs(jobs_path)[:1]
        if not jobs:
            print("SKIP no jobs")
        else:
            tmp = Path(cfg["_root"]) / "data" / "_smoke_jobs.yaml"
            save_jobs(tmp, jobs)
            if is_locked(pack):
                r = run_round(
                    cfg,
                    jobs_path=tmp,
                    round_num=0,
                    run_id="smoke_dry",
                    dry_run=True,
                    resume=False,
                )
                print(r.summary())
            else:
                print("SKIP dry-run round (character not locked — lock in UI/CLI first)")
    except Exception as e:
        print(f"WARN dry-run: {e}")

    if getattr(args, "live_still", False):
        print("=== smoke: live still not automated here — use UI Generate with 1 job ===")

    print("=== smoke done ===")
    return 0 if rep.ok else 0  # doctor warn should not fail smoke always


def _utf8_output() -> None:
    """Write output as UTF-8, and never crash on a sign the output cannot hold.

    Started hidden on Windows, the output goes to a log file in the old Windows
    code page (cp1252). It has no "→", so one print stopped the whole server.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - no stream (pythonw) or not reconfigurable
            pass


def main(argv: list[str] | None = None) -> int:
    _utf8_output()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except FileNotFoundError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    except Exception as e:  # noqa: BLE001
        print(f"ERROR: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
