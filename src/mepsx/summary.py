"""Topic summary table: share of posts matching each topic, by slice.

Dimensions: overall, kind (original/reply/quote/retweet), ep_group, national party, month.
Party and EP group are resolved *as of the post date* from the stored histories.
Metrics per (dimension, key, topic): posts_total, posts_nonrt, n_own_strict (non-ambiguous own-text match),
n_own_all (incl. ambiguous), n_own_strict_nonrt, n_ref_only_strict (match only in the referenced text).
"""

from __future__ import annotations

import csv
import json
import sqlite3
from collections import defaultdict
from pathlib import Path

KIND = {None: "original", "replied_to": "reply", "quoted": "quote", "retweeted": "retweet"}
COLUMNS = ["dimension", "key", "scope", "topic", "n_accounts", "posts_total", "posts_nonrt", "n_own_strict",
           "n_own_all", "n_own_strict_nonrt", "n_ref_only_strict", "share_own_strict_pct",
           "share_own_strict_nonrt_pct"]  # fmt: skip


def history_value(js: str | None, date: str, default):
    """Value of a ``[[start, end, value], ...]`` history on ``date`` (ISO)."""
    try:
        hist = json.loads(js or "[]")
    except ValueError:
        return default
    val = default
    for s, e, v in hist:
        if s <= date and (not e or date <= e):
            val = v
    return val


def topic_summary(con: sqlite3.Connection, merge_party: dict[str, str] | None = None) -> list[list]:
    merge_party = merge_party or {}
    meps = {
        r["x_user_id"]: r
        for r in con.execute(
            "SELECT x_user_id, national_party, national_party_history, ep_group_history, ep_group FROM meps "
            "WHERE x_user_id IS NOT NULL"
        )
    }
    complete = {r[0] for r in con.execute("SELECT x_user_id FROM fetch_state WHERE completed=1")}
    topics = [r[0] for r in con.execute("SELECT DISTINCT topic FROM post_topics ORDER BY 1")]
    own: dict = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    ref: dict = defaultdict(set)
    for pid, tp, src, amb in con.execute("SELECT post_id, topic, source, ambiguous FROM post_topics"):
        if src == "text":
            o = own[pid][tp]
            o[1] = 1
            if not amb:
                o[0] = 1
        elif not amb:
            ref[pid].add(tp)
    agg: dict = defaultdict(lambda: defaultdict(int))
    accts: dict = defaultdict(set)
    for pid, uid, created, rt in con.execute(
        "SELECT post_id, author_x_user_id, created_at, referenced_type FROM posts"
    ):
        if uid not in meps:
            continue
        m, d = meps[uid], created[:10]
        party = history_value(m["national_party_history"], d, m["national_party"])
        party = merge_party.get(party, party)
        group = history_value(m["ep_group_history"], d, m["ep_group"])
        kind, nonrt = KIND.get(rt, rt), rt != "retweeted"
        scopes = ["all_accounts"] + (["complete_accounts_only"] if uid in complete else [])
        for scope in scopes:
            for dim, key in (("overall", "all"), ("kind", kind), ("ep_group", group), ("party", party),
                             ("month", created[:7])):  # fmt: skip
                for tp in topics + ["ANY"]:
                    k = (dim, key, scope, tp)
                    a = agg[k]
                    if tp == "ANY":
                        ss = any(v[0] for v in own[pid].values())
                        sa = any(v[1] for v in own[pid].values())
                        rs = bool(ref[pid]) and not ss
                    else:
                        v = own[pid].get(tp, [0, 0])
                        ss, sa = v[0], v[1]
                        rs = (tp in ref[pid]) and not ss
                    a["posts_total"] += 1
                    a["posts_nonrt"] += nonrt
                    a["n_own_strict"] += bool(ss)
                    a["n_own_all"] += bool(sa)
                    a["n_own_strict_nonrt"] += bool(ss) and nonrt
                    a["n_ref_only_strict"] += rs
                    accts[k].add(uid)
    rows = []
    for (dim, key, scope, tp), a in sorted(agg.items(), key=lambda kv: tuple(str(x) for x in kv[0])):
        rows.append([
            dim, key, scope, tp, len(accts[(dim, key, scope, tp)]), a["posts_total"], a["posts_nonrt"],
            a["n_own_strict"], a["n_own_all"], a["n_own_strict_nonrt"], a["n_ref_only_strict"],
            round(100 * a["n_own_strict"] / a["posts_total"], 2),
            round(100 * a["n_own_strict_nonrt"] / a["posts_nonrt"], 2) if a["posts_nonrt"] else "",
        ])  # fmt: skip
    return rows


def write_summary(rows: list[list], path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
        w.writerows(rows)
    return p
