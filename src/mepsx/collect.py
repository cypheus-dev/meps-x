"""Collection logic: handle import, verification, page ingestion, backfill and incremental updates.

Paging uses the ``until_id`` cursor (exclusive, snowflake ids are time-ordered), which is exact even when
several posts share a timestamp. An empty page is the real end of a window.
"""

from __future__ import annotations

import csv
import datetime as dt
import logging
import sqlite3
from pathlib import Path

from .sources import PostPage, PostQuery, PostSource

log = logging.getLogger("mepsx.collect")


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class AuthorMismatch(RuntimeError):
    """A page contained posts by someone other than the account it was requested for."""


def import_handles(con: sqlite3.Connection, csv_path: str | Path) -> int:
    """Import ``ep_id,handle`` pairs (CSV with header). Marks them ``unverified``."""
    n = 0
    with open(csv_path, newline="", encoding="utf-8-sig") as f, con:
        for row in csv.DictReader(f):
            handle = (row.get("handle") or "").strip().lstrip("@")
            if not handle:
                continue
            cur = con.execute(
                "UPDATE meps SET x_handle=?, x_handle_status='unverified', notes=COALESCE(?, notes) WHERE ep_id=?",
                (handle, row.get("notes") or None, int(row["ep_id"])),
            )
            n += cur.rowcount
    return n


def verify_handles(con: sqlite3.Connection, source: PostSource, window_start: str) -> dict:
    """Resolve handles to user ids via the source, store them and create ``fetch_state`` rows.

    The collection window per MEP is [max(window_start, mandate_start), mandate_end + 1 day).
    """
    rows = con.execute(
        "SELECT ep_id, x_handle, mandate_start, mandate_end FROM meps WHERE x_handle IS NOT NULL"
    ).fetchall()
    found = {u.username.lower(): u for u in source.lookup_users([r["x_handle"] for r in rows])}
    stats = {"verified": 0, "not_found": 0}
    with con:
        for r in rows:
            u = found.get(r["x_handle"].lower())
            if not u:
                con.execute("UPDATE meps SET x_handle_status='not_found' WHERE ep_id=?", (r["ep_id"],))
                stats["not_found"] += 1
                continue
            start = max(window_start, r["mandate_start"] or window_start)
            end = (
                (dt.date.fromisoformat(r["mandate_end"]) + dt.timedelta(days=1)).isoformat()
                if r["mandate_end"]
                else None
            )
            con.execute(
                "UPDATE meps SET x_handle=?, x_user_id=?, x_handle_status='verified', x_followers=?, x_checked_at=? "
                "WHERE ep_id=?",
                (u.username, u.id, u.followers, _now(), r["ep_id"]),
            )
            con.execute(
                "INSERT INTO fetch_state(x_user_id, handle, window_start, window_end) VALUES(?,?,?,?) "
                "ON CONFLICT(x_user_id) DO UPDATE SET handle=excluded.handle, window_start=excluded.window_start, "
                "window_end=excluded.window_end",
                (u.id, u.username, start, end),
            )
            stats["verified"] += 1
    return stats


def ingest_page(con: sqlite3.Connection, handle: str, page: PostPage, source_name: str, note: str = "") -> int:
    """Upsert one page of posts for ``handle``; aborts if any post has a foreign author id."""
    row = con.execute("SELECT x_user_id FROM meps WHERE lower(x_handle)=lower(?)", (handle,)).fetchone()
    if not row or not row[0]:
        raise ValueError(f"handle {handle!r} is not verified (run `mepsx handles verify`)")
    uid = row[0]
    bad = [p["id"] for p in page.posts if p.get("author_id") and p["author_id"] != uid]
    if bad:
        raise AuthorMismatch(f"{len(bad)} posts not authored by {handle}; page rejected")
    now = _now()
    with con:
        for p in page.posts:
            ref = (p.get("referenced_tweets") or [{}])[0]
            orig = page.referenced.get(ref.get("id"))
            m = p.get("public_metrics") or {}
            con.execute(
                """INSERT INTO posts(post_id, author_x_user_id, created_at, text, lang, conversation_id,
                     referenced_type, referenced_id, like_count, retweet_count, reply_count, quote_count,
                     impression_count, bookmark_count, source, fetched_at, referenced_text,
                     referenced_author_id, referenced_author_username)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(post_id) DO UPDATE SET like_count=excluded.like_count,
                     retweet_count=excluded.retweet_count, reply_count=excluded.reply_count,
                     quote_count=excluded.quote_count, impression_count=excluded.impression_count,
                     bookmark_count=excluded.bookmark_count, fetched_at=excluded.fetched_at,
                     referenced_text=COALESCE(excluded.referenced_text, referenced_text),
                     referenced_author_id=COALESCE(excluded.referenced_author_id, referenced_author_id),
                     referenced_author_username=COALESCE(excluded.referenced_author_username,
                                                         referenced_author_username)""",
                (p["id"], p.get("author_id", uid), p["created_at"], p.get("text"), p.get("lang"),
                 p.get("conversation_id"), ref.get("type"), ref.get("id"), m.get("like_count"),
                 m.get("retweet_count"), m.get("reply_count"), m.get("quote_count"), m.get("impression_count"),
                 m.get("bookmark_count"), f"{source_name}:{note}", now, orig.get("text") if orig else None,
                 orig.get("author_id") if orig else None,
                 page.users.get(orig.get("author_id")) if orig else None),
            )  # fmt: skip
        con.execute(
            "INSERT INTO fetch_log(ts, source, x_user_id, handle, result_count, oldest_id, newest_id, note) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (now, source_name, uid, handle, len(page.posts), page.oldest_id, page.newest_id, note),
        )
        con.execute(
            "UPDATE fetch_state SET last_fetch_at=?, posts_fetched=posts_fetched+?, api_calls=api_calls+1 "
            "WHERE x_user_id=?",
            (now, len(page.posts), uid),
        )
    return len(page.posts)


def _state(con: sqlite3.Connection, handle: str) -> sqlite3.Row:
    row = con.execute("SELECT * FROM fetch_state WHERE lower(handle)=lower(?)", (handle,)).fetchone()
    if not row:
        raise ValueError(f"no fetch_state for {handle!r}; verify handles first")
    return row


def _id_max(a: str | None, b: str | None) -> str | None:
    return b if a is None else a if b is None else str(max(int(a), int(b)))


def _id_min(a: str | None, b: str | None) -> str | None:
    return b if a is None else a if b is None else str(min(int(a), int(b)))


def backfill(con: sqlite3.Connection, source: PostSource, handle: str, max_calls: int = 1000,
             max_results: int = 100) -> dict:  # fmt: skip
    """Page backwards from the newest post to ``window_start``. Resumable; stops after ``max_calls``."""
    st = _state(con, handle)
    if st["completed"]:
        return {"handle": handle, "calls": 0, "posts": 0, "completed": True}
    calls = posts = 0
    while calls < max_calls:
        cur = _state(con, handle)
        page = source.search_page(PostQuery(
            handle=handle, start_time=f"{cur['window_start']}T00:00:00Z",
            end_time=f"{cur['window_end']}T00:00:00Z" if cur["window_end"] else None,
            until_id=cur["cursor_until_id"], max_results=max_results))  # fmt: skip
        calls += 1
        n = ingest_page(con, handle, page, source.name, note="backfill")
        posts += n
        with con:
            if n == 0:
                con.execute(
                    "UPDATE fetch_state SET completed=1, cursor_until_id=NULL WHERE x_user_id=?", (cur["x_user_id"],)
                )
                return {"handle": handle, "calls": calls, "posts": posts, "completed": True}
            con.execute(
                "UPDATE fetch_state SET newest_id_fetched=?, oldest_id_fetched=?, cursor_until_id=? WHERE x_user_id=?",
                (_id_max(cur["newest_id_fetched"], page.newest_id), _id_min(cur["oldest_id_fetched"], page.oldest_id),
                 page.oldest_id, cur["x_user_id"]),
            )  # fmt: skip
    return {"handle": handle, "calls": calls, "posts": posts, "completed": False}


def incremental(con: sqlite3.Connection, source: PostSource, handle: str, max_calls: int = 50,
                max_results: int = 100) -> dict:  # fmt: skip
    """Fetch posts newer than ``newest_id_fetched`` (run after a backfill completed)."""
    st = _state(con, handle)
    if not st["newest_id_fetched"]:
        raise ValueError(f"{handle}: run backfill first")
    since, until, newest, calls, posts = st["newest_id_fetched"], None, st["newest_id_fetched"], 0, 0
    while calls < max_calls:
        page = source.search_page(PostQuery(handle=handle, since_id=since, until_id=until, max_results=max_results))
        calls += 1
        n = ingest_page(con, handle, page, source.name, note="incr")
        posts += n
        newest = _id_max(newest, page.newest_id)
        if n == 0:
            break
        until = page.oldest_id
    with con:
        con.execute("UPDATE fetch_state SET newest_id_fetched=? WHERE x_user_id=?", (newest, st["x_user_id"]))
    return {"handle": handle, "calls": calls, "posts": posts}


def status(con: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in con.execute(
        """SELECT f.handle, f.completed, f.posts_fetched, f.api_calls, f.last_fetch_at,
                  (SELECT count(*) FROM posts p WHERE p.author_x_user_id = f.x_user_id) AS posts_in_db
           FROM fetch_state f ORDER BY f.handle""")]  # fmt: skip


def export_ids(con: sqlite3.Connection, path: str | Path) -> int:
    """Export post IDs only (ToS-friendly way to share a dataset; others re-hydrate via the API)."""
    rows = con.execute(
        "SELECT p.post_id, p.created_at, m.ep_id FROM posts p JOIN meps m ON m.x_user_id=p.author_x_user_id "
        "ORDER BY p.post_id"
    ).fetchall()
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["post_id", "created_at", "mep_ep_id"])
        w.writerows([tuple(r) for r in rows])
    return len(rows)


__all__ = ["backfill", "incremental", "ingest_page", "import_handles", "verify_handles", "status", "export_ids",
           "AuthorMismatch"]  # fmt: skip
