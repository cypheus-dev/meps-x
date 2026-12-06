# meps-x

[![ci](https://github.com/cypheus-dev/meps-x/actions/workflows/ci.yml/badge.svg)](https://github.com/cypheus-dev/meps-x/actions)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Research toolkit for studying **Members of the European Parliament on X** - for *any* EU member state and
parliamentary term. It builds a roster with national-party and EP-group history from EP Open Data, ingests
posts through a **pluggable source adapter** (official X API v2 reference implementation included), tags posts
with a dictionary of topics, and supports a reproducible **hand-coding workflow** with inter-coder agreement
statistics (e.g. human coders vs. an LLM coder).

It contains **code only, no data** (no posts, no X user data, no API responses).

> Developed with AI assistance (Grok); reviewed and covered by offline tests. You remain responsible for
> validating the tool for your study. Not affiliated with the European Parliament or X Corp.

## Research use cases

* Corpus of MEP communication on a topic (EU integration, euro adoption, Green Deal, Russia/Ukraine, ...)
  with **party and EP group resolved as of the post date** (MEPs change groups and parties).
* Comparing communication across national parties/EP groups, original posts vs. replies/quotes/reposts.
* Drawing a stratified sample for **manual content analysis**, producing a *blind* XLSX sheet with dropdowns
  from your own codebook, then measuring **Cohen's kappa / Krippendorff's alpha / F1** against a second coder.
* Sharing a dataset in a terms-compliant way: export **post IDs only** (others re-hydrate via the API).

## Quickstart

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt && pip install -e .
cp .env.example .env            # set MEPSX_COUNTRY, MEPSX_TERM and your own X_BEARER_TOKEN

mepsx roster                                        # MEPs of MEPSX_COUNTRY in MEPSX_TERM (EP Open Data)
mepsx handles import examples/handles.example.csv   # ep_id,handle - you supply/verify the handles
mepsx handles verify                                # resolve handles -> X user ids
mepsx collect backfill --max-calls 200              # resumable, rate-limited
mepsx collect incremental                           # later: only newer posts
mepsx status

mepsx topics tag --dictionary examples/dictionaries/en_eu_topics.yaml
mepsx topics summary --merge-party PO=KO            # shares per topic by party / group / month
mepsx coding sheet --codebook examples/codebook.example.yaml
mepsx export-ids                                    # shareable IDs-only export
```

## Configuration

Environment variables / local `.env` (see [`.env.example`](.env.example)):

| Variable | Default | Meaning |
|---|---|---|
| `MEPSX_COUNTRY` | `PL` | ISO 3166-1 alpha-2 code of the member state |
| `MEPSX_TERM` | `10` | EP term (8, 9, 10; others need `MEPSX_WINDOW_START`) |
| `MEPSX_WINDOW_START` | first day of term | start of the collection window |
| `X_BEARER_TOKEN` | - | your own X API app-only token (never committed) |
| `MEPSX_DATA_DIR`, `MEPSX_DB` | `./data` | where the SQLite DB lives (git-ignored) |
| `MEPSX_REQUEST_DELAY` | `1.2` | seconds between X API calls |
| `MEPSX_TIMEOUT`, `MEPSX_MAX_RETRIES` | `60`, `5` | per-request timeout, bounded retries |
| `MEPSX_USER_AGENT` | `meps-x/0.1 (academic research; contact: blazjus@gmail.com)` | Override if you prefer a different contact |

### Plugging in another post source

`collect` talks to a `PostSource` ([`sources.py`](src/mepsx/sources.py)) with two methods:

```python
class PostSource(Protocol):
    name: str

    def lookup_users(self, handles) -> list[UserInfo]: ...
    def search_page(self, query: PostQuery) -> PostPage: ...  # newest-first, until_id = paging cursor
```

`PostPage` carries X-API-v2-shaped post objects (`id, created_at, text, author_id, public_metrics,
referenced_tweets, ...`), so exporters, institutional archives or licensed providers only need to map their
records to that shape (`parse_api_page` converts a raw v2 response). Shipped sources: `XApiV2Source`
(official API, full-archive search) and `ReplaySource` (replays saved API pages from
`<dir>/<handle>/page_001.json`, useful for offline work: `mepsx collect backfill --replay-dir DIR`).

### Topic dictionaries and codebooks

* Dictionaries are YAML files of regex terms with ambiguity flags and false-positive filters
  ([`examples/dictionaries/`](examples/dictionaries/): a small English one and a Polish one used in earlier work).
* Codebooks are YAML ([`examples/codebook.example.yaml`](examples/codebook.example.yaml)): dimensions, allowed
  labels, optional `max_labels` for multi-label dimensions. The same codebook drives the sheet, the import of
  model/other-coder labels (`mepsx coding import`) and the agreement report (`mepsx coding agree`).

## Architecture

```
src/mepsx/
  config.py    env/.env settings (token never in repr; https enforced)
  ep.py        EP Open Data client; roster, party/group spells clipped to the mandate (contact data discarded)
  sources.py   PostSource protocol, XApiV2Source (reference), ReplaySource, parse_api_page
  collect.py   handles, page ingestion (author check), backfill (until_id cursor), incremental, ID export
  topics.py    dictionary tagging;  summary.py  shares by party/group/month as of post date
  coding.py    codebook, stratified sampling, blind XLSX sheet, codings table, kappa/alpha/F1 report
  schema.sql   meps, mep_ep_groups, posts, fetch_state/log, post_topics, codings
  cli.py       `mepsx` entry point
tests/         offline tests on synthetic fixtures (fictional MEPs and posts)
```

Design notes: paging uses the exact `until_id` cursor (not timestamps), an empty page marks the end of a window,
every ingested page is checked to belong to the requested account, and re-ingesting is idempotent (upserts that
refresh metrics).

## Data terms and responsible use

* **X data.** Use your own developer account and follow the X Developer Agreement & Policy. X's terms
  restrict redistributing post content beyond **post IDs** (and limited derived data): do **not** publish the
  database, CSVs of post text or screenshots in bulk; share `mepsx export-ids` output instead. Honour deletions
  when you re-hydrate. Access tiers and prices for full-archive search change - check the current terms.
* **EP Open Data.** Roster data comes from <https://data.europarl.europa.eu> (European Parliament Open Data
  Portal). Check its current legal notice/licence (re-use is generally permitted with attribution; verify the
  wording for your use) and cite it. This tool discards e-mail addresses, phone numbers and office data.
* **Public figures, still personal data.** MEPs are public figures acting in an official capacity, but the
  collected data is personal data under the GDPR. Prefer the research exemptions of your institution/country,
  document your legal basis, keep the database private and minimise (collect only the window and accounts you
  need). Do not use the toolkit to profile private individuals; replies/quotes can contain third-party content
  and handles - anonymise or aggregate before publishing.
* **Handles.** You provide the MEP-to-handle mapping; verify it manually (parody and fan accounts exist).
* **Models as coders.** If you use an LLM as a coder, treat it as one imperfect coder, report agreement with
  humans and keep the human-coded sheet blind (`coding sheet` never writes model labels into it).

## Development

```bash
pip install -r requirements-dev.txt && pip install -e .
ruff check . && pytest -q
```

Status: the X API adapter is tested against recorded-shape fixtures and a mocked HTTP layer; it has not been
validated here against a live X API account - run a small `--max-calls 2` trial first.

## Citation

See [`CITATION.cff`](CITATION.cff). Licence: [MIT](LICENSE) (code only).
