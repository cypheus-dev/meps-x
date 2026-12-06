"""Code posts with Grok through the official xAI API (OpenAI-compatible endpoint).

The codebook is read from files (YAML label scheme + prose). Nothing about the
label set is hard-coded here. Each coding stores the model id, codebook hash,
prompt version and timestamp, and successful calls are cached so a re-run does
not call the API again.

An LLM coder is a second coder, not a ground truth. Validate it against human
coding (kappa, Krippendorff's alpha, per-class F1, disagreements) before using
the labels as a measure.

API: ``POST {XAI_API_BASE}/chat/completions`` (default ``https://api.x.ai/v1``),
``response_format.type = json_schema``. Docs checked 2026-12-06; default model
``grok-4.7``. Temperature is fixed at 0. The reasoning page (updated 2026-11-25)
rejects ``presence_penalty``, ``frequency_penalty`` and ``stop`` on this endpoint;
it does not list temperature among the rejected fields. ``reasoning_effort`` is
sent as ``high`` (the grok-4.7 default) and stored with the coding. Reasoning
still varies, and reasoning tokens are billed as output — use ``--dry-run``
before a batch.

The user message carries opaque post indices, not platform ids. A trailing
codebook chapter whose heading says the rules are not yet in force (chapter 10
of the pilot codebook) is left out of the prompt. The stored sha256 is of the
full files.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import json
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

import requests

from .. import __version__
from ..config import ConfigError

log = logging.getLogger("mepsx.coders.xai")

#: Bump when the text the model sees changes (instructions or how the prompt is built).
PROMPT_VERSION = "2"
#: Default xAI model id (https://docs.x.ai/developers/models/grok-4.7). Override with --model / XAI_MODEL.
DEFAULT_MODEL = "grok-4.7"
DEFAULT_BASE_URL = "https://api.x.ai/v1"
TEMPERATURE = 0
# Chat Completions field. grok-4.7 always reasons; this does not turn that off.
# https://docs.x.ai/developers/model-capabilities/text/reasoning (2026-11-25).
REASONING_EFFORT = "high"
# Short-context (<200k) global list prices, USD per 1M tokens.
# Source: https://docs.x.ai/developers/pricing (page updated 2026-11-25; grok-4.7 page 2026-11-30).
# Long-context and the US regional endpoint (us.api.x.ai) cost more; this table does not apply there.
_PRICES_USD_PER_MTOK: dict[str, tuple[float, float]] = {
    "grok-4.7": (2.0, 6.0),
    "grok-4.6": (2.0, 6.0),
    "grok-4.5": (2.0, 6.0),
    "grok-4.3": (1.25, 2.50),
}
# grok-4.x bills reasoning tokens as output. The allowance covers a JSON coding plus reasoning.
# It is a planning figure, not a quote. Override with output_tokens_per_post.
DEFAULT_OUTPUT_TOKENS_PER_POST = 1000
JUSTIFICATION_MAX = 500

# Scheme-agnostic. Dimension definitions and allowed labels come from the codebook files.
SYSTEM_INSTRUCTIONS = """\
You are a content analyst coding social-media posts for a research project.
You are one coder among others. Your labels will be compared with human coding.

Follow the codebook below exactly. It is the only coding scheme. If the codebook
marks a rule as proposed, draft, or not yet in force, do not apply that rule.
Code what the post says, not what you know about its author. Do not infer labels
from a party, a biography, or a hypothesis that is not written in the post.

Code the author's own text. Use referenced_text only as context, unless the
codebook says a pure repost is coded from the forwarded text (then set rt to 1).
Otherwise set rt to 0.

Return JSON that matches the response schema: one object per input post, in any
order, echoing post_id exactly. The post_id values in the user message are
opaque indices for that request, not platform identifiers and not URLs. Echo
those indices exactly. Do not replace one with a status id, a URL, or a post
you recognise. Use only labels listed in the schema (codebook slugs, not
display names). Where the schema allows null, return null when the dimension
does not apply; do not invent a label. justification is one short sentence, in
the language of the codebook, stating why the labels were chosen. confidence
is an integer from 1 to 3 as defined in the codebook.

CODEBOOK:
"""


class XaiAuthError(RuntimeError):
    """xAI rejected the API key (HTTP 401/403)."""


class XaiRateLimitError(RuntimeError):
    """Retries exhausted on rate limits or transient errors."""


class InvalidCoding(ValueError):
    """Model JSON failed label-set / shape checks. ``errors`` is a list of reasons."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("; ".join(errors))


class CodingError(RuntimeError):
    """A post could not be coded (invalid output after retries, or a request error)."""


@dataclass
class PostToCode:
    post_id: str
    text: str
    referenced_text: str = ""
    referenced_type: str = ""


@dataclass
class CodingRecord:
    post_id: str
    labels: dict
    rt: int
    confidence: int
    justification: str
    model: str
    requested_model: str
    codebook_sha256: str
    prompt_version: str
    codebook_version: str
    coded_at: str
    temperature: int = TEMPERATURE
    reasoning_effort: str = REASONING_EFFORT
    cached: bool = False


@dataclass
class CostEstimate:
    model: str
    posts: int
    cached: int
    api_posts: int
    batches: int
    batch_size: int
    concurrency: int
    input_tokens: int
    output_tokens: int
    input_usd_per_mtok: float
    output_usd_per_mtok: float
    usd: float
    price_note: str
    output_tokens_per_post: int

    def format(self) -> str:
        return (
            f"dry-run: model={self.model} posts={self.posts} cached={self.cached} "
            f"to_call={self.api_posts} batches={self.batches} batch_size={self.batch_size} "
            f"concurrency={self.concurrency}\n"
            f"estimated input tokens={self.input_tokens} output tokens={self.output_tokens} "
            f"(allowance {self.output_tokens_per_post}/post, JSON plus reasoning)\n"
            f"estimated cost USD {self.usd:.4f} "
            f"(input ${self.input_usd_per_mtok:.2f}/1M, output ${self.output_usd_per_mtok:.2f}/1M)\n"
            f"{self.price_note}\n"
            "Cached posts are not sent and are not billed again. This is an estimate, not a quote.\n"
        )


@dataclass
class Completion:
    content: str
    model: str
    usage: dict = field(default_factory=dict)


def estimate_tokens(text: str) -> int:
    """Rough token count (about 4 characters per token). Not the API tokenizer."""
    return max(1, (len(text) + 3) // 4)


def digest_codebook(yaml_path: str | Path, text_path: str | Path) -> str:
    """sha256 of the codebook files that define a run (label scheme, then prose)."""
    h = hashlib.sha256()
    for path in (Path(yaml_path), Path(text_path)):
        data = path.read_bytes()
        h.update(len(data).to_bytes(8, "big"))
        h.update(data)
    return h.hexdigest()


def resolve_model(model: str | None, environ=None) -> str:
    env = os.environ if environ is None else environ
    chosen = (model or env.get("XAI_MODEL") or DEFAULT_MODEL).strip()
    if not chosen:
        raise ConfigError("XAI model id is empty. Pass --model or set XAI_MODEL.")
    return chosen


def resolve_base_url(url: str | None, environ=None) -> str:
    env = os.environ if environ is None else environ
    base = (url or env.get("XAI_API_BASE") or DEFAULT_BASE_URL).strip().rstrip("/")
    if not base.lower().startswith("https://"):
        raise ConfigError("XAI_API_BASE must start with https://")
    return base


def lookup_prices(model: str, input_override: float | None = None, output_override: float | None = None,
                  environ=None) -> tuple[float, float, str]:  # fmt: skip
    """USD per 1M tokens (input, output) and a note about which rate was used."""
    env = os.environ if environ is None else environ
    if input_override is None and env.get("XAI_PRICE_INPUT_PER_MTOK"):
        input_override = float(env["XAI_PRICE_INPUT_PER_MTOK"])
    if output_override is None and env.get("XAI_PRICE_OUTPUT_PER_MTOK"):
        output_override = float(env["XAI_PRICE_OUTPUT_PER_MTOK"])
    if input_override is not None and output_override is not None:
        return input_override, output_override, "prices from the override (not the built-in table)"
    known = sorted(_PRICES_USD_PER_MTOK, key=len, reverse=True)
    for name in known:
        if model == name or model.startswith(name + "-"):
            in_p, out_p = _PRICES_USD_PER_MTOK[name]
            note = (
                f"short-context global list price for {name} "
                "(docs.x.ai/developers/pricing, November 2026). "
                "Long-context (>=200k prompt tokens) and https://us.api.x.ai/v1 cost more. "
                "Prompt-cache discounts are not assumed."
            )
            return (input_override if input_override is not None else in_p,
                    output_override if output_override is not None else out_p, note)  # fmt: skip
    in_p, out_p = _PRICES_USD_PER_MTOK[DEFAULT_MODEL]
    note = (
        f"model {model!r} is not in the built-in price table; using {DEFAULT_MODEL} short-context rates. "
        "Pass --input-usd-per-mtok and --output-usd-per-mtok to override."
    )
    return (input_override if input_override is not None else in_p,
            output_override if output_override is not None else out_p, note)  # fmt: skip


def codebook_for_prompt(codebook_text: str) -> str:
    """Prose sent to the model.

    A trailing chapter whose heading says the rules are not yet in force is
    omitted, together with everything after it. The pilot codebook's chapter 10
    is that chapter. The file hash stored with a coding still covers the full text.
    """
    text = codebook_text.replace("\r\n", "\n").replace("\r", "\n")
    match = re.search(r"(?m)^## [^\n]*proponowane, do zatwierdzenia[^\n]*\n", text)
    if match:
        text = text[: match.start()]
    return text.strip()


def system_message(codebook_text: str, codebook_sha256: str, codebook_version: str) -> str:
    header = (
        f"{SYSTEM_INSTRUCTIONS}"
        f"(file sha256={codebook_sha256}, version={codebook_version}, prompt_version={PROMPT_VERSION})\n\n"
    )
    return header + codebook_for_prompt(codebook_text) + "\n"


def prompt_index(posts: list[PostToCode]) -> list[tuple[str, PostToCode]]:
    """``(opaque index, post)`` in input order. Indices are ``1`` .. ``n`` for this request only."""
    return [(str(i), post) for i, post in enumerate(posts, start=1)]


def posts_payload(posts: list[PostToCode]) -> str:
    rows = [
        {
            "post_id": token,
            "text": post.text,
            "referenced_text": post.referenced_text,
            "referenced_type": post.referenced_type,
        }
        for token, post in prompt_index(posts)
    ]
    return (
        "Code every post below. The post_id values are opaque indices for this request. "
        "Echo each one exactly. Return JSON only.\n"
        + json.dumps(rows, ensure_ascii=False)
    )


def _enum(values: list[str], allow_empty: bool, description: str) -> dict:
    schema: dict = {"type": "string", "enum": list(values), "description": description}
    if allow_empty:
        return {
            "description": description + " Null when the dimension does not apply.",
            "anyOf": [schema, {"type": "null"}],
        }
    return schema


def item_schema(cb: dict) -> dict:
    """JSON schema for one coding. Allowed labels come only from ``cb``."""
    properties: dict = {
        "post_id": {"type": "string", "description": "Echo the input post_id."},
        "rt": {"type": "integer", "enum": [0, 1], "description": "1 if a pure repost, else 0."},
    }
    required = ["post_id", "rt"]
    for name, dim in cb["dimensions"].items():
        desc = str(dim.get("title") or name)
        if dim["max_labels"] > 1:
            properties[name] = {
                "type": "array",
                "description": desc,
                "minItems": 0 if dim["allow_empty"] else 1,
                "maxItems": dim["max_labels"],
                "items": {"type": "string", "enum": list(dim["values"])},
            }
        else:
            properties[name] = _enum(dim["values"], dim["allow_empty"], desc)
        required.append(name)
    properties["confidence"] = {
        "type": "integer",
        "enum": [1, 2, 3],
        "description": "Coder confidence: 3 unambiguous, 2 reasonable, 1 guess.",
    }
    properties["justification"] = {
        "type": "string",
        "minLength": 1,
        "maxLength": JUSTIFICATION_MAX,
        "description": "One short sentence justifying the coding, in the codebook language.",
    }
    required.extend(["confidence", "justification"])
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
        "required": required,
    }


def response_schema(cb: dict, n: int) -> dict:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "codings": {
                "type": "array",
                "minItems": n,
                "maxItems": n,
                "items": item_schema(cb),
            }
        },
        "required": ["codings"],
    }


def response_format(cb: dict, n: int) -> dict:
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "post_codings",
            "strict": True,
            "schema": response_schema(cb, n),
        },
    }


def schema_sha256(cb: dict) -> str:
    blob = json.dumps(item_schema(cb), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _as_confidence(raw) -> int:
    if type(raw) is bool:
        raise InvalidCoding(["confidence must be an integer 1, 2 or 3"])
    if isinstance(raw, str):
        if raw.strip() not in {"1", "2", "3"}:
            raise InvalidCoding([f"confidence {raw!r} is not 1, 2 or 3"])
        return int(raw.strip())
    if isinstance(raw, float):
        if not raw.is_integer():
            raise InvalidCoding([f"confidence {raw!r} is not 1, 2 or 3"])
        raw = int(raw)
    if type(raw) is not int or raw not in (1, 2, 3):
        raise InvalidCoding([f"confidence {raw!r} is not 1, 2 or 3"])
    return raw


def validate_coding(obj: dict, cb: dict) -> dict:
    """Check one coding against the codebook label sets. Returns normalised fields."""
    if not isinstance(obj, dict):
        raise InvalidCoding(["coding is not a JSON object"])
    errors: list[str] = []
    labels: dict = {}
    for name, dim in cb["dimensions"].items():
        raw = obj.get(name)
        allowed = set(dim["values"])
        if dim["max_labels"] > 1:
            if not isinstance(raw, list):
                errors.append(f"{name} must be a list of labels")
                continue
            cleaned = [str(x).strip() for x in raw]
            bad = [x for x in cleaned if x not in allowed]
            if bad:
                errors.append(f"{name} has label(s) not in the codebook: {bad}")
            if len(cleaned) != len(set(cleaned)):
                errors.append(f"{name} repeats a label")
            if len(cleaned) > dim["max_labels"]:
                errors.append(f"{name} has {len(cleaned)} labels; max is {dim['max_labels']}")
            if not cleaned and not dim["allow_empty"]:
                errors.append(f"{name} needs at least one label")
            exclusive = set(dim["exclusive"])
            if exclusive.intersection(cleaned) and len(cleaned) > 1:
                errors.append(f"{name}: {sorted(exclusive)} cannot be combined with other labels")
            if not bad:
                labels[name] = cleaned
        else:
            if raw is None or (isinstance(raw, str) and raw.strip() == ""):
                if dim["allow_empty"]:
                    labels[name] = ""
                else:
                    errors.append(f"{name} is required")
                continue
            value = str(raw).strip()
            if value not in allowed:
                errors.append(f"{name} label {value!r} is not in the codebook")
            else:
                labels[name] = value
    try:
        confidence = _as_confidence(obj.get("confidence"))
    except InvalidCoding as exc:
        errors.extend(exc.errors)
        confidence = 0
    justification = obj.get("justification")
    if not isinstance(justification, str) or not justification.strip():
        errors.append("justification must be one non-empty sentence")
        justification = ""
    elif len(justification.strip()) > JUSTIFICATION_MAX:
        errors.append(f"justification is longer than {JUSTIFICATION_MAX} characters")
    rt = obj.get("rt")
    if type(rt) is bool or type(rt) is not int or rt not in (0, 1):
        errors.append("rt must be 0 or 1")
        rt = 0
    post_id = str(obj.get("post_id") or "").strip()
    if not post_id:
        errors.append("post_id is required")
    if errors:
        raise InvalidCoding(errors)
    return {
        "post_id": post_id,
        "labels": labels,
        "rt": rt,
        "confidence": confidence,
        "justification": justification.strip(),
    }


def parse_model_json(content: str) -> dict:
    text = content.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1]
        if text.rstrip().endswith("```"):
            text = text.rstrip()[: -3]
    try:
        data = json.loads(text.strip())
    except json.JSONDecodeError as exc:
        raise InvalidCoding([f"response is not JSON ({exc.msg})"]) from exc
    if not isinstance(data, dict) or not isinstance(data.get("codings"), list):
        raise InvalidCoding(["response JSON must be an object with a codings array"])
    return data


def align_codings(payload: dict, posts: list[PostToCode], cb: dict) -> list[dict]:
    found: dict[str, dict] = {}
    errors: list[str] = []
    for item in payload["codings"]:
        try:
            norm = validate_coding(item, cb)
        except InvalidCoding as exc:
            errors.extend(exc.errors)
            continue
        pid = norm["post_id"]
        if pid in found:
            errors.append(f"duplicate post_id {pid}")
        found[pid] = norm
    expected = [p.post_id for p in posts]
    missing = [pid for pid in expected if pid not in found]
    extra = [pid for pid in found if pid not in set(expected)]
    if missing:
        errors.append(f"missing post_id(s): {missing}")
    if extra:
        errors.append(f"unexpected post_id(s): {extra}")
    if len(payload["codings"]) != len(posts):
        errors.append(f"expected {len(posts)} codings, got {len(payload['codings'])}")
    if errors:
        raise InvalidCoding(errors)
    return [found[pid] for pid in expected]


def _redact(text: str, secret: str) -> str:
    if secret and secret in text:
        return text.replace(secret, "***")
    return text


def _wait_seconds(headers, attempt: int, clock) -> float:
    retry_after = headers.get("Retry-After") or headers.get("retry-after")
    if retry_after and str(retry_after).replace(".", "", 1).isdigit():
        return min(900.0, max(0.0, float(retry_after)))
    reset = headers.get("x-rate-limit-reset")
    if reset and str(reset).isdigit():
        return min(900.0, max(1.0, float(reset) - float(clock()) + 1))
    return min(60.0, float(2**attempt))


class XaiClient:
    """Minimal client for ``POST /chat/completions`` on the xAI OpenAI-compatible API."""

    def __init__(self, api_key: str, base_url: str = DEFAULT_BASE_URL, session=None, timeout: float = 180,
                 max_retries: int = 5, sleep=time.sleep, clock=time.time, user_agent: str | None = None):  # fmt: skip
        if not api_key or not str(api_key).strip():
            raise ConfigError("No xAI API key. Set XAI_API_KEY (see .env.example).")
        if not str(base_url).lower().startswith("https://"):
            raise ConfigError("XAI_API_BASE must start with https://")
        self._key = str(api_key).strip()
        self.base_url = str(base_url).rstrip("/")
        self.timeout = timeout
        self.max_retries = max(1, int(max_retries))
        self._sleep = sleep
        self._clock = clock
        self._headers = {
            "Authorization": f"Bearer {self._key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": user_agent or f"meps-x/{__version__} (academic research; contact: blazjus@gmail.com)",
        }
        self._injected = session
        self._local = threading.local()
        if session is not None:
            session.headers.update(self._headers)

    def _session(self):
        if self._injected is not None:
            return self._injected
        sess = getattr(self._local, "session", None)
        if sess is None:
            sess = requests.Session()
            sess.headers.update(self._headers)
            self._local.session = sess
        return sess

    def complete(self, *, model: str, messages: list[dict], response_format: dict) -> Completion:
        url = f"{self.base_url}/chat/completions"
        body = {
            "model": model,
            "temperature": TEMPERATURE,
            "reasoning_effort": REASONING_EFFORT,
            "messages": messages,
            "response_format": response_format,
        }
        last = "request failed"
        for attempt in range(self.max_retries):
            try:
                response = self._session().post(url, json=body, timeout=self.timeout)
            except requests.RequestException as exc:
                last = _redact(str(exc), self._key)[:300]
                log.warning("xAI network error (try %s): %s", attempt + 1, last)
                self._sleep(min(60.0, float(2**attempt)))
                continue
            if response.status_code == 200:
                try:
                    payload = response.json()
                except ValueError as exc:
                    raise CodingError("xAI returned a 200 response that is not JSON") from exc
                return _completion_from(payload, model)
            if response.status_code in (401, 403):
                raise XaiAuthError(f"xAI rejected the API key (HTTP {response.status_code}).")
            if response.status_code == 429 or response.status_code in (408, 409) or 500 <= response.status_code < 600:
                wait = _wait_seconds(response.headers, attempt, self._clock)
                log.warning("xAI HTTP %s; waiting %.0fs (try %s)", response.status_code, wait, attempt + 1)
                self._sleep(wait)
                last = f"HTTP {response.status_code}"
                continue
            snippet = _redact(getattr(response, "text", "") or "", self._key)[:300]
            raise CodingError(f"xAI request failed with HTTP {response.status_code}: {snippet}")
        raise XaiRateLimitError(f"xAI retry budget exhausted ({last})")


def _completion_from(payload: dict, requested: str) -> Completion:
    try:
        choice = payload["choices"][0]["message"]
    except (KeyError, IndexError, TypeError) as exc:
        raise CodingError("xAI response has no choices[0].message") from exc
    if choice.get("refusal"):
        raise InvalidCoding([f"model refusal: {choice['refusal']}"])
    content = choice.get("content")
    if not isinstance(content, str) or not content.strip():
        raise InvalidCoding(["model returned an empty message"])
    return Completion(content=content, model=str(payload.get("model") or requested), usage=payload.get("usage") or {})


def _batch_fingerprint(group: list[PostToCode]) -> str:
    """Ordered identity of the posts that share one request."""
    blob = json.dumps(
        [
            {
                "post_id": post.post_id,
                "text": post.text,
                "referenced_text": post.referenced_text,
                "referenced_type": post.referenced_type,
            }
            for post in group
        ],
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _cache_key(requested_model: str, codebook_sha256: str, schema_sha: str, post: PostToCode,
               batch_size: int, batch_fingerprint: str | None = None) -> str:  # fmt: skip
    """Identity of one cached coding.

    ``batch_size`` is included because a multi-post request is a different prompt.
    For ``batch_size`` > 1 the key also includes an ordered hash of the requested
    batch, so a coding made beside post B is not reused beside post C. A requested
    batch is taken from the cache only when every post in it hits; otherwise the
    whole batch is sent again. Prefer ``--batch-size 1`` when the coding will be
    compared with humans: the neighbours still change the coding.
    """
    payload = {
        "model": requested_model,
        "temperature": TEMPERATURE,
        "reasoning_effort": REASONING_EFFORT,
        "prompt_version": PROMPT_VERSION,
        "instructions_sha256": hashlib.sha256(SYSTEM_INSTRUCTIONS.encode("utf-8")).hexdigest(),
        "codebook_sha256": codebook_sha256,
        "schema_sha256": schema_sha,
        "batch_size": batch_size,
        "post_id": post.post_id,
        "text": post.text,
        "referenced_text": post.referenced_text,
        "referenced_type": post.referenced_type,
    }
    if batch_size > 1:
        payload["batch_fingerprint"] = batch_fingerprint or ""
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _cache_path(cache_dir: Path, key: str) -> Path:
    return cache_dir / f"{key}.json"


def read_cache(cache_dir: Path, key: str, post_id: str) -> dict | None:
    path = _cache_path(cache_dir, key)
    if not path.is_file():
        return None
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        log.warning("ignoring unreadable cache file %s (%s)", path.name, exc)
        return None
    if not isinstance(record, dict) or record.get("post_id") != post_id:
        log.warning("ignoring cache file %s (post_id mismatch)", path.name)
        return None
    return record


def write_cache(cache_dir: Path, key: str, record: dict) -> None:
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = _cache_path(cache_dir, key)
    tmp = cache_dir / f".{key}.tmp"
    tmp.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _record_from_cache(record: dict, requested_model: str, codebook_version: str) -> CodingRecord:
    coding = record["coding"]
    return CodingRecord(
        post_id=record["post_id"],
        labels=coding["labels"],
        rt=int(coding["rt"]),
        confidence=int(coding["confidence"]),
        justification=coding["justification"],
        model=str(record.get("model") or requested_model),
        requested_model=requested_model,
        codebook_sha256=record["codebook_sha256"],
        prompt_version=record.get("prompt_version") or PROMPT_VERSION,
        codebook_version=codebook_version,
        coded_at=record["coded_at"],
        temperature=int(record.get("temperature", TEMPERATURE)),
        reasoning_effort=str(record.get("reasoning_effort") or REASONING_EFFORT),
        cached=True,
    )


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def load_posts_csv(path: str | Path) -> list[PostToCode]:
    """Read posts to code. Required columns: post_id and text (several header aliases)."""
    with open(path, newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    if not rows:
        raise ValueError(f"no posts in {path}")
    posts: list[PostToCode] = []
    seen: set[str] = set()
    for row in rows:
        post_id = _cell(row, "post_id", "Post ID", "id")
        if not post_id:
            raise ValueError("input CSV needs a post_id column (aliases: Post ID, id)")
        if post_id in seen:
            raise ValueError(f"duplicate post_id {post_id}")
        seen.add(post_id)
        text = _cell(row, "text", "Text", "Text (code THIS)")
        if text == "" and not any(k in row for k in ("text", "Text", "Text (code THIS)")):
            raise ValueError("input CSV needs a text column (aliases: Text, Text (code THIS))")
        posts.append(PostToCode(
            post_id=post_id,
            text=text,
            referenced_text=_cell(row, "referenced_text", "context", "Context", prefix="Context"),
            referenced_type=_cell(row, "referenced_type", "kind", "Type"),
        ))  # fmt: skip
    return posts


def _cell(row: dict, *names: str, prefix: str | None = None) -> str:
    for name in names:
        if name in row and row[name] not in (None, ""):
            return str(row[name]).strip()
    if prefix:
        for key, value in row.items():
            if key and str(key).startswith(prefix) and value not in (None, ""):
                return str(value).strip()
    return ""


def csv_fieldnames(cb: dict) -> list[str]:
    return ["post_id", *cb["dimensions"].keys(), "rt", "confidence", "justification", "coder", "model",
            "codebook_version", "codebook_sha256", "prompt_version", "temperature", "reasoning_effort",
            "coded_at"]  # fmt: skip


def write_codings_csv(path: str | Path, records: list[CodingRecord], cb: dict, coder: str) -> None:
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=csv_fieldnames(cb))
        writer.writeheader()
        for rec in records:
            row = {name: _csv_value(rec.labels.get(name, "")) for name in cb["dimensions"]}
            row.update({
                "post_id": rec.post_id,
                "rt": rec.rt,
                "confidence": rec.confidence,
                "justification": rec.justification,
                "coder": coder,
                "model": rec.model,
                "codebook_version": rec.codebook_version,
                "codebook_sha256": rec.codebook_sha256,
                "prompt_version": rec.prompt_version,
                "temperature": rec.temperature,
                "reasoning_effort": rec.reasoning_effort,
                "coded_at": rec.coded_at,
            })
            writer.writerow(row)


def _csv_value(value) -> str:
    if isinstance(value, list):
        return ";".join(value)
    return "" if value is None else str(value)


def _batches(posts: list[PostToCode], batch_size: int) -> list[list[PostToCode]]:
    return [posts[i : i + batch_size] for i in range(0, len(posts), batch_size)]


def estimate_cost(posts: list[PostToCode], *, codebook_text: str, cb: dict, model: str, codebook_sha256: str,
                  batch_size: int, concurrency: int, cached: int, input_usd: float, output_usd: float,
                  price_note: str, output_tokens_per_post: int) -> CostEstimate:  # fmt: skip
    system = system_message(codebook_text, codebook_sha256, str(cb.get("version", "")))
    pending = posts
    groups = _batches(pending, batch_size) if pending else []
    input_tokens = 0
    for group in groups:
        # Schema travels in response_format, counted here so the estimate includes it.
        schema = json.dumps(response_format(cb, len(group)), ensure_ascii=False)
        input_tokens += estimate_tokens(system + "\n" + posts_payload(group) + "\n" + schema)
    output_tokens = output_tokens_per_post * len(pending)
    if input_tokens >= 200_000:
        price_note += " A batch prompt is at or above 200k estimated tokens; long-context rates may apply."
    usd = (input_tokens * input_usd + output_tokens * output_usd) / 1_000_000
    return CostEstimate(
        model=model, posts=len(posts) + cached, cached=cached, api_posts=len(posts), batches=len(groups),
        batch_size=batch_size, concurrency=concurrency, input_tokens=input_tokens, output_tokens=output_tokens,
        input_usd_per_mtok=input_usd, output_usd_per_mtok=output_usd, usd=usd, price_note=price_note,
        output_tokens_per_post=output_tokens_per_post,
    )  # fmt: skip


def code_posts(
    posts: list[PostToCode], *, cb: dict, codebook_text: str, codebook_sha256: str, model: str,
    cache_dir: str | Path, client: XaiClient | None = None, batch_size: int = 1, concurrency: int = 2,
    max_retries: int = 5, dry_run: bool = False, input_usd_per_mtok: float | None = None,
    output_usd_per_mtok: float | None = None, output_tokens_per_post: int = DEFAULT_OUTPUT_TOKENS_PER_POST,
) -> tuple[list[CodingRecord], CostEstimate]:
    """Code ``posts``. On a dry run, return an empty coding list and a cost estimate. No API key needed."""
    if batch_size < 1 or concurrency < 1:
        raise ConfigError("--batch-size and --concurrency must be >= 1")
    if output_tokens_per_post < 1:
        raise ConfigError("--output-tokens-per-post must be >= 1")
    if max_retries < 1:
        raise ConfigError("--max-retries must be >= 1")
    cache = Path(cache_dir)
    schema_sha = schema_sha256(cb)
    version = str(cb.get("version", ""))
    cached_records: dict[str, CodingRecord] = {}
    pending_groups: list[list[PostToCode]] = []
    for group in _batches(posts, batch_size):
        fingerprint = _batch_fingerprint(group) if batch_size > 1 else None
        hits: dict[str, CodingRecord] = {}
        for post in group:
            key = _cache_key(model, codebook_sha256, schema_sha, post, batch_size, fingerprint)
            hit = read_cache(cache, key, post.post_id)
            if hit is None:
                hits = {}
                break
            hits[post.post_id] = _record_from_cache(hit, model, version)
        if len(hits) == len(group):
            cached_records.update(hits)
        else:
            pending_groups.append(group)
    pending = [post for group in pending_groups for post in group]
    in_price, out_price, price_note = lookup_prices(model, input_usd_per_mtok, output_usd_per_mtok)
    estimate = estimate_cost(
        pending, codebook_text=codebook_text, cb=cb, model=model, codebook_sha256=codebook_sha256,
        batch_size=batch_size, concurrency=concurrency, cached=len(cached_records), input_usd=in_price,
        output_usd=out_price, price_note=price_note, output_tokens_per_post=output_tokens_per_post,
    )  # fmt: skip
    if dry_run:
        return [], estimate
    if pending and client is None:
        raise ConfigError("No xAI API key. Set XAI_API_KEY (see .env.example).")
    fresh: dict[str, CodingRecord] = {}
    if pending_groups:
        system = system_message(codebook_text, codebook_sha256, version)
        groups = pending_groups

        def worker(group: list[PostToCode]) -> list[CodingRecord]:
            return _code_batch(
                group, client=client, cb=cb, model=model, system=system, codebook_sha256=codebook_sha256,
                codebook_version=version, schema_sha=schema_sha, cache_dir=cache, max_retries=max_retries,
                batch_size=batch_size,
            )  # fmt: skip

        if concurrency == 1 or len(groups) == 1:
            coded_groups = [worker(group) for group in groups]
        else:
            coded_groups = [None] * len(groups)
            with ThreadPoolExecutor(max_workers=min(concurrency, len(groups))) as pool:
                futures = {pool.submit(worker, group): index for index, group in enumerate(groups)}
                for future in as_completed(futures):
                    coded_groups[futures[future]] = future.result()
        for group in coded_groups:
            for rec in group:
                fresh[rec.post_id] = rec
    ordered = []
    for post in posts:
        rec = fresh.get(post.post_id) or cached_records.get(post.post_id)
        if rec is None:
            raise CodingError(f"no coding produced for post {post.post_id}")
        ordered.append(rec)
    return ordered, estimate


def _code_batch(group, *, client: XaiClient, cb, model, system, codebook_sha256, codebook_version, schema_sha,
                cache_dir: Path, max_retries: int, batch_size: int) -> list[CodingRecord]:  # fmt: skip
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": posts_payload(group)},
    ]
    fmt = response_format(cb, len(group))
    last = "invalid output"
    raw = ""
    ids = [p.post_id for p in group]
    # The model sees 1..n. Map those indices back onto the real post ids after validation.
    pairs = prompt_index(group)
    opaque = [
        PostToCode(token, post.text, post.referenced_text, post.referenced_type) for token, post in pairs
    ]
    for attempt in range(max_retries):
        try:
            completion = client.complete(model=model, messages=messages, response_format=fmt)
            raw = completion.content
            normalised = align_codings(parse_model_json(raw), opaque, cb)
        except InvalidCoding as exc:
            last = str(exc)
            log.warning("invalid coding for %s (try %s): %s", ids, attempt + 1, last)
            messages.append({"role": "assistant", "content": raw or "{}"})
            messages.append({
                "role": "user",
                "content": "The previous JSON was rejected: "
                + last
                + ". Return the full corrected JSON object for the same posts. "
                "Use only labels from the schema.",
            })
            continue
        coded_at = _now()
        records = []
        fingerprint = _batch_fingerprint(group) if batch_size > 1 else None
        for (_token, post), norm in zip(pairs, normalised, strict=True):
            norm["post_id"] = post.post_id
            record = {
                "post_id": post.post_id,
                "model": completion.model,
                "requested_model": model,
                "temperature": TEMPERATURE,
                "reasoning_effort": REASONING_EFFORT,
                "prompt_version": PROMPT_VERSION,
                "codebook_sha256": codebook_sha256,
                "batch_size": batch_size,
                "coded_at": coded_at,
                "coding": norm,
            }
            if fingerprint is not None:
                record["batch_fingerprint"] = fingerprint
            write_cache(
                cache_dir,
                _cache_key(model, codebook_sha256, schema_sha, post, batch_size, fingerprint),
                record,
            )
            records.append(CodingRecord(
                post_id=post.post_id, labels=norm["labels"], rt=norm["rt"], confidence=norm["confidence"],
                justification=norm["justification"], model=completion.model, requested_model=model,
                codebook_sha256=codebook_sha256, prompt_version=PROMPT_VERSION,
                codebook_version=codebook_version, coded_at=coded_at, reasoning_effort=REASONING_EFFORT,
                cached=False,
            ))  # fmt: skip
        return records
    raise CodingError(f"giving up on posts {ids} after {max_retries} invalid responses: {last}")
