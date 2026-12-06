"""xAI coder: mocked HTTP only. These tests must not call api.x.ai."""

import csv
import json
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
    digest_codebook,
    load_posts_csv,
    lookup_prices,
    resolve_base_url,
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
    prose = (EXAMPLES / "codebook_v1.1.md").read_text(encoding="utf-8")
    assert "v1.1" in prose and "kierunek" in prose and "proponowane, do zatwierdzenia" in prose
    assert digest_codebook(EXAMPLES / "codebook_v1.1.yaml", EXAMPLES / "codebook_v1.1.md")


def test_labels_come_from_the_codebook_file_not_source(tmp_path):
    cb, yaml_path, text_path = _cb(tmp_path, TINY)
    posts = [PostToCode("p1", "Hello", referenced_text="ctx", referenced_type="quoted")]
    records, _est, session = _run(tmp_path, cb, yaml_path, text_path, posts, [_completion(_filled(cb, "p1"))])
    body = session.calls[0]["json"]
    assert body["model"] == "grok-4.7"
    assert body["temperature"] == 0
    assert TEMPERATURE == 0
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
    assert records[0].prompt_version == PROMPT_VERSION == "1"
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
    _records, _est, session = _run(tmp_path, cb, yaml_path, text_path, posts, [_completion(_filled(cb, "p1"))])
    sent = json.dumps(session.calls[0]["json"]["messages"], ensure_ascii=False)
    assert "Platforma" not in sent
    assert "Hello UE" in sent


def test_invalid_output_is_retried_then_accepted(tmp_path):
    cb, yaml_path, text_path = _cb(tmp_path, TINY)
    bad = _filled(cb, "p1", mood="nope")
    good = _filled(cb, "p1", mood="eta")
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
        _completion(_filled(cb, "p1")),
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
    first, _est, session = _run(tmp_path, cb, yaml_path, text_path, posts, [_completion(_filled(cb, "p1"))])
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
        [_completion([_filled(cb, "b"), _filled(cb, "a", mood="eta")])],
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
        _filled(cb, "101", stance="euroentuzjazm", target="brak", frames=["bezpieczenstwo"],
                kierunek="poglebianie", blame=["brak"], sent_ue="pozytywny", sent_rosja=None,
                justification="Autor chwali wspólną obronę."),
        _filled(cb, "102", stance="eurosceptycyzm_twardy", target="zasada", frames=["suwerennosc"],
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
    assert meta["102"]["prompt_version"] == "1"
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
        "101": {"model": "grok-4.7", "prompt_version": "1", "codebook_sha256": "aaa",
                "temperature": 0, "coded_at": "2026-12-06T00:00:00+00:00"},
        "999": {"model": "other-model", "prompt_version": "9", "codebook_sha256": "bbb",
                "temperature": 1, "coded_at": "1999-01-01T00:00:00+00:00"},
    }
    scoped = coding.meta_for_posts(meta, ["101"])
    note = coding.reproducibility_note(scoped)
    assert "grok-4.7" in note and "aaa" in note
    assert "other-model" not in note and "bbb" not in note and "1999" not in note


def test_gives_up_when_every_response_is_invalid(tmp_path):
    cb, yaml_path, text_path = _cb(tmp_path, TINY)
    bad = _completion(_filled(cb, "p1", mood="nope"))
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
                cb, "ex1", stance="neutralny", target="brak", frames=["brak"], kierunek="nie_dotyczy",
                blame=["brak"], justification="Wpis nie ocenia UE.",
            )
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
    assert rows[0]["prompt_version"] == "1"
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
