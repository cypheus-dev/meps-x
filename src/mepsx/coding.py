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
    if not isinstance(cb, dict) or not cb.get("dimensions"):
        raise ValueError(f"codebook {path} has no dimensions")
    for name, d in cb["dimensions"].items():
        if not isinstance(d, dict) or not d.get("values"):
            raise ValueError(f"dimension {name!r} has no values")
        d.setdefault("title", name)
        d["values"] = [str(v) for v in d["values"]]
        d["max_labels"] = int(d.get("max_labels", 1))
        if d["max_labels"] < 1:
            raise ValueError(f"dimension {name!r} max_labels must be >= 1")
        d["allow_empty"] = bool(d.get("allow_empty", False))
        d["exclusive"] = [str(v) for v in (d.get("exclusive") or [])]
        unknown = [v for v in d["exclusive"] if v not in d["values"]]
        if unknown:
            raise ValueError(f"dimension {name!r} exclusive labels not in values: {unknown}")
    overlap = set(cb["dimensions"]) & set(cb.get("annotations") or {})
    if overlap:
        raise ValueError(f"annotations collide with dimensions: {sorted(overlap)}")
    for name, d in (cb.get("annotations") or {}).items():
        if not isinstance(d, dict):
            raise ValueError(f"annotation {name!r} must be a mapping")
        d.setdefault("title", name)
        if d.get("values"):
            d["values"] = [str(v) for v in d["values"]]
        elif not d.get("free_text"):
            raise ValueError(f"annotation {name!r} needs values or free_text: true")
    cb.setdefault("version", "v1")
    cb["version"] = str(cb["version"])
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


def _annotation_columns(cb: dict) -> list[tuple[str, str]]:
    """[(header, annotation name)]. Not nominal agreement variables."""
    return [
        (f"{name}{SEP}{d.get('title', name)}", name)
        for name, d in (cb.get("annotations") or {}).items()
    ]


def build_sheet(rows: list[dict], cb: dict, xlsx_path: str | Path, key_csv: str | Path) -> None:
    """Write a blind coding sheet (no model labels, dropdowns from the codebook) and a key CSV."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = Workbook()
    ws = wb.active
    ws.title = "Coding"
    cols = _columns(cb)
    ann_cols = _annotation_columns(cb)
    headers = BASE_HEADERS + [c[0] for c in cols] + [c[0] for c in ann_cols] + ["Notes"]
    ws.append(headers)
    for i in range(1, len(headers) + 1):
        c = ws.cell(1, i)
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F3864")
        c.alignment = Alignment(wrap_text=True, vertical="center")
    for r in rows:
        ws.append([r["nr"], r["date"], r["mep"], r["party"], r["kind"], r["text"], r["context"], r["post_id"],
                   f"https://x.com/i/status/{r['post_id']}"] + [None] * (len(cols) + len(ann_cols) + 1))  # fmt: skip
    # dropdowns (Excel limits a list literal to 255 chars -> use a hidden 'lists' sheet)
    lists = wb.create_sheet("lists")
    list_values = [(name, d["values"]) for name, d in cb["dimensions"].items()]
    list_values += [
        (name, d["values"]) for name, d in (cb.get("annotations") or {}).items() if d.get("values")
    ]
    for j, (_name, values) in enumerate(list_values, 1):
        for i, v in enumerate(values, 1):
            lists.cell(i, j, v)
    lists.sheet_state = "hidden"
    list_index = {name: j for j, (name, _values) in enumerate(list_values, 1)}
    from openpyxl.utils import get_column_letter

    def _dropdown(idx: int, name: str, n_values: int) -> None:
        j = list_index[name]
        col = get_column_letter(idx)
        letter = get_column_letter(j)
        formula = f"=lists!${letter}$1:${letter}${n_values}"
        dv = DataValidation(type="list", formula1=formula, allow_blank=True)
        ws.add_data_validation(dv)
        dv.add(f"{col}2:{col}{len(rows) + 1}")

    for idx, (_h, name, _k) in enumerate(cols, len(BASE_HEADERS) + 1):
        _dropdown(idx, name, len(cb["dimensions"][name]["values"]))
    ann_start = len(BASE_HEADERS) + len(cols) + 1
    for offset, (_h, name) in enumerate(ann_cols):
        spec = cb["annotations"][name]
        if spec.get("values"):
            _dropdown(ann_start + offset, name, len(spec["values"]))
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
    text_col = hdr.index("Text (code THIS)") if "Text (code THIS)" in hdr else None
    cols = {h: (name, k) for h, name, k in _columns(cb)}
    ann = {h: name for h, name in _annotation_columns(cb)}
    out: dict[str, dict] = {}
    for row in ws.iter_rows(min_row=2, values_only=True):
        pid = str(row[pid_col] or "").strip()
        if not pid:
            continue
        rec: dict = {}
        extra: dict = {}
        for i, h in enumerate(hdr):
            if row[i] in (None, ""):
                continue
            if h in cols:
                name, _k = cols[h]
                v = str(row[i]).strip()
                if v not in cb["dimensions"][name]["values"]:
                    raise ValueError(f"unknown label {v!r} for {name!r} (post {pid})")
                if cb["dimensions"][name]["max_labels"] > 1:
                    rec.setdefault(name, []).append(v)
                else:
                    rec[name] = v
            elif h in ann:
                name = ann[h]
                v = str(row[i]).strip()
                spec = cb["annotations"][name]
                if spec.get("values") and v not in spec["values"]:
                    raise ValueError(f"unknown label {v!r} for {name!r} (post {pid})")
                extra[name] = v
        if rec:
            for name, dim in cb["dimensions"].items():
                value = rec.get(name)
                if isinstance(value, list):
                    check_label_list(name, value, dim, pid)
            if text_col is not None:
                rec["text"] = str(row[text_col] or "")
            rec.update(extra)
            out[pid] = rec
    return out


def check_label_list(name: str, parts: list[str], dim: dict, pid: str) -> None:
    """Reject a multi-label cell that exceeds the codebook (count, repeats, exclusive labels)."""
    if len(parts) > dim["max_labels"]:
        raise ValueError(
            f"{name} has {len(parts)} labels; the maximum is {dim['max_labels']} (post {pid})"
        )
    if len(parts) != len(set(parts)):
        raise ValueError(f"{name} repeats a label (post {pid})")
    exclusive = set(dim["exclusive"])
    if exclusive.intersection(parts) and len(parts) > 1:
        blocked = ", ".join(sorted(exclusive))
        raise ValueError(f"{name}: {blocked} cannot be combined with other labels (post {pid})")


def parsed_label(name: str, raw: str, dim: dict, pid: str) -> str:
    """One non-empty CSV cell → the value stored for that dimension."""
    parts = [part.strip() for part in raw.split(";")]
    if any(part == "" for part in parts):
        raise ValueError(f"{name} has an empty label (post {pid})")
    bad = [part for part in parts if part not in dim["values"]]
    if bad:
        raise ValueError(f"unknown label(s) {bad} for {name!r} (post {pid})")
    if dim["max_labels"] == 1:
        if len(parts) != 1:
            raise ValueError(f"{name} accepts one label (post {pid})")
    else:
        check_label_list(name, parts, dim, pid)
    return ";".join(parts)


def labels_from_csv_row(row: dict, cb: dict) -> dict[str, str]:
    """Non-empty dimension cells, checked against the codebook. Multi-label values stay ``;``-joined."""
    pid = str(row.get("post_id") or "")
    out: dict[str, str] = {}
    for name, dim in cb["dimensions"].items():
        if name not in row:
            continue
        raw = (row.get(name) or "").strip()
        if not raw:
            continue
        out[name] = parsed_label(name, raw, dim, pid)
    return out


# Provenance that says which run produced the labels. A model row must carry every one of
# these, including the timestamp, and they are written together. A later import must not
# attach a new value of one of them to a label whose column was left out of the file.
_MODEL_COLUMNS = ("model", "codebook_sha256", "prompt_version", "reasoning_effort", "temperature")
_RUN_COLUMNS = (*_MODEL_COLUMNS, "coded_at")


def _provenance_value(column: str, raw) -> str | float | None:
    text = ("" if raw is None else str(raw)).strip()
    if not text:
        return None
    if column == "temperature":
        return float(text)
    return text


def _stored_provenance(stored, column: str):
    if stored is None or stored[column] is None or stored[column] == "":
        return None
    if column == "temperature":
        return float(stored[column])
    return str(stored[column])


def _reject_provenance_mismatch(con: sqlite3.Connection, pid: str, coder: str, row: dict, run: dict) -> None:
    """Refuse a row that would describe a kept label with a different model (or other run id)."""
    kept = [
        r["dimension"]
        for r in con.execute("SELECT dimension, value FROM codings WHERE post_id=? AND coder=?", (pid, coder))
        if r["dimension"] not in row and r["value"]
    ]
    if not kept:
        return
    stored = con.execute("SELECT * FROM coding_meta WHERE post_id=? AND coder=?", (pid, coder)).fetchone()
    changed = [column for column in _RUN_COLUMNS if run[column] != _stored_provenance(stored, column)]
    if not changed:
        return
    raise ValueError(
        f"post {pid}: {', '.join(kept)} still has a label because those columns are absent from the CSV, "
        f"but this row changes {', '.join(changed)}. Include the columns (an empty cell clears the label, "
        "a value keeps it) so the stored provenance matches the labels."
    )


def _stored_is_model(stored) -> bool:
    return stored is not None and any(stored[column] not in (None, "") for column in _MODEL_COLUMNS)


def _row_changes_labels(con: sqlite3.Connection, pid: str, coder: str, row: dict, cb: dict) -> bool:
    stored = {
        r["dimension"]: r["value"]
        for r in con.execute("SELECT dimension, value FROM codings WHERE post_id=? AND coder=?", (pid, coder))
    }
    for name, dim in cb["dimensions"].items():
        if name not in row:
            continue
        raw = row[name].strip()
        if not raw:
            if stored.get(name):
                return True
            continue
        if parsed_label(name, raw, dim, pid) != (stored.get(name) or ""):
            return True
    return False


def coding_csv_rows(csv_path: str | Path) -> tuple[list[str], list[tuple[int, dict[str, str]]]]:
    """Read a codings CSV. Every data row must have one field per header column.

    ``csv.DictReader`` fills a short row with ``None``. That is not an empty cell: an empty
    cell is a real empty string, and only that deletes a stored label. Extra fields are
    rejected as well. Blank lines are skipped. Record numbers count the header as row 1.
    """
    path = Path(csv_path)
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.reader(handle)
        try:
            header = next(reader)
        except StopIteration as exc:
            raise ValueError(f"{path.name} is empty") from exc
        header = [cell.strip() for cell in header]
        if not any(header):
            raise ValueError(f"{path.name} has an empty header")
        if any(not name for name in header):
            raise ValueError(f"{path.name} has an empty column name")
        dupes = sorted({name for name in header if header.count(name) > 1})
        if dupes:
            raise ValueError(f"{path.name} repeats column(s): {', '.join(dupes)}")
        if "post_id" not in header:
            raise ValueError(f"{path.name} is missing a post_id column")
        width = len(header)
        bad: list[str] = []
        rows: list[tuple[int, dict[str, str]]] = []
        for record_no, fields in enumerate(reader, start=2):
            if not fields or not any(cell.strip() for cell in fields):
                continue
            if len(fields) != width:
                bad.append(f"row {record_no} has {len(fields)}")
                continue
            rows.append((record_no, dict(zip(header, fields, strict=True))))
        if bad:
            listed = ", ".join(bad)
            raise ValueError(
                f"{path.name}: {listed}; the header has {width} columns ({', '.join(header)}). "
                "A short row is not an empty cell, and extra fields are rejected. Nothing was written."
            )
    return header, rows


def _complete_run_meta(row: dict, pid: str, lineno: int) -> dict | None:
    """The six run fields, or ``None`` when the row is not a model coding.

    A row that names any of model, codebook hash, prompt version, reasoning effort or
    temperature must name all six, including ``coded_at``. An empty member is missing.
    """
    if not any(column in row for column in _MODEL_COLUMNS):
        return None
    missing = [column for column in _RUN_COLUMNS if not str(row.get(column) or "").strip()]
    if missing:
        raise ValueError(
            f"CSV row {lineno} (post {pid}) records model provenance but is missing "
            f"{', '.join(missing)}. Include model, codebook_sha256, prompt_version, "
            "reasoning_effort, temperature and coded_at together. "
            "A later import must not keep one of those fields from the previous run. Nothing was written."
        )
    parsed = {column: str(row[column]).strip() for column in _RUN_COLUMNS}
    try:
        temperature = float(parsed["temperature"])
    except ValueError as exc:
        raise ValueError(
            f"CSV row {lineno} (post {pid}) has temperature {parsed['temperature']!r}"
        ) from exc
    parsed["temperature"] = temperature
    return parsed


# --------------------------------------------------------------------------- codings table
def import_codings(con: sqlite3.Connection, csv_path: str | Path, coder: str, cb: dict) -> int:
    """CSV: post_id + one column per dimension (multi-label values joined with ';').

    A column that is present and empty (a real empty string) deletes the stored label for that
    post, coder and dimension. A column that is absent leaves the stored label as it is. A short
    row, whose missing cells would otherwise arrive as ``None``, is rejected before any write,
    as is a row with extra fields. The error names every bad record number.

    A row that includes a model, codebook hash, prompt version, reasoning effort or temperature
    must include all of those plus ``coded_at``. The six fields replace the stored set together.
    If the row changes any label and the stored coding already has model provenance, but the CSV
    has none of those columns, the import is rejected. Human codings that never stored model
    provenance can still change labels without it. Confidence, justification and ``rt`` are kept
    when their columns are absent and the run is the same one already stored. A different run
    clears an annotation whose column is absent, so the new labels are not shown with the
    previous model's justification or confidence.
    """
    _header, rows = coding_csv_rows(csv_path)
    for lineno, row in rows:
        pid = row["post_id"].strip()
        if not pid:
            raise ValueError(f"CSV row {lineno} is missing post_id")
        _complete_run_meta(row, pid, lineno)
        for name, dim in cb["dimensions"].items():
            if name in row and row[name].strip():
                parsed_label(name, row[name].strip(), dim, pid)
    now = dt.datetime.now().isoformat(timespec="seconds")
    n = 0
    with con:
        for lineno, row in rows:
            pid = row["post_id"].strip()
            got_coder = row.get("coder", "").strip() if "coder" in row else ""
            if got_coder and got_coder != coder:
                raise ValueError(
                    f"CSV row {lineno}: coder {got_coder!r} does not match --coder {coder!r} (post {pid})"
                )
            got_version = row.get("codebook_version", "").strip() if "codebook_version" in row else ""
            if got_version and got_version != str(cb["version"]):
                raise ValueError(
                    f"CSV row {lineno}: codebook_version {got_version!r} does not match "
                    f"codebook {cb['version']} (post {pid})"
                )
            run = _complete_run_meta(row, pid, lineno)
            stored = con.execute(
                "SELECT * FROM coding_meta WHERE post_id=? AND coder=?", (pid, coder)
            ).fetchone()
            if run is None and _row_changes_labels(con, pid, coder, row, cb) and _stored_is_model(stored):
                raise ValueError(
                    f"CSV row {lineno} (post {pid}) changes labels but has no model, codebook_sha256, "
                    "prompt_version, reasoning_effort or temperature. The stored coding already records "
                    f"model {stored['model']!r}; keeping that provenance on the new labels would mix two runs. "
                    "Repeat the full provenance columns. Nothing was written."
                )
            if run is not None:
                _reject_provenance_mismatch(con, pid, coder, row, run)
                coded_at = str(run["coded_at"])
            else:
                coded_at = now
            for name, dim in cb["dimensions"].items():
                if name not in row:
                    continue
                raw = row[name].strip()
                if not raw:
                    con.execute(
                        "DELETE FROM codings WHERE post_id=? AND coder=? AND dimension=?",
                        (pid, coder, name),
                    )
                    continue
                value = parsed_label(name, raw, dim, pid)
                con.execute(
                    "INSERT OR REPLACE INTO codings(post_id, coder, dimension, value, codebook_version, coded_at) "
                    "VALUES(?,?,?,?,?,?)", (pid, coder, name, value, cb["version"], coded_at))  # fmt: skip
            _import_meta(con, row, coder, cb, coded_at, run)
            n += 1
    return n


def _meta_from_row(row: dict, column: str, pid: str):
    """New value when the column is in the CSV, or ``None`` sentinel ``_ABSENT`` when it is not."""
    if column == "justification":
        present = [name for name in ("justification", "uzasadnienie") if name in row]
        if not present:
            return _ABSENT
        raw = ""
        for name in present:
            raw = (row.get(name) or "").strip() or raw
        return raw or None
    if column not in row:
        return _ABSENT
    raw = (row.get(column) or "").strip()
    if column == "confidence":
        if raw and raw not in {"1", "2", "3"}:
            raise ValueError(f"confidence {raw!r} is not 1, 2 or 3 (post {pid})")
        return int(raw) if raw else None
    if column == "rt":
        if raw and raw not in {"0", "1"}:
            raise ValueError(f"rt {raw!r} is not 0 or 1 (post {pid})")
        return int(raw) if raw else None
    if column == "temperature":
        return float(raw) if raw else None
    if column == "coded_at":
        return raw or None
    return raw or None


_ABSENT = object()


def _run_replaces_stored(stored, run: dict | None) -> bool:
    """True when this row is a different model run from the one already stored.

    Annotations omitted from the CSV belong to the previous run and must not be copied onto the new one.
    The same six provenance fields, or a row that is not a model coding, leave omitted annotations in place.
    """
    if run is None or stored is None:
        return False
    return any(run[column] != _stored_provenance(stored, column) for column in _RUN_COLUMNS)


def _import_meta(con: sqlite3.Connection, row: dict, coder: str, cb: dict, coded_at: str,
                 run: dict | None) -> None:  # fmt: skip
    pid = row["post_id"].strip()
    incoming = {column: _meta_from_row(row, column, pid) for column in ("confidence", "justification", "rt")}
    if run is None and all(value is _ABSENT for value in incoming.values()):
        return
    stored = con.execute("SELECT * FROM coding_meta WHERE post_id=? AND coder=?", (pid, coder)).fetchone()
    replace = _run_replaces_stored(stored, run)

    def pick(column: str):
        value = incoming[column]
        if value is _ABSENT:
            if stored is None or replace:
                return None
            return stored[column]
        return value

    if run is not None:
        model = run["model"]
        digest = run["codebook_sha256"]
        prompt = run["prompt_version"]
        temperature = run["temperature"]
        effort = run["reasoning_effort"]
        stamped = run["coded_at"]
    else:
        model = None if stored is None else stored["model"]
        digest = None if stored is None else stored["codebook_sha256"]
        prompt = None if stored is None else stored["prompt_version"]
        temperature = None if stored is None else stored["temperature"]
        effort = None if stored is None else stored["reasoning_effort"]
        stamped = stored["coded_at"] if stored is not None and stored["coded_at"] else coded_at
    con.execute(
        "INSERT OR REPLACE INTO coding_meta(post_id, coder, model, codebook_sha256, prompt_version, "
        "codebook_version, coded_at, temperature, reasoning_effort, confidence, justification, rt) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (pid, coder, model, digest, prompt, str(cb["version"]), stamped, temperature, effort,
         pick("confidence"), pick("justification"), pick("rt")),
    )  # fmt: skip


def read_meta(con: sqlite3.Connection, coder: str) -> dict[str, dict]:
    """Per-post reproducibility fields for ``coder`` (empty if the table has no rows)."""
    try:
        rows = con.execute("SELECT * FROM coding_meta WHERE coder=?", (coder,))
    except sqlite3.OperationalError:
        return {}
    return {r["post_id"]: dict(r) for r in rows}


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


def _cell(value) -> str:
    if isinstance(value, list):
        return ";".join(str(x) for x in value)
    return "" if value is None else str(value)


def write_disagreements(diffs: list[dict], path: str | Path, texts: dict | None = None,
                        notes: dict | None = None) -> None:  # fmt: skip
    """One row per (post, dimension) where two coders differ. ``notes`` is coding_meta by post_id."""
    texts, notes = texts or {}, notes or {}
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["post_id", "dimension", "A", "B", "justification_B", "text"])
        for diff in diffs:
            pid = diff["post_id"]
            note = notes.get(pid) or {}
            writer.writerow([
                pid, diff["dimension"], _cell(diff["A"]), _cell(diff["B"]),
                note.get("justification") or "", (texts.get(pid) or "")[:500],
            ])


def meta_for_posts(meta: dict[str, dict], ids) -> dict[str, dict]:
    """Keep metadata for the posts in this comparison. Other rows for the same coder stay out of the report."""
    wanted = set(ids)
    return {pid: row for pid, row in meta.items() if pid in wanted}


def reproducibility_note(meta: dict[str, dict]) -> str:
    """Markdown lines describing model id, prompt version and codebook hash, when meta exists.

    Pass only the posts being compared (see :func:`meta_for_posts`). Rows for other posts coded by the
    same coder would otherwise be listed as if they belonged to this sample.
    """
    if not meta:
        return ""

    def uniq(key: str) -> str:
        vals = sorted({str(row[key]) for row in meta.values() if row.get(key) not in (None, "")})
        if not vals:
            return "n/a"
        if key == "coded_at" and len(vals) > 3:
            return f"{len(vals)} timestamps ({vals[0]} … {vals[-1]})"
        return ", ".join(vals)

    return (
        "\n## Coding metadata\n\n"
        f"Model: {uniq('model')}. Prompt version: {uniq('prompt_version')}. "
        f"Codebook sha256: {uniq('codebook_sha256')}. Temperature: {uniq('temperature')}. "
        f"Reasoning effort: {uniq('reasoning_effort')}. "
        f"Coded at: {uniq('coded_at')}.\n"
    )


def confidence_note(human: dict[str, dict], meta: dict[str, dict], ids: list[str]) -> str:
    """Mean confidence for the two coders. Confidence is not a nominal agreement variable."""

    def nums(values) -> list[int]:
        out = []
        for raw in values:
            if raw in (None, ""):
                continue
            out.append(int(raw))
        return out

    human_c = nums(human[i].get("confidence") for i in ids)
    model_c = nums((meta.get(i) or {}).get("confidence") for i in ids)
    if not human_c and not model_c:
        return ""

    def avg(xs: list[int]) -> str:
        return f"{sum(xs) / len(xs):.2f}" if xs else "n/a"

    return (
        f"\n## Confidence\n\nmean (A) = {avg(human_c)}; mean (B) = {avg(model_c)} "
        "(1-3; not an agreement statistic).\n"
    )
