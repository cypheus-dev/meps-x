"""Dictionary-based topic tagging of posts (regex terms in a YAML file).

Dictionary format (see ``examples/dictionaries/``)::

    topics:
      <topic>:
        description: ...
        terms:
          - {name: label, re: 'regex', cs: false, amb: false, not_before: 'regex', not_after: 'regex'}

``cs`` = case-sensitive, ``amb`` = ambiguous term (reported separately as "strict" vs "all"),
``not_before`` / ``not_after`` = false-positive filters tested on the 40 characters around the match.
URLs and @mentions are removed before matching; hashtags are kept.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import yaml

URL = re.compile(r"https?://\S+|www\.\S+")
MENTION = re.compile(r"@\w+")


def load_dictionary(path: str | Path) -> list[dict]:
    cfg = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    terms = []
    for topic, t in cfg["topics"].items():
        for term in t["terms"]:
            terms.append({
                "topic": topic,
                "name": term["name"],
                "amb": 1 if term.get("amb") else 0,
                "re": re.compile(term["re"], 0 if term.get("cs") else re.IGNORECASE),
                "nb": re.compile(term["not_before"]) if term.get("not_before") else None,
                "na": re.compile(term["not_after"], re.IGNORECASE) if term.get("not_after") else None,
            })  # fmt: skip
    return terms


def clean(s: str | None) -> str:
    return MENTION.sub(" ", URL.sub(" ", s or ""))


def _find(term: dict, text: str) -> str | None:
    for m in term["re"].finditer(text):
        if term["nb"] and term["nb"].search(text[max(0, m.start() - 40) : m.start()]):
            continue
        if term["na"] and term["na"].search(text[m.end() : m.end() + 40]):
            continue
        return m.group(0)
    return None


def tag_text(terms: list[dict], text: str | None) -> list[tuple[str, str, int, str]]:
    text = clean(text)
    out = []
    if not text.strip():
        return out
    for t in terms:
        g = _find(t, text)
        if g is not None:
            out.append((t["topic"], t["name"], t["amb"], g.lower()[:60]))
    return out


def tag_posts(con: sqlite3.Connection, terms: list[dict]) -> dict:
    """Re-tag all posts (idempotent: delete + rebuild in one transaction)."""
    rows, n = [], 0
    for pid, text, rtext in con.execute("SELECT post_id, text, referenced_text FROM posts").fetchall():
        n += 1
        for src, s in (("text", text), ("referenced", rtext)):
            for topic, name, amb, g in tag_text(terms, s):
                rows.append((pid, topic, name, src, amb, g))
    with con:
        con.execute("DELETE FROM post_topics")
        con.executemany("INSERT OR IGNORE INTO post_topics VALUES(?,?,?,?,?,?)", rows)
    return {"posts": n, "rows": len(rows), "terms": len(terms)}
