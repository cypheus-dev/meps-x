"""Offline tests: no network, no tokens, synthetic fixtures only (fictional MEPs and posts)."""

import json
from pathlib import Path

import pytest
import requests

from mepsx import cli, coding, collect, topics
from mepsx.config import ConfigError, Settings, load_dotenv, load_settings
from mepsx.db import connect
from mepsx.ep import EPClient, derive_mep, save_roster, term_bounds
from mepsx.sources import (
    PostQuery,
    RateLimitError,
    ReplaySource,
    SourceAuthError,
    UserInfo,
    XApiV2Source,
    parse_api_page,
)
from mepsx.summary import history_value, topic_summary

FIX = Path(__file__).parent / "fixtures"
EP = json.loads((FIX / "ep_synthetic.json").read_text("utf-8"))
TOKEN = "AAAA-not-a-real-token-1234"
EXAMPLES = Path(__file__).parent.parent / "examples"


@pytest.fixture()
def con(tmp_path):
    c = connect(tmp_path / "t.db")
    rows = [derive_mep(p, EP["labels"], 10) for p in EP["persons"]]
    save_roster(c, rows, "XX")
    handles = tmp_path / "h.csv"
    handles.write_text("ep_id,handle\n900001,anna_test\n")
    collect.import_handles(c, handles)
    return c


@pytest.fixture()
def verified(con):
    src = ReplaySource(FIX / "replay", [UserInfo("555", "anna_test", 10)])
    collect.verify_handles(con, src, "2024-07-16")
    return con, src


# ---- config ---------------------------------------------------------------
def test_settings_defaults_and_token_hidden():
    s = load_settings({"X_BEARER_TOKEN": TOKEN, "MEPSX_COUNTRY": "de", "MEPSX_TERM": "9"})
    assert s.country == "DE" and s.window_start == "2019-07-02" and TOKEN not in repr(s)


def test_settings_validation():
    with pytest.raises(ConfigError):
        load_settings({"MEPSX_COUNTRY": "POL"})
    with pytest.raises(ConfigError):
        load_settings({"MEPSX_TERM": "99"})
    with pytest.raises(ConfigError):
        load_settings({"X_API_BASE": "http://insecure"})
    assert load_settings({"MEPSX_TERM": "99", "MEPSX_WINDOW_START": "2030-01-01"}).window_start == "2030-01-01"
    with pytest.raises(ConfigError):
        Settings().require_token()


def test_dotenv(tmp_path):
    p = tmp_path / ".env"
    p.write_text("X_BEARER_TOKEN=abc\n# c\nMEPSX_COUNTRY=FR\n")
    env = {"MEPSX_COUNTRY": "PL"}
    load_dotenv(p, env)
    assert env == {"MEPSX_COUNTRY": "PL", "X_BEARER_TOKEN": "abc"}


# ---- EP roster ------------------------------------------------------------
def test_term_bounds():
    assert term_bounds(9) == ("2019-07-02", "2024-07-15")
    assert term_bounds(10) == ("2024-07-16", None)


def test_derive_mep_groups_parties_clipped_and_no_contact_data():
    anna = derive_mep(EP["persons"][0], EP["labels"], 10)
    assert anna["groups"] == [["2024-07-16", None, "EPP"]]  # PPE alias; 2019-24 group excluded
    assert anna["parties"] == [["2024-07-16", "2025-03-31", "Party One"], ["2025-04-01", None, "Party Two"]]
    assert anna["is_current"] == 1 and anna["gender"] == "FEMALE"
    assert "email" not in json.dumps(anna).lower()
    bruno = derive_mep(EP["persons"][1], EP["labels"], 10)
    assert bruno["groups"] == [["2024-07-16", "2024-12-31", "S&D"], ["2025-01-01", "2025-01-31", "NI"]]
    assert bruno["mandate_end"] == "2025-01-31" and bruno["is_current"] == 0  # OBSERVER role ignored


def test_roster_saved_with_group_view(con):
    assert con.execute("SELECT count(*) FROM meps").fetchone()[0] == 2
    assert con.execute("SELECT count(*) FROM mep_ep_groups").fetchone()[0] == 3
    assert con.execute("SELECT x_handle FROM meps WHERE ep_id=900001").fetchone()[0] == "anna_test"
    save_roster(con, [derive_mep(EP["persons"][0], EP["labels"], 10)], "XX")  # re-run keeps the handle
    assert con.execute("SELECT x_handle FROM meps WHERE ep_id=900001").fetchone()[0] == "anna_test"


def test_ep_client_pagination_and_retry():
    calls = []

    class R:
        def __init__(self, status, body):
            self.status_code, self._b = status, body

        def json(self):
            return self._b

    class S:
        headers = {}

        def get(self, url, params=None, timeout=None):
            calls.append(params)
            if len(calls) == 1:
                return R(500, {})
            off = params["offset"]
            return R(200, {"data": [{"identifier": str(i)} for i in range(off, min(off + params["limit"], 5))]})

    c = EPClient(Settings(max_retries=3), session=S(), sleep=lambda _x: None)
    assert [x["identifier"] for x in c.list_meps("XX", 10, page=2)] == list("01234")
    assert calls[0]["country-of-representation"] == "XX" and calls[0]["format"] == "application/ld+json"


# ---- sources ----------------------------------------------------------------
class FakeResp:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code, self._b, self.headers = status, body or {}, headers or {}

    def json(self):
        return self._b


class FakeSession:
    def __init__(self, responses):
        self.headers, self.responses, self.calls = {}, list(responses), []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params, timeout))
        return self.responses.pop(0)


def _x(responses, **kw):
    s = Settings(bearer_token=TOKEN, delay=0, max_retries=3, **kw)
    return XApiV2Source(s, session=FakeSession(responses), sleep=lambda _x: None, clock=lambda: 1000.0)


def test_x_source_request_shape_and_header():
    src = _x([FakeResp(200, {"data": [], "meta": {}})])
    src.search_page(PostQuery("anna_test", start_time="2024-07-16T00:00:00Z", until_id="42", max_results=5))
    url, params, timeout = src.session.calls[0]
    assert url == "https://api.x.com/2/tweets/search/all" and timeout == 60.0
    assert params["query"] == "from:anna_test" and params["until_id"] == "42" and params["max_results"] == 10
    assert src.session.headers["Authorization"] == f"Bearer {TOKEN}"
    assert TOKEN not in url and TOKEN not in json.dumps(params)


def test_x_source_rejects_odd_handles():
    with pytest.raises(ValueError):
        _x([]).search_page(PostQuery("a OR from:b"))


def test_x_source_rate_limit_waits_then_succeeds():
    waits = []
    src = _x([FakeResp(429, headers={"x-rate-limit-reset": "1060"}), FakeResp(200, {"data": []})])
    src._sleep = waits.append
    src.search_page(PostQuery("anna_test"))
    assert 61 in [round(w) for w in waits]


def test_x_source_auth_and_budget_errors():
    with pytest.raises(SourceAuthError):
        _x([FakeResp(401)]).search_page(PostQuery("a"))
    with pytest.raises(RateLimitError):
        _x([FakeResp(503)] * 3).search_page(PostQuery("a"))


def test_x_source_network_error_redacts_token():
    class Boom(FakeSession):
        def get(self, *a, **k):
            raise requests.ConnectionError(f"failed {TOKEN}")

    s = Settings(bearer_token=TOKEN, delay=0, max_retries=2)
    src = XApiV2Source(s, session=Boom([]), sleep=lambda _x: None)
    with pytest.raises(RateLimitError) as e:
        src.search_page(PostQuery("a"))
    assert TOKEN not in str(e.value)


def test_x_source_lookup_users():
    src = _x([FakeResp(200, {"data": [{"id": "5", "username": "A", "public_metrics": {"followers_count": 3}}]})])
    assert src.lookup_users(["@a"]) == [UserInfo("5", "A", 3)]


def test_parse_api_page():
    page = parse_api_page(json.loads((FIX / "replay" / "anna_test" / "page_001.json").read_text()))
    assert len(page.posts) == 3 and page.newest_id == "1005" and page.users == {"777": "other_account"}


# ---- collection ---------------------------------------------------------------
def test_verify_creates_window_per_mep(verified):
    con, _ = verified
    r = con.execute("SELECT * FROM fetch_state").fetchone()
    assert r["handle"] == "anna_test" and r["window_start"] == "2024-07-16" and r["window_end"] is None


def test_backfill_ingests_and_completes(verified):
    con, src = verified
    out = collect.backfill(con, src, "anna_test")
    assert out == {"handle": "anna_test", "calls": 3, "posts": 5, "completed": True}
    st = con.execute("SELECT * FROM fetch_state").fetchone()
    assert st["completed"] == 1 and st["newest_id_fetched"] == "1005" and st["oldest_id_fetched"] == "1001"
    row = con.execute("SELECT * FROM posts WHERE post_id='1004'").fetchone()
    assert row["referenced_type"] == "retweeted" and row["referenced_author_username"] == "other_account"
    assert "climate" in row["referenced_text"]
    assert collect.backfill(con, src, "anna_test")["calls"] == 0  # already complete


def test_backfill_resumes_after_budget(verified):
    con, src = verified
    first = collect.backfill(con, src, "anna_test", max_calls=1)
    assert not first["completed"] and con.execute("SELECT cursor_until_id FROM fetch_state").fetchone()[0] == "1003"
    rest = collect.backfill(con, src, "anna_test")
    assert rest["completed"] and con.execute("SELECT count(*) FROM posts").fetchone()[0] == 5


def test_incremental(verified):
    con, src = verified
    collect.backfill(con, src, "anna_test")
    incr_dir = Path(src.dir).parent / "unused"
    assert not incr_dir.exists()

    class OneShot:
        name = "replay"

        def __init__(self):
            self.pages = [parse_api_page(json.loads((FIX / "incr_page.json").read_text())), parse_api_page({})]
            self.queries = []

        def search_page(self, q):
            self.queries.append(q)
            return self.pages.pop(0)

    s = OneShot()
    out = collect.incremental(con, s, "anna_test")
    assert out["posts"] == 2 and s.queries[0].since_id == "1005" and s.queries[1].until_id == "1006"
    assert con.execute("SELECT newest_id_fetched FROM fetch_state").fetchone()[0] == "1007"


def test_foreign_author_page_rejected(verified):
    con, _ = verified
    page = parse_api_page(json.loads((FIX / "foreign_author_page.json").read_text()))
    with pytest.raises(collect.AuthorMismatch):
        collect.ingest_page(con, "anna_test", page, "replay")
    assert con.execute("SELECT count(*) FROM posts").fetchone()[0] == 0


def test_export_ids_has_no_content(verified, tmp_path):
    con, src = verified
    collect.backfill(con, src, "anna_test")
    n = collect.export_ids(con, tmp_path / "ids.csv")
    text = (tmp_path / "ids.csv").read_text()
    assert n == 5 and "post_id" in text and "Lunch" not in text


# ---- topics & summary ---------------------------------------------------------
@pytest.fixture()
def tagged(verified):
    con, src = verified
    collect.backfill(con, src, "anna_test")
    topics.tag_posts(con, topics.load_dictionary(EXAMPLES / "dictionaries" / "en_eu_topics.yaml"))
    return con


def test_tagging_rules(tagged):
    got = {(r[0], r[1], r[2]) for r in tagged.execute("SELECT post_id, topic, source FROM post_topics")}
    assert ("1005", "eu", "text") in got and ("1005", "euro", "text") in got  # hashtag + euro adoption
    assert ("1004", "eu", "referenced") in got  # match inside the quoted original
    assert not any(p == "1003" for p, _, _ in got)
    assert (
        topics.tag_text(
            topics.load_dictionary(EXAMPLES / "dictionaries" / "en_eu_topics.yaml"),
            "Meeting in Brussels, see https://eu.example/EU @EU",
        )
        == []
    )  # url/mention stripped, "in Brussels"


def test_tag_is_idempotent(tagged):
    n = tagged.execute("SELECT count(*) FROM post_topics").fetchone()[0]
    topics.tag_posts(tagged, topics.load_dictionary(EXAMPLES / "dictionaries" / "en_eu_topics.yaml"))
    assert tagged.execute("SELECT count(*) FROM post_topics").fetchone()[0] == n


def test_polish_dictionary_compiles():
    terms = topics.load_dictionary(EXAMPLES / "dictionaries" / "pl_eu_topics.yaml")
    assert {t["topic"] for t in terms} >= {"polexit", "euro", "ue"}
    assert any(t[0] == "polexit" for t in topics.tag_text(terms, "Czy czeka nas Polexit?"))


def test_history_value_and_summary(tagged):
    hist = '[["2024-07-16","2025-03-31","A"],["2025-04-01",null,"B"]]'
    assert history_value(hist, "2025-01-01", "x") == "A" and history_value(hist, "2025-06-01", "x") == "B"
    rows = topic_summary(tagged, {"Party One": "Merged"})
    overall = [r for r in rows if r[0] == "overall" and r[3] == "eu" and r[2] == "all_accounts"][0]
    assert overall[5] == 5 and overall[7] >= 1
    assert any(r[0] == "party" and r[1] == "Merged" for r in rows)
    assert any(r[0] == "ep_group" and r[1] == "EPP" for r in rows)


# ---- coding / agreement ------------------------------------------------------------
def test_metrics_known_values():
    a = ["x", "x", "y", "y", "x", "y"]
    b = ["x", "y", "y", "y", "x", "x"]
    assert coding.pct_agree(a, b) == pytest.approx(4 / 6)
    assert coding.cohen_kappa(a, b) == pytest.approx(1 / 3)
    assert coding.kripp_alpha_nominal(a, a) == 1.0
    assert coding.kripp_alpha_nominal(a, b) == pytest.approx(7 / 18)  # hand-computed
    pr = coding.prf(a, b, ["x", "y"])
    assert pr["x"][:3] == pytest.approx((2 / 3, 2 / 3, 2 / 3))
    assert coding.cohen_kappa(["x"] * 4, ["x"] * 4) != coding.cohen_kappa(["x"] * 4, ["x"] * 4)  # NaN when pe == 1


def test_codebook_sheet_roundtrip_and_agreement(tagged, tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    cb = coding.load_codebook(EXAMPLES / "codebook.example.yaml")
    rows = coding.sample_posts(tagged, per_topic=1, n_none=1, seed=1)
    assert len(rows) >= 3 and rows == coding.sample_posts(tagged, per_topic=1, n_none=1, seed=1)  # deterministic
    assert all(r["kind"] != "retweet" for r in rows)
    xlsx, key = tmp_path / "s.xlsx", tmp_path / "k.csv"
    coding.build_sheet(rows, cb, xlsx, key)
    wb = openpyxl.load_workbook(xlsx)
    ws = wb["Coding"]
    header = [c.value for c in ws[1]]
    assert not any("model" in str(h).lower() for h in header)  # blind sheet
    col = {h.split(" | ")[0]: i + 1 for i, h in enumerate(header) if " | " in str(h)}
    for r in range(2, ws.max_row + 1):  # human codes everything "critical" / "economy"
        ws.cell(r, col["stance"], "critical")
        ws.cell(r, col["frames_1"], "economy")
        if r == 2:
            ws.cell(r, col["frames_2"], "security")
    wb.save(xlsx)
    human = coding.read_sheet(xlsx, cb)
    assert len(human) == len(rows)
    model_csv = tmp_path / "m.csv"
    model_csv.write_text("post_id,stance,frames\n" + "".join(f"{r['post_id']},critical,economy\n" for r in rows))
    assert coding.import_codings(tagged, model_csv, "model_v1", cb) == len(rows)
    md, table = coding.agreement_report(human, coding.read_codings(tagged, "model_v1", cb), cb, "human", "model_v1")
    assert "Cohen's kappa" in md and "Confusion matrix" in md
    assert coding.disagreements(human, coding.read_codings(tagged, "model_v1", cb), cb)[0]["dimension"] == "frames"
    coding.write_report(md, table, tmp_path / "rep")
    assert (tmp_path / "rep.md").exists() and (tmp_path / "rep.csv").exists()


def test_unknown_label_rejected(tagged, tmp_path):
    cb = coding.load_codebook(EXAMPLES / "codebook.example.yaml")
    bad = tmp_path / "bad.csv"
    bad.write_text("post_id,stance\n1001,banana\n")
    with pytest.raises(ValueError):
        coding.import_codings(tagged, bad, "x", cb)


# ---- cli ------------------------------------------------------------------------------
def test_cli_offline_flow(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("X_BEARER_TOKEN", raising=False)
    c = connect(tmp_path / "data" / "meps_x.db")
    save_roster(c, [derive_mep(p, EP["labels"], 10) for p in EP["persons"]], "XX")
    c.close()
    h = tmp_path / "h.csv"
    h.write_text("ep_id,handle\n900001,anna_test\n")
    assert cli.main(["handles", "import", str(h)]) == 0
    assert cli.main(["handles", "verify"]) == 2  # no token configured -> clear error, exit code 2
    assert "X_BEARER_TOKEN" in capsys.readouterr().err
    c = connect(tmp_path / "data" / "meps_x.db")
    collect.verify_handles(c, ReplaySource(FIX / "replay", [UserInfo("555", "anna_test")]), "2024-07-16")
    c.close()
    assert cli.main(["collect", "backfill", "--replay-dir", str(FIX / "replay")]) == 0
    assert cli.main(["status"]) == 0
    assert cli.main(["topics", "tag", "--dictionary", str(EXAMPLES / "dictionaries" / "en_eu_topics.yaml")]) == 0
    assert cli.main(["topics", "summary", "--out", "out/ts.csv"]) == 0
    assert cli.main(["export-ids", "--out", "out/ids.csv"]) == 0
    assert (tmp_path / "out" / "ts.csv").exists() and (tmp_path / "out" / "ids.csv").exists()


def test_no_stray_data_files():
    root = Path(__file__).parent.parent
    for pattern in ("*.db", "*.sqlite", "*.xlsx", "*.zip"):
        assert not [p for p in root.rglob(pattern) if ".venv" not in p.parts]


def test_ep_client_429_honours_retry_after():
    waits = []

    class R:
        def __init__(self, status, headers=None):
            self.status_code, self.headers = status, headers or {}

        def json(self):
            return {"data": []}

    class S:
        headers = {}
        seq = [R(429, {"Retry-After": "7"}), R(200)]

        def get(self, url, params=None, timeout=None):
            return self.seq.pop(0)

    c = EPClient(Settings(max_retries=3), session=S(), sleep=waits.append)
    assert c.get("meps") == {"data": []} and 7.0 in waits
