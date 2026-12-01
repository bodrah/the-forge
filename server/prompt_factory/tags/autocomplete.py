"""Tag autocomplete from SQLite (danbooru/e621)."""
from __future__ import annotations

import sqlite3
from typing import Any, Sequence


def _field(row: Any, key: str, index: int) -> Any:
    if isinstance(row, sqlite3.Row):
        return row[key]
    if isinstance(row, dict):
        return row[key]
    return row[index]


def autocomplete(
    conn: sqlite3.Connection,
    prefix: str,
    *,
    sources: Sequence[str] | None = None,
    limit: int = 30,
    min_count: int = 0,
) -> list[dict[str, Any]]:
    """
    Prefix search for tags. Returns list of {tag, source, category, post_count}.
    Underscores in the prefix are literal (danbooru style), not SQL wildcards.
    """
    prefix = (prefix or "").strip().replace(" ", "_")
    if not prefix:
        return []

    like = _like_prefix(prefix)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    # Alias hits
    alias_sql = """
        SELECT a.canonical_tag AS tag, a.source AS source,
               COALESCE(t.category, 0) AS category,
               COALESCE(t.post_count, 0) AS post_count
        FROM tag_aliases a
        LEFT JOIN tags t ON t.tag = a.canonical_tag AND t.source = a.source
        WHERE a.alias LIKE ? ESCAPE '\\'
    """
    params: list[Any] = [like]
    if sources:
        alias_sql += f" AND a.source IN ({','.join('?' * len(sources))})"
        params.extend(sources)
    alias_sql += " LIMIT ?"
    params.append(limit)

    try:
        rows = conn.execute(alias_sql, params).fetchall()
    except sqlite3.Error:
        rows = []

    for r in rows:
        tag = _field(r, "tag", 0)
        if not tag or tag in seen:
            continue
        pc = int(_field(r, "post_count", 3) or 0)
        if min_count and pc < min_count:
            continue
        seen.add(tag)
        out.append(
            {
                "tag": tag,
                "source": _field(r, "source", 1),
                "category": _field(r, "category", 2),
                "post_count": pc,
                "via_alias": True,
            }
        )

    if len(out) >= limit:
        return out[:limit]

    sql = """
        SELECT tag, source, category, post_count FROM tags
        WHERE tag LIKE ? ESCAPE '\\'
    """
    params = [like]
    if sources:
        sql += f" AND source IN ({','.join('?' * len(sources))})"
        params.extend(sources)
    if min_count:
        sql += " AND post_count >= ?"
        params.append(min_count)
    sql += " ORDER BY post_count DESC, tag ASC LIMIT ?"
    params.append(limit - len(out))

    for r in conn.execute(sql, params).fetchall():
        tag = _field(r, "tag", 0)
        if tag in seen:
            continue
        seen.add(tag)
        out.append(
            {
                "tag": tag,
                "source": _field(r, "source", 1),
                "category": _field(r, "category", 2),
                "post_count": int(_field(r, "post_count", 3) or 0),
                "via_alias": False,
            }
        )
    return out


def _like_prefix(prefix: str) -> str:
    # Escape % and \ only — underscores are real characters in booru tags
    esc = prefix.replace("\\", "\\\\").replace("%", "\\%")
    return esc + "%"


def tag_exists(conn: sqlite3.Connection, tag: str) -> bool:
    tag = tag.strip().replace(" ", "_")
    row = conn.execute(
        "SELECT 1 FROM tags WHERE tag = ? LIMIT 1", (tag,)
    ).fetchone()
    if row:
        return True
    row = conn.execute(
        "SELECT 1 FROM tag_aliases WHERE alias = ? LIMIT 1", (tag,)
    ).fetchone()
    return bool(row)
