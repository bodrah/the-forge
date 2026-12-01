"""Import danbooru/e621 tag CSVs from dbr-e621-lists-archive."""
from __future__ import annotations

import csv
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence


@dataclass
class ImportReport:
    source: str
    file_name: str
    rows: int = 0
    inserted: int = 0
    errors: int = 0


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _detect_source(path: Path) -> str:
    n = path.name.lower()
    if "e621" in n and "danbooru" in n:
        return "merged"
    if "e621" in n:
        return "e621"
    if "danbooru" in n or "dbr" in n:
        return "danbooru"
    if "gelbooru" in n:
        return "gelbooru"
    return "unknown"


def import_tag_csv(
    conn: sqlite3.Connection,
    csv_path: str | Path,
    *,
    source: str | None = None,
    clear_source: bool = False,
) -> ImportReport:
    """
    Import a tag list CSV.

    Supports common layouts:
      - tag,category,count
      - tag,category,count,aliases...
      - first column tag, second category, third count
    """
    path = Path(csv_path)
    if not path.is_file():
        raise FileNotFoundError(path)
    src = source or _detect_source(path)
    report = ImportReport(source=src, file_name=path.name)

    if clear_source:
        conn.execute("DELETE FROM tags WHERE source = ?", (src,))
        conn.execute("DELETE FROM tag_aliases WHERE source = ?", (src,))

    # Large imports: batch
    batch: list[tuple] = []
    alias_batch: list[tuple] = []

    with path.open(encoding="utf-8", errors="replace", newline="") as f:
        # sniff
        sample = f.read(4096)
        f.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",\t")
        except csv.Error:
            dialect = csv.excel
        reader = csv.reader(f, dialect)
        header = next(reader, None)
        # detect if header
        has_header = False
        if header:
            h0 = (header[0] or "").lower()
            if h0 in ("tag", "name", "token", "string"):
                has_header = True
            else:
                # first row is data
                f.seek(0)
                reader = csv.reader(f, dialect)

        for row in reader:
            report.rows += 1
            if not row or not row[0].strip():
                continue
            tag = row[0].strip().replace(" ", "_")
            try:
                category = int(float(row[1])) if len(row) > 1 and row[1] != "" else 0
            except ValueError:
                category = 0
            try:
                count = int(float(row[2])) if len(row) > 2 and row[2] != "" else 0
            except ValueError:
                count = 0
            batch.append((tag, src, category, count))
            # remaining columns as aliases
            for alias in row[3:]:
                a = (alias or "").strip().replace(" ", "_")
                if a and a != tag:
                    alias_batch.append((a, tag, src))
            if len(batch) >= 5000:
                _flush(conn, batch, alias_batch, report)
                batch.clear()
                alias_batch.clear()

    if batch:
        _flush(conn, batch, alias_batch, report)

    conn.execute(
        """
        INSERT INTO tag_list_meta(source, file_name, imported_at, row_count)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(source) DO UPDATE SET
          file_name=excluded.file_name,
          imported_at=excluded.imported_at,
          row_count=excluded.row_count
        """,
        (src, path.name, _now(), report.inserted),
    )
    conn.commit()
    return report


def _flush(conn, batch, alias_batch, report: ImportReport) -> None:
    try:
        conn.executemany(
            """
            INSERT INTO tags(tag, source, category, post_count)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(tag, source) DO UPDATE SET
              category=excluded.category,
              post_count=excluded.post_count
            """,
            batch,
        )
        report.inserted += len(batch)
        if alias_batch:
            conn.executemany(
                """
                INSERT OR IGNORE INTO tag_aliases(alias, canonical_tag, source)
                VALUES (?, ?, ?)
                """,
                alias_batch,
            )
    except Exception:
        report.errors += len(batch)
        raise


def import_tag_dir(
    conn: sqlite3.Connection,
    directory: str | Path,
    patterns: Sequence[str] | None = None,
) -> list[ImportReport]:
    d = Path(directory)
    if not d.is_dir():
        return []
    files = sorted(d.glob("*.csv"))
    if patterns:
        # reserved for future glob filters
        pass
    reports = []
    for f in files:
        reports.append(import_tag_csv(conn, f))
    return reports
