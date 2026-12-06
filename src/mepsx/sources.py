"""Post sources: the adapter interface and two implementations.

A *source* is anything that can (1) resolve handles to user ids and (2) return one page of a handle's
posts in the shape of X API v2 objects. Implement :class:`PostSource` to plug in another provider
(a licensed archive, a university data service, another platform's exporter, ...) and pass it to
:func:`mepsx.collect.backfill`. Two implementations are shipped:

* :class:`XApiV2Source` - reference implementation for the official X API v2 (bearer token from env).
* :class:`ReplaySource` - replays saved X-API-v2-shaped JSON pages from a directory (offline work, tests).
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, Sequence

import requests

from .config import Settings

log = logging.getLogger("mepsx.sources")

TWEET_FIELDS = "created_at,lang,public_metrics,referenced_tweets,conversation_id,entities,author_id,text"
EXPANSIONS = "referenced_tweets.id,referenced_tweets.id.author_id"


class RateLimitError(RuntimeError):
    """Rate limit hit and retry budget exhausted."""


class SourceAuthError(RuntimeError):
    """Credentials rejected (HTTP 401/403)."""


@dataclass(frozen=True)
class UserInfo:
    id: str
    username: str
    followers: int | None = None


@dataclass
class PostQuery:
    handle: str
    start_time: str | None = None  # ISO 8601, inclusive
    end_time: str | None = None  # exclusive
    since_id: str | None = None  # only newer than
    until_id: str | None = None  # only older than (exclusive) - used as the paging cursor
    max_results: int = 100


@dataclass
class PostPage:
    posts: list[dict] = field(default_factory=list)  # X API v2 tweet objects
    referenced: dict[str, dict] = field(default_factory=dict)  # id -> tweet (includes.tweets)
    users: dict[str, str] = field(default_factory=dict)  # author_id -> username (includes.users)
    newest_id: str | None = None
    oldest_id: str | None = None


class PostSource(Protocol):
    name: str

    def lookup_users(self, handles: Sequence[str]) -> list[UserInfo]: ...

    def search_page(self, query: PostQuery) -> PostPage: ...


def parse_api_page(payload: dict) -> PostPage:
    """Convert an X API v2 JSON response (``data`` / ``includes`` / ``meta``) into a :class:`PostPage`."""
    posts = payload.get("data") or []
    inc = payload.get("includes") or {}
    meta = payload.get("meta") or {}
    ids = [p["id"] for p in posts if p.get("id")]
    return PostPage(
        posts=posts,
        referenced={t["id"]: t for t in inc.get("tweets", [])},
        users={u["id"]: u.get("username") for u in inc.get("users", [])},
        newest_id=meta.get("newest_id") or (max(ids, key=int) if ids else None),
        oldest_id=meta.get("oldest_id") or (min(ids, key=int) if ids else None),
    )


class XApiV2Source:
    """Reference source for the official X API v2 (full-archive search ``/2/tweets/search/all``).

    Needs an access tier that includes full-archive search; use your own developer credentials and
    respect the X Developer Agreement and Policy. Rate limits are honoured (back-off on HTTP 429).
    """

    name = "x_api_v2"

    def __init__(self, settings: Settings, session=None, sleep=time.sleep, clock=time.time):
        self.s = settings
        self._sleep, self._clock = sleep, clock
        self.session = session or requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {settings.require_token()}",
            "User-Agent": settings.user_agent,
        })  # fmt: skip
        self._token = settings.bearer_token

    def _get(self, path: str, params: dict) -> dict:
        url = f"{self.s.x_api_base}/{path.lstrip('/')}"
        for attempt in range(self.s.max_retries):
            self._sleep(self.s.delay)
            try:
                r = self.session.get(url, params=params, timeout=self.s.timeout)
            except requests.RequestException as exc:
                log.warning("network error (try %s): %s", attempt, str(exc).replace(self._token, "***")[:150])
                self._sleep(min(60, 3 * 2**attempt))
                continue
            if r.status_code == 200:
                return r.json()
            if r.status_code in (401, 403):
                raise SourceAuthError(f"X API rejected the credentials/tier (HTTP {r.status_code}).")
            if r.status_code == 429:
                reset = r.headers.get("x-rate-limit-reset")
                wait = max(1.0, float(reset) - self._clock() + 1) if reset and reset.isdigit() else 60.0
                log.warning("rate limited; waiting %.0fs", min(wait, 900))
                self._sleep(min(wait, 900))
                continue
            if 500 <= r.status_code < 600:
                self._sleep(min(60, 3 * 2**attempt))
                continue
            raise RuntimeError(f"X API error HTTP {r.status_code}")
        raise RateLimitError("retry budget exhausted")

    def lookup_users(self, handles: Sequence[str]) -> list[UserInfo]:
        out: list[UserInfo] = []
        hs = [h.lstrip("@") for h in handles]
        for i in range(0, len(hs), 100):
            data = self._get("users/by", {"usernames": ",".join(hs[i : i + 100]), "user.fields": "public_metrics"})
            for u in data.get("data", []):
                out.append(UserInfo(u["id"], u["username"], (u.get("public_metrics") or {}).get("followers_count")))
        return out

    def search_page(self, q: PostQuery) -> PostPage:
        handle = q.handle.lstrip("@")
        if not handle.replace("_", "").isalnum():  # X handles are [A-Za-z0-9_]; never forward odd input
            raise ValueError(f"invalid handle {q.handle!r}")
        params = {"query": f"from:{handle}", "max_results": max(10, min(q.max_results, 500)),
                  "tweet.fields": TWEET_FIELDS, "expansions": EXPANSIONS, "user.fields": "username"}  # fmt: skip
        for k, v in (("start_time", q.start_time), ("end_time", q.end_time),
                     ("since_id", q.since_id), ("until_id", q.until_id)):  # fmt: skip
            if v:
                params[k] = v
        return parse_api_page(self._get("tweets/search/all", params))


class ReplaySource:
    """Replays saved X-API-v2-shaped pages; one JSON file per page, served in filename order per handle.

    Layout: ``<dir>/<handle>/page_001.json`` ... Each file is a raw API response. Use it to ingest data
    you obtained elsewhere (exporters, institutional archives) or for offline tests.
    """

    name = "replay"

    def __init__(self, directory: str | Path, users: Sequence[UserInfo] = ()):
        self.dir = Path(directory)
        self._users = {u.username.lower(): u for u in users}
        self._pos: dict[str, int] = {}

    def lookup_users(self, handles: Sequence[str]) -> list[UserInfo]:
        return [self._users[h.lstrip("@").lower()] for h in handles if h.lstrip("@").lower() in self._users]

    def search_page(self, q: PostQuery) -> PostPage:
        files = sorted((self.dir / q.handle).glob("page_*.json")) if (self.dir / q.handle).is_dir() else []
        i = self._pos.get(q.handle, 0)
        self._pos[q.handle] = i + 1
        if i >= len(files):
            return PostPage()
        return parse_api_page(json.loads(files[i].read_text("utf-8")))
