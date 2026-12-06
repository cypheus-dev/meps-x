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
# optional second coder (needs XAI_API_KEY); --dry-run prints a cost estimate and makes no request:
# meps-x code --coder xai --input posts.csv --codebook examples/codebook_v1.1.yaml --out codings.csv --dry-run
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
| `MEPSX_USER_AGENT` | `meps-x/0.1.0 (academic research; contact: blazjus@gmail.com)` | Override if you prefer a different contact |
| `XAI_API_KEY` | - | xAI API key for the Grok coder (never committed) |
| `XAI_MODEL` | `grok-4.7` | model id sent to `https://api.x.ai/v1` |
| `XAI_API_BASE` | `https://api.x.ai/v1` | OpenAI-compatible xAI API base (https only) |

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
* [`examples/codebook_v1.1.yaml`](examples/codebook_v1.1.yaml) is the label scheme for the Polish v1.1 pilot
  codebook ([`examples/codebook_v1.1.md`](examples/codebook_v1.1.md)): stance toward the EU (Kopecký & Mudde /
  Szczerbiak & Taggart), target of critique (Vasilopoulou), frame, direction of integration, Polexit discourse
  function, blame, and target-dependent sentiment toward the EU and toward Russia. Chapter 10 of the prose
  file is explicitly not in force. Blame is capped at three labels, matching the three `Wina` columns on
  the pilot hand sheet.

## LLM coder (xAI / Grok)

`mepsx code` (also installed as `meps-x`) sends posts to Grok and writes a codings CSV in the same columns
the agreement step already imports. The prose codebook and the YAML label set are both read from files;
the label lists are not hard-coded. Temperature is fixed at 0 and `reasoning_effort` is sent as `high`
(the grok-4.7 default; reasoning stays on). Each row stores the model id returned by the API, the codebook
sha256, prompt version `2` and a UTC timestamp. Successful calls are cached under `data/xai_cache/`
(git-ignored). The cache key includes the batch size and, when that size is greater than 1, an ordered
hash of the posts in the request. A coding made beside one post is not reused beside another. A batch is
read from the cache only when every post in it hits; otherwise the whole batch is sent again.

```bash
export XAI_API_KEY=...          # https://console.x.ai  — put it in .env, never commit it

meps-x code --coder xai \
  --input examples/posts_to_code.example.csv \
  --codebook examples/codebook_v1.1.yaml \
  --codebook-text examples/codebook_v1.1.md \
  --out exports/codings_xai.csv \
  --dry-run                         # token and USD estimate; no request

meps-x code --coder xai \
  --input examples/posts_to_code.example.csv \
  --codebook examples/codebook_v1.1.yaml \
  --out exports/codings_xai.csv \
  --batch-size 1 --concurrency 2    # both configurable

mepsx coding import exports/codings_xai.csv --coder xai --codebook examples/codebook_v1.1.yaml
mepsx coding agree exports/coding/coding_sheet.xlsx --coder xai \
  --codebook examples/codebook_v1.1.yaml --out exports/agreement_report
```

`--codebook-text` defaults to the YAML path with a `.md` suffix when that file exists. The CSV plugs into
`coding import`: one column per dimension (multi-label values joined with `;`), plus `confidence`,
`justification`, `rt` and the reproducibility fields. An empty cell deletes that label for the post
and coder. A column left out of the file leaves the stored label unchanged. Every data row must have
one field per header column: a short row is rejected, and nothing is written. A model row must carry
model, codebook hash, prompt version, reasoning effort, temperature and `coded_at` together. If a later
file changes a label and omits that set, the import is rejected, so a previous run's model is not left
on the new labels. Confidence, justification and `rt` are kept when those columns are absent and the
run is unchanged. A different run clears an omitted annotation, so the new labels are not reported
with the previous model's justification or confidence. Human codings that never stored model
provenance can still change labels without it.
`coding agree` then reports Cohen's kappa, Krippendorff's alpha, per-class F1 and writes
`agreement_report_disagreements.csv`.

From the input file, the request carries `text`, `referenced_text` and `referenced_type`, plus an opaque
index in place of `post_id`. The real id is mapped back locally after the response. A party or MEP name
in the CSV is ignored, matching the codebook rule that party is for analysis, not for coding. Chapter 10
of the prose codebook (rules marked as not yet in force) is omitted from the prompt; the sha256 stored
with the coding is still of the full files. Status URLs that are part of the post text are sent, because
they belong to the utterance a human coder sees.

**Cost.** The default model is `grok-4.7` on `https://api.x.ai/v1/chat/completions` (structured
`json_schema` output). Short-context global list prices used by `--dry-run` are **$2.00 / 1M input tokens
and $6.00 / 1M output tokens** (xAI pricing page, November 2026). The estimate counts about 4 characters
per token and adds an output allowance (default 1000 tokens/post) because Grok 4.x bills reasoning tokens
as output. It does not apply prompt-cache discounts, long-context rates (prompts at or above 200k tokens)
or the US regional endpoint (`https://us.api.x.ai/v1`, about 1.1×). Cached posts are treated as $0.
Override prices with `--input-usd-per-mtok` and `--output-usd-per-mtok`. This is a planning figure, not a
quote; check current prices before a large run. Batching sends the codebook once per request, which lowers
input cost and can hurt coding quality — the default batch size is 1.

**Which agreement path.** `mepsx coding agree` on a sheet from `mepsx coding sheet` is the canonical
metric for this release: slug labels, long-format `codings`, every paired post, `(none)` where a single
label is missing, frames and blame compared as sets. The pilot hand sheet (`Kodowanie`, Polish display
labels, `Wina 1`–`Wina 3`) is read with `mepsx coding agree --sheet-format owner`. The header must
match those columns (`Rama 1`, not `Ramy 1`); a missing dimension is an error. A link cell whose
display text is not a URL is read from the hyperlink target. `mepsx coding export-owner` writes the
wide SQLite table the private `agreement.py` reads (default coder `model_v1_1`) only after the CSV
header matches the wide columns and the file has at least one data row. That script scores Polexit
function on posts where someone coded it, scores direction of
integration where both coders filled it, and also scores the first-listed frame and the first-listed
blame. Quote one path with the result; the two sets of figures describe different samples.

**Methodological caveat.** An LLM coder has to be validated against human coding before its labels are
used as a measure. Run the agreement step (kappa, alpha, per-class F1, and the disagreement list) and
adjudicate disagreements. Do not treat model output as ground truth. Temperature 0, `reasoning_effort`
high and the cache make a re-run repeatable; they do not make the coder valid, and reasoning models can
still vary. Grok has been trained on X, so a public post can still be recognisable from its text. Keep
the human sheet blind (`coding sheet` never writes model labels into it). Report the model id, codebook
hash, prompt version and reasoning effort with any result. Prefer `--batch-size 1` (the default) for a
coding you will compare with humans. The cache records which posts shared the request, and the CLI
warns when `--batch-size` is greater than 1, because those neighbours still change the coding.

## Architecture

```
src/mepsx/
  config.py    env/.env settings (token never in repr; https enforced)
  ep.py        EP Open Data client; roster, party/group spells clipped to the mandate (contact data discarded)
  sources.py   PostSource protocol, XApiV2Source (reference), ReplaySource, parse_api_page
  collect.py   handles, page ingestion (author check), backfill (until_id cursor), incremental, ID export
  topics.py    dictionary tagging;  summary.py  shares by party/group/month as of post date
  coding.py    codebook, stratified sampling, blind XLSX sheet, codings table, kappa/alpha/F1 report
  owner_sheet.py Polish 'Kodowanie' sheet and the wide table for the private agreement script
  coders/xai.py  Grok coder: codebook files, JSON schema, cache, retries, dry-run cost estimate
  schema.sql   meps, mep_ep_groups, posts, fetch_state/log, post_topics, codings, coding_meta
  cli.py       `mepsx` / `meps-x` entry point (`code`, `coding agree`, ...)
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
* **Models as coders.** The xAI coder is one imperfect coder. Validate it against human coding and keep the
  human-coded sheet blind (`coding sheet` never writes model labels into it). See the caveat in
  [LLM coder](#llm-coder-xai--grok).

## Development

```bash
pip install -r requirements-dev.txt && pip install -e .
ruff check . && pytest -q
```

Status: the X API adapter is tested against recorded-shape fixtures and a mocked HTTP layer; it has not been
validated here against a live X API account - run a small `--max-calls 2` trial first.

## Citation

See [`CITATION.cff`](CITATION.cff). Licence: [MIT](LICENSE) (code only).
