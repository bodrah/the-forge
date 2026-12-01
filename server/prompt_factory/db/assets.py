"""Asset registry queries: LoRAs / embeddings multi-category."""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Iterable, Sequence


def get_asset_by_path(conn: sqlite3.Connection, path: str) -> dict[str, Any] | None:
    """Lookup by abs_path, comfy_ref, or rel_path."""
    p = path.replace("/", "\\")
    row = conn.execute(
        """
        SELECT * FROM assets
        WHERE abs_path = ? OR abs_path = ? OR comfy_ref = ? OR rel_path = ?
           OR name = ?
        LIMIT 1
        """,
        (path, p, p, p, Path(p).stem if p else path),
    ).fetchone()
    return dict(row) if row else None


def comfy_ref_from_rel(rel_path: str) -> str:
    """Strip leading loras\\ or embeddings\\ for Comfy token paths."""
    p = rel_path.replace("/", "\\")
    low = p.lower()
    for prefix in ("loras\\", "embeddings\\"):
        if low.startswith(prefix):
            return p[len(prefix) :]
    return p


def get_asset_categories(conn: sqlite3.Connection, asset_id: int) -> list[str]:
    rows = conn.execute(
        """
        SELECT c.name FROM categories c
        JOIN asset_categories ac ON ac.category_id = c.id
        WHERE ac.asset_id = ?
        ORDER BY c.name
        """,
        (asset_id,),
    ).fetchall()
    return [r[0] for r in rows]


def set_asset_categories(
    conn: sqlite3.Connection,
    asset_id: int,
    category_names: Sequence[str],
    *,
    replace: bool = True,
) -> None:
    if replace:
        conn.execute("DELETE FROM asset_categories WHERE asset_id = ?", (asset_id,))
    for name in category_names:
        name = name.strip().lower()
        if not name:
            continue
        conn.execute("INSERT OR IGNORE INTO categories(name) VALUES (?)", (name,))
        cid = conn.execute("SELECT id FROM categories WHERE name = ?", (name,)).fetchone()[0]
        conn.execute(
            "INSERT OR IGNORE INTO asset_categories(asset_id, category_id) VALUES (?, ?)",
            (asset_id, cid),
        )


def upsert_scanned_asset(
    conn: sqlite3.Connection,
    *,
    kind: str,
    name: str,
    root_path: str,
    rel_path: str,
    abs_path: str,
    base_model: str | None,
    file_size: int,
    mtime_ns: int,
    sha256: str | None,
    now: str,
    inferred_categories: Sequence[str] | None = None,
    triggers: str | None = None,
    example_prompt: str | None = None,
) -> tuple[str, int]:
    """
    Insert or update from filesystem scan.
    Identity key is abs_path (unique across F:/ D:/ G:/ roots).
    Returns (action, asset_id) where action is 'new' | 'updated' | 'skipped'.
    """
    abs_path = str(Path(abs_path))
    comfy_ref = comfy_ref_from_rel(rel_path)
    row = conn.execute("SELECT * FROM assets WHERE abs_path = ?", (abs_path,)).fetchone()
    existing = dict(row) if row else None
    if existing:
        same = (
            int(existing["file_size"]) == int(file_size)
            and int(existing["mtime_ns"]) == int(mtime_ns)
        )
        if same:
            conn.execute(
                """
                UPDATE assets SET last_seen = ?, active = 1, root_path = ?,
                  rel_path = ?, comfy_ref = ? WHERE id = ?
                """,
                (now, root_path, rel_path, comfy_ref, existing["id"]),
            )
            return "skipped", int(existing["id"])

        if existing["user_locked"]:
            conn.execute(
                """
                UPDATE assets SET
                  file_size = ?, mtime_ns = ?, sha256 = COALESCE(?, sha256),
                  root_path = ?, rel_path = ?, comfy_ref = ?,
                  last_seen = ?, active = 1,
                  base_model = COALESCE(base_model, ?)
                WHERE id = ?
                """,
                (
                    file_size,
                    mtime_ns,
                    sha256,
                    root_path,
                    rel_path,
                    comfy_ref,
                    now,
                    base_model,
                    existing["id"],
                ),
            )
        else:
            conn.execute(
                """
                UPDATE assets SET
                  file_size = ?, mtime_ns = ?, sha256 = COALESCE(?, sha256),
                  root_path = ?, rel_path = ?, comfy_ref = ?,
                  last_seen = ?, active = 1,
                  base_model = COALESCE(?, base_model),
                  triggers = CASE
                    WHEN triggers IS NULL OR triggers = '' THEN COALESCE(?, triggers)
                    ELSE triggers END,
                  example_prompt = CASE
                    WHEN example_prompt IS NULL OR example_prompt = '' THEN COALESCE(?, example_prompt)
                    ELSE example_prompt END
                WHERE id = ?
                """,
                (
                    file_size,
                    mtime_ns,
                    sha256,
                    root_path,
                    rel_path,
                    comfy_ref,
                    now,
                    base_model,
                    triggers,
                    example_prompt,
                    existing["id"],
                ),
            )
            if inferred_categories:
                set_asset_categories(
                    conn, int(existing["id"]), inferred_categories, replace=False
                )
        return "updated", int(existing["id"])

    cur = conn.execute(
        """
        INSERT INTO assets (
          kind, name, root_path, rel_path, abs_path, comfy_ref, base_model,
          file_size, mtime_ns, sha256, triggers, example_prompt,
          first_seen, last_seen, active
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
        """,
        (
            kind,
            name,
            root_path,
            rel_path,
            abs_path,
            comfy_ref,
            base_model,
            file_size,
            mtime_ns,
            sha256,
            triggers or "",
            example_prompt or "",
            now,
            now,
        ),
    )
    asset_id = int(cur.lastrowid)
    if inferred_categories:
        set_asset_categories(conn, asset_id, inferred_categories, replace=True)
    return "new", asset_id


def search_assets(
    conn: sqlite3.Connection,
    *,
    kind: str | None = None,
    categories: Sequence[str] | None = None,
    base_model: str | None = None,
    query: str | None = None,
    exclude_base_stack: bool = True,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """Retrieve candidates for LLM shortlist / UI."""
    sql = [
        "SELECT DISTINCT a.* FROM assets a",
    ]
    params: list[Any] = []
    joins = []
    wheres = ["a.active = 1"]

    if categories:
        joins.append(
            "JOIN asset_categories ac ON ac.asset_id = a.id "
            "JOIN categories c ON c.id = ac.category_id"
        )
        placeholders = ",".join("?" * len(categories))
        wheres.append(f"c.name IN ({placeholders})")
        params.extend(categories)

    if query:
        joins.append("JOIN assets_fts fts ON fts.rowid = a.id")
        wheres.append("assets_fts MATCH ?")
        # FTS5: quote tokens simply
        params.append(query)

    sql.append(" ".join(joins))
    if kind:
        wheres.append("a.kind = ?")
        params.append(kind)
    if base_model:
        wheres.append("(a.base_model = ? OR a.base_model IS NULL OR a.base_model = 'unknown')")
        params.append(base_model)
    if exclude_base_stack:
        wheres.append("a.is_base_stack = 0")

    sql.append("WHERE " + " AND ".join(wheres))
    sql.append("ORDER BY a.name LIMIT ?")
    params.append(limit)

    rows = conn.execute(" ".join(sql), params).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["categories"] = get_asset_categories(conn, d["id"])
        out.append(d)
    return out


def mark_missing_inactive(
    conn: sqlite3.Connection, kind: str, seen_rel_paths: set[str]
) -> int:
    rows = conn.execute(
        "SELECT id, rel_path FROM assets WHERE kind = ? AND active = 1", (kind,)
    ).fetchall()
    n = 0
    for r in rows:
        if r["rel_path"] not in seen_rel_paths:
            conn.execute("UPDATE assets SET active = 0 WHERE id = ?", (r["id"],))
            n += 1
    return n


def format_lora_token(rel_or_comfy: str, weight: float) -> str:
    """Comfy style: <lora:illustrious\\name.safetensors:0.7> (path under loras/)."""
    p = comfy_ref_from_rel(rel_or_comfy).replace("/", "\\")
    low = p.lower()
    if not low.endswith((".safetensors", ".pt", ".ckpt", ".bin")):
        p = p + ".safetensors"
    return f"<lora:{p}:{weight:g}>"


def format_embedding_token(rel_or_comfy: str) -> str:
    """embedding:Lazy\\lazypos or embedding:WaiIL25PosC (no extension)."""
    p = comfy_ref_from_rel(rel_or_comfy).replace("/", "\\")
    for ext in (".safetensors", ".pt", ".bin"):
        if p.lower().endswith(ext):
            p = p[: -len(ext)]
            break
    return f"embedding:{p}"


def is_negative_embedding_name(name_or_path: str) -> bool:
    """Heuristic: EasyNegative / bad* / ng_* embeddings belong on the negative side."""
    n = (name_or_path or "").lower().replace("\\", "/")
    stem = n.split("/")[-1]
    for ext in (".safetensors", ".pt", ".bin"):
        if stem.endswith(ext):
            stem = stem[: -len(ext)]
    if "negative" in stem or stem.startswith("bad") or stem.startswith("ng_"):
        return True
    if stem in ("easynegative", "bad-hands-5", "badhandv4", "unrealisticdream"):
        return True
    return False
