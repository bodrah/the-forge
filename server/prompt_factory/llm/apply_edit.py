"""Apply LLM JSON edit → MutableFields + AiExtra list with hard caps."""
from __future__ import annotations

import sqlite3
from typing import Any

from prompt_factory.db.assets import get_asset_by_path, search_assets
from prompt_factory.stitch.stitcher import AiExtra, MutableFields, clamp_ai_extras


def resolve_ai_extras_from_llm(
    conn: sqlite3.Connection,
    llm_obj: dict[str, Any],
    *,
    max_loras: int = 2,
    max_embeddings: int = 1,
) -> tuple[list[AiExtra], list[str]]:
    """Map LLM loras/embeddings arrays to AiExtra using DB paths only."""
    extras: list[AiExtra] = []
    warnings: list[str] = []

    for item in llm_obj.get("loras") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("path") or "").strip()
        weight = float(item.get("weight", 0.7))
        asset = _find_asset(conn, name, kind="lora")
        if not asset:
            warnings.append(f"Unknown LoRA ignored: {name}")
            continue
        if asset.get("is_base_stack"):
            warnings.append(f"Base-stack LoRA not counted/picked: {name}")
            continue
        extras.append(
            AiExtra(
                kind="lora",
                rel_path=asset["rel_path"],
                weight=weight if weight > 0 else float(asset.get("default_weight") or 0.7),
                name=asset["name"],
            )
        )

    for item in llm_obj.get("embeddings") or []:
        if isinstance(item, str):
            item = {"name": item}
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("path") or "").strip()
        asset = _find_asset(conn, name, kind="embedding")
        if not asset:
            warnings.append(f"Unknown embedding ignored: {name}")
            continue
        if asset.get("is_base_stack"):
            warnings.append(f"Base-stack embedding skipped: {name}")
            continue
        extras.append(
            AiExtra(kind="embedding", rel_path=asset["rel_path"], weight=1.0, name=asset["name"])
        )

    loras, embs, w2 = clamp_ai_extras(
        extras, max_loras=max_loras, max_embeddings=max_embeddings
    )
    return loras + embs, warnings + w2


def _find_asset(conn: sqlite3.Connection, name_or_path: str, *, kind: str):
    if not name_or_path:
        return None
    # exact path
    row = get_asset_by_path(conn, name_or_path.replace("/", "\\"))
    if row and row["kind"] == kind:
        return row
    # by name stem
    r = conn.execute(
        "SELECT * FROM assets WHERE kind = ? AND active = 1 AND "
        "(name = ? OR rel_path LIKE ? OR rel_path LIKE ?) LIMIT 1",
        (
            kind,
            name_or_path,
            f"%\\{name_or_path}",
            f"%\\{name_or_path}.%",
        ),
    ).fetchone()
    return dict(r) if r else None


def mutable_from_llm(
    llm_obj: dict[str, Any], previous: MutableFields
) -> MutableFields:
    d = previous.as_dict()
    for key in d:
        if key in llm_obj and llm_obj[key] is not None:
            d[key] = str(llm_obj[key])
    return MutableFields.from_dict(d)


def build_candidate_shortlist(
    conn: sqlite3.Connection,
    *,
    categories: list[str] | None = None,
    base_model: str = "illustrious",
    limit: int = 8,
) -> list[dict[str, Any]]:
    cats = categories or ["clothing", "outfit", "style", "concept", "pose", "setting"]
    loras = search_assets(
        conn,
        kind="lora",
        categories=cats,
        base_model=base_model,
        exclude_base_stack=True,
        limit=limit,
    )
    embs = search_assets(
        conn,
        kind="embedding",
        base_model=base_model,
        exclude_base_stack=True,
        limit=max(2, limit // 2),
    )
    return loras + embs
