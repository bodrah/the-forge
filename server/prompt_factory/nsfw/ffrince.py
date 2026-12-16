"""
NSFW scene stack: match FFrince embeddings + action LoRAs to each job's
pose/action text (nearest concept), not one global embedding for all images.

Example: "on all fours in bed" → FFF_arm_grab_doggystyle + Doggystyle_sex LoRA
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from prompt_factory.stitch.stitcher import AiExtra

# Primary concept → pose/action phrases (scene text) + filename tokens (emb/lora)
CONCEPTS: dict[str, dict[str, tuple[str, ...]]] = {
    "doggystyle": {
        "phrases": (
            "all fours",
            "on all fours",
            "hands and knees",
            "doggy",
            "doggystyle",
            "doggy style",
            "from behind",
            "sex from behind",
            "bent over",
            "bent over bed",
            "bent over desk",
            "prone bone",
            "face down",
            "ass up",
        ),
        "emb": (
            "doggystyle",
            "doggy",
            "pov_doggystyle",
            "arm_grab_doggystyle",
            "sex_from_behind",
            "prone_bone",
            "standing_sex",
        ),
        "lora": (
            "doggystyle",
            "doggy",
            "from_behind",
            "from behind",
            "sex from behind",
            "prone",
        ),
    },
    "missionary": {
        "phrases": (
            "missionary",
            "on her back",
            "on back",
            "lying on back",
            "legs up",
            "mating press",
            "legs over",
            "facing each other lying",
        ),
        "emb": (
            "missionary",
            "mating_press",
            "pov_missionary",
            "standing_missionary",
            "imminent_missionary",
            "after_mating_press",
        ),
        "lora": ("missionary", "mating_press", "mating press", "matingpress"),
    },
    "cowgirl": {
        "phrases": (
            "cowgirl",
            "straddling",
            "riding on top",
            "on top riding",
            "girl on top",
            "sitting on lap sex",
        ),
        "emb": (
            "cowgirl",
            "girl_straddling",
            "straddling",
            "imminent_cowgirl",
            "sitting_reverse",
            "reverse_cowgirl",
        ),
        "lora": ("cowgirl", "straddl", "girl on top", "riding"),
    },
    "reverse_cowgirl": {
        "phrases": (
            "reverse cowgirl",
            "reverse_cowgirl",
            "facing away riding",
            "back to partner riding",
        ),
        "emb": ("reverse_cowgirl", "sitting_reverse", "imminent_reverse_cowgirl"),
        "lora": ("reverse_cowgirl", "reverse cowgirl", "cowgirl"),
    },
    "oral_blowjob": {
        "phrases": (
            "blowjob",
            "fellatio",
            "oral sex",
            "sucking cock",
            "sucking penis",
            "deepthroat",
            "facefuck",
            "giving head",
            "on knees oral",
        ),
        "emb": (
            "fellatio",
            "blowjob",
            "deepthroat",
            "vacuum_fellatio",
            "oral_invitation",
            "after_fellatio",
            "licking_penis",
            "splitroat",
            "legs_hug_fellatio",
        ),
        "lora": (
            "blowjob",
            "fellatio",
            "oral",
            "deepthroat",
            "afteroral",
            "after-sex-fellatio",
        ),
    },
    "cunnilingus": {
        "phrases": (
            "cunnilingus",
            "eating her out",
            "oral on her",
            "licking pussy",
            "facesitting",
            "sitting on face",
        ),
        "emb": (
            "cunnilingus",
            "sitting_on_face",
            "standing_cunnilingus",
        ),
        "lora": ("cunnilingus", "facesit", "sitting on face"),
    },
    "handjob": {
        "phrases": ("handjob", "hand job", "stroking penis", "jerking off partner"),
        "emb": ("handjob", "double_handjob", "nursing_handjob", "straddling_handjob"),
        "lora": ("handjob", "hand job"),
    },
    "paizuri": {
        "phrases": ("paizuri", "titfuck", "tit fuck", "breast sex", "titjob"),
        "emb": ("paizuri", "straddling_paizuri", "breast_smother"),
        "lora": ("paizuri", "titfuck", "breast"),
    },
    "spooning": {
        "phrases": ("spooning", "from side sex", "lying on side sex"),
        "emb": ("spooning", "after_spooning", "lying_on_side"),
        "lora": ("spooning", "sideways"),
    },
    "full_nelson": {
        "phrases": ("full nelson", "nelson"),
        "emb": ("full_nelson", "nelson"),
        "lora": ("nelson", "full_nelson"),
    },
    "standing_sex": {
        "phrases": (
            "standing sex",
            "against wall",
            "wall sex",
            "standing fuck",
            "lifted sex",
            "carrying sex",
        ),
        "emb": (
            "standing_sex",
            "standing_missionary",
            "standing_arm_grab",
            "suspended_congress",
            "reverse_suspended",
        ),
        "lora": ("standing", "wall", "suspended"),
    },
    "bdsm": {
        "phrases": (
            "bound",
            "tied up",
            "bondage",
            "bdsm",
            "shibari",
            "restraints",
            "collar and leash",
        ),
        "emb": ("bdsm", "shibari", "tied_to_chair", "bdsm_invitation"),
        "lora": ("bondage", "bdsm", "shibari", "bound"),
    },
    "after_sex": {
        "phrases": (
            "after sex",
            "afterglow",
            "creampie aftermath",
            "exhausted after",
            "post sex",
        ),
        "emb": (
            "after_sex",
            "after_mating_press",
            "after_spooning",
            "exhausted_after_sex",
            "on_stomach_after_sex",
            "after_fellatio",
        ),
        "lora": ("after_sex", "after-sex", "afteroral", "creampie"),
    },
    "fingering": {
        "phrases": ("fingering", "finger inside", "fingered"),
        "emb": ("fingering", "implied_fingering", "standing_fingering", "breast_sucking_fingering"),
        "lora": ("fingering", "finger"),
    },
    "footjob": {
        "phrases": ("footjob", "foot job"),
        "emb": ("footjob",),
        "lora": ("footjob", "foot job"),
    },
}

DEFAULT_ROOTS = [
    Path.home() / "ComfyUI" / "models" / "embeddings" / "FFrince",
    Path(r"C:\ComfyUI\models\embeddings\FFrince"),
]

# Prefer stills LoRAs for the active checkpoint family; skip video packs
LORA_PATH_SKIP = ("ltx-2.3", "ltx2", "ltxv", "wanvideo", "animatediff", "hunyuan", "svd")

# Path/name tokens that pin a LoRA to a specific stills base (mutually exclusive)
_FAMILY_TOKENS: dict[str, tuple[str, ...]] = {
    "illustrious": (
        "illustrious",
        "illust",
        "noobai",
        "noob",
        "waiillustrious",
        "wai_illustrious",
        "\\il\\",
        "/il/",
        "_il_",
        "-il-",
        "il-v",
        "il_v",
    ),
    "anima": ("anima", "\\anima\\", "/anima/"),
    "pony": ("pony", "ponydiffusion", "\\pony\\"),
    "sdxl": ("sdxl", "\\sdxl\\", "/sdxl/"),
}


def checkpoint_base_family(checkpoint: str | None, profile_id: str | None = None) -> str:
    """
    Map generation checkpoint / profile → LoRA family filter.
    Illustrious / NoobAI / WAI → illustrious. Anima → anima (not interchangeable).
    Flux/Krea → fluxkrea2.
    """
    if profile_id:
        pid = profile_id.lower().strip()
        if pid == "anima":
            return "anima"
        if pid in ("fluxkrea2", "flux", "krea", "krea2", "k2", "kroma", "chimera"):
            return "fluxkrea2"
        if pid == "illustrious":
            return "illustrious"
    n = (checkpoint or "").lower().replace("/", "\\")
    if not n:
        return "illustrious"
    if "anima" in n:
        return "anima"
    # Kroma / Chimera are Krea 2 builds whose file names have no "krea" in them
    # (the Generate tab already treats them as Krea 2). Missing them here sent
    # them down the Illustrious path, which silently dropped every Krea LoRA.
    if any(x in n for x in ("flux", "krea", "kroma", "chimera")):
        return "fluxkrea2"
    if "pony" in n:
        return "pony"
    if any(x in n for x in ("illust", "noob", "wai", "rouwei", "nova")):
        return "illustrious"
    if "sdxl" in n:
        return "sdxl"
    # Default stills pipeline in this app is Illustrious
    return "illustrious"


def lora_base_family(path_or_name: str | None) -> str:
    """Infer LoRA base from path/name (folder Anima\\, Illustrious\\, etc.)."""
    n = (path_or_name or "").lower().replace("/", "\\")
    if not n:
        return "unknown"
    from prompt_factory.civitai_box import added

    if added.get("loras", path_or_name):
        return "fluxkrea2"              # added with a CivitAI link: CivitAI said what it is for
    # Explicit folders first
    if "\\anima\\" in n or n.startswith("anima\\") or "/anima/" in n.replace("\\", "/"):
        return "anima"
    if any(x in n for x in ("\\flux\\", "flux-krea", "flux_krea", "\\flux/", "krea")):
        return "fluxkrea2"
    if "illustrious" in n or "\\illust" in n:
        return "illustrious"
    if "\\pony\\" in n or "pony" in n.split("\\")[0:2]:
        return "pony"
    for fam, toks in _FAMILY_TOKENS.items():
        if any(t in n for t in toks):
            return fam
    return "unknown"


def lora_compatible_with_family(path_or_name: str | None, family: str) -> bool:
    """
    True if this LoRA may load with the checkpoint family.
    Unknown-family LoRAs are allowed (generic SDXL) unless they clearly belong elsewhere.
    """
    fam = (family or "illustrious").lower()
    lora_fam = lora_base_family(path_or_name)
    if lora_fam == "unknown":
        # Path has no clear family — reject Anima-looking stems only via tokens above
        # Flux: allow unknown only if no anima/illustrious markers
        if fam == "fluxkrea2":
            return True
        return True
    if fam == "illustrious":
        # Illustrious stack must not load Anima / Pony-only packs
        return lora_fam in ("illustrious", "sdxl")
    if fam == "anima":
        # Hard architectural boundary — no SDXL/Illustrious LoRAs
        return lora_fam == "anima"
    if fam in ("fluxkrea2", "flux"):
        return lora_fam in ("fluxkrea2", "flux")
    return lora_fam == fam or lora_fam == "sdxl"


def strip_incompatible_lora_tags(prompt: str, family: str) -> tuple[str, list[str]]:
    """Remove <lora:…> tags that do not match checkpoint family. Returns (prompt, removed)."""
    removed: list[str] = []
    if not prompt:
        return prompt or "", removed

    def _repl(m: re.Match) -> str:
        body = m.group(1)  # path:weight or path
        path = body.split(":")[0].strip()
        if lora_compatible_with_family(path, family):
            return m.group(0)
        removed.append(path)
        return ""

    out = re.sub(r"<lora:([^>]+)>", _repl, prompt, flags=re.IGNORECASE)
    out = re.sub(r",\s*,+", ", ", out)
    out = re.sub(r"\s{2,}", " ", out)
    out = re.sub(r"\s+,", ",", out)
    return out.strip(" ,"), removed


@dataclass
class ConceptHit:
    concept: str
    score: float
    phrases: list[str] = field(default_factory=list)


@dataclass
class FfrinceHit:
    name: str
    rel_path: str
    abs_path: str
    score: float
    matched: list[str]
    concept: str = ""


@dataclass
class LoraHit:
    name: str
    rel_path: str
    comfy_ref: str
    score: float
    concept: str = ""
    weight: float = 0.75
    triggers: str = ""


def _ffrince_cfg(cfg: dict | None) -> dict[str, Any]:
    return ((cfg or {}).get("nsfw_assist") or {}).get("ffrince") or {}


def list_ffrince_embeddings(cfg: dict | None = None) -> list[dict[str, Any]]:
    fcfg = _ffrince_cfg(cfg)
    roots = [Path(p) for p in (fcfg.get("roots") or DEFAULT_ROOTS)]
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for root in roots:
        if not root.is_dir():
            continue
        for p in sorted(root.glob("*.safetensors")):
            key = p.stem.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(
                {
                    "name": p.stem,
                    "rel_path": f"embeddings\\FFrince\\{p.name}",
                    "comfy_ref": f"FFrince\\{p.stem}",
                    "abs_path": str(p.resolve()),
                    "kind": "embedding",
                    "categories": ["nsfw", "ffrince", "pose", "action"],
                    "triggers": p.stem,
                    "example_prompt": f"embedding:FFrince\\{p.stem}",
                    "default_weight": 1.0,
                }
            )
    return out


# Job action field → primary concept (wins over noisy pose text)
ACTION_TO_CONCEPT: dict[str, str] = {
    "cowgirl": "cowgirl",
    "reverse_cowgirl": "reverse_cowgirl",
    "reverse cowgirl": "reverse_cowgirl",
    "doggy_style": "doggystyle",
    "doggystyle": "doggystyle",
    "doggy": "doggystyle",
    "doggy style": "doggystyle",
    "from_behind": "doggystyle",
    "sex_from_behind": "doggystyle",
    "missionary": "missionary",
    "mating_press": "missionary",
    "mating press": "missionary",
    "full_nelson": "full_nelson",
    "full nelson": "full_nelson",
    "nelson": "full_nelson",
    "facefuck": "oral_blowjob",
    "face_fuck": "oral_blowjob",
    "blowjob": "oral_blowjob",
    "deepthroat": "oral_blowjob",
    "oral": "oral_blowjob",
    "fellatio": "oral_blowjob",
    "cunnilingus": "cunnilingus",
    "facesitting": "cunnilingus",
    "prone_bone": "doggystyle",
    "prone bone": "doggystyle",
    "against_wall": "standing_sex",
    "against wall": "standing_sex",
    "standing_sex": "standing_sex",
    "bent_over_desk": "doggystyle",
    "bent over desk": "doggystyle",
    "bent_over": "doggystyle",
    "handjob": "handjob",
    "paizuri": "paizuri",
    "titfuck": "paizuri",
    "spooning": "spooning",
    "fingering": "fingering",
    "footjob": "footjob",
    "bdsm": "bdsm",
    "bondage": "bdsm",
}

# Soft activation words when DB has no triggers sidecar
CONCEPT_TRIGGER_FALLBACK: dict[str, str] = {
    "doggystyle": "doggystyle, doggy style, from behind, on all fours",
    "missionary": "missionary, on back, mating press",
    "cowgirl": "cowgirl, girl on top, straddling",
    "reverse_cowgirl": "reverse cowgirl, reverse_cowgirl, facing away",
    "oral_blowjob": "blowjob, fellatio, oral, deepthroat",
    "cunnilingus": "cunnilingus, facesitting",
    "handjob": "handjob, hand job",
    "paizuri": "paizuri, titfuck",
    "spooning": "spooning, from side",
    "full_nelson": "full nelson, full_nelson",
    "standing_sex": "standing sex, against wall, wall sex",
    "bdsm": "bdsm, bondage, bound",
    "after_sex": "after sex, afterglow",
    "fingering": "fingering",
    "footjob": "footjob",
}


def _norm_action(action: str) -> str:
    a = (action or "").strip().lower()
    a = a.replace("-", "_").replace(" ", "_")
    a = re.sub(r"_+", "_", a).strip("_")
    return a


def _scene_blob(
    mutable: dict[str, Any] | None,
    extra_hints: Sequence[str] | None = None,
    positive_prompt: str | None = None,
    *,
    include_pose: bool = True,
) -> str:
    m = mutable or {}
    parts = [
        # Action first / repeated — highest signal for concept matching
        m.get("action") or "",
        m.get("action") or "",
        (m.get("pose") or "") if include_pose else "",
        m.get("extra_tags") or "",
        # only action-like hints (avoid full category dump)
        " ".join(
            h
            for h in (extra_hints or [])
            if "action" in h.lower() or "pose" in h.lower() or ":" in h
        ),
        (positive_prompt or "")[:200] if positive_prompt else "",
    ]
    text = " ".join(str(p) for p in parts).lower()
    text = text.replace("-", " ").replace("_", " ").replace("\\", " ")
    text = re.sub(r"\s+", " ", text)
    return text


def detect_concepts(
    blob: str,
    *,
    action: str | None = None,
    mutable: dict[str, Any] | None = None,
) -> list[ConceptHit]:
    """
    Score concepts. Job `action` is authoritative when it maps to a known concept
    so pose tags like from_behind_looking_back do not turn cowgirl into doggystyle.
    """
    mut = mutable or {}
    act = _norm_action(action if action is not None else str(mut.get("action") or ""))
    hits: dict[str, ConceptHit] = {}

    def _add(concept: str, score: float, phrases: list[str]) -> None:
        if concept not in CONCEPTS:
            return
        if concept in hits:
            hits[concept].score += score
            for p in phrases:
                if p not in hits[concept].phrases:
                    hits[concept].phrases.append(p)
        else:
            hits[concept] = ConceptHit(concept=concept, score=score, phrases=list(phrases))

    # 1) Direct action map — strong primary
    if act and act in ACTION_TO_CONCEPT:
        c = ACTION_TO_CONCEPT[act]
        _add(c, 80.0, [act.replace("_", " ")])
    else:
        # fuzzy: action contains concept key
        for key, concept in ACTION_TO_CONCEPT.items():
            if key.replace("_", "") in act.replace("_", "") and len(key) >= 4:
                _add(concept, 60.0, [key.replace("_", " ")])
                break

    # 2) Phrase scan — action-only blob first (high weight), full blob lower
    action_blob = (mut.get("action") or action or "").lower().replace("_", " ").replace("-", " ")
    for concept, spec in CONCEPTS.items():
        score = 0.0
        phrases: list[str] = []
        for ph in spec["phrases"]:
            if ph in action_blob:
                score += 12.0 + min(len(ph), 24) * 0.2
                phrases.append(ph)
            elif ph in blob:
                # Pose/extra can support but not override a strong action hit
                score += 2.0 + min(len(ph), 20) * 0.08
                phrases.append(ph)
        if score > 0:
            _add(concept, score, phrases)

    out = sorted(hits.values(), key=lambda h: -h.score)
    # If we have a clear action-primary concept, drop weak rivals (< 25% of top)
    if out and out[0].score >= 50:
        top = out[0].score
        out = [h for h in out if h.score >= top * 0.35 or h.concept == out[0].concept]
    return out


def is_nsfw_scene(
    mutable: dict[str, Any] | None,
    *,
    rating_mode: str | None = None,
    positive_prompt: str | None = None,
) -> bool:
    m = mutable or {}
    if str(m.get("nsfw_level") or "sfw").lower() == "nsfw":
        return True
    if (rating_mode or "").lower() == "nsfw":
        return True
    blob = _scene_blob(m, positive_prompt=positive_prompt)
    if detect_concepts(blob):
        return True
    markers = (
        "sex",
        "nsfw",
        "nude",
        "penetration",
        "creampie",
        "cum ",
        "cock",
        "pussy",
        "penis",
    )
    return any(x in blob for x in markers)


def match_ffrince(
    cfg: dict | None,
    *,
    mutable: dict[str, Any] | None = None,
    extra_hints: Sequence[str] | None = None,
    positive_prompt: str | None = None,
    limit: int = 1,
    concepts: list[ConceptHit] | None = None,
    used_names: set[str] | None = None,
) -> list[FfrinceHit]:
    catalog = list_ffrince_embeddings(cfg)
    if not catalog:
        return []
    blob = _scene_blob(mutable, extra_hints, positive_prompt, include_pose=False)
    # include pose at lower signal via full blob only for secondary scoring
    blob_full = _scene_blob(mutable, extra_hints, positive_prompt, include_pose=True)
    concepts = (
        concepts
        if concepts is not None
        else detect_concepts(blob_full, mutable=mutable)
    )
    primary = concepts[0].concept if concepts else ""
    used = {u.lower() for u in (used_names or set())}
    hits: list[FfrinceHit] = []

    for item in catalog:
        stem = item["name"]
        stem_l = stem.lower().replace("-", "_")
        score = 0.0
        matched: list[str] = []
        best_concept = ""

        for ch in concepts:
            spec = CONCEPTS[ch.concept]
            local = 0.0
            for tok in spec["emb"]:
                t = tok.lower().replace(" ", "_")
                if t and t in stem_l:
                    # Prefer tokens for the primary concept
                    pri = 2.5 if ch.concept == primary else 1.0
                    w = (4.0 + ch.score * 0.15 + (1.5 if len(t) > 6 else 0.5)) * pri
                    tok_phrase = tok.replace("_", " ")
                    if tok_phrase in blob or t in blob.replace(" ", "_"):
                        w += 10.0 * pri
                    local += w
                    matched.append(f"{ch.concept}:{tok}")
            for ph in ch.phrases:
                pn = ph.lower().replace(" ", "_")
                if len(pn) >= 4 and pn in stem_l:
                    local += 12.0 if ch.concept == primary else 4.0
                    matched.append(f"phrase:{ph}")
            if local > score:
                score = local
                best_concept = ch.concept

        if "pov" in blob and "pov" in stem_l:
            score += 1.0
            matched.append("pov")

        # Penalize wrong-concept embeds when we know primary (cowgirl job ≠ doggystyle emb)
        if primary and best_concept and best_concept != primary:
            score *= 0.25
        if primary and best_concept == primary:
            score += 15.0

        # Avoid reverse_* embeds when primary is plain cowgirl (not reverse_cowgirl)
        if primary == "cowgirl" and "reverse" in stem_l:
            score *= 0.08
            matched.append("anti_reverse")
        if primary == "reverse_cowgirl" and "reverse" in stem_l:
            score += 12.0
        # Avoid doggystyle embeds when primary is clearly not doggystyle
        if primary and primary != "doggystyle" and any(
            x in stem_l for x in ("doggystyle", "doggy", "prone_bone", "from_behind")
        ):
            if primary not in ("standing_sex",):
                score *= 0.1
                matched.append("anti_doggy")

        # Hard-skip aftermath embeds unless the scene is aftercare
        if primary != "after_sex" and (
            stem_l.startswith("fff_after")
            or "_after_" in stem_l
            or stem_l.endswith("_after_sex")
            or "after_fellatio" in stem_l
            or "after_sex" in stem_l
            or "exhausted_after" in stem_l
        ):
            continue
        if "after" in stem_l and "after" not in blob_full and "aftermath" not in blob_full:
            score *= 0.08
            matched.append("anti_after")
        if "imminent" in stem_l and "imminent" not in blob_full and "about to" not in blob_full:
            score *= 0.45

        # Diversity: already used this emb on another job this batch → strong penalty
        if stem.lower() in used:
            score *= 0.12
            matched.append("reuse_penalty")

        if score <= 0:
            continue
        hits.append(
            FfrinceHit(
                name=stem,
                rel_path=item["rel_path"],
                abs_path=item["abs_path"],
                score=score,
                matched=matched[:8],
                concept=best_concept,
            )
        )

    def _tie_break(h: FfrinceHit) -> tuple:
        phrase_lens = [
            len(m.split(":", 1)[-1])
            for m in h.matched
            if m.startswith("phrase:")
        ]
        longest_phrase = max(phrase_lens) if phrase_lens else 0
        primary_boost = 1 if h.concept == primary else 0
        unused = 0 if h.name.lower() in used else 1
        return (-unused, -primary_boost, -h.score, -longest_phrase, h.name)

    hits.sort(key=_tie_break)
    if hits:
        return hits[: max(1, limit)]

    # Concept-aware fallback (prefer unused embeds for this concept)
    fcfg = _ffrince_cfg(cfg)
    by_name = {c["name"]: c for c in catalog}
    concept_fallback = {
        "doggystyle": [
            "FFF_arm_grab_doggystyle",
            "FFF_pov_doggystyle",
            "FFF_sex_from_behind",
            "FFF_prone_bone",
            "FFF_standing_sex_v4",
        ],
        "missionary": [
            "FFF_POV_missionary",
            "FFF_mating_press",
            "FFF_imminent_missionary",
            "FFF_standing_missionary",
        ],
        "cowgirl": [
            "FFF_cowgirl_position",
            "FFF_girl_straddling_on_top",
            "FFF_imminent_cowgirl",
        ],
        "reverse_cowgirl": [
            "FFF_reverse_cowgirl_position_foursome",
            "FFF_sitting_reverse",
            "FFF_imminent_reverse_cowgirl",
            "FFF_cowgirl_position",
        ],
        "oral_blowjob": [
            "FFF_deepthroat_v1",
            "FFF_blowjob_from_side",
            "FFF_oral_invitation",
            "FFF_facefuck",
            "FFF_vacuum_fellatio",
        ],
        "cunnilingus": ["FFF_cunnilingus", "FFF_sitting_on_face"],
        "standing_sex": [
            "FFF_standing_sex_v4",
            "FFF_standing_missionary",
            "FFF_standing_arm_grab",
            "FFF_suspended_congress",
        ],
        "full_nelson": ["FFF_full_nelson", "FFF_standing_sex_v4"],
        "handjob": ["FFF_handjob", "FFF_double_handjob", "FFF_nursing_handjob"],
        "paizuri": ["FFF_paizuri", "FFF_straddling_paizuri"],
        "spooning": ["FFF_spooning", "FFF_lying_on_side"],
        "bdsm": ["FFF_BDSM_invitation", "FFF_shibari", "FFF_tied_to_chair"],
        "after_sex": ["FFF_after_sex_v3", "FFF_exhausted_after_sex"],
        "fingering": ["FFF_fingering", "FFF_standing_fingering"],
        "footjob": ["FFF_footjob"],
    }
    names: list[str] = []
    for ch in concepts:
        names.extend(concept_fallback.get(ch.concept, []))
    # Prefer unused names first
    names_unused = [n for n in names if n.lower() not in used]
    names_used = [n for n in names if n.lower() in used]
    names = names_unused + names_used
    names.extend(
        fcfg.get("fallback")
        or ["FFF_come_to_sex", "FFF_imminent_missionary", "FFF_arm_grab_doggystyle"]
    )
    out: list[FfrinceHit] = []
    seen: set[str] = set()
    for name in names:
        if name in seen or name not in by_name:
            continue
        seen.add(name)
        c = by_name[name]
        out.append(
            FfrinceHit(
                name=c["name"],
                rel_path=c["rel_path"],
                abs_path=c["abs_path"],
                score=0.5 if c["name"].lower() not in used else 0.15,
                matched=["fallback"],
                concept=concepts[0].concept if concepts else "",
            )
        )
        if len(out) >= max(1, limit):
            break
    return out


def synthesize_lora_triggers(
    name: str,
    *,
    concept: str = "",
    db_triggers: str = "",
    example_prompt: str = "",
) -> str:
    """
    Build activation tags for a LoRA.
    Prefer DB triggers / example prompt; else concept fallback + cleaned name tokens.
    """
    parts: list[str] = []
    if db_triggers and str(db_triggers).strip():
        parts.append(str(db_triggers).strip())
    elif example_prompt and str(example_prompt).strip():
        # take non-lora words from example
        ex = re.sub(r"<lora:[^>]+>", " ", str(example_prompt), flags=re.I)
        ex = re.sub(r"embedding:[^\s,]+", " ", ex, flags=re.I)
        ex = re.sub(r"\s+", " ", ex).strip(" ,")
        if ex and len(ex) < 200:
            parts.append(ex)

    if concept and concept in CONCEPT_TRIGGER_FALLBACK:
        parts.append(CONCEPT_TRIGGER_FALLBACK[concept])

    # Cleaned name tokens (drop version noise)
    stem = Path(name or "").stem
    stem = re.sub(
        r"(?i)(illustrious|illust|ill_|_il\b|xl|v\d+(\.\d+)?|step\d+|lora|nochekaiser|safetensors)",
        " ",
        stem,
    )
    stem = stem.replace("_", " ").replace("-", " ")
    stem = re.sub(r"\s+", " ", stem).strip()
    # keep short meaningful words
    words = [
        w
        for w in stem.split()
        if len(w) > 2 and w.lower() not in {"the", "and", "for", "with", "from", "sex"}
    ]
    if words:
        parts.append(" ".join(words[:6]))

    # de-dupe comma tags
    seen: set[str] = set()
    out: list[str] = []
    for block in parts:
        for tag in re.split(r"[,;\n]+", block):
            t = tag.strip()
            if not t:
                continue
            k = t.lower()
            if k in seen:
                continue
            seen.add(k)
            out.append(t)
    return ", ".join(out[:12])


def lookup_lora_triggers(
    conn: sqlite3.Connection | None,
    *,
    name: str,
    rel_path: str = "",
    comfy_ref: str = "",
    concept: str = "",
) -> str:
    """DB triggers first, then synthesize from concept + name."""
    db_tr, example = "", ""
    if conn is not None:
        try:
            row = conn.execute(
                """
                SELECT triggers, example_prompt FROM assets
                WHERE kind='lora' AND active=1 AND (
                  name = ? OR comfy_ref = ? OR rel_path = ?
                  OR lower(comfy_ref) = lower(?) OR lower(name) = lower(?)
                )
                LIMIT 1
                """,
                (name, comfy_ref, rel_path, comfy_ref, name),
            ).fetchone()
            if row:
                if hasattr(row, "keys"):
                    db_tr = row["triggers"] or ""
                    example = row["example_prompt"] or ""
                else:
                    db_tr, example = row[0] or "", row[1] or ""
        except Exception:
            pass
    return synthesize_lora_triggers(
        name or comfy_ref or rel_path,
        concept=concept,
        db_triggers=str(db_tr or ""),
        example_prompt=str(example or ""),
    )


def match_action_loras(
    conn: sqlite3.Connection | None,
    *,
    concepts: list[ConceptHit],
    limit: int = 1,
    base_model_prefer: str = "illustrious",
    used_names: set[str] | None = None,
) -> list[LoraHit]:
    """Nearest NSFW action LoRAs from assets DB for detected concepts (base-family filtered)."""
    if conn is None or not concepts or limit <= 0:
        return []

    family = (base_model_prefer or "illustrious").lower()
    used = {u.lower() for u in (used_names or set())}
    primary = concepts[0].concept if concepts else ""
    tokens: list[str] = []
    for ch in concepts[:3]:
        tokens.extend(CONCEPTS[ch.concept]["lora"])
        tokens.append(ch.concept)

    # Build OR likes
    likes = []
    params: list[Any] = []
    for t in tokens:
        t = t.strip()
        if len(t) < 3:
            continue
        likes.append("(lower(name) LIKE ? OR lower(rel_path) LIKE ? OR lower(comfy_ref) LIKE ?)")
        q = f"%{t.lower().replace(' ', '%')}%"
        params.extend([q, q, q])
    if not likes:
        return []

    sql = f"""
        SELECT name, rel_path, comfy_ref, default_weight, base_model
        FROM assets
        WHERE kind = 'lora' AND active = 1
          AND ({' OR '.join(likes)})
        LIMIT 120
    """
    try:
        rows = conn.execute(sql, params).fetchall()
    except Exception:
        return []

    hits: list[LoraHit] = []
    for r in rows:
        if hasattr(r, "keys"):
            name = r["name"] or ""
            rel = r["rel_path"] or ""
            ref = r["comfy_ref"] or rel
            base = (r["base_model"] or "").lower()
            w = float(r["default_weight"] or 0.75)
        else:
            name, rel, ref, w, base = r[0], r[1], r[2], float(r[3] or 0.75), str(r[4] or "")
        path_blob = f"{name} {rel} {ref} {base}"
        path_l = path_blob.lower().replace("\\", "/")
        if any(skip in path_l for skip in LORA_PATH_SKIP):
            continue
        # HARD reject wrong base family (Anima LoRA on Illustrious, etc.)
        if not lora_compatible_with_family(path_blob, family):
            continue
        if base and base not in ("unknown", "") and not lora_compatible_with_family(base, family):
            # DB base_model column also incompatible
            if base in ("anima", "pony", "flux", "ltx") and family == "illustrious":
                continue
            if base == "illustrious" and family == "anima":
                continue

        score = 0.0
        best_c = ""
        pl = path_l.replace(" ", "").replace("_", "").replace("-", "")
        blob_c = " ".join(ch.concept for ch in concepts) + " " + " ".join(
            p for ch in concepts for p in ch.phrases
        )
        for ch in concepts:
            for tok in CONCEPTS[ch.concept]["lora"]:
                tt = tok.lower().replace(" ", "").replace("_", "")
                if tt and tt in pl:
                    score += 5.0 + ch.score * 0.2
                    best_c = ch.concept
                    if tok.replace("_", " ") in blob_c or any(
                        ph.replace(" ", "") in pl for ph in ch.phrases if len(ph) > 4
                    ):
                        score += 4.0
            if ch.concept.replace("_", "") in pl:
                score += 3.0
                best_c = ch.concept or best_c
        # Prefer matching family
        lora_fam = lora_base_family(path_blob)
        if lora_fam == family:
            score += 5.0
        elif base and family in base:
            score += 3.0
        if family == "illustrious" and (
            "illustrious" in path_l or "/new/" in path_l or "\\new\\" in (rel or "").lower()
        ):
            score += 2.0
        if primary and best_c == primary:
            score += 8.0
        elif primary and best_c and best_c != primary:
            score *= 0.35
        # diversity across jobs
        if name.lower() in used or Path(str(ref or rel)).stem.lower() in used:
            score *= 0.15
        # avoid aftermath/afteroral when scene is active sex
        if "after" in path_l and "after" not in blob_c:
            score *= 0.25
        if score <= 0:
            continue
        comfy = ref or rel
        if comfy.lower().startswith("loras\\") or comfy.lower().startswith("loras/"):
            comfy = comfy.split("loras", 1)[-1].lstrip("\\/")
        triggers = lookup_lora_triggers(
            conn,
            name=name,
            rel_path=rel,
            comfy_ref=comfy,
            concept=best_c or primary,
        )
        hits.append(
            LoraHit(
                name=name,
                rel_path=rel if rel.lower().startswith("loras") else f"loras\\{comfy}",
                comfy_ref=comfy.replace("/", "\\"),
                score=score,
                concept=best_c,
                weight=min(max(w, 0.5), 0.9),
                triggers=triggers,
            )
        )
    hits.sort(key=lambda h: (-(0 if h.name.lower() in used else 1), -h.score))
    out: list[LoraHit] = []
    seen: set[str] = set()
    for h in hits:
        k = h.comfy_ref.lower()
        if k in seen:
            continue
        seen.add(k)
        out.append(h)
        if len(out) >= limit:
            break
    return out


def inject_ffrince_for_nsfw(
    cfg: dict | None,
    ai_extras: Sequence[AiExtra] | None,
    mutable: dict[str, Any] | None,
    *,
    rating_mode: str | None = None,
    scene_hints: Sequence[str] | None = None,
    positive_prompt: str | None = None,
    conn: sqlite3.Connection | None = None,
    max_action_loras: int | None = None,
    checkpoint: str | None = None,
    base_model: str | None = None,
    used_embeddings: set[str] | None = None,
    used_loras: set[str] | None = None,
) -> tuple[list[AiExtra], list[str]]:
    """
    Per-scene NSFW stack:
      - detect concepts from THIS job's action (primary) + pose
      - nearest FFrince embedding(s) with batch diversity
      - nearest action LoRA(s) + trigger words, matching checkpoint family
    Never injects Anima LoRAs into Illustrious (or vice versa).
    """
    fcfg = _ffrince_cfg(cfg)
    notes: list[str] = []
    extras = list(ai_extras or [])
    if fcfg.get("enabled", True) is False:
        return extras, notes

    # Resolve base family from checkpoint (generation.ckpt) or explicit override
    ckpt = checkpoint or ((cfg or {}).get("generation") or {}).get("checkpoint") or ""
    family = (base_model or checkpoint_base_family(str(ckpt))).lower()
    notes.append(f"nsfw base_filter={family} (ckpt={Path(str(ckpt)).name or '?'})")

    # Always drop extras that belong to a different stills family
    filtered_extras: list[AiExtra] = []
    for e in extras:
        if e.kind == "lora":
            blob = f"{e.rel_path} {e.name}"
            if not lora_compatible_with_family(blob, family):
                notes.append(
                    f"nsfw: dropped incompatible lora {e.name or e.rel_path} "
                    f"(family={lora_base_family(blob)} ≠ {family})"
                )
                continue
        filtered_extras.append(e)
    extras = filtered_extras

    blob = _scene_blob(mutable, scene_hints, positive_prompt, include_pose=True)
    concepts = detect_concepts(blob, mutable=mutable)
    # Use job nsfw_level primarily; global rating alone must not force a single emb on all jobs
    job_nsfw = str((mutable or {}).get("nsfw_level") or "sfw").lower() == "nsfw"
    if not job_nsfw and not concepts:
        if (rating_mode or "").lower() != "nsfw":
            return extras, notes
        if not is_nsfw_scene(mutable, rating_mode=None, positive_prompt=positive_prompt):
            return extras, notes
        concepts = detect_concepts(blob, mutable=mutable)

    notes.append(
        "nsfw concepts: "
        + (
            ", ".join(f"{c.concept}({c.score:.1f}:{c.phrases[:2]})" for c in concepts[:3])
            if concepts
            else "(generic nsfw)"
        )
    )
    if mutable and mutable.get("action"):
        notes.append(f"nsfw action_field={mutable.get('action')}")

    emb_limit = int(fcfg.get("max_embeddings", 1))
    lora_limit = int(
        max_action_loras
        if max_action_loras is not None
        else fcfg.get("max_action_loras", 1)
    )

    ff_hits = match_ffrince(
        cfg,
        mutable=mutable,
        extra_hints=scene_hints,
        positive_prompt=positive_prompt,
        limit=emb_limit,
        concepts=concepts,
        used_names=used_embeddings,
    )
    lora_hits = match_action_loras(
        conn,
        concepts=concepts,
        limit=lora_limit,
        base_model_prefer=family,
        used_names=used_loras,
    )

    prioritize = bool(fcfg.get("prioritize_over_other_ai_emb", True))
    replace_loras = bool(fcfg.get("replace_action_loras", True))

    from prompt_factory.db.assets import is_negative_embedding_name

    kept: list[AiExtra] = []
    for e in extras:
        if e.kind == "embedding":
            if is_negative_embedding_name(e.name or e.rel_path):
                kept.append(e)
            elif "ffrince" in (e.rel_path or "").lower() or (e.name or "").startswith("FFF_"):
                continue  # re-add matched
            elif prioritize:
                notes.append(f"nsfw: demoted emb {e.name or e.rel_path}")
            else:
                kept.append(e)
        elif e.kind == "lora":
            if replace_loras and lora_hits:
                # drop previous AI action/style loras; base enhancers are in character pack not here
                notes.append(f"nsfw: replaced AI lora {e.name or e.rel_path}")
                continue
            kept.append(e)
        else:
            kept.append(e)
    extras = kept

    # Add action LoRAs first (then FFrince emb) — stitch order: emb then lora tags for AI block
    for lh in lora_hits:
        extras.append(
            AiExtra(
                kind="lora",
                rel_path=lh.rel_path,
                weight=lh.weight,
                name=lh.name,
                triggers=lh.triggers or "",
            )
        )
        notes.append(
            f"nsfw lora: +{lh.name} (concept={lh.concept}, score={lh.score:.1f}"
            f"{'; triggers=' + lh.triggers[:60] if lh.triggers else ''})"
        )
        if used_loras is not None:
            used_loras.add(lh.name.lower())

    for h in ff_hits:
        extras.insert(
            0,
            AiExtra(
                kind="embedding",
                rel_path=h.rel_path,
                weight=1.0,
                name=h.name,
            ),
        )
        notes.append(
            f"ffrince: +{h.name} (concept={h.concept or '?'}, score={h.score:.1f}, {h.matched[:3]})"
        )
        if used_embeddings is not None:
            used_embeddings.add(h.name.lower())

    if not ff_hits:
        notes.append("ffrince: no match")
    if concepts and not lora_hits:
        notes.append("nsfw lora: no DB match for concepts")

    return extras, notes


def ffrince_candidates_for_llm(
    cfg: dict | None,
    *,
    mutable: dict[str, Any] | None = None,
    limit: int = 12,
) -> list[dict[str, Any]]:
    blob = _scene_blob(mutable)
    concepts = detect_concepts(blob)
    hits = match_ffrince(cfg, mutable=mutable, limit=max(4, limit // 2), concepts=concepts)
    catalog = list_ffrince_embeddings(cfg)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for h in hits:
        seen.add(h.name.lower())
        out.append(
            {
                "kind": "embedding",
                "name": h.name,
                "rel_path": h.rel_path,
                "default_weight": 1.0,
                "categories": ["nsfw", "ffrince", h.concept or "priority"],
                "triggers": h.name,
                "example_prompt": f"embedding:FFrince\\{h.name}",
                "ffrince_score": h.score,
            }
        )
    for c in catalog:
        if c["name"].lower() in seen:
            continue
        # prefer catalog items that match concept emb tokens
        stem = c["name"].lower()
        if concepts:
            ok = False
            for ch in concepts:
                if any(t in stem for t in CONCEPTS[ch.concept]["emb"]):
                    ok = True
                    break
            if not ok and len(out) > 4:
                continue
        out.append(c)
        if len(out) >= limit:
            break
    return out[:limit]
