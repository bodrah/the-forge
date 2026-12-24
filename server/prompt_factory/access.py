"""Who may call which route. Default-deny.

The owner may call everything. Everyone else may call ONLY what is listed here,
so a route added next year is owner-only until someone opens it up on purpose.

A rule is (methods, regex on the URL path). `*` means any method.
Rules are checked in two groups: USER_BASE (every signed-in user) and one
group per optional feature (only when the owner ticked that feature).
"""
from __future__ import annotations

import re
from typing import Iterable

Rule = tuple[str, str]

# ── every signed-in account (owner or user) ────────────────────────────
COMMON: list[Rule] = [
    ("GET", r"^/$"),
    ("*", r"^/api/auth/(me|logout|password)$"),
    # two yes/no answers: is The Forge up, does its ComfyUI answer (app loading screen)
    ("GET", r"^/api/ready$"),
    # sampler / scheduler lists and each model family's default pair
    ("GET", r"^/api/sampling$"),
    # which optional features are installed (the apps hide the others)
    ("GET", r"^/api/features$"),
    ("GET", r"^/static/"),
    # Shared tab. Each route re-checks the grant itself.
    ("*", r"^/api/shared/"),
    # the "moving files" window every page must be able to show
    ("GET", r"^/api/storage/status$"),
    # "something changed" signals: no data in them, only the kind (push.py)
    ("GET", r"^/api/push/stream$"),
]

# ── role: user — Quick Conjure, Gallery, own Queue rows ────────────────
USER_BASE: list[Rule] = [
    # what the Quick Conjure form needs to draw itself
    ("GET", r"^/api/(profiles|generation|health|sacguard|complete)$"),
    ("GET", r"^/api/checkpoints/names$"),
    ("GET", r"^/api/loras/(local|illustrious)$"),
    ("GET", r"^/api/instances(/status)?$"),
    ("GET", r"^/api/resources$"),
    ("GET", r"^/api/face-redraw$"),
    ("GET", r"^/api/character/folders$"),      # Quick Conjure's name list (their own folders)
    ("GET", r"^/api/gen/progress(/lanes)?$"),
    ("GET", r"^/api/gen/preview$"),
    ("GET", r"^/api/gen/live(/picture)?$"),   # their own running pictures
    ("POST", r"^/api/quickgen(/cancel-all)?$"),
    ("GET", r"^/api/quickgen/batch/[^/]+$"),
    # their own pictures (the folder is fixed per request in the server)
    ("GET", r"^/api/(gallery|runs|file|thumb|recycle)$"),
    ("GET", r"^/api/gallery/(prompt|prompt-fields)$"),
    ("POST", r"^/api/gallery/(zip|move|delete|upload)$"),
    ("GET", r"^/api/recycle/file$"),
    ("POST", r"^/api/recycle/(restore|purge|empty)$"),
    # their own queue rows (the route filters / checks the owner)
    ("GET", r"^/api/video/queue(/state|/page|/job/[^/]+)?$"),
    ("GET", r"^/api/video/queue/cancelled$"),              # their own saved cancelled jobs
    ("POST", r"^/api/video/queue/cancelled/requeue$"),
    ("POST", r"^/api/video/queue/[^/]+/(remove|retry)$"),
    ("POST", r"^/api/video/queue/reorder$"),     # the route clamps it to their own rows
    # the "Queue complete" timer: each person gets their own
    ("GET", r"^/api/session/stats$"),
    ("POST", r"^/api/session/stats/ack$"),
]

# ── optional services, ticked per user by the owner ────────────────────
FEATURE_RULES: dict[str, list[Rule]] = {
    "snake": [
        ("*", r"^/api/(jobs|master-prompt|scene-guidance|scene-taxonomy|prompts)(/.*)?$"),
        ("*", r"^/api/(run-round|evolve|transmute/prompt|rounds/.*|scan)$"),
        ("PUT", r"^/api/(generation|face-redraw)$"),
        ("GET", r"^/api/loras/.*$"),
    ],
    "character": [("*", r"^/api/character(/.*)?$")],
    "storyboard": [("*", r"^/api/storyboard/.*$")],
    "ltx": [
        ("*", r"^/api/(ltx|video/webp)/.*$"),
        # NOT pause / resume / rebalance: those hold the line for everybody.
        ("POST", r"^/api/video/queue/[^/]+/rerun-size$"),
        ("POST", r"^/api/ltx/cancel$"),
    ],
    "vision": [("*", r"^/api/vision/.*$")],
    "detail": [("*", r"^/api/detail/.*$")],
    "grow": [("*", r"^/api/upscale/(video|image)/.*$")],
    "edit": [("*", r"^/api/(edit|merge)/.*$")],
}

# Things that read or write arbitrary places on the server's disk. Never opened
# to anyone but the owner, even when a feature is ticked.
ALWAYS_OWNER_ONLY = re.compile(
    r"^/api/(ltx/(import-local|folders/(add|pick|remove)|folder-tree|folder-file|folder-images)"
    r"|reveal-path|restart|settings/.*|downloads/.*|engine/.*|agents.*|remote/.*|hermes/.*|llm/.*"
    r"|vram/.*|preflight.*|instances/(detect|matched.*|parity)|checkpoints/names/.*"
    r"|loras/(upload|library).*)$"
)

def _match(rules: Iterable[Rule], method: str, path: str) -> bool:
    for m, pat in rules:
        if m != "*" and m != method:
            continue
        if re.match(pat, path):
            return True
    return False


def allowed(user: dict | None, method: str, path: str) -> bool:
    """May this account call this route?  `user=None` means auth is switched off."""
    if user is None or user.get("role") == "owner":
        return True
    method = method.upper()
    if ALWAYS_OWNER_ONLY.match(path):
        return False
    if _match(COMMON, method, path):
        return True
    if user.get("role") != "user":
        return False
    if _match(USER_BASE, method, path):
        return True
    for feat in user.get("features") or []:
        if _match(FEATURE_RULES.get(feat, []), method, path):
            return True
    return False


def tabs_for(user: dict | None) -> list[str]:
    """Which top-level tabs the web page should show for this account."""
    if user is None or user.get("role") == "owner":
        return ["*"]
    tabs = ["quickgen", "queue", "gallery", "shared"]
    f = set(user.get("features") or [])
    if "snake" in f:
        tabs.insert(0, "generate")
    for key, tab in (("storyboard", "storyboard"), ("ltx", "ltx"), ("vision", "vision"),
                     ("detail", "detail"), ("grow", "grow"), ("character", "character")):
        if key in f:
            tabs.append(tab)
    if "ltx" in f:
        tabs.append("t2v")
    return tabs
