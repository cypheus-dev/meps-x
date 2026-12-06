"""xAI coder: mocked HTTP only. These tests must not call api.x.ai."""

import csv
import json
import sqlite3
import threading
from pathlib import Path

import pytest
import requests

from mepsx import __version__, cli, coding
from mepsx.coders.xai import (
    DEFAULT_MODEL,
    PROMPT_VERSION,
    TEMPERATURE,
    CodingError,
    Completion,
    InvalidCoding,
    PostToCode,
    XaiAuthError,
    XaiClient,
    XaiRateLimitError,
    code_posts,
    codebook_for_prompt,
    digest_codebook,
    load_posts_csv,
    lookup_prices,
    resolve_base_url,
    system_message,
    validate_coding,
    write_codings_csv,
)
from mepsx.config import ConfigError
from mepsx.db import connect

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
KEY = "xai-test-key-not-real"
ROOT = Path(__file__).resolve().parents[1]


class FakeResp:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code = status
        self._body = body if body is not None else {}
        self.headers = headers or {}
        self.text = self._body if isinstance(self._body, str) else json.dumps(self._body)

    def json(self):
        if isinstance(self._body, str):
            return json.loads(self._body)
        return self._body


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.headers = {}
        self._lock = threading.Lock()

    def post(self, url, json=None, timeout=None):
        with self._lock:
            self.calls.append({"url": url, "json": json, "timeout": timeout})
            if not self.responses:
                raise AssertionError(f"unexpected API call to {url}")
            item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _cb(tmp_path: Path, body: str, prose: str = "UNIQUE_CODEBOOK_SENTENCE defines zeta.\n"):
    yaml_path = tmp_path / "codebook.yaml"
    text_path = tmp_path / "codebook.md"
    yaml_path.write_text(body, encoding="utf-8")
    text_path.write_text(prose, encoding="utf-8")
    return coding.load_codebook(yaml_path), yaml_path, text_path


TINY = """
version: t1
dimensions:
  mood:
    title: Mood
    values: [zeta, eta]
  tags:
    title: Tags
    values: [none, other]
    max_labels: 2
    exclusive: [none]
  note:
    title: Note
    values: [present]
    allow_empty: true
"""


def _filled(cb, post_id, **overrides):
    obj = {"post_id": post_id, "rt": 0, "confidence": 3, "justification": "Jedno zdanie."}
    for name, dim in cb["dimensions"].items():
        if dim["max_labels"] > 1:
            obj[name] = [dim["values"][-1]]
        elif dim["allow_empty"]:
            obj[name] = None
        else:
            obj[name] = dim["values"][0]
    obj.update(overrides)
    return obj


def _completion(obj, model="grok-4.7"):
    if isinstance(obj, list):
        payload = {"codings": obj}
    else:
        payload = {"codings": [obj]}
    return FakeResp(200, {
        "model": model,
        "choices": [{"message": {"role": "assistant", "content": json.dumps(payload, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 20},
    })


def _run(tmp_path, cb, yaml_path, text_path, posts, responses, **kw):
    session = FakeSession(responses)
    client = XaiClient(KEY, session=session, sleep=lambda _s: None, max_retries=kw.pop("http_retries", 4))
    records, estimate = code_posts(
        posts, cb=cb, codebook_text=text_path.read_text(encoding="utf-8"),
        codebook_sha256=digest_codebook(yaml_path, text_path), model=kw.pop("model", DEFAULT_MODEL),
        cache_dir=tmp_path / "cache", client=client, input_usd_per_mtok=2, output_usd_per_mtok=6, **kw,
    )  # fmt: skip
    return records, estimate, session


def test_version_and_scripts_are_0_1_0():
    assert __version__ == "0.1.0"
    project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'version = "0.1.0"' in project
    assert 'meps-x = "mepsx.cli:main"' in project
    citation = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
    assert "version: 0.1.0" in citation
    import importlib.util

    spec = importlib.util.spec_from_file_location("publish_release", ROOT / ".github" / "publish_release.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.package_version() == "0.1.0"
    notes = module.notes_for("0.1.0")
    assert notes.startswith("## [0.1.0]")
    assert "Grok" in notes and "kappa" in notes


def test_v11_codebook_matches_section_8():
    cb = coding.load_codebook(EXAMPLES / "codebook_v1.1.yaml")
    assert cb["version"] == "v1.1"
    assert list(cb["dimensions"]) == [
        "stance", "target", "frames", "kierunek", "polexit_fn", "blame", "sent_ue", "sent_rosja",
    ]
    assert cb["dimensions"]["stance"]["values"] == [
        "euroentuzjazm", "europragmatyzm", "eurosceptycyzm_miekki", "eurosceptycyzm_twardy",
        "neutralny", "nie_dotyczy",
    ]
    assert cb["dimensions"]["target"]["values"] == ["zasada", "praktyka", "przyszlosc", "brak"]
    assert cb["dimensions"]["frames"]["max_labels"] == 2
    assert cb["dimensions"]["frames"]["exclusive"] == ["brak"]
    assert cb["dimensions"]["kierunek"]["values"] == [
        "poglebianie", "status_quo", "oslabianie", "rozszerzenie", "nie_dotyczy",
    ]
    assert cb["dimensions"]["polexit_fn"]["allow_empty"] is True
    assert cb["dimensions"]["blame"]["values"] == [
        "bruksela", "niemcy", "tusk_ko", "pis", "konfederacja", "rosja", "inna", "brak",
    ]
    assert cb["dimensions"]["blame"]["max_labels"] == 3
    assert cb["dimensions"]["blame"]["exclusive"] == ["brak"]
    prose = (EXAMPLES / "codebook_v1.1.md").read_text(encoding="utf-8")
    assert "v1.1" in prose and "kierunek" in prose and "proponowane, do zatwierdzenia" in prose
    assert digest_codebook(EXAMPLES / "codebook_v1.1.yaml", EXAMPLES / "codebook_v1.1.md")


def test_labels_come_from_the_codebook_file_not_source(tmp_path):
    cb, yaml_path, text_path = _cb(tmp_path, TINY)
    posts = [PostToCode("9876543210", "Hello", referenced_text="ctx", referenced_type="quoted")]
    records, _est, session = _run(tmp_path, cb, yaml_path, text_path, posts, [_completion(_filled(cb, "1"))])
    body = session.calls[0]["json"]
    assert body["model"] == "grok-4.7"
    assert body["temperature"] == 0
    assert body["reasoning_effort"] == "high"
    assert TEMPERATURE == 0
    assert "9876543210" not in json.dumps(body)
    assert records[0].post_id == "9876543210"
    schema = body["response_format"]["json_schema"]
    assert body["response_format"]["type"] == "json_schema" and schema["strict"] is True
    blob = json.dumps(schema)
    assert "zeta" in blob and "euroentuzjazm" not in blob
    system = body["messages"][0]["content"]
    assert "UNIQUE_CODEBOOK_SENTENCE" in system
    assert "euroentuzjazm" not in system
    assert session.calls[0]["url"] == "https://api.x.ai/v1/chat/completions"
    assert session.headers["Authorization"] == f"Bearer {KEY}"
    assert KEY not in json.dumps(body)
    assert records[0].model == "grok-4.7"
    assert records[0].prompt_version == PROMPT_VERSION == "2"
    assert records[0].reasoning_effort == "high"
    assert records[0].temperature == 0
    assert records[0].codebook_sha256 == digest_codebook(yaml_path, text_path)
    assert "T" in records[0].coded_at
    assert records[0].labels["mood"] == "zeta"
    assert records[0].cached is False


def test_party_column_is_not_sent_to_the_model(tmp_path):
    cb, yaml_path, text_path = _cb(tmp_path, TINY)
    src = tmp_path / "in.csv"
    src.write_text("post_id,text,party\np1,Hello UE,Platforma\n", encoding="utf-8")
    posts = load_posts_csv(src)
    assert posts[0].text == "Hello UE"
    _records, _est, session = _run(tmp_path, cb, yaml_path, text_path, posts, [_completion(_filled(cb, "1"))])
    sent = json.dumps(session.calls[0]["json"]["messages"], ensure_ascii=False)
    assert "Platforma" not in sent
    assert "Hello UE" in sent
    assert "p1" not in sent


def test_invalid_output_is_retried_then_accepted(tmp_path):
    cb, yaml_path, text_path = _cb(tmp_path, TINY)
    bad = _filled(cb, "1", mood="nope")
    good = _filled(cb, "1", mood="eta")
    records, _est, session = _run(
        tmp_path, cb, yaml_path, text_path, [PostToCode("p1", "t")],
        [_completion(bad), _completion(good)],
    )
    assert len(session.calls) == 2
    assert records[0].labels["mood"] == "eta"
    retry = session.calls[1]["json"]["messages"][-1]["content"]
    assert "nope" in retry or "not in the codebook" in retry


def test_rate_limit_and_server_error_retry(tmp_path):
    waits = []
    cb, yaml_path, text_path = _cb(tmp_path, TINY)
    session = FakeSession([
        FakeResp(429, {"error": "slow"}, headers={"Retry-After": "3"}),
        FakeResp(503, {"error": "down"}),
        _completion(_filled(cb, "1")),
    ])
    client = XaiClient(KEY, session=session, sleep=waits.append, max_retries=4)
    records, _est = code_posts(
        [PostToCode("p1", "t")], cb=cb, codebook_text="UNIQUE_CODEBOOK_SENTENCE\n",
        codebook_sha256=digest_codebook(yaml_path, text_path), model=DEFAULT_MODEL,
        cache_dir=tmp_path / "cache", client=client, input_usd_per_mtok=2, output_usd_per_mtok=6,
    )
    assert records[0].labels["mood"] == "zeta"
    assert waits[0] == 3.0
    assert len(session.calls) == 3


def test_auth_error_is_not_retried_and_key_is_redacted():
    session = FakeSession([FakeResp(401, {"error": "no"})])
    client = XaiClient(KEY, session=session, sleep=lambda _s: None, max_retries=4)
    with pytest.raises(XaiAuthError):
        client.complete(model="grok-4.7", messages=[{"role": "user", "content": "x"}], response_format={})
    assert len(session.calls) == 1
    session = FakeSession([requests.ConnectionError(f"dial failed {KEY}")] * 2)
    client = XaiClient(KEY, session=session, sleep=lambda _s: None, max_retries=2)
    with pytest.raises(XaiRateLimitError) as exc:
        client.complete(model="grok-4.7", messages=[{"role": "user", "content": "x"}], response_format={})
    assert KEY not in str(exc.value)


def test_cache_skips_the_api_and_keeps_the_original_timestamp(tmp_path):
    cb, yaml_path, text_path = _cb(tmp_path, TINY)
    posts = [PostToCode("p1", "same text")]
    first, _est, session = _run(tmp_path, cb, yaml_path, text_path, posts, [_completion(_filled(cb, "1"))])
    session.responses.append(AssertionError("cache miss billed a second call"))
    second, _est, session2 = _run(tmp_path, cb, yaml_path, text_path, posts, [])
    assert session2.calls == []
    assert second[0].cached is True
    assert second[0].coded_at == first[0].coded_at
    assert second[0].labels == first[0].labels
    blob = "".join(path.read_text(encoding="utf-8") for path in (tmp_path / "cache").glob("*.json"))
    assert KEY not in blob


def test_batch_and_concurrency_preserve_input_order(tmp_path):
    cb, yaml_path, text_path = _cb(tmp_path, TINY)
    posts = [PostToCode("b", "two"), PostToCode("a", "one")]
    records, _est, session = _run(
        tmp_path, cb, yaml_path, text_path, posts,
        [_completion([_filled(cb, "1"), _filled(cb, "2", mood="eta")])],
        batch_size=2, concurrency=1,
    )
    assert len(session.calls) == 1
    assert [r.post_id for r in records] == ["b", "a"]
    assert records[1].labels["mood"] == "eta"
    schema = session.calls[0]["json"]["response_format"]["json_schema"]["schema"]
    assert schema["properties"]["codings"]["minItems"] == 2

    class Echo:
        """Returns a coding for whatever post_id the request contains, so threads cannot cross wires."""

        def __init__(self):
            self.calls = 0
            self._lock = threading.Lock()

        def complete(self, *, model, messages, response_format):
            with self._lock:
                self.calls += 1
            asked = json.loads(messages[-1]["content"].split("\n", 1)[1])
            return Completion(
                content=json.dumps({"codings": [_filled(cb, row["post_id"], mood="eta") for row in asked]}),
                model=model,
            )

    echo = Echo()
    posts2 = [PostToCode("1", "x"), PostToCode("2", "y")]
    records2, _est = code_posts(
        posts2, cb=cb, codebook_text=text_path.read_text(encoding="utf-8"),
        codebook_sha256=digest_codebook(yaml_path, text_path), model=DEFAULT_MODEL,
        cache_dir=tmp_path / "cache2", client=echo, batch_size=1, concurrency=2,
        input_usd_per_mtok=2, output_usd_per_mtok=6,
    )
    assert [r.post_id for r in records2] == ["1", "2"]
    assert echo.calls == 2
    assert all(r.labels["mood"] == "eta" for r in records2)


def test_dry_run_estimates_cost_without_calling(tmp_path):
    cb, yaml_path, text_path = _cb(tmp_path, TINY, prose="x" * 40)
    posts = [PostToCode("p1", "hello")]
    records, estimate = code_posts(
        posts, cb=cb, codebook_text=text_path.read_text(encoding="utf-8"),
        codebook_sha256=digest_codebook(yaml_path, text_path), model="grok-4.7",
        cache_dir=tmp_path / "cache", client=None, dry_run=True, input_usd_per_mtok=2, output_usd_per_mtok=6,
        output_tokens_per_post=1000,
    )
    assert records == []
    assert estimate.api_posts == 1 and estimate.cached == 0
    assert estimate.input_usd_per_mtok == 2 and estimate.output_usd_per_mtok == 6
    assert estimate.output_tokens == 1000
    assert estimate.usd > 0
    assert "not a quote" in estimate.format()
    assert not (tmp_path / "cache").exists()
    with pytest.raises(ConfigError):
        code_posts(
            posts, cb=cb, codebook_text="x", codebook_sha256="abc", model="grok-4.7",
            cache_dir=tmp_path / "cache", client=None, dry_run=False,
        )


def test_prices_follow_the_documented_table():
    in_p, out_p, note = lookup_prices("grok-4.7", environ={})
    assert (in_p, out_p) == (2.0, 6.0)
    assert "November 2026" in note
    assert lookup_prices("grok-4.7-latest", environ={})[:2] == (2.0, 6.0)
    assert "not in the built-in" in lookup_prices("grok-unknown", environ={})[2]
    assert lookup_prices("grok-unknown", input_override=1.5, output_override=3, environ={})[:2] == (1.5, 3.0)
    assert resolve_base_url(None, environ={}) == "https://api.x.ai/v1"
    with pytest.raises(ConfigError):
        resolve_base_url("http://api.x.ai/v1", environ={})
    with pytest.raises(ConfigError):
        XaiClient(KEY, base_url="http://api.x.ai/v1")


def test_validator_rejects_labels_outside_the_codebook(tmp_path):
    cb, _y, _t = _cb(tmp_path, TINY)
    validate_coding(_filled(cb, "p1"), cb)
    with pytest.raises(InvalidCoding):
        validate_coding(_filled(cb, "p1", mood="banana"), cb)
    with pytest.raises(InvalidCoding):
        validate_coding(_filled(cb, "p1", tags=["none", "other"]), cb)
    with pytest.raises(InvalidCoding):
        validate_coding(_filled(cb, "p1", confidence=4), cb)
    with pytest.raises(InvalidCoding):
        validate_coding(_filled(cb, "p1", justification="  "), cb)
    with pytest.raises(InvalidCoding):
        validate_coding(_filled(cb, "p1", rt=2), cb)


def test_v11_csv_imports_and_agrees_with_a_human_coding(tmp_path):
    cb = coding.load_codebook(EXAMPLES / "codebook_v1.1.yaml")
    yaml_path = EXAMPLES / "codebook_v1.1.yaml"
    text_path = EXAMPLES / "codebook_v1.1.md"
    posts = [
        PostToCode("101", "Potrzebujemy wspólnej obrony w UE."),
        PostToCode("102", "Czas na Polexit."),
    ]
    good = [
        _filled(cb, "1", stance="euroentuzjazm", target="brak", frames=["bezpieczenstwo"],
                kierunek="poglebianie", blame=["brak"], sent_ue="pozytywny", sent_rosja=None,
                justification="Autor chwali wspólną obronę."),
        _filled(cb, "2", stance="eurosceptycyzm_twardy", target="zasada", frames=["suwerennosc"],
                kierunek="oslabianie", polexit_fn="postulat", blame=["bruksela"], sent_ue="negatywny",
                justification="Autor wprost postuluje polexit."),
    ]
    records, _est, _session = _run(tmp_path, cb, yaml_path, text_path, posts, [_completion(good)], batch_size=2)
    out = tmp_path / "codings.csv"
    write_codings_csv(out, records, cb, "xai")
    text = out.read_text(encoding="utf-8-sig")
    assert "euroentuzjazm" in text and "codebook_sha256" in text and "prompt_version" in text
    con = connect(tmp_path / "t.db")
    assert coding.import_codings(con, out, "xai", cb) == 2
    model = coding.read_codings(con, "xai", cb)
    assert model["101"]["frames"] == ["bezpieczenstwo"]
    assert model["102"]["polexit_fn"] == "postulat"
    assert "sent_rosja" not in model["101"]  # null sentiment is omitted, comparable to a blank human cell
    meta = coding.read_meta(con, "xai")
    assert meta["102"]["model"] == "grok-4.7"
    assert meta["102"]["prompt_version"] == "2"
    assert meta["102"]["reasoning_effort"] == "high"
    assert meta["102"]["confidence"] == 3
    assert meta["102"]["codebook_sha256"] == digest_codebook(yaml_path, text_path)
    assert meta["102"]["temperature"] == 0
    human = {pid: dict(labels) for pid, labels in model.items()}
    human["102"] = dict(human["102"], stance="eurosceptycyzm_miekki")
    human["101"]["text"] = posts[0].text
    md, _rows = coding.agreement_report(human, model, cb, "human", "xai")
    assert "Cohen's kappa" in md and "Krippendorff's alpha" in md and "F1" in md
    diffs = coding.disagreements(human, model, cb)
    assert diffs == [{"post_id": "102", "dimension": "stance",
                      "A": "eurosceptycyzm_miekki", "B": "eurosceptycyzm_twardy"}]
    diff_path = tmp_path / "agreement_report_disagreements.csv"
    coding.write_disagreements(diffs, diff_path, {pid: human[pid].get("text", "") for pid in human}, meta)
    row = list(csv.DictReader(diff_path.open(encoding="utf-8-sig")))[0]
    assert row["dimension"] == "stance"
    assert "polexit" in row["justification_B"]
    note = coding.reproducibility_note(meta)
    assert "grok-4.7" in note and "sha256" in note


def test_reproducibility_note_ignores_other_posts_by_the_same_coder():
    meta = {
        "101": {"model": "grok-4.7", "prompt_version": "2", "codebook_sha256": "aaa",
                "temperature": 0, "reasoning_effort": "high", "coded_at": "2026-12-06T00:00:00+00:00"},
        "999": {"model": "other-model", "prompt_version": "9", "codebook_sha256": "bbb",
                "temperature": 1, "coded_at": "1999-01-01T00:00:00+00:00"},
    }
    scoped = coding.meta_for_posts(meta, ["101"])
    note = coding.reproducibility_note(scoped)
    assert "grok-4.7" in note and "aaa" in note and "high" in note
    assert "other-model" not in note and "bbb" not in note and "1999" not in note


def test_gives_up_when_every_response_is_invalid(tmp_path):
    cb, yaml_path, text_path = _cb(tmp_path, TINY)
    bad = _completion(_filled(cb, "1", mood="nope"))
    with pytest.raises(CodingError):
        _run(tmp_path, cb, yaml_path, text_path, [PostToCode("p1", "t")], [bad, bad], max_retries=2)


def test_cli_dry_run_and_missing_key(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    for name in ("XAI_API_KEY", "XAI_MODEL", "XAI_API_BASE", "XAI_PRICE_INPUT_PER_MTOK",
                 "XAI_PRICE_OUTPUT_PER_MTOK", "MEPSX_DB", "MEPSX_DATA_DIR"):
        monkeypatch.delenv(name, raising=False)
    out = tmp_path / "codings.csv"
    base = [
        "code", "--coder", "xai", "--input", str(EXAMPLES / "posts_to_code.example.csv"),
        "--codebook", str(EXAMPLES / "codebook_v1.1.yaml"), "--out", str(out),
        "--cache", str(tmp_path / "cache"),
    ]
    assert cli.main([*base, "--dry-run"]) == 0
    printed = capsys.readouterr().out
    assert "model=grok-4.7" in printed and "USD" in printed and "to_call=2" in printed
    assert not out.exists()
    assert cli.main(base) == 2
    assert "XAI_API_KEY" in capsys.readouterr().err
    monkeypatch.setenv("XAI_API_BASE", "http://insecure.example/v1")
    monkeypatch.setenv("XAI_API_KEY", KEY)
    assert cli.main(base) == 2
    assert "https://" in capsys.readouterr().err


def test_cli_code_and_agree(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XAI_API_KEY", KEY)
    for name in ("XAI_API_BASE", "XAI_MODEL", "MEPSX_DB", "MEPSX_DATA_DIR"):
        monkeypatch.delenv(name, raising=False)
    cb = coding.load_codebook(EXAMPLES / "codebook_v1.1.yaml")
    captured = {}

    class Stub:
        def __init__(self, *args, **kwargs):
            captured["key"] = args[0] if args else kwargs.get("api_key")
            captured["base"] = kwargs.get("base_url")

        def complete(self, *, model, messages, response_format):
            assert model == "grok-4.7"
            assert response_format["type"] == "json_schema"
            assert "Książka kodowa" in messages[0]["content"]
            obj = _filled(
                cb, "1", stance="neutralny", target="brak", frames=["brak"], kierunek="nie_dotyczy",
                blame=["brak"], justification="Wpis nie ocenia UE.",
            )
            assert "Wyjście z ETS" not in messages[0]["content"]
            assert "## 10." not in messages[0]["content"]
            assert "ex1" not in messages[1]["content"]
            return Completion(content=json.dumps({"codings": [obj]}), model="grok-4.7-resolved")

    monkeypatch.setattr(cli, "XaiClient", Stub)
    src = tmp_path / "in.csv"
    src.write_text("post_id,text\nex1,Dziś posiedzenie.\n", encoding="utf-8")
    out = tmp_path / "codings.csv"
    rc = cli.main([
        "code", "--coder", "xai", "--input", str(src), "--codebook", str(EXAMPLES / "codebook_v1.1.yaml"),
        "--out", str(out), "--cache", str(tmp_path / "cache"), "--limit", "1",
    ])
    assert rc == 0, capsys.readouterr()
    assert captured["base"] == "https://api.x.ai/v1"
    assert captured["key"] == KEY
    rows = list(csv.DictReader(out.open(encoding="utf-8-sig")))
    assert rows[0]["stance"] == "neutralny"
    assert rows[0]["model"] == "grok-4.7-resolved"
    assert rows[0]["coder"] == "xai"
    assert rows[0]["prompt_version"] == "2"
    assert rows[0]["reasoning_effort"] == "high"
    con = connect(tmp_path / "data" / "meps_x.db")
    # main() already created this database; import into it and compare with a one-row sheet.
    assert coding.import_codings(con, out, "xai", cb) == 1
    con.close()
    openpyxl = pytest.importorskip("openpyxl")
    # Build a blind sheet the way the toolkit does, then fill the human labels.
    coding.build_sheet(
        [{"nr": 1, "date": "2024-07-16", "mep": "A", "party": "P", "kind": "original",
          "text": "Dziś posiedzenie.", "context": "", "post_id": "ex1", "stratum": "none"}],
        cb, tmp_path / "sheet.xlsx", tmp_path / "key.csv",
    )
    wb = openpyxl.load_workbook(tmp_path / "sheet.xlsx")
    ws = wb["Coding"]
    headers = [cell.value for cell in ws[1]]
    assert not any("model" in str(h).lower() for h in headers)
    col = {h.split(" | ")[0]: i + 1 for i, h in enumerate(headers) if isinstance(h, str) and " | " in h}
    ws.cell(2, col["stance"], "nie_dotyczy")
    ws.cell(2, col["target"], "brak")
    ws.cell(2, col["frames_1"], "brak")
    ws.cell(2, col["kierunek"], "nie_dotyczy")
    ws.cell(2, col["blame_1"], "brak")
    ws.cell(2, col["confidence"], "2")
    wb.save(tmp_path / "sheet.xlsx")
    human = coding.read_sheet(tmp_path / "sheet.xlsx", cb)
    assert human["ex1"]["confidence"] == "2"
    assert human["ex1"]["text"].startswith("Dziś")
    capsys.readouterr()
    rc = cli.main([
        "coding", "agree", str(tmp_path / "sheet.xlsx"), "--coder", "xai",
        "--codebook", str(EXAMPLES / "codebook_v1.1.yaml"), "--out", str(tmp_path / "agreement_report"),
    ])
    assert rc == 0, capsys.readouterr()
    report = (tmp_path / "agreement_report.md").read_text(encoding="utf-8")
    assert "Cohen's kappa" in report and "grok-4.7-resolved" in report
    diffs = (tmp_path / "agreement_report_disagreements.csv").read_text(encoding="utf-8-sig")
    assert "stance" in diffs and "nie_dotyczy" in diffs


def test_chapter_10_stays_in_the_file_and_out_of_the_prompt():
    prose = (EXAMPLES / "codebook_v1.1.md").read_text(encoding="utf-8")
    assert "Wyjście z ETS" in prose and "## 10." in prose
    sent = system_message(prose, "abc", "v1.1")
    assert "Książka kodowa" in sent and "skonstruowane" in sent
    # K4 uses the word in an approved rule. The unapproved category definition is chapter 10.
    assert "Wyjście z ETS" not in sent and "## 10." not in sent and "P2. Nowa kategoria" not in sent
    assert codebook_for_prompt("no chapter here") == "no chapter here"


def test_cache_key_includes_batch_size(tmp_path):
    cb, yaml_path, text_path = _cb(tmp_path, TINY)
    posts = [PostToCode("999001", "same text")]
    _run(tmp_path, cb, yaml_path, text_path, posts, [_completion(_filled(cb, "1"))], batch_size=1)
    records, _est, session = _run(
        tmp_path, cb, yaml_path, text_path, posts, [_completion(_filled(cb, "1"))], batch_size=2,
    )
    assert len(session.calls) == 1
    assert records[0].cached is False
    assert records[0].post_id == "999001"
    assert "999001" not in json.dumps(session.calls[0]["json"])


def test_owner_sheet_and_wide_export(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    from mepsx.owner_sheet import export_owner_db, read_owner_sheet

    cb = coding.load_codebook(EXAMPLES / "codebook_v1.1.yaml")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Kodowanie"
    headers = [
        "Nr", "Europoseł", "Tekst (kodujesz to)", "Link", "Stosunek do UE", "Cel krytyki",
        "Kierunek integracji", "Rama 1", "Rama 2", "Funkcja w dyskursie polexitu",
        "Wina 1", "Wina 2", "Wina 3", "Sentyment wobec UE", "Sentyment wobec Rosji", "Pewność",
    ]
    ws.append(headers)
    ws.append([
        1, "Ada Test", "Czas na Polexit.", "https://x.com/i/status/555",
        "eurosceptycyzm twardy", "zasada", "osłabianie (renacjonalizacja kompetencji)",
        "suwerenność i demokracja", None, "postulat wyjścia",
        "Bruksela-instytucje UE", "Niemcy", None, "negatywny", "brak celu", "2",
    ])
    # Uncoded row is skipped.
    ws.append([2, "Bea Test", "Dzień dobry.", "https://x.com/i/status/556"] + [None] * (len(headers) - 4))
    path = tmp_path / "hand.xlsx"
    wb.save(path)
    human = read_owner_sheet(path, cb)
    assert set(human) == {"555"}
    assert human["555"]["stance"] == "eurosceptycyzm_twardy"
    assert human["555"]["kierunek"] == "oslabianie"
    assert human["555"]["frames"] == ["suwerennosc"]
    assert human["555"]["polexit_fn"] == "postulat"
    assert human["555"]["blame"] == ["bruksela", "niemcy"]
    assert "sent_rosja" not in human["555"]
    assert human["555"]["confidence"] == "2"
    model = {"555": {
        "stance": "eurosceptycyzm_twardy", "target": "zasada", "kierunek": "oslabianie",
        "frames": ["suwerennosc"], "polexit_fn": "postulat", "blame": ["bruksela"],
        "sent_ue": "negatywny",
    }}
    md, _rows = coding.agreement_report(human, model, cb, "human", "model")
    assert "Cohen's kappa" in md and "Krippendorff's alpha" in md and "F1" in md
    overflow = tmp_path / "wina4.xlsx"
    wb2 = openpyxl.load_workbook(path)
    wb2["Kodowanie"].cell(1, headers.index("Wina 3") + 2, "Wina 4")
    wb2.save(overflow)
    with pytest.raises(ValueError, match="Wina 4"):
        read_owner_sheet(overflow, cb)

    src = tmp_path / "model.csv"
    src.write_text(
        "post_id,stance,target,frames,kierunek,polexit_fn,blame,sent_ue,sent_rosja,confidence,justification\n"
        "555,eurosceptycyzm_twardy,zasada,suwerennosc,oslabianie,postulat,bruksela;niemcy,negatywny,,3,Jedno zdanie.\n",
        encoding="utf-8",
    )
    dest = tmp_path / "owner.db"
    assert export_owner_db(src, dest, "model_v1_1", cb) == 1
    con = sqlite3.connect(dest)
    row = con.execute("SELECT * FROM codings WHERE coder='model_v1_1'").fetchone()
    assert row[0] == "555"  # post_id
    names = [d[0] for d in con.execute("SELECT * FROM codings").description]
    record = dict(zip(names, row))
    assert record["blame"] == "bruksela;niemcy"
    assert record["sent_rosja"] == ""
    assert record["kierunek"] == "oslabianie"
    con.close()
    with pytest.raises(ValueError, match="maximum is 3"):
        bad = tmp_path / "four.csv"
        bad.write_text(
            "post_id,stance,target,frames,kierunek,polexit_fn,blame,sent_ue,sent_rosja\n"
            "555,neutralny,brak,brak,nie_dotyczy,,bruksela;niemcy;tusk_ko;pis,neutralny,\n",
            encoding="utf-8",
        )
        export_owner_db(bad, tmp_path / "other.db", "model_v1_1", cb)


def _write_csv(path: Path, header: list[str], rows: list[list]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)


_RUN_COLUMNS = [
    "model", "codebook_sha256", "prompt_version", "reasoning_effort", "temperature", "coded_at",
]
_RUN_A = ["grok-old", "aaa", "2", "high", "0", "2026-12-01T00:00:00"]
_RUN_B = ["grok-new", "bbb", "2", "high", "0", "2026-12-02T00:00:00"]


def _v11_filled():
    return {
        "stance": "euroentuzjazm",
        "target": "brak",
        "frames": "ekonomia;bezpieczenstwo",
        "kierunek": "poglebianie",
        "polexit_fn": "odparcie",
        "blame": "bruksela;niemcy",
        "sent_ue": "pozytywny",
        "sent_rosja": "negatywny",
    }


def test_reimport_clears_empty_cells_and_keeps_missing_columns(tmp_path):
    """An empty cell must not leave the previous run's label under the new model."""
    cb = coding.load_codebook(EXAMPLES / "codebook_v1.1.yaml")
    con = connect(tmp_path / "t.db")
    dims = list(cb["dimensions"])
    filled = _v11_filled()
    header = ["post_id", *_RUN_COLUMNS, *dims]
    first = tmp_path / "first.csv"
    _write_csv(first, header, [["p", *_RUN_A, *[filled[name] for name in dims]]])
    assert coding.import_codings(con, first, "xai", cb) == 1
    stored = coding.read_codings(con, "xai", cb)["p"]
    assert stored["sent_rosja"] == "negatywny"
    assert stored["frames"] == ["ekonomia", "bezpieczenstwo"]
    assert stored["blame"] == ["bruksela", "niemcy"]
    for name in dims:
        assert name in stored
    meta = coding.read_meta(con, "xai")["p"]
    assert meta["model"] == "grok-old"
    assert meta["codebook_sha256"] == "aaa"
    assert meta["prompt_version"] == "2"
    assert meta["reasoning_effort"] == "high"
    assert meta["temperature"] == 0
    assert meta["coded_at"] == "2026-12-01T00:00:00"

    # Every present column is restated. Empty single- and multi-value cells are deleted.
    # blame is replaced, not appended. The new run's provenance is written as one set.
    cleared = dict(filled)
    cleared["frames"] = ""
    cleared["polexit_fn"] = ""
    cleared["sent_rosja"] = ""
    cleared["sent_ue"] = ""
    cleared["blame"] = "bruksela"
    cleared["stance"] = "neutralny"
    second = tmp_path / "second.csv"
    _write_csv(second, header, [["p", *_RUN_B, *[cleared[name] for name in dims]]])
    assert coding.import_codings(con, second, "xai", cb) == 1
    after = coding.read_codings(con, "xai", cb)["p"]
    assert after["stance"] == "neutralny"
    assert after["blame"] == ["bruksela"]
    assert after["target"] == "brak"
    assert after["kierunek"] == "poglebianie"
    for name in ("frames", "polexit_fn", "sent_rosja", "sent_ue"):
        assert name not in after
    meta = coding.read_meta(con, "xai")["p"]
    assert meta["model"] == "grok-new"
    assert meta["codebook_sha256"] == "bbb"
    assert meta["prompt_version"] == "2"
    assert meta["reasoning_effort"] == "high"
    assert meta["temperature"] == 0
    assert meta["coded_at"] == "2026-12-02T00:00:00"

    # A column absent from the file leaves the label when the restated provenance matches.
    # A different coder does not inherit the label.
    kept_header = ["post_id", *_RUN_COLUMNS, "blame"]
    third = tmp_path / "third.csv"
    _write_csv(third, kept_header, [["p", *_RUN_B, ""]])
    assert coding.import_codings(con, third, "xai", cb) == 1
    kept = coding.read_codings(con, "xai", cb)["p"]
    assert kept["stance"] == "neutralny"
    assert kept["kierunek"] == "poglebianie"
    assert "blame" not in kept
    assert coding.read_meta(con, "xai")["p"]["model"] == "grok-new"
    assert coding.read_meta(con, "xai")["p"]["codebook_sha256"] == "bbb"
    assert coding.import_codings(con, third, "other", cb) == 1
    assert "p" not in coding.read_codings(con, "other", cb)
    assert coding.read_codings(con, "xai", cb)["p"]["stance"] == "neutralny"

    # Changing the model while a filled column is absent would attribute the old label to the new model.
    clash = tmp_path / "clash.csv"
    clash_run = ["grok-other", "ccc", "2", "high", "0", "2026-12-03T00:00:00"]
    _write_csv(clash, ["post_id", *_RUN_COLUMNS, "sent_rosja"], [["p", *clash_run, "neutralny"]])
    with pytest.raises(ValueError, match="stance"):
        coding.import_codings(con, clash, "xai", cb)
    assert coding.read_codings(con, "xai", cb)["p"]["stance"] == "neutralny"
    assert "sent_rosja" not in coding.read_codings(con, "xai", cb)["p"]
    assert coding.read_meta(con, "xai")["p"]["model"] == "grok-new"
    assert coding.read_meta(con, "xai")["p"]["coded_at"] == "2026-12-02T00:00:00"


def test_new_run_clears_annotations_the_csv_does_not_mention(tmp_path):
    """A new model must not be reported with the previous model's justification or confidence."""
    cb = coding.load_codebook(EXAMPLES / "codebook_v1.1.yaml")
    con = connect(tmp_path / "t.db")
    dims = list(cb["dimensions"])
    filled = _v11_filled()
    full = ["post_id", *_RUN_COLUMNS, *dims, "confidence", "justification", "rt"]
    first = tmp_path / "first.csv"
    _write_csv(first, full, [[
        "p", *_RUN_A, *[filled[name] for name in dims], "3", "Uzasadnienie modelu A.", "1",
    ]])
    assert coding.import_codings(con, first, "xai", cb) == 1
    meta = coding.read_meta(con, "xai")["p"]
    assert meta["confidence"] == 3
    assert meta["justification"] == "Uzasadnienie modelu A."
    assert meta["rt"] == 1

    # The same six provenance fields, with the annotation columns left out, keep those annotations.
    restated = tmp_path / "same-run.csv"
    _write_csv(restated, ["post_id", *_RUN_COLUMNS, *dims], [["p", *_RUN_A, *[filled[name] for name in dims]]])
    assert coding.import_codings(con, restated, "xai", cb) == 1
    meta = coding.read_meta(con, "xai")["p"]
    assert meta["model"] == "grok-old"
    assert meta["confidence"] == 3
    assert meta["justification"] == "Uzasadnienie modelu A."
    assert meta["rt"] == 1

    # Model B restates every label and the six run fields, and omits confidence, justification and rt.
    revised = dict(filled)
    revised["stance"] = "neutralny"
    second = tmp_path / "second.csv"
    _write_csv(second, ["post_id", *_RUN_COLUMNS, *dims], [["p", *_RUN_B, *[revised[name] for name in dims]]])
    assert coding.import_codings(con, second, "xai", cb) == 1
    assert coding.read_codings(con, "xai", cb)["p"]["stance"] == "neutralny"
    meta = coding.read_meta(con, "xai")["p"]
    assert meta["model"] == "grok-new"
    assert meta["codebook_sha256"] == "bbb"
    assert meta["coded_at"] == "2026-12-02T00:00:00"
    assert meta["confidence"] is None
    assert meta["justification"] is None
    assert meta["rt"] is None

    # A supplied annotation is stored. An omitted one is still cleared rather than copied from model A.
    run_c = ["grok-c", "ccc", "2", "high", "0", "2026-12-03T00:00:00"]
    third = tmp_path / "third.csv"
    _write_csv(
        third,
        ["post_id", *_RUN_COLUMNS, *dims, "justification", "confidence"],
        [["p", *run_c, *[filled[name] for name in dims], "Uzasadnienie modelu C.", "2"]],
    )
    assert coding.import_codings(con, third, "xai", cb) == 1
    meta = coding.read_meta(con, "xai")["p"]
    assert meta["model"] == "grok-c"
    assert meta["justification"] == "Uzasadnienie modelu C."
    assert meta["confidence"] == 2
    assert meta["rt"] is None

    # A human coding has no model run, so an omitted annotation stays when the label changes.
    human = tmp_path / "human.csv"
    _write_csv(human, ["post_id", "stance", "confidence", "justification"], [["h", "neutralny", "2", "Reczne."]])
    assert coding.import_codings(con, human, "human", cb) == 1
    later = tmp_path / "human-later.csv"
    _write_csv(later, ["post_id", "stance"], [["h", "eurosceptycyzm_twardy"]])
    assert coding.import_codings(con, later, "human", cb) == 1
    assert coding.read_codings(con, "human", cb)["h"]["stance"] == "eurosceptycyzm_twardy"
    human_meta = coding.read_meta(con, "human")["h"]
    assert human_meta["confidence"] == 2
    assert human_meta["justification"] == "Reczne."
    assert human_meta["model"] is None


def test_short_csv_rows_do_not_clear_labels(tmp_path):
    cb = coding.load_codebook(EXAMPLES / "codebook_v1.1.yaml")
    con = connect(tmp_path / "t.db")
    dims = list(cb["dimensions"])
    filled = _v11_filled()
    header = ["post_id", *_RUN_COLUMNS, *dims]
    first = tmp_path / "first.csv"
    _write_csv(first, header, [["p", *_RUN_A, *[filled[name] for name in dims]]])
    assert coding.import_codings(con, first, "xai", cb) == 1

    short = tmp_path / "short.csv"
    short.write_text("post_id,stance,frames,sent_rosja\np,neutralny\n", encoding="utf-8")
    with pytest.raises(ValueError, match="row 2 has 2"):
        coding.import_codings(con, short, "xai", cb)
    stored = coding.read_codings(con, "xai", cb)["p"]
    assert stored["stance"] == "euroentuzjazm"
    assert stored["frames"] == ["ekonomia", "bezpieczenstwo"]
    assert stored["sent_rosja"] == "negatywny"
    assert coding.read_meta(con, "xai")["p"]["model"] == "grok-old"

    extra = tmp_path / "extra.csv"
    extra.write_text("post_id,stance\np,neutralny,leftover\n", encoding="utf-8")
    with pytest.raises(ValueError, match="row 2 has 3"):
        coding.import_codings(con, extra, "xai", cb)
    assert coding.read_codings(con, "xai", cb)["p"]["stance"] == "euroentuzjazm"

    # A real empty string still clears. A later short row rejects the whole file, including an earlier valid row.
    mixed = tmp_path / "mixed.csv"
    mixed.write_text(
        "post_id,stance,frames,sent_rosja\n"
        "p,neutralny,,\n"
        "q,neutralny\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="row 3 has 2"):
        coding.import_codings(con, mixed, "xai", cb)
    assert coding.read_codings(con, "xai", cb)["p"]["sent_rosja"] == "negatywny"
    assert coding.read_codings(con, "xai", cb)["p"]["frames"] == ["ekonomia", "bezpieczenstwo"]

    cleared = tmp_path / "cleared.csv"
    cleared.write_text("post_id,stance,frames,sent_rosja\np,neutralny,,\n", encoding="utf-8")
    with pytest.raises(ValueError, match="model"):
        coding.import_codings(con, cleared, "xai", cb)
    assert coding.read_codings(con, "xai", cb)["p"]["sent_rosja"] == "negatywny"


def test_model_provenance_is_replaced_as_one_set(tmp_path):
    cb = coding.load_codebook(EXAMPLES / "codebook_v1.1.yaml")
    con = connect(tmp_path / "t.db")
    dims = list(cb["dimensions"])
    filled = _v11_filled()
    header = ["post_id", *_RUN_COLUMNS, *dims]
    first = tmp_path / "first.csv"
    _write_csv(first, header, [
        ["p", *_RUN_A, *[filled[name] for name in dims]],
        ["q", *_RUN_A, *[filled[name] for name in dims]],
    ])
    assert coding.import_codings(con, first, "xai", cb) == 2

    partial = tmp_path / "partial.csv"
    _write_csv(partial, ["post_id", "model", "stance"], [["p", "grok-b", "neutralny"]])
    with pytest.raises(ValueError, match="codebook_sha256"):
        coding.import_codings(con, partial, "xai", cb)
    assert coding.read_codings(con, "xai", cb)["p"]["stance"] == "euroentuzjazm"
    assert coding.read_meta(con, "xai")["p"]["model"] == "grok-old"
    assert coding.read_meta(con, "xai")["p"]["codebook_sha256"] == "aaa"
    assert coding.read_meta(con, "xai")["p"]["prompt_version"] == "2"
    assert coding.read_meta(con, "xai")["p"]["reasoning_effort"] == "high"
    assert coding.read_meta(con, "xai")["p"]["coded_at"] == "2026-12-01T00:00:00"

    bare = tmp_path / "bare.csv"
    _write_csv(bare, ["post_id", "stance"], [["p", "neutralny"], ["q", "neutralny"]])
    with pytest.raises(ValueError, match="mix two runs"):
        coding.import_codings(con, bare, "xai", cb)
    assert coding.read_codings(con, "xai", cb)["p"]["stance"] == "euroentuzjazm"
    assert coding.read_codings(con, "xai", cb)["q"]["stance"] == "euroentuzjazm"
    assert coding.read_meta(con, "xai")["q"]["model"] == "grok-old"

    same = tmp_path / "same.csv"
    _write_csv(same, ["post_id", "stance"], [["p", "euroentuzjazm"]])
    assert coding.import_codings(con, same, "xai", cb) == 1
    assert coding.read_meta(con, "xai")["p"]["model"] == "grok-old"
    assert coding.read_meta(con, "xai")["p"]["codebook_sha256"] == "aaa"

    human = tmp_path / "human.csv"
    _write_csv(human, ["post_id", "stance"], [["h", "neutralny"]])
    assert coding.import_codings(con, human, "human", cb) == 1
    again = tmp_path / "human2.csv"
    _write_csv(again, ["post_id", "stance"], [["h", "eurosceptycyzm_twardy"]])
    assert coding.import_codings(con, again, "human", cb) == 1
    assert coding.read_codings(con, "human", cb)["h"]["stance"] == "eurosceptycyzm_twardy"
    assert "h" not in coding.read_meta(con, "human")


def test_export_owner_does_not_replace_rows_until_the_file_is_valid(tmp_path):
    from mepsx.owner_sheet import export_owner_db

    cb = coding.load_codebook(EXAMPLES / "codebook_v1.1.yaml")
    wide = (
        "post_id,stance,target,frames,kierunek,polexit_fn,blame,sent_ue,sent_rosja\n"
        "555,eurosceptycyzm_twardy,zasada,suwerennosc,oslabianie,postulat,bruksela,negatywny,\n"
    )
    src = tmp_path / "ok.csv"
    src.write_text(wide, encoding="utf-8")
    dest = tmp_path / "owner.db"
    assert export_owner_db(src, dest, "model_v1_1", cb) == 1
    con = sqlite3.connect(dest)
    con.execute(
        "INSERT INTO codings(post_id, coder, stance) VALUES ('999', 'other', 'neutralny')"
    )
    con.commit()
    con.close()

    wrong = tmp_path / "wrong.csv"
    wrong.write_text("not_a_column\n", encoding="utf-8")
    with pytest.raises(ValueError, match="post_id column"):
        export_owner_db(wrong, dest, "model_v1_1", cb)
    empty = tmp_path / "empty.csv"
    empty.write_text(
        "post_id,stance,target,frames,kierunek,polexit_fn,blame,sent_ue,sent_rosja\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="no data rows"):
        export_owner_db(empty, dest, "model_v1_1", cb)
    con = sqlite3.connect(dest)
    row = con.execute("SELECT post_id, stance FROM codings WHERE coder='model_v1_1'").fetchone()
    other = con.execute("SELECT stance FROM codings WHERE coder='other'").fetchone()
    con.close()
    assert row[0] == "555" and row[1] == "eurosceptycyzm_twardy"
    assert other[0] == "neutralny"


def test_owner_sheet_rejects_a_mistyped_header_and_reads_hyperlinks(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    from mepsx.owner_sheet import read_owner_sheet

    cb = coding.load_codebook(EXAMPLES / "codebook_v1.1.yaml")
    headers = [
        "Nr", "Europoseł", "Tekst (kodujesz to)", "Link", "Stosunek do UE", "Cel krytyki",
        "Kierunek integracji", "Rama 1", "Rama 2", "Funkcja w dyskursie polexitu",
        "Wina 1", "Wina 2", "Wina 3", "Sentyment wobec UE", "Sentyment wobec Rosji", "Pewność",
    ]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Kodowanie"
    ws.append(headers)
    ws.append([
        1, "Ada Test", "Czas na Polexit.", "https://x.com/i/status/555",
        "eurosceptycyzm twardy", "zasada", "osłabianie (renacjonalizacja kompetencji)",
        "suwerenność i demokracja", None, "postulat wyjścia",
        "Bruksela-instytucje UE", None, None, "negatywny", "brak celu", "2",
    ])
    path = tmp_path / "hand.xlsx"
    wb.save(path)
    typo = tmp_path / "ramy.xlsx"
    broken = openpyxl.load_workbook(path)
    broken["Kodowanie"].cell(1, headers.index("Rama 1") + 1, "Ramy 1")
    broken.save(typo)
    with pytest.raises(ValueError, match="Rama 1") as exc:
        read_owner_sheet(typo, cb)
    assert "Ramy 1" in str(exc.value)

    linked = openpyxl.load_workbook(path)
    sheet = linked["Kodowanie"]
    cell = sheet.cell(2, headers.index("Link") + 1, "Otwórz")
    cell.hyperlink = "https://x.com/i/status/777"
    linked.save(tmp_path / "link.xlsx")
    human = read_owner_sheet(tmp_path / "link.xlsx", cb)
    assert set(human) == {"777"}
    assert human["777"]["frames"] == ["suwerennosc"]


def test_cache_key_includes_the_requested_batch(tmp_path):
    cb, yaml_path, text_path = _cb(tmp_path, TINY)
    together = [PostToCode("A", "text-a"), PostToCode("B", "text-b")]
    _run(
        tmp_path, cb, yaml_path, text_path, together,
        [_completion([_filled(cb, "1"), _filled(cb, "2")])], batch_size=2,
    )
    other = [PostToCode("A", "text-a"), PostToCode("C", "text-c")]
    records, _est, session = _run(
        tmp_path, cb, yaml_path, text_path, other,
        [_completion([_filled(cb, "1", mood="eta"), _filled(cb, "2")])], batch_size=2,
    )
    assert len(session.calls) == 1
    body = session.calls[0]["json"]["messages"][1]["content"]
    assert "text-a" in body and "text-c" in body and "text-b" not in body
    assert records[0].cached is False and records[0].labels["mood"] == "eta"
    assert records[1].post_id == "C"
    again, _est, cached = _run(tmp_path, cb, yaml_path, text_path, together, [], batch_size=2)
    assert cached.calls == []
    assert all(rec.cached for rec in again)
    assert again[0].labels["mood"] == "zeta"


def test_cli_warns_when_batch_size_exceeds_one(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    for name in ("XAI_API_KEY", "XAI_MODEL", "XAI_API_BASE", "MEPSX_DB", "MEPSX_DATA_DIR"):
        monkeypatch.delenv(name, raising=False)
    base = [
        "code", "--coder", "xai", "--input", str(EXAMPLES / "posts_to_code.example.csv"),
        "--codebook", str(EXAMPLES / "codebook_v1.1.yaml"), "--out", str(tmp_path / "codings.csv"),
        "--cache", str(tmp_path / "cache"), "--dry-run",
    ]
    assert cli.main(base) == 0
    _out, err = capsys.readouterr()
    assert "batch-size" not in err
    assert cli.main([*base, "--batch-size", "2"]) == 0
    _out, err = capsys.readouterr()
    assert "--batch-size 2" in err and "--batch-size 1" in err
