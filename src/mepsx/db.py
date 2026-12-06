"""SQLite helpers."""

from __future__ import annotations

import sqlite3
from importlib import resources
from pathlib import Path


def connect(path: str | Path) -> sqlite3.Connection:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p, timeout=60)
    con.row_factory = sqlite3.Row
    con.executescript(resources.files("mepsx").joinpath("schema.sql").read_text("utf-8"))
    _ensure_column(con, "coding_meta", "reasoning_effort", "TEXT")
    return con


def _ensure_column(con: sqlite3.Connection, table: str, column: str, declaration: str) -> None:
    """Add a column when an existing database was created before schema.sql grew it."""
    have = {row[1] for row in con.execute(f"PRAGMA table_info({table})")}
    if column not in have:
        con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")
