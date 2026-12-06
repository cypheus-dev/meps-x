"""Hand-coding workflow: codebook (YAML) -> blind coding sheet (XLSX) -> codings table -> agreement.

Everything is driven by a YAML codebook, so any coding scheme can be used::

    version: v1
    dimensions:
      stance:   {title: "Attitude to the EU", values: [pro, neutral, critical, not_applicable]}
      frames:   {title: "Frame", values: [economy, security, identity, other, none], max_labels: 2}
"""

from __future__ import annotations

import csv
import datetime as dt
import random
import sqlite3
from pathlib import Path

import yaml

KIND = {None: "original", "replied_to": "reply", "quoted": "quote", "retweeted": "retweet"}
BASE_HEADERS = ["Nr", "Date", "MEP", "Party", "Type", "Text (code THIS)", "Context (quoted/replied-to; context only)",
                "Post ID", "Link"]  # fmt: skip
SEP = " | "


# --------------------------------------------------------------------------- codebook
def load_codebook(path: str | Path) -> dict:
    cb = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    for name, d in cb["dimensions"].items():
        if not d.get("values"):
            raise ValueError(f"dimension {name!r} has no values")
        d.setdefault("title", name)
        d["max_labels"] = int(d.get("max_labels", 1))
    cb.setdefault("version", "v1")
    return cb


# --------------------------------------------------------------------------- sampling
def sample_posts(con: sqlite3.Connection, per_topic: int = 10, n_none: int = 10, seed: int = 7,
                 include_retweets: bool = False) -> list[dict]:  # fmt: skip
    """Stratified random sample: ``per_topic`` posts per topic (own-text strict match) + ``n_none`` without topic."""
    rng = random.Random(seed)
    base = {
        r["post_id"]: dict(r)
        for r in con.execute(
            """SELECT p.post_id, p.created_at, p.text, p.referenced_type, p.referenced_text, m.full_name,
                      m.national_party FROM posts p JOIN meps m ON m.x_user_id = p.author_x_user_id"""
        )
        if include_retweets or r["referenced_type"] != "retweeted"
    }
    by_topic: dict[str, list[str]] = {}
    tagged: set[str] = set()
    for pid, topic in con.execute(
        "SELECT DISTINCT post_id, topic FROM post_topics WHERE source='text' AND ambiguous=0"
    ):
        tagged.add(pid)
        if pid in base:
            by_topic.setdefault(topic, []).append(pid)
    chosen: list[tuple[str, str]] = []
    seen: set[str] = set()
    for topic in sorted(by_topic):
        pool = sorted(by_topic[topic])
        rng.shuffle(pool)
        for pid in [p for p in pool if p not in seen][:per_topic]:
            chosen.append((pid, topic))
            seen.add(pid)
    none_pool = sorted(p for p in base if p not in tagged and p not in seen)
    rng.shuffle(none_pool)
    chosen += [(p, "none") for p in none_pool[:n_none]]
    rng.shuffle(chosen)
    out = []
    for nr, (pid, stratum) in enumerate(chosen, 1):
        b = base[pid]
        out.append({"nr": nr, "post_id": pid, "date": b["created_at"][:10], "mep": b["full_name"],
                    "party": b["national_party"], "kind": KIND.get(b["referenced_type"], b["referenced_type"]),
                    "text": b["text"] or "", "context": b["referenced_text"] or "", "stratum": stratum})  # fmt: skip
    return out


# --------------------------------------------------------------------------- sheet
def _columns(cb: dict) -> list[tuple[str, str, int]]:
    """[(header, dimension, slot)]"""
    cols = []
    for name, d in cb["dimensions"].items():
        for k in range(1, d["max_labels"] + 1):
            suffix = f" {k}" if d["max_labels"] > 1 else ""
            cols.append((f"{name}{'_' + str(k) if d['max_labels'] > 1 else ''}{SEP}{d['title']}{suffix}", name, k))
    return cols


def build_sheet(rows: list[dict], cb: dict, xlsx_path: str | Path, key_csv: str | Path) -> None:
    """Write a blind coding sheet (no model labels, dropdowns from the codebook) and a key CSV."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = Workbook()
    ws = wb.active
    ws.title = "Coding"
    cols = _columns(cb)
    headers = BASE_HEADERS + [c[0] for c in cols] + ["Notes"]
    ws.append(headers)
    for i in range(1, len(headers) + 1):
        c = ws.cell(1, i)
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F3864")
        c.alignment = Alignment(wrap_text=True, vertical="center")
    for r in rows:
        ws.append([r["nr"], r["date"], r["mep"], r["party"], r["kind"], r["text"], r["context"], r["post_id"],
                   f"https://x.com/i/status/{r['post_id']}"] + [None] * (len(cols) + 1))  # fmt: skip
    # dropdowns (Excel limits a list literal to 255 chars -> use a hidden 'lists' sheet)
    lists = wb.create_sheet("lists")
    for j, d in enumerate(cb["dimensions"].values(), 1):
        for i, v in enumerate(d["values"], 1):
            lists.cell(i, j, v)
    lists.sheet_state = "hidden"
    dim_index = {name: j for j, name in enumerate(cb["dimensions"], 1)}
    from openpyxl.utils import get_column_letter

    for idx, (_h, name, _k) in enumerate(cols, len(BASE_HEADERS) + 1):
        j, n = dim_index[name], len(cb["dimensions"][name]["values"])
        col = get_column_letter(idx)
        dv = DataValidation(type="list", formula1=f"=lists!${get_column_letter(j)}$1:${get_column_letter(j)}${n}",
                            allow_blank=True)  # fmt: skip
        ws.add_data_validation(dv)
        dv.add(f"{col}2:{col}{len(rows) + 1}")
    ws.freeze_panes = "A2"
    for letter, w in zip("ABCDEFGHI", (6, 11, 22, 10, 10, 70, 50, 20, 28)):
        ws.column_dimensions[letter].width = w
    for row in ws.iter_rows(min_row=2, min_col=6, max_col=7):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    Path(xlsx_path).parent.mkdir(parents=True, exist_ok=True)
    wb.save(xlsx_path)
    with open(key_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["nr", "post_id", "stratum"])
        w.writerows([(r["nr"], r["post_id"], r["stratum"]) for r in rows])


def read_sheet(xlsx_path: str | Path, cb: dict) -> dict[str, dict]:
    """Read a filled sheet -> {post_id: {dimension: value | [values]}}; unfilled rows are skipped."""
    from openpyxl import load_workbook

    ws = load_workbook(xlsx_path, data_only=True)["Coding"]
    hdr = [str(c.value or "") for c in ws[1]]
    pid_col = hdr.index("Post ID")
    cols = {h: (name, k) for h, name, k in _columns(cb)}
    out: dict[str, dict] = {}
    for row in ws.iter_rows(min_row=2, values_only=True):
        pid = str(row[pid_col] or "").strip()
        if not pid:
            continue
        rec: dict = {}
        for i, h in enumerate(hdr):
            if h not in cols or row[i] in (None, ""):
                continue
            name, _k = cols[h]
            v = str(row[i]).strip()
            if v not in cb["dimensions"][name]["values"]:
                raise ValueError(f"unknown label {v!r} for {name!r} (post {pid})")
            if cb["dimensions"][name]["max_labels"] > 1:
                rec.setdefault(name, []).append(v)
            else:
                rec[name] = v
        if rec:
            out[pid] = rec
    return out


# --------------------------------------------------------------------------- codings table
def import_codings(con: sqlite3.Connection, csv_path: str | Path, coder: str, cb: dict) -> int:
    """CSV: post_id + one column per dimension (multi-label values joined with ';')."""
    now = dt.datetime.now().isoformat(timespec="seconds")
    n = 0
    with open(csv_path, newline="", encoding="utf-8-sig") as f, con:
        for row in csv.DictReader(f):
            for name, d in cb["dimensions"].items():
                v = (row.get(name) or "").strip()
                if not v:
                    continue
                bad = [x for x in v.split(";") if x not in d["values"]]
                if bad:
                    raise ValueError(f"unknown label(s) {bad} for {name!r} (post {row['post_id']})")
                con.execute(
                    "INSERT OR REPLACE INTO codings(post_id, coder, dimension, value, codebook_version, coded_at) "
                    "VALUES(?,?,?,?,?,?)", (row["post_id"], coder, name, v, cb["version"], now))  # fmt: skip
            n += 1
    return n


def read_codings(con: sqlite3.Connection, coder: str, cb: dict, ids: set[str] | None = None) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in con.execute("SELECT post_id, dimension, value FROM codings WHERE coder=?", (coder,)):
        if ids is not None and r["post_id"] not in ids:
            continue
        d = cb["dimensions"].get(r["dimension"])
        if not d or not r["value"]:
            continue
        out.setdefault(r["post_id"], {})[r["dimension"]] = r["value"].split(";") if d["max_labels"] > 1 else r["value"]
    return out


# --------------------------------------------------------------------------- metrics
def pct_agree(a, b) -> float:
    return sum(x == y for x, y in zip(a, b)) / len(a)


def cohen_kappa(a, b) -> float:
    n = len(a)
    po = pct_agree(a, b)
    ca, cb_ = _counts(a), _counts(b)
    pe = sum(ca.get(k, 0) * cb_.get(k, 0) for k in set(ca) | set(cb_)) / n**2
    return float("nan") if pe == 1 else (po - pe) / (1 - pe)


def _counts(xs) -> dict:
    out: dict = {}
    for x in xs:
        out[x] = out.get(x, 0) + 1
    return out


def kripp_alpha_nominal(a, b) -> float:
    """Krippendorff's alpha, nominal, two coders, no missing data (coincidence-matrix form)."""
    n = len(a) * 2
    o: dict = {}
    for x, y in zip(a, b):
        o[(x, y)] = o.get((x, y), 0) + 1
        o[(y, x)] = o.get((y, x), 0) + 1
    nc: dict = {}
    for (x, _y), v in o.items():
        nc[x] = nc.get(x, 0) + v
    do = sum(v for (x, y), v in o.items() if x != y) / n
    de = sum(nc[x] * nc[y] for x in nc for y in nc if x != y) / (n * (n - 1)) if n > 1 else 0
    return float("nan") if de == 0 else 1 - do / de


def prf(ref, pred, labels) -> dict:
    res = {}
    for lab in labels:
        tp = sum(r == lab and p == lab for r, p in zip(ref, pred))
        fp = sum(r != lab and p == lab for r, p in zip(ref, pred))
        fn = sum(r == lab and p != lab for r, p in zip(ref, pred))
        prec = tp / (tp + fp) if tp + fp else float("nan")
        rec = tp / (tp + fn) if tp + fn else float("nan")
        if prec == prec and rec == rec and prec + rec:
            f1 = 2 * prec * rec / (prec + rec)
        else:
            f1 = 0.0 if (tp + fp + fn) else float("nan")
        res[lab] = (prec, rec, f1, tp + fn, tp + fp)
    return res


def _fmt(x) -> str:
    return "n/a" if x != x else f"{x:.2f}"


def interpret(alpha: float) -> str:
    if alpha != alpha:
        return "n/a"
    return "insufficient" if alpha < 0.667 else "tentative conclusions only" if alpha < 0.8 else "good"


def _nominal(name, a, b, labels, md, csv_rows):
    n = len(a)
    k, al, pa = cohen_kappa(a, b), kripp_alpha_nominal(a, b), pct_agree(a, b)
    pr = prf(a, b, labels)
    f1s = [v[2] for v in pr.values() if v[2] == v[2] and (v[3] or v[4])]
    macro = sum(f1s) / len(f1s) if f1s else float("nan")
    md.append(f"### {name}\n\nn = {n}; agreement = {pa:.1%}; Cohen's kappa = {_fmt(k)}; Krippendorff's alpha = "
              f"{_fmt(al)} ({interpret(al)}); macro-F1 = {_fmt(macro)}\n")  # fmt: skip
    md.append("| class | precision | recall | F1 | n (A) | n (B) |\n|---|---|---|---|---|---|")
    for lab in labels:
        p, r, f, sa, sb = pr[lab]
        md.append(f"| {lab} | {_fmt(p)} | {_fmt(r)} | {_fmt(f)} | {sa} | {sb} |")
    cm = _counts(list(zip(a, b)))
    md.append("\nConfusion matrix (rows = coder A, columns = coder B):\n")
    md.append("| | " + " | ".join(labels) + " |\n|---|" + "---|" * len(labels))
    for ra in labels:
        md.append(f"| **{ra}** | " + " | ".join(str(cm.get((ra, cb_), 0)) for cb_ in labels) + " |")
    md.append("")
    csv_rows.append([name, "__overall__", n, pa, k, al, macro])


def _multilabel(name, sa, sb, labels, md, csv_rows):
    n = len(sa)
    jac = sum(len(x & y) / len(x | y) if (x | y) else 1 for x, y in zip(sa, sb)) / n
    exact = sum(x == y for x, y in zip(sa, sb)) / n
    md.append(f"### {name} (label sets)\n\nn = {n}; exact set match = {exact:.1%}; mean Jaccard = {jac:.2f}\n")
    md.append("| label | agreement | kappa | alpha | F1 | n (A) | n (B) |\n|---|---|---|---|---|---|---|")
    for lab in labels:
        a = [lab in s for s in sa]
        b = [lab in s for s in sb]
        if not any(a) and not any(b):
            continue
        k, al = cohen_kappa(a, b), kripp_alpha_nominal(a, b)
        f = prf(a, b, [True])[True][2]
        md.append(f"| {lab} | {pct_agree(a, b):.1%} | {_fmt(k)} | {_fmt(al)} | {_fmt(f)} | {sum(a)} | {sum(b)} |")
        csv_rows.append([f"{name} [binary]", lab, n, pct_agree(a, b), k, al, f])
    md.append("")
    csv_rows.append([f"{name} [sets]", "__overall__", n, exact, "", "", jac])


def agreement_report(a: dict[str, dict], b: dict[str, dict], cb: dict, label_a="A", label_b="B"):
    """Compare two codings ``{post_id: {dimension: value | [values]}}`` -> (markdown, csv rows)."""
    ids = sorted(set(a) & set(b))
    if not ids:
        raise ValueError("no posts coded by both coders")
    md = [f"# Agreement report: {label_a} vs {label_b}\n",
          f"Codebook version: {cb['version']}; posts coded by both: {len(ids)}.\n",
          "Interpretation (Krippendorff): alpha >= 0.80 good, 0.667-0.80 tentative conclusions only, "
          "< 0.667 insufficient. "
          "With small n the confidence intervals are wide - treat results as indicative.\n"]  # fmt: skip
    rows = [["dimension", "class", "n", "agreement", "kappa", "alpha", "f1_or_macro_f1_or_jaccard"]]
    for name, d in cb["dimensions"].items():
        vals = d["values"]
        if d["max_labels"] > 1:
            _multilabel(f"{d['title']} ({name})", [set(a[p].get(name, [])) for p in ids],
                        [set(b[p].get(name, [])) for p in ids], vals, md, rows)  # fmt: skip
        else:
            _nominal(f"{d['title']} ({name})", [a[p].get(name, "(none)") for p in ids],
                     [b[p].get(name, "(none)") for p in ids], vals + ["(none)"], md, rows)  # fmt: skip
    return "\n".join(md), rows


def disagreements(a: dict, b: dict, cb: dict) -> list[dict]:
    out = []
    for p in sorted(set(a) & set(b)):
        for name in cb["dimensions"]:
            va, vb = a[p].get(name), b[p].get(name)
            if (sorted(va) if isinstance(va, list) else va) != (sorted(vb) if isinstance(vb, list) else vb):
                out.append({"post_id": p, "dimension": name, "A": va, "B": vb})
    return out


def write_report(md: str, rows: list[list], out_prefix: str | Path) -> None:
    out = Path(out_prefix)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".md").write_text(md, encoding="utf-8")
    with open(out.with_suffix(".csv"), "w", newline="", encoding="utf-8-sig") as f:
        csv.writer(f).writerows(rows)
