"""Command-line interface: ``mepsx <command>`` (see ``mepsx --help``)."""

from __future__ import annotations

import argparse
import logging
import sys

from . import __version__, coding, collect, topics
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
    ag = ks.add_parser("agree", help="agreement between a filled sheet and a coder in the codings table")
    ag.add_argument("sheet")
    ag.add_argument("--coder", required=True)
    ag.add_argument("--codebook", required=True)
    ag.add_argument("--out", default="exports/agreement_report")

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
            else:
                human = coding.read_sheet(args.sheet, cb)
                other = coding.read_codings(con, args.coder, cb, set(human))
                md, rows = coding.agreement_report(human, other, cb, "human", args.coder)
                coding.write_report(md, rows, args.out)
                print(f"report -> {args.out}.md / .csv")
        elif args.cmd == "export-ids":
            print("post ids exported:", collect.export_ids(con, args.out))
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    except SourceAuthError as exc:
        print(f"authentication error: {exc}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
