"""LTX LoRA stack: always-on enhancers + optional DB picks, max_total cap."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence


@dataclass
class LtxLoraSlot:
    name: str
    comfy_ref: str
    abs_path: str | None = None
    strength: float = 1.0
    vs: float = 1.0  # video strength (DaSiWa loader)
    as_: float = 1.0  # audio strength
    is_base_stack: bool = False
    source: str = "enhancer"  # enhancer | db | distilled | manual

    def to_dasiwa_slot(self) -> dict[str, Any]:
        return {
            "on": True,
            "lora": self.comfy_ref.replace("\\", "/"),
            "str": float(self.strength),
            "vs": float(self.vs),
            "as": float(self.as_),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "comfy_ref": self.comfy_ref,
            "abs_path": self.abs_path,
            "strength": self.strength,
            "vs": self.vs,
            "as": self.as_,
            "is_base_stack": self.is_base_stack,
            "source": self.source,
        }


def _enhancers_from_cfg(cfg: dict) -> list[LtxLoraSlot]:
    ltx = cfg.get("ltx") or {}
    loras = ltx.get("loras") or {}
    out: list[LtxLoraSlot] = []
    for e in loras.get("enhancers") or []:
        if e.get("enabled", True) is False:
            continue  # per-LoRA toggle from the LTX tab's LoRAs panel
        out.append(
            LtxLoraSlot(
                name=str(e.get("name") or Path(e.get("file", "lora")).stem),
                comfy_ref=str(
                    e.get("comfy_ref")
                    or e.get("file")
                    or e.get("abs_path")
                    or ""
                ),
                abs_path=e.get("abs_path"),
                strength=float(e.get("strength", 1.0)),
                vs=float(e.get("vs", 1.0)),
                as_=float(e.get("as", 1.0)),
                is_base_stack=True,
                source="enhancer",
            )
        )
    return out


def search_ltx_loras(
    conn: sqlite3.Connection,
    cfg: dict,
    *,
    query: str | None = None,
    limit: int = 12,
    exclude_names: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Query assets DB for LTX-2.3 LoRAs (not still-image Illustrious stack)."""
    ltx = (cfg.get("ltx") or {}).get("loras") or {}
    path_key = ltx.get("db_path_contains") or "LTX-2.3"
    exclude = {n.lower() for n in (exclude_names or [])}

    sql = """
        SELECT id, name, rel_path, abs_path, comfy_ref, default_weight,
               triggers, example_prompt, base_model, is_base_stack
        FROM assets
        WHERE kind = 'lora' AND active = 1
          AND (
            base_model = 'ltx'
            OR rel_path LIKE ?
            OR abs_path LIKE ?
            OR comfy_ref LIKE ?
          )
    """
    like = f"%{path_key}%"
    params: list[Any] = [like, like, like]
    if query:
        sql += " AND (name LIKE ? OR triggers LIKE ? OR example_prompt LIKE ?)"
        q = f"%{query}%"
        params.extend([q, q, q])
    sql += " ORDER BY name LIMIT ?"
    params.append(limit * 3)  # over-fetch then filter excludes

    rows = conn.execute(sql, params).fetchall()
    out = []
    for r in rows:
        name = r["name"] if not isinstance(r, tuple) else r[1]
        if str(name).lower() in exclude:
            continue
        if isinstance(r, sqlite3.Row):
            d = dict(r)
        else:
            d = {
                "id": r[0],
                "name": r[1],
                "rel_path": r[2],
                "abs_path": r[3],
                "comfy_ref": r[4],
                "default_weight": r[5],
                "triggers": r[6],
                "example_prompt": r[7],
                "base_model": r[8],
                "is_base_stack": r[9],
            }
        # prefer comfy_ref under LTX-2.3/
        ref = d.get("comfy_ref") or d.get("rel_path") or ""
        if "LTX-2.3" not in ref.replace("/", "\\") and d.get("rel_path"):
            # build from rel if needed
            rp = d["rel_path"].replace("/", "\\")
            if "loras\\" in rp.lower():
                ref = rp.split("loras\\", 1)[-1]
            else:
                ref = rp
        d["comfy_ref"] = ref.replace("\\", "/")
        out.append(d)
        if len(out) >= limit:
            break
    return out


def build_ltx_lora_stack(
    cfg: dict,
    *,
    conn: sqlite3.Connection | None = None,
    extra_from_db: Sequence[dict[str, Any]] | None = None,
    extra_names: Sequence[str] | None = None,
) -> list[LtxLoraSlot]:
    """
    Final stack for one LTX I2V job:
      distilled (if enabled, first — 9in1 quality) + enhancers + DB/manual extras
      truncated to max_total (default 3). Distilled is never dropped when enabled.
    """
    ltx = (cfg.get("ltx") or {}).get("loras") or {}
    max_total = int(ltx.get("max_total", 3))
    stack: list[LtxLoraSlot] = []
    used: set[str] = set()

    def _add(slot: LtxLoraSlot) -> None:
        key = slot.name.lower()
        stem = Path(slot.comfy_ref).stem.lower()
        if key in used or stem in used:
            return
        stack.append(slot)
        used.add(key)
        used.add(stem)

    # distilled first (9in1 ManualSigmas path depends on it)
    dist = ltx.get("distilled_lora") or {}
    if dist.get("enabled"):
        n = Path(dist.get("abs_path") or dist.get("comfy_name") or "distilled").stem
        _add(
            LtxLoraSlot(
                name=n,
                comfy_ref=str(dist.get("comfy_name") or dist.get("abs_path")),
                abs_path=dist.get("abs_path"),
                strength=float(dist.get("strength", 0.5)),
                source="distilled",
            )
        )

    for s in _enhancers_from_cfg(cfg):
        _add(s)

    # explicit extras (from UI/AI)
    for e in extra_from_db or []:
        name = str(e.get("name") or Path(str(e.get("comfy_ref") or e.get("rel_path") or "x")).stem)
        ref = str(e.get("comfy_ref") or e.get("rel_path") or name)
        _add(
            LtxLoraSlot(
                name=name,
                comfy_ref=ref.replace("\\", "/"),
                abs_path=e.get("abs_path"),
                strength=float(e.get("default_weight") or e.get("strength") or 1.0),
                source=str(e.get("source") or "db"),
            )
        )

    # resolve extra_names via DB if connected
    if conn is not None and extra_names:
        for nm in extra_names:
            if nm.lower() in used:
                continue
            hits = search_ltx_loras(conn, cfg, query=nm, limit=3, exclude_names=list(used))
            hit = next(
                (
                    h
                    for h in hits
                    if h["name"].lower() == nm.lower() or nm.lower() in h["name"].lower()
                ),
                None,
            )
            if not hit and hits:
                hit = hits[0]
            if hit:
                _add(
                    LtxLoraSlot(
                        name=hit["name"],
                        comfy_ref=str(hit.get("comfy_ref") or hit.get("rel_path")),
                        abs_path=hit.get("abs_path"),
                        strength=float(hit.get("default_weight") or 1.0),
                        source="db",
                    )
                )

    if len(stack) > max_total:
        # Never drop distilled; prefer enhancers over free extras
        distilled = [s for s in stack if s.source == "distilled"]
        enh = [s for s in stack if s.is_base_stack or s.source == "enhancer"]
        rest = [
            s
            for s in stack
            if s.source not in ("distilled", "enhancer") and not s.is_base_stack
        ]
        room = max(0, max_total - len(distilled))
        keep_enh = enh[:room]
        room2 = max(0, room - len(keep_enh))
        stack = distilled + keep_enh + rest[:room2]

    return stack[:max_total]


def to_dasiwa_loader_json(slots: Sequence[LtxLoraSlot], total_slots: int = 10) -> list[dict[str, Any]]:
    """Pad to DaSiWa_LTX2LoraLoader stack_data (10 slots in current DaSiWa nodes)."""
    out = [s.to_dasiwa_slot() for s in slots]
    while len(out) < total_slots:
        out.append({"on": False, "lora": "None", "str": 1, "vs": 1, "as": 1})
    return out[:total_slots]


def pin_ltx_enhancers_in_db(conn: sqlite3.Connection, cfg: dict) -> int:
    """Mark LTX enhancer files as is_base_stack + categories."""
    from prompt_factory.db.assets import set_asset_categories

    n = 0
    for e in ((cfg.get("ltx") or {}).get("loras") or {}).get("enhancers") or []:
        name = e.get("name") or Path(e.get("file", "")).stem
        file = e.get("file") or ""
        rows = conn.execute(
            """
            SELECT id FROM assets WHERE kind='lora' AND (
              name = ? OR rel_path LIKE ? OR abs_path LIKE ? OR comfy_ref LIKE ?
            )
            """,
            (name, f"%{file}%", f"%{file}%", f"%{file}%"),
        ).fetchall()
        for r in rows:
            aid = r[0] if not isinstance(r, sqlite3.Row) else r["id"]
            conn.execute(
                "UPDATE assets SET is_base_stack=1, user_locked=1, base_model='ltx' WHERE id=?",
                (aid,),
            )
            set_asset_categories(
                conn, aid, ["locked_stack", "ltx", "motion", "enhancer"], replace=False
            )
            n += 1
    # also tag all LTX-2.3 path assets as base_model ltx
    conn.execute(
        """
        UPDATE assets SET base_model='ltx'
        WHERE kind='lora' AND (
          rel_path LIKE '%LTX-2.3%' OR abs_path LIKE '%LTX-2.3%' OR comfy_ref LIKE '%LTX-2.3%'
        )
        """
    )
    conn.commit()
    return n
