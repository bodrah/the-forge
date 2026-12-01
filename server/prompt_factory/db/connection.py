"""SQLite connection + schema bootstrap."""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Iterable

SCHEMA_PATH = Path(__file__).with_name("schema.sql")

DEFAULT_CATEGORIES = [
    "locked_stack",
    "detailer",
    "style",
    "quality",
    "character",
    "clothing",
    "outfit",
    "pose",
    "action",
    "expression",
    "setting",
    "lighting",
    "camera",
    "concept",
    "nsfw",
    "sfw",
    "composition",
    "body",
    "hair",
    "eyes",
    "other",
]


def connect(db_file: str | Path) -> sqlite3.Connection:
    path = Path(db_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_db(conn: sqlite3.Connection, categories: Iterable[str] | None = None) -> None:
    sql = SCHEMA_PATH.read_text(encoding="utf-8")
    conn.executescript(sql)
    cats = list(categories) if categories else DEFAULT_CATEGORIES
    for name in cats:
        conn.execute("INSERT OR IGNORE INTO categories(name) VALUES (?)", (name,))
    conn.commit()


def ensure_db(db_file: str | Path, categories: Iterable[str] | None = None) -> sqlite3.Connection:
    conn = connect(db_file)
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='assets'"
    ).fetchone()
    if not row:
        init_db(conn, categories)
    else:
        # Migrate: require abs_path + root_path columns (v1 multi-root)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(assets)").fetchall()}
        if "root_path" not in cols or "comfy_ref" not in cols:
            conn.close()
            path = Path(db_file)
            for suffix in ("", "-wal", "-shm"):
                p = Path(str(path) + suffix) if suffix else path
                if p.is_file():
                    p.unlink()
            conn = connect(db_file)
            init_db(conn, categories)
        else:
            for name in categories or DEFAULT_CATEGORIES:
                conn.execute("INSERT OR IGNORE INTO categories(name) VALUES (?)", (name,))
            conn.commit()
    return conn


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {k: row[k] for k in row.keys()}
