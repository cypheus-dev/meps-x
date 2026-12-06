"""Command-line interface: ``mepsx`` / ``meps-x`` (see ``--help``)."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

from . import __version__, coding, collect, owner_sheet, topics
from .coders.xai import (
    DEFAULT_MODEL,
    DEFAULT_OUTPUT_TOKENS_PER_POST,
    XaiAuthError,
    XaiClient,
    XaiRateLimitError,
    code_posts,
    digest_codebook,
    load_posts_csv,
    resolve_base_url,
    resolve_model,
    write_codings_csv,
)
from .config import ConfigError, load_dotenv, load_settings
from .db import connect
from .ep import EPClient, build_roster
from .sources import PostSource, ReplaySource, SourceAuthError, UserInfo, XApiV2Source
from .summary import topic_summary, write_summary


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mepsx", description=__doc__)
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("roster", help="download roster + EP group/party history for MEPSX_COUNTRY / MEPSX_TERM")

    h = sub.add_parser("handles", help="X handles of MEPs")
    hs = h.add_subparsers(dest="sub", required=True)
    hi = hs.add_parser("import", help="import a CSV with columns ep_id,handle[,notes]")
    hi.add_argument("csv")
    hs.add_parser("verify", help="resolve handles to X user ids (needs a source)")

    c = sub.add_parser("collect", help="collect posts via a PostSource")
    cs = c.add_subparsers(dest="sub", required=True)
    for name in ("backfill", "incremental"):
        s = cs.add_parser(name)
        s.add_argument("--handle", help="only this handle (default: all verified)")
        s.add_argument("--max-calls", type=int, default=200, help="API call budget per handle for this run")
        s.add_argument("--replay-dir", help="use saved API pages from this directory instead of the X API")
    sub.add_parser("status", help="collection progress per account")

    t = sub.add_parser("topics", help="dictionary-based topic tagging")
    ts = t.add_subparsers(dest="sub", required=True)
    tt = ts.add_parser("tag")
    tt.add_argument("--dictionary", required=True)
    tsum = ts.add_parser("summary")
    tsum.add_argument("--out", default="exports/topic_summary.csv")
    tsum.add_argument("--merge-party", action="append", default=[], metavar="OLD=NEW",
                      help="merge renamed national parties, e.g. PO=KO (repeatable)")  # fmt: skip

    k = sub.add_parser("coding", help="hand-coding sheet, codings and inter-coder agreement")
    ks = k.add_subparsers(dest="sub", required=True)
    sh = ks.add_parser("sheet", help="sample posts and write a blind XLSX coding sheet + key")
    sh.add_argument("--codebook", required=True)
    sh.add_argument("--per-topic", type=int, default=10)
    sh.add_argument("--n-none", type=int, default=10)
    sh.add_argument("--seed", type=int, default=7)
    sh.add_argument("--out-dir", default="exports/coding")
    im = ks.add_parser("import", help="import codings (CSV: post_id + one column per dimension)")
    im.add_argument("csv")
    im.add_argument("--coder", required=True)
    im.add_argument("--codebook", required=True)
    ex = ks.add_parser(
        "export-owner",
        help="write a wide SQLite codings table for the private agreement.py",
    )
    ex.add_argument("csv")
    ex.add_argument("--codebook", required=True)
    ex.add_argument("--coder", default="model_v1_1", help="coder id agreement.py looks up (default model_v1_1)")
    ex.add_argument("--out", required=True, help="SQLite path, separate from the research database")
    ag = ks.add_parser("agree", help="agreement between a filled sheet and a coder in the codings table")
    ag.add_argument("sheet")
    ag.add_argument("--coder", required=True)
    ag.add_argument("--codebook", required=True)
    ag.add_argument("--sheet-format", choices=("repo", "owner"), default="repo",
                    help="repo: sheet from `coding sheet`. owner: Polish sheet 'Kodowanie'")  # fmt: skip
    ag.add_argument("--out", default="exports/agreement_report")

    code = sub.add_parser(
        "code",
        help="code posts with an automated coder and write a CSV for `coding import`",
    )
    code.add_argument("--coder", required=True, choices=["xai"], help="xai: Grok via the xAI API (XAI_API_KEY)")
    code.add_argument("--input", required=True, help="CSV with post_id and text (optional context columns)")
    code.add_argument("--out", required=True, help="codings CSV (post_id + one column per codebook dimension)")
    code.add_argument("--codebook", required=True, help="YAML label scheme, same file as coding import/agree")
    code.add_argument("--codebook-text", help="prose codebook sent to the model (default: the YAML path with .md)")
    code.add_argument("--model", help=f"xAI model id (default: {DEFAULT_MODEL}, or XAI_MODEL)")
    code.add_argument("--batch-size", type=int, default=1, help="posts per API request (default 1)")
    code.add_argument("--concurrency", type=int, default=2, help="parallel requests (default 2)")
    code.add_argument("--max-retries", type=int, default=5, help="retries for invalid JSON, 429 and 5xx")
    code.add_argument("--cache", default="data/xai_cache", help="directory of cached codings (git-ignored under data/)")
    code.add_argument("--timeout", type=float, default=180, help="per-request timeout in seconds")
    code.add_argument("--limit", type=int, default=0, help="code only the first N posts (0 = all)")
    code.add_argument("--dry-run", action="store_true",
                      help="estimate tokens and USD cost; no API call and no output file")  # fmt: skip
    code.add_argument("--input-usd-per-mtok", type=float, help="override the input price used by --dry-run")
    code.add_argument("--output-usd-per-mtok", type=float, help="override the output price used by --dry-run")
    code.add_argument("--output-tokens-per-post", type=int, default=DEFAULT_OUTPUT_TOKENS_PER_POST,
                      help="dry-run output-token allowance per post, including reasoning tokens")  # fmt: skip

    e = sub.add_parser("export-ids", help="export post IDs only (shareable under X terms)")
    e.add_argument("--out", default="exports/post_ids.csv")
    return p


def _source(args, s, con) -> PostSource:
    if getattr(args, "replay_dir", None):
        users = [UserInfo(r["x_user_id"], r["x_handle"]) for r in con.execute(
            "SELECT x_user_id, x_handle FROM meps WHERE x_handle IS NOT NULL")]  # fmt: skip
        return ReplaySource(args.replay_dir, users)
    return XApiV2Source(s)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(asctime)s %(message)s")
    load_dotenv()
    try:
        s = load_settings()
        con = connect(s.db_path)
        if args.cmd == "roster":
            print("MEPs stored:", build_roster(EPClient(s), con, s.country, s.term))
        elif args.cmd == "handles":
            if args.sub == "import":
                print("handles imported:", collect.import_handles(con, args.csv))
            else:
                print(collect.verify_handles(con, XApiV2Source(s), s.window_start))
        elif args.cmd == "collect":
            src = _source(args, s, con)
            handles = [args.handle] if args.handle else [
                r[0] for r in con.execute("SELECT handle FROM fetch_state ORDER BY handle")]  # fmt: skip
            fn = collect.backfill if args.sub == "backfill" else collect.incremental
            for hd in handles:
                print(fn(con, src, hd, max_calls=args.max_calls))
        elif args.cmd == "status":
            for row in collect.status(con):
                print(row)
        elif args.cmd == "topics":
            if args.sub == "tag":
                print(topics.tag_posts(con, topics.load_dictionary(args.dictionary)))
            else:
                merge = dict(x.split("=", 1) for x in args.merge_party)
                print(write_summary(topic_summary(con, merge), args.out))
        elif args.cmd == "coding":
            cb = coding.load_codebook(args.codebook)
            if args.sub == "sheet":
                rows = coding.sample_posts(con, args.per_topic, args.n_none, args.seed)
                coding.build_sheet(rows, cb, f"{args.out_dir}/coding_sheet.xlsx", f"{args.out_dir}/coding_key.csv")
                print(f"{len(rows)} posts -> {args.out_dir}/coding_sheet.xlsx")
            elif args.sub == "import":
                print("rows imported:", coding.import_codings(con, args.csv, args.coder, cb))
            elif args.sub == "export-owner":
                n = owner_sheet.export_owner_db(args.csv, args.out, args.coder, cb)
                print(
                    f"wrote {n} wide codings for coder {args.coder} -> {args.out} "
                    "(private agreement.py). Canonical metrics: coding agree"
                )
            else:
                if args.sheet_format == "owner":
                    human = owner_sheet.read_owner_sheet(args.sheet, cb)
                else:
                    human = coding.read_sheet(args.sheet, cb)
                other = coding.read_codings(con, args.coder, cb, set(human))
                md, rows = coding.agreement_report(human, other, cb, "human", args.coder)
                ids = sorted(set(human) & set(other))
                meta = coding.meta_for_posts(coding.read_meta(con, args.coder), ids)
                md += coding.reproducibility_note(meta)
                md += coding.confidence_note(human, meta, ids)
                coding.write_report(md, rows, args.out)
                diffs = coding.disagreements(human, other, cb)
                texts = {pid: rec.get("text", "") for pid, rec in human.items()}
                diff_path = Path(args.out).with_name(Path(args.out).name + "_disagreements.csv")
                coding.write_disagreements(diffs, diff_path, texts, meta)
                print(f"report -> {args.out}.md / .csv; disagreements -> {diff_path}")
        elif args.cmd == "code":
            _code_xai(args)
        elif args.cmd == "export-ids":
            print("post ids exported:", collect.export_ids(con, args.out))
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    except (SourceAuthError, XaiAuthError) as exc:
        print(f"authentication error: {exc}", file=sys.stderr)
        return 3
    except (XaiRateLimitError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


def _codebook_text_path(yaml_path: Path, explicit: str | None) -> Path:
    if explicit:
        path = Path(explicit)
        if not path.is_file():
            raise ConfigError(f"codebook text not found: {path}")
        return path
    sibling = yaml_path.with_suffix(".md")
    if sibling.is_file():
        return sibling
    raise ConfigError(f"No prose codebook next to {yaml_path.name}. Pass --codebook-text path/to/codebook.md.")


def _code_xai(args) -> None:
    """``mepsx code --coder xai``: file codebook -> xAI JSON -> codings CSV for ``coding import``."""
    from .coders.xai import CodingError

    yaml_path = Path(args.codebook)
    if not yaml_path.is_file():
        raise ConfigError(f"codebook not found: {yaml_path}")
    text_path = _codebook_text_path(yaml_path, args.codebook_text)
    cb = coding.load_codebook(yaml_path)
    posts = load_posts_csv(args.input)
    if args.limit:
        posts = posts[: args.limit]
    model = resolve_model(args.model)
    if args.batch_size > 1:
        print(
            f"warning: --batch-size {args.batch_size} sends several posts in one request, so each coding "
            "depends on the others in that batch. Use --batch-size 1 for a coding you will compare with humans.",
            file=sys.stderr,
        )
    base = resolve_base_url(None)
    digest = digest_codebook(yaml_path, text_path)
    prose = text_path.read_text(encoding="utf-8-sig")
    client = None
    if not args.dry_run:
        key = (os.environ.get("XAI_API_KEY") or "").strip()
        # A fully cached re-run makes no request. code_posts raises if a call is needed and client is None.
        if key:
            client = XaiClient(key, base_url=base, timeout=args.timeout, max_retries=args.max_retries)
    try:
        records, estimate = code_posts(
            posts, cb=cb, codebook_text=prose, codebook_sha256=digest, model=model, cache_dir=args.cache,
            client=client, batch_size=args.batch_size, concurrency=args.concurrency, max_retries=args.max_retries,
            dry_run=args.dry_run, input_usd_per_mtok=args.input_usd_per_mtok,
            output_usd_per_mtok=args.output_usd_per_mtok, output_tokens_per_post=args.output_tokens_per_post,
        )  # fmt: skip
    except CodingError as exc:
        raise ValueError(str(exc)) from exc
    if args.dry_run:
        print(estimate.format(), end="")
        return
    write_codings_csv(args.out, records, cb, args.coder)
    cached = sum(1 for rec in records if rec.cached)
    print(
        f"coded {len(records)} posts ({cached} cached, {len(records) - cached} from the API) "
        f"model={model} codebook_sha256={digest[:12]} prompt_version={records[0].prompt_version if records else 'n/a'} "
        f"-> {args.out}"
    )


if __name__ == "__main__":
    raise SystemExit(main())
