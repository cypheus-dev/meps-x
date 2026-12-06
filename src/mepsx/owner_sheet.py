"""Polish pilot hand sheet ↔ this toolkit.

Canonical agreement for the package is ``mepsx coding agree`` on a sheet from
``mepsx coding sheet`` (slug labels, sheet ``Coding``, long-format ``codings``).
That report scores every paired post. A missing single label is the class
``(none)``. Frames and blame are compared as sets.

The owner's hand sheet is ``Kodowanie`` with Polish display labels and three
``Wina`` columns. :func:`read_owner_sheet` feeds that sheet into the canonical
metric. :func:`export_owner_db` writes the wide ``codings`` table the owner's
private ``agreement.py`` reads (coder ``model_v1_1`` by default).

The private script scores ``polexit_fn`` on posts where at least one coder
entered a function, scores ``kierunek`` on posts where both coders filled it,
and also scores the first-listed frame and the first-listed blame. Those
figures are a separate analysis from ``coding agree``.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from .coding import check_label_list, coding_csv_rows, labels_from_csv_row

# Display label on the hand sheet → codebook slug. Empty slug means "dimension does not apply".
OWNER_LABELS = {
    "stance": {
        "euroentuzjazm": "euroentuzjazm",
        "europragmatyzm": "europragmatyzm",
        "eurosceptycyzm miękki": "eurosceptycyzm_miekki",
        "eurosceptycyzm twardy": "eurosceptycyzm_twardy",
        "neutralny-informacyjny": "neutralny",
        "nie dotyczy": "nie_dotyczy",
    },
    "target": {"zasada": "zasada", "praktyka": "praktyka", "przyszłość": "przyszlosc", "brak": "brak"},
    "kierunek": {
        "pogłębianie": "poglebianie",
        "status quo": "status_quo",
        "osłabianie (renacjonalizacja kompetencji)": "oslabianie",
        "rozszerzenie UE": "rozszerzenie",
        "nie dotyczy": "nie_dotyczy",
    },
    "frame": {
        "suwerenność i demokracja": "suwerennosc",
        "tożsamość i wartości": "tozsamosc",
        "ekonomia i interes": "ekonomia",
        "bezpieczeństwo i geopolityka": "bezpieczenstwo",
        "praworządność i instytucje": "praworzadnosc",
        "dominacja Niemiec": "niemcy",
        "inna": "inna",
        "brak": "brak",
    },
    "pfn": {
        "oskarżenie": "oskarzenie",
        "odparcie": "odparcie",
        "postulat wyjścia": "postulat",
        "scenariusz-ostrzeżenie": "scenariusz",
        "inne": "inne",
        "nie dotyczy": "",
    },
    "blame": {
        "Bruksela-instytucje UE": "bruksela",
        "Niemcy": "niemcy",
        "rząd Tuska-KO": "tusk_ko",
        "PiS": "pis",
        "Konfederacja": "konfederacja",
        "Rosja": "rosja",
        "inna": "inna",
        "brak": "brak",
    },
    "sent": {
        "pozytywny": "pozytywny",
        "negatywny": "negatywny",
        "neutralny": "neutralny",
        "mieszany": "mieszany",
        "brak celu": "",
    },
}

# Header prefix → field. Matches the owner's sheet even when a header has a longer suffix.
_HEADERS = {
    "stance": "Stosunek do UE",
    "target": "Cel krytyki",
    "kierunek": "Kierunek integracji",
    "frame1": "Rama 1",
    "frame2": "Rama 2",
    "pfn": "Funkcja w dyskursie polexitu",
    "blame1": "Wina 1",
    "blame2": "Wina 2",
    "blame3": "Wina 3",
    "sent_ue": "Sentyment wobec UE",
    "sent_rosja": "Sentyment wobec Rosji",
    "conf": "Pewność",
    "link": "Link",
    "text": "Tekst (kodujesz",
    "nr": "Nr",
}

_PILOT_DIMENSIONS = {
    "stance", "target", "frames", "kierunek", "polexit_fn", "blame", "sent_ue", "sent_rosja",
}
_WIDE = ["stance", "target", "frames", "blame", "polexit_fn", "sent_ue", "sent_rosja", "kierunek"]


def _require_pilot(cb: dict) -> None:
    if set(cb["dimensions"]) != _PILOT_DIMENSIONS:
        raise ValueError(
            "the owner-sheet adapter expects the v1.1 pilot dimensions: "
            + ", ".join(sorted(_PILOT_DIMENSIONS))
        )


def _header_index(headers: list[str], prefix: str) -> int | None:
    for i, header in enumerate(headers):
        if header.startswith(prefix):
            return i
    return None


def _slug(kind: str, value: str, field: str, nr: str, allowed: set[str]) -> str | None:
    if value == "":
        return None
    mapped = OWNER_LABELS[kind]
    if value not in mapped:
        raise ValueError(f"unknown label {value!r} in {field} (row Nr {nr})")
    slug = mapped[value]
    if slug == "":
        return None
    if slug not in allowed:
        raise ValueError(f"label {value!r} maps to {slug!r}, which is not in the codebook ({field})")
    return slug


def _cell(raw, idx: dict, key: str) -> str:
    pos = idx.get(key)
    if pos is None or pos >= len(raw) or raw[pos] in (None, ""):
        return ""
    return str(raw[pos]).strip()


def _expected_header_prefixes(cb: dict) -> list[tuple[str, str]]:
    blame_max = int(cb["dimensions"]["blame"]["max_labels"])
    frame_max = int(cb["dimensions"]["frames"]["max_labels"])
    out = []
    for key, prefix in _HEADERS.items():
        if key.startswith("frame") and int(key.removeprefix("frame")) > frame_max:
            continue
        if key.startswith("blame") and int(key.removeprefix("blame")) > blame_max:
            continue
        out.append((key, prefix))
    return out


def _link_text(cell) -> str:
    """Display text, or the hyperlink target when the display text is not a status URL."""
    display = "" if cell is None or cell.value in (None, "") else str(cell.value).strip()
    if re.search(r"status/\d+", display):
        return display
    link = None if cell is None else getattr(cell, "hyperlink", None)
    target = str(getattr(link, "target", "") or "").strip() if link is not None else ""
    return target or display


def read_owner_sheet(xlsx_path: str | Path, cb: dict) -> dict[str, dict]:
    """Read the owner's ``Kodowanie`` sheet into the same dict shape as :func:`mepsx.coding.read_sheet`."""
    from openpyxl import load_workbook

    _require_pilot(cb)
    wb = load_workbook(xlsx_path, data_only=True)
    if "Kodowanie" not in wb.sheetnames:
        raise ValueError("owner sheet format expects a workbook sheet named 'Kodowanie'")
    ws = wb["Kodowanie"]
    headers = [str(cell.value or "") for cell in ws[1]]
    blame_max = int(cb["dimensions"]["blame"]["max_labels"])
    frame_max = int(cb["dimensions"]["frames"]["max_labels"])
    for header in headers:
        blame = re.match(r"Wina\s+(\d+)", header)
        if blame and int(blame.group(1)) > blame_max:
            raise ValueError(
                f"column {header!r} exceeds the {blame_max} blame slots on this codebook "
                "(the pilot sheet has Wina 1–3)"
            )
        frame = re.match(r"Rama\s+(\d+)", header)
        if frame and int(frame.group(1)) > frame_max:
            raise ValueError(
                f"column {header!r} exceeds the {frame_max} frame slots on this codebook "
                "(the pilot sheet has Rama 1–2)"
            )
    expected = _expected_header_prefixes(cb)
    idx = {key: _header_index(headers, prefix) for key, prefix in expected}
    missing = [prefix for key, prefix in expected if idx[key] is None]
    if missing:
        unmatched = [
            header for header in headers
            if header and not any(header.startswith(prefix) for _key, prefix in expected)
        ]
        extra = f" Unrecognised headers: {', '.join(unmatched)}." if unmatched else ""
        raise ValueError(
            "owner sheet is missing columns: " + ", ".join(missing) + "." + extra
            + " No rows were read."
        )

    out: dict[str, dict] = {}
    allowed = {name: set(dim["values"]) for name, dim in cb["dimensions"].items()}
    for cells in ws.iter_rows(min_row=2):
        raw = tuple(cell.value for cell in cells)
        nr = _cell(raw, idx, "nr")
        stance = _slug("stance", _cell(raw, idx, "stance"), "Stosunek do UE", nr, allowed["stance"])
        if stance is None:
            continue
        link_at = idx["link"]
        link = _link_text(cells[link_at]) if link_at is not None and link_at < len(cells) else ""
        match = re.search(r"status/(\d+)", str(link or ""))
        if not match:
            raise ValueError(f"row Nr {nr or '?'} has a stance but the Link has no status id")
        pid = match.group(1)
        if pid in out:
            raise ValueError(f"duplicate status id {pid} (row Nr {nr})")
        rec: dict = {"stance": stance, "text": _cell(raw, idx, "text")}
        singles = (
            ("target", "target", "target", "Cel krytyki"),
            ("kierunek", "kierunek", "kierunek", "Kierunek integracji"),
            ("polexit_fn", "pfn", "pfn", "Funkcja w dyskursie polexitu"),
            ("sent_ue", "sent", "sent_ue", "Sentyment wobec UE"),
            ("sent_rosja", "sent", "sent_rosja", "Sentyment wobec Rosji"),
        )
        for name, kind, key, field in singles:
            slug = _slug(kind, _cell(raw, idx, key), field, nr, allowed[name])
            if slug is not None:
                rec[name] = slug
        frames = []
        for key, field in (("frame1", "Rama 1"), ("frame2", "Rama 2")):
            if idx[key] is None:
                continue
            slug = _slug("frame", _cell(raw, idx, key), field, nr, allowed["frames"])
            if slug:
                frames.append(slug)
        if frames:
            check_label_list("frames", frames, cb["dimensions"]["frames"], pid)
            rec["frames"] = frames
        blame = []
        for slot in range(1, blame_max + 1):
            key = f"blame{slot}"
            if idx.get(key) is None:
                continue
            slug = _slug("blame", _cell(raw, idx, key), f"Wina {slot}", nr, allowed["blame"])
            if slug:
                blame.append(slug)
        if blame:
            check_label_list("blame", blame, cb["dimensions"]["blame"], pid)
            rec["blame"] = blame
        confidence = _cell(raw, idx, "conf")
        if confidence:
            if confidence not in {"1", "2", "3"}:
                raise ValueError(f"confidence {confidence!r} is not 1, 2 or 3 (row Nr {nr})")
            rec["confidence"] = confidence
        out[pid] = rec
    return out


_OWNER_OPTIONAL = {
    "coder", "codebook_version", "model", "codebook_sha256", "prompt_version", "temperature",
    "reasoning_effort", "confidence", "justification", "uzasadnienie", "rt", "coded_at",
}


def _validate_owner_header(header: list[str]) -> None:
    required = ["post_id", *_WIDE]
    missing = [name for name in required if name not in header]
    unknown = [name for name in header if name not in required and name not in _OWNER_OPTIONAL]
    if not missing and not unknown:
        return
    parts = []
    if missing:
        parts.append("missing " + ", ".join(missing))
    if unknown:
        parts.append("unrecognised " + ", ".join(unknown))
    raise ValueError(
        "owner export CSV header does not match the wide codings columns ("
        + "; ".join(parts)
        + "). Nothing was written."
    )


def export_owner_db(csv_path: str | Path, sqlite_path: str | Path, coder: str, cb: dict) -> int:
    """Write a wide ``codings`` table for the owner's ``agreement.py``.

    The file must be separate from the research database. The header must name
    ``post_id`` and every pilot dimension, and the file must contain at least
    one data row. Only then are that coder's rows replaced, in one transaction.
    An empty dimension cell is stored as an empty string (the private script
    treats that as "no code"). More blame labels than the codebook allows raise,
    rather than dropping the extras.
    """
    _require_pilot(cb)
    header, rows = coding_csv_rows(csv_path)
    _validate_owner_header(header)
    if not rows:
        raise ValueError(
            f"{Path(csv_path).name} has no data rows. The existing export was left unchanged."
        )
    parsed = []
    for lineno, row in rows:
        pid = row["post_id"].strip()
        if not pid:
            raise ValueError(f"CSV row {lineno} is missing post_id")
        got_version = row["codebook_version"].strip() if "codebook_version" in row else ""
        if got_version and got_version != str(cb["version"]):
            raise ValueError(
                f"codebook_version {got_version!r} does not match codebook {cb['version']} (post {pid})"
            )
        labels = labels_from_csv_row(row, cb)
        confidence = row["confidence"].strip() if "confidence" in row else ""
        if confidence and confidence not in {"1", "2", "3"}:
            raise ValueError(f"confidence {confidence!r} is not 1, 2 or 3 (post {pid})")
        justification = ""
        if "justification" in row and row["justification"].strip():
            justification = row["justification"].strip()
        elif "uzasadnienie" in row:
            justification = row["uzasadnienie"].strip()
        parsed.append((pid, labels, confidence, justification))
    dest = Path(sqlite_path)
    if dest.exists():
        existing = sqlite3.connect(dest)
        try:
            tables = {row[0] for row in existing.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "posts" in tables:
                raise ValueError(f"{dest} is a meps-x research database; pass a separate --out file")
            if "codings" in tables:
                cols = [row[1] for row in existing.execute("PRAGMA table_info(codings)")]
                if "dimension" in cols:
                    raise ValueError(f"{dest} holds long-format codings; pass a separate --out file")
        finally:
            existing.close()
    dest.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(dest)
    try:
        con.execute(
            """CREATE TABLE IF NOT EXISTS codings (
                post_id TEXT NOT NULL,
                coder TEXT NOT NULL,
                stance TEXT,
                target TEXT,
                frames TEXT,
                blame TEXT,
                polexit_fn TEXT,
                sent_ue TEXT,
                sent_rosja TEXT,
                kierunek TEXT,
                confidence INTEGER,
                justification TEXT,
                PRIMARY KEY (post_id, coder)
            )"""
        )
        with con:
            con.execute("DELETE FROM codings WHERE coder=?", (coder,))
            for pid, labels, confidence, justification in parsed:
                values = [labels.get(name, "") for name in _WIDE]
                con.execute(
                    "INSERT INTO codings(post_id, coder, stance, target, frames, blame, polexit_fn, "
                    "sent_ue, sent_rosja, kierunek, confidence, justification) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (pid, coder, *values, int(confidence) if confidence else None, justification),
                )
        return len(parsed)
    finally:
        con.close()
