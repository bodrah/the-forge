"""Stitch locked character + mutable fields + AI extras (capped).

Positive prompt layout (matches user / A1111-style blocks):

    {enhancers line — unlabeled}
    Hyperrealistic keywords stay with enhancers

    {concept}
    AI FFrince emb + action <lora:…> tags

    {triggers}
    activation words for those LoRAs

    {character}
    …

    {species_details}   # optional pack field
    …

    {eyes}              # omitted if empty
    …

    {hair}
    …

    {face}
    …

    {outfit}
    …

    {pose}
    …

    {lighting_camera}
    …

    {quality}
    …
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

from prompt_factory.db.assets import (
    format_embedding_token,
    format_lora_token,
    is_negative_embedding_name,
)
from prompt_factory.character.pack import snapshot_blocks

DEFAULT_MAX_LORAS = 2
DEFAULT_MAX_EMBEDDINGS = 1


@dataclass
class AiExtra:
    """One AI-selected LoRA or embedding (must exist in DB)."""

    kind: str  # lora | embedding
    rel_path: str
    weight: float = 0.7
    name: str = ""
    triggers: str = ""


@dataclass
class MutableFields:
    pose: str = ""
    action: str = ""
    outfit: str = ""
    setting: str = ""
    lighting: str = ""
    camera: str = ""
    nsfw_level: str = "sfw"
    extra_tags: str = ""

    def as_dict(self) -> dict[str, str]:
        return {
            "pose": self.pose,
            "action": self.action,
            "outfit": self.outfit,
            "setting": self.setting,
            "lighting": self.lighting,
            "camera": self.camera,
            "nsfw_level": self.nsfw_level,
            "extra_tags": self.extra_tags,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> "MutableFields":
        d = d or {}
        return cls(
            pose=str(d.get("pose", "") or ""),
            action=str(d.get("action", "") or ""),
            outfit=str(d.get("outfit", "") or ""),
            setting=str(d.get("setting", "") or ""),
            lighting=str(d.get("lighting", "") or ""),
            camera=str(d.get("camera", "") or ""),
            nsfw_level=str(d.get("nsfw_level", "sfw") or "sfw"),
            extra_tags=str(d.get("extra_tags", "") or ""),
        )


@dataclass
class StitchResult:
    positive: str
    negative: str
    ai_loras_used: list[AiExtra] = field(default_factory=list)
    ai_embeddings_used: list[AiExtra] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    positive_embeddings: list[str] = field(default_factory=list)
    negative_embeddings: list[str] = field(default_factory=list)
    blocks: dict[str, str] = field(default_factory=dict)


def _clean_block(text: str) -> str:
    t = " ".join(str(text or "").replace("\n", " ").split()).strip(" ,")
    while ", ," in t:
        t = t.replace(", ,", ",")
    while ",," in t:
        t = t.replace(",,", ",")
    return t.strip(" ,")


def _join_csv(parts: Sequence[str]) -> str:
    cleaned = []
    for p in parts:
        p = _clean_block(p)
        if p:
            cleaned.append(p)
    return ", ".join(cleaned)


def _dedupe_trigger_csv(text: str) -> str:
    seen: set[str] = set()
    out: list[str] = []
    for tag in str(text or "").replace("\n", ",").split(","):
        t = tag.strip()
        if not t:
            continue
        k = t.lower()
        if k in seen:
            continue
        seen.add(k)
        out.append(t)
    return ", ".join(out)


def clamp_ai_extras(
    extras: Sequence[AiExtra] | None,
    *,
    max_loras: int = DEFAULT_MAX_LORAS,
    max_embeddings: int = DEFAULT_MAX_EMBEDDINGS,
) -> tuple[list[AiExtra], list[AiExtra], list[str]]:
    warnings: list[str] = []
    loras: list[AiExtra] = []
    embs: list[AiExtra] = []
    for e in extras or []:
        if e.kind == "lora":
            if len(loras) >= max_loras:
                warnings.append(
                    f"Dropped LoRA {e.name or e.rel_path}: max {max_loras} AI LoRAs"
                )
                continue
            loras.append(e)
        elif e.kind == "embedding":
            if len(embs) >= max_embeddings:
                warnings.append(
                    f"Dropped embedding {e.name or e.rel_path}: "
                    f"max {max_embeddings} AI embedding"
                )
                continue
            embs.append(e)
        else:
            warnings.append(f"Unknown extra kind {e.kind!r}")
    return loras, embs, warnings


def _format_labeled_prompt(blocks: dict[str, str], order: Sequence[str]) -> str:
    """
    Render:

        unlabeled enhancers line

        {character}
        content

        {hair}
        content
        ...
    """
    chunks: list[str] = []
    for key in order:
        body = _clean_block(blocks.get(key) or "")
        if not body:
            continue
        if key == "enhancers":
            # Unlabeled top stack (user format)
            chunks.append(body)
            chunks.append("")  # blank line before first {block}
            continue
        chunks.append(f"{{{key}}}")
        chunks.append(body)
        chunks.append("")
    # trim trailing blank lines
    while chunks and chunks[-1] == "":
        chunks.pop()
    return "\n".join(chunks)


def stitch_prompt(
    character_pack: dict[str, Any],
    mutable: MutableFields | dict[str, Any] | None,
    *,
    ai_extras: Sequence[AiExtra] | None = None,
    max_loras: int = DEFAULT_MAX_LORAS,
    max_embeddings: int = DEFAULT_MAX_EMBEDDINGS,
) -> StitchResult:
    """
    Build positive as labeled blocks matching the user template:

      enhancers
      {concept}
      {triggers}
      {character}
      {species_details}
      {eyes}
      {hair}
      {face}
      {outfit}
      {pose}
      {lighting_camera}
      {quality}
    """
    pack_blocks = snapshot_blocks(character_pack)
    mut = (
        mutable
        if isinstance(mutable, MutableFields)
        else MutableFields.from_dict(mutable)
    )
    loras, embs, warnings = clamp_ai_extras(
        ai_extras, max_loras=max_loras, max_embeddings=max_embeddings
    )

    # {concept}: loaders only
    ai_pos_emb: list[str] = []
    ai_neg_emb: list[str] = []
    ai_lora_tags: list[str] = []
    trigger_parts: list[str] = []

    for e in embs:
        tok = format_embedding_token(e.rel_path)
        if is_negative_embedding_name(e.name or e.rel_path or tok):
            ai_neg_emb.append(tok)
        else:
            ai_pos_emb.append(tok)
            if e.triggers:
                trigger_parts.append(str(e.triggers).strip())

    for e in loras:
        ai_lora_tags.append(format_lora_token(e.rel_path, e.weight))
        if e.triggers and str(e.triggers).strip():
            trigger_parts.append(str(e.triggers).strip())

    concept_block = _join_csv(ai_pos_emb + ai_lora_tags)
    triggers_block = _dedupe_trigger_csv(", ".join(trigger_parts))

    # Scene splits to match user template
    outfit_block = _join_csv(
        [
            pack_blocks.get("outfit") or "",
            mut.outfit,
        ]
    )
    pose_block = _join_csv(
        [
            pack_blocks.get("pose") or "",
            mut.pose,
            mut.action,
            mut.extra_tags,
        ]
    )
    lighting_camera_block = _join_csv(
        [
            mut.lighting,
            mut.camera,
            mut.setting,
        ]
    )

    blocks: dict[str, str] = {
        "enhancers": _clean_block(pack_blocks.get("enhancers") or ""),
        "concept": concept_block,
        "triggers": triggers_block,
        "character": _clean_block(pack_blocks.get("character") or ""),
        "species_details": _clean_block(pack_blocks.get("species_details") or ""),
        "eyes": _clean_block(pack_blocks.get("eyes") or ""),
        "hair": _clean_block(pack_blocks.get("hair") or ""),
        "face": _clean_block(pack_blocks.get("face") or ""),
        "outfit": outfit_block,
        "pose": pose_block,
        "lighting_camera": lighting_camera_block,
        "quality": _clean_block(pack_blocks.get("quality") or ""),
    }

    order = (
        "enhancers",
        "concept",
        "triggers",
        "character",
        "species_details",
        "eyes",
        "hair",
        "face",
        "outfit",
        "pose",
        "lighting_camera",
        "quality",
    )
    positive = _format_labeled_prompt(blocks, order)

    negative = _join_csv(
        [
            " ".join(ai_neg_emb),
            pack_blocks.get("negative_base") or "",
        ]
    )

    from prompt_factory.comfy.prompt_parse import parse_embeddings

    return StitchResult(
        positive=positive,
        negative=negative,
        ai_loras_used=loras,
        ai_embeddings_used=embs,
        warnings=warnings,
        positive_embeddings=parse_embeddings(positive),
        negative_embeddings=parse_embeddings(negative),
        blocks=blocks,
    )
