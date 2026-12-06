"""Roster and group history from EP Open Data (https://data.europarl.europa.eu, API v2).

Only the fields needed for research are kept: name, gender, national party and EP group spells,
mandate dates. E-mail addresses, phone numbers and office data present in the raw records are
deliberately discarded and nothing is cached to disk.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import sqlite3
import time

import requests

from .config import TERM_START, Settings

log = logging.getLogger("mepsx.ep")

GROUP = "def/ep-entities/EU_POLITICAL_GROUP"
NATIONAL = "def/ep-entities/NATIONAL_POLITICAL_GROUP"
MANDATE_ROLE = "def/ep-roles/MEMBER_PARLIAMENT"
OBSERVER = "def/ep-roles/OBSERVER"

#: EP uses (mostly French) acronyms in some labels; normalise to the English ones.
GROUP_ALIASES = {"PPE": "EPP", "Verts/ALE": "Greens/EFA", "GUE/NGL": "The Left", "PPE-DE": "EPP-ED"}


class EPClient:
    """Minimal read-only client with timeout, retries, and a polite delay."""

    def __init__(self, settings: Settings, session=None, sleep=time.sleep):
        self.s = settings
        self.session = session or requests.Session()
        self.session.headers.update({"Accept": "application/ld+json", "User-Agent": settings.user_agent})
        self._sleep = sleep

    def get(self, path: str, **params) -> dict:
        params["format"] = "application/ld+json"
        url = f"{self.s.ep_api_base}/{path.lstrip('/')}"
        last: Exception | None = None
        for attempt in range(self.s.max_retries):
            try:
                r = self.session.get(url, params=params, timeout=self.s.timeout)
                if r.status_code == 200:
                    self._sleep(0.7)  # pace requests: the portal answers 429 to bursts
                    return r.json()
                last = RuntimeError(f"HTTP {r.status_code} for {path}")
                if r.status_code == 429:
                    retry_after = str(getattr(r, "headers", {}).get("Retry-After", ""))
                    self._sleep(min(120.0, float(retry_after)) if retry_after.isdigit() else 30.0 * (attempt + 1))
                    continue
            except (requests.RequestException, ValueError) as exc:
                last = exc
            self._sleep(min(30, 2 * 2**attempt))
        raise RuntimeError(f"EP Open Data request failed: {last}")

    def list_meps(self, country: str, term: int, page: int = 100) -> list[dict]:
        out: list[dict] = []
        offset = 0
        while True:
            data = self.get(
                "meps",
                **{"country-of-representation": country, "parliamentary-term": term, "offset": offset, "limit": page},
            )["data"]
            out += data
            if len(data) < page:
                return out
            offset += page

    def person(self, ep_id: int | str) -> dict:
        return self.get(f"meps/{ep_id}")["data"][0]

    def org(self, org_ref: str) -> dict:
        return self.get(f"corporate-bodies/{org_ref.split('/')[-1]}")["data"][0]


def _next_day(d: str) -> str:
    return (dt.date.fromisoformat(d) + dt.timedelta(days=1)).isoformat()


def _merge(spells: list[list]) -> list[list]:
    """Merge adjacent/overlapping spells with the same label; spells are [start, end|None, label]."""
    out: list[list] = []
    for s, e, label in sorted(spells, key=lambda x: (x[0], x[2])):
        if out and out[-1][2] == label and (out[-1][1] is None or _next_day(out[-1][1]) >= s):
            out[-1][1] = None if (out[-1][1] is None or e is None) else max(out[-1][1], e)
        else:
            out.append([s, e, label])
    return out


def _overlaps(s, e, lo, hi) -> bool:
    return (e is None or e >= lo) and (hi is None or s <= hi)


def term_bounds(term: int) -> tuple[str, str | None]:
    start = TERM_START.get(term)
    if not start:
        raise ValueError(f"unknown term {term}")
    nxt = TERM_START.get(term + 1)
    return start, (dt.date.fromisoformat(nxt) - dt.timedelta(days=1)).isoformat() if nxt else None


def derive_mep(person: dict, labels: dict[str, str], term: int) -> dict:
    """Turn a raw EP person record into the research row (no contact data)."""
    t_start, t_end = term_bounds(term)
    mandates = [
        (m["memberDuring"]["startDate"], m["memberDuring"].get("endDate"))
        for m in person.get("hasMembership", [])
        if m.get("organization") == f"org/ep-{term}" and m.get("role") == MANDATE_ROLE and m.get("memberDuring")
    ]
    if not mandates:
        raise ValueError(f"person {person.get('identifier')} has no mandate in term {term}")
    m_start = min(a for a, _ in mandates)
    m_end = None if any(b is None for _, b in mandates) else max(b for _, b in mandates)
    lo = max(t_start, m_start)
    groups: list[list] = []
    parties: list[list] = []
    for m in person.get("hasMembership", []):
        cls, org = m.get("membershipClassification"), m.get("organization")
        if cls not in (GROUP, NATIONAL) or m.get("role") == OBSERVER or org not in labels:
            continue
        md = m.get("memberDuring") or {}
        s, e = md.get("startDate"), md.get("endDate")
        if not s or not _overlaps(s, e, lo, m_end or t_end):
            continue
        s = max(s, lo)
        hi = m_end or t_end
        if e and hi and e > hi:
            e = hi
        label = labels[org]
        if cls == GROUP:
            label = GROUP_ALIASES.get(label, label)
            groups.append([s, e, label])
        else:
            parties.append([s, e, label])
    groups, parties = _merge(groups), _merge(parties)
    full = f"{person.get('givenName', '').strip()} {person.get('familyName', '').strip()}".strip()
    return {
        "ep_id": int(person["identifier"]),
        "full_name": full or person.get("label"),
        "gender": (person.get("hasGender") or "").rsplit("/", 1)[-1] or None,
        "mandate_start": m_start,
        "mandate_end": m_end,
        "is_current": 0 if m_end else 1,
        "groups": groups,
        "parties": parties,
    }


def collect_org_refs(persons: list[dict]) -> set[str]:
    return {
        m["organization"]
        for p in persons
        for m in p.get("hasMembership", [])
        if m.get("membershipClassification") in (GROUP, NATIONAL) and m.get("organization")
    }


def save_roster(con: sqlite3.Connection, rows: list[dict], country: str) -> int:
    """Upsert roster rows; X-related columns of existing rows are preserved."""
    with con:
        for r in rows:
            g, p = r["groups"], r["parties"]
            con.execute(
                """INSERT INTO meps(ep_id, full_name, gender, country, national_party, national_party_history,
                     ep_group, ep_group_history, mandate_start, mandate_end, is_current)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(ep_id) DO UPDATE SET full_name=excluded.full_name, gender=excluded.gender,
                     country=excluded.country, national_party=excluded.national_party,
                     national_party_history=excluded.national_party_history, ep_group=excluded.ep_group,
                     ep_group_history=excluded.ep_group_history, mandate_start=excluded.mandate_start,
                     mandate_end=excluded.mandate_end, is_current=excluded.is_current""",
                (r["ep_id"], r["full_name"], r["gender"], country, p[-1][2] if p else None,
                 json.dumps(p, ensure_ascii=False), g[-1][2] if g else None, json.dumps(g, ensure_ascii=False),
                 r["mandate_start"], r["mandate_end"], r["is_current"]),
            )  # fmt: skip
            con.execute("DELETE FROM mep_ep_groups WHERE mep_id=?", (r["ep_id"],))
            for s, e, label in g:
                con.execute("INSERT INTO mep_ep_groups VALUES(?,?,?,?)", (r["ep_id"], label, s, e))
    return len(rows)


def build_roster(client: EPClient, con: sqlite3.Connection, country: str, term: int) -> int:
    """Download the roster for ``country``/``term`` and store it. Returns number of MEPs."""
    listing = client.list_meps(country, term)
    persons = [client.person(x["identifier"]) for x in listing]
    labels: dict[str, str] = {}
    for ref in sorted(collect_org_refs(persons)):
        labels[ref] = client.org(ref).get("label") or ref  # failure aborts: a missing label would drop spells
    rows = []
    for p in persons:
        try:
            rows.append(derive_mep(p, labels, term))
        except ValueError as exc:
            log.warning("skipping: %s", exc)
    return save_roster(con, rows, country)
