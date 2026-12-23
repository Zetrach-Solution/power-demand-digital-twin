"""The solar PV columns of ANRE's FIT/FIP area tables: Table A by prefecture and Table B by municipality, one
workbook each per quarter-end.

Source: https://www.fit-portal.go.jp/PublicInfoSummary (Agency for Natural Resources and Energy). Terms:
https://www.fit-portal.go.jp/Terms, the Government Standard Terms of Use 2.0, usable under CC BY 4.0: cite the
source and state any processing. The processing here is stated in LICENSE. The Validator labels the A and B tables
observation (installed equipment, not output), on two conditions (2026-10-25): they are kept apart from every barred
family, and they are never fitted or scaled against a supply-demand PV actual on the estimating side. The C table on
the same page (energy purchased, amounts paid) is an examiner statistic; it is never fetched, stored or read here.

The workbook, as profiled on 2026-10-25 (2017-06, 2021-12 and 2026-03 compared; identical layout): six sheets in a
fixed order, each with a title row, a unit row and three header rows, then one row per area and a total row last.
Table A has 47 prefectures; Table B has 1,789 municipality rows (an "unknown municipality" row per prefecture among
them) and keeps a merged municipality's old row (the page's note 5). The sheets, in order:

  installed count (newly certified), installed count (transferred), installed capacity kW (newly certified),
  installed capacity kW (transferred), certified count (newly certified), certified capacity kW (newly certified).

"Installed" is ANRE's word for purchase under the scheme having begun, not physical commissioning; "transferred"
is equipment already generating when the scheme began in July 2012 and moved into it. Only the solar PV columns
are read: under 10 kW, of which with other on-site generation (absent on the transferred sheets), 10 kW and over,
and the five bands that partition 10 kW and over. A band marked `of_which` is part of another value; never add it.

Every sheet's first five rows must match the sha256 pinned in HEADER_SHA, so the columns below are taken by position
only where the layout is the one profiled. Each area's value is checked to add up to the total row, and the 10 kW
and over value to equal its five bands. Values are stored as the workbook holds them (no rounding, no
interpolation): a quarter-end snapshot stays a quarter-end snapshot.

`--fetch` lands the workbooks itself (SO-1: the catalogue row first, the polite client, robots.txt obeyed): it reads
the page's links (`listed`), requests each Table A or B quarter that data/fit_area_tables/<T>/ does not hold, keeps a
body only when its Content-Disposition names the same table and month, and writes the workbook and its retrieval
record (sha256 at landing, method "fit_area_tables --fetch") once, never over a held file. Landing is not loading:
data/MANIFEST.yaml stays the only voucher (SO-5), so a landed workbook is read or loaded only after a reviewed
`governance/data_manifest.py --write` pins it and its record; until then a run refuses before any database write and
names the files that wait.

No engine reads the table. The estimate's own PV input (`lab_data.pv_regional_gen`) is unchanged.
"""

import datetime as dt
import hashlib
import json
import math
import re

TABLES = ("A", "B")
SHEETS = (
    ("installed_new", "count"),
    ("installed_transferred", "count"),
    ("installed_new", "capacity_kw"),
    ("installed_transferred", "capacity_kw"),
    ("certified_new", "count"),
    ("certified_new", "capacity_kw"),
)
# sha256 of json.dumps of the first five rows, each cell str(v).strip() or "" (see header_digest), per table and sheet.
HEADER_SHA = {
    "A": (
        "2f37ddeb14fde095",
        "716cfd5ecfae7590",
        "0f50c589c3857616",
        "dacbf940ea37d555",
        "088b9adc84bef3cc",
        "d7fd50355be3f865",
    ),
    "B": (
        "61298dbfbf13fb02",
        "d104b9708f35a56c",
        "d4a26050d95275be",
        "757fed1841de0c91",
        "4299ef50a5374208",
        "b93b5d88a9f60d24",
    ),
}
# (1-based column, size band, of_which). The newly certified sheets carry the on-site generation column; the
# transferred ones do not, so their columns sit one to the left.
_BANDS_GE10 = (
    "ge10kw_lt50kw",
    "ge50kw_lt500kw",
    "ge500kw_lt1000kw",
    "ge1000kw_lt2000kw",
    "ge2000kw",
)
COLUMNS = {
    "new": ((2, "lt10kw", False), (3, "lt10kw_with_onsite_generation", True), (4, "ge10kw", False))
    + tuple((5 + i, b, True) for i, b in enumerate(_BANDS_GE10)),
    "transferred": ((2, "lt10kw", False), (3, "ge10kw", False))
    + tuple((4 + i, b, True) for i, b in enumerate(_BANDS_GE10)),
}
AREAS = {
    "A": (47, 47),
    "B": (1700, 1900),
}  # area rows per sheet, total row excluded (B: 1,788 in 2018-06)
TOTAL_LABEL = "\u5408\u8a08"  # the total row's label, 'total'
TOLERANCE_KW = 0.01  # the workbook's own sums carry binary float noise
# A difference the source itself carries is recorded, not refused (the page's note 4: "small errors remain").
# Measured over the 33 .xlsx quarters, 2017-06 to 2026-03 (2026-10-25): every difference lies in 2018-06 to 2020-03;
# from 2020-06 on, Tables A and B agree exactly. The largest: bands against their total, 2 kW; a total row against
# its areas, 88 kW (0.02%); Table A against Table B, 2 counts, and 1,980 kW where one 1,000-2,000 kW facility sits in
# Saga in Table A and in a Kagoshima municipality in Table B (2018-09). A difference beyond GROSS (absolute, or
# relative to the value, whichever is larger) is refused, because a misread column would produce one.
GROSS = {"count": (5.0, 0.001), "capacity_kw": (2500.0, 0.001)}
DATA_ROW = 6


class Refused(ValueError):
    pass


def header_digest(rows):
    return hashlib.sha256(
        json.dumps(
            [["" if v is None else str(v).strip() for v in r] for r in rows], ensure_ascii=True
        ).encode()
    ).hexdigest()[:16]


def _number(v, where):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
        raise Refused(f"{where}: {v!r} is not a non-negative number")
    return float(v)


def _compare(check, where, quantity, expected, got, found, gross):
    """Record a difference between what a value should be and what the workbook says; refuse a gross one."""
    d = got - expected
    if abs(d) <= max(TOLERANCE_KW, 1e-9 * abs(expected)):
        return
    absolute, relative = (gross or GROSS)[quantity]
    if abs(d) > max(absolute, relative * abs(expected)):
        raise Refused(
            f"{check} {where}: {got} against {expected}, beyond what the source's own rounding explains"
        )
    found.append((check, where, quantity, expected, got))


def parse(sheets, table, header_sha=None, gross=None):
    """(rows, discrepancies) from a workbook's sheets, each a list of rows (tuples of cell values, as openpyxl's
    iter_rows(values_only=True) gives them). rows: [(area_label, is_total, measure, quantity, size_band, of_which,
    value)], as published. discrepancies: [(check, where, quantity, expected, got)], each within GROSS."""
    if table not in TABLES:
        raise Refused(f"table {table!r}")
    want = (header_sha or HEADER_SHA)[table]
    if len(sheets) != len(SHEETS):
        raise Refused(f"{len(sheets)} sheets, {len(SHEETS)} expected")
    out, found = [], []
    lo, hi = AREAS[table]
    for i, (rows, (measure, quantity)) in enumerate(zip(sheets, SHEETS, strict=False)):
        got = header_digest(rows[: DATA_ROW - 1])
        if got != want[i]:
            raise Refused(
                f"sheet {i + 1}: header {got}, {want[i]} expected; the layout is not the one profiled"
            )
        cols = COLUMNS["transferred" if measure == "installed_transferred" else "new"]
        body = [r for r in rows[DATA_ROW - 1 :] if r and r[0] is not None]
        labels = [str(r[0]).strip() for r in body]
        if (
            labels[-1:] != [TOTAL_LABEL]
            or labels.count(TOTAL_LABEL) != 1
            or not lo <= len(labels) - 1 <= hi
        ):
            raise Refused(
                f"sheet {i + 1}: {len(labels) - 1} area rows and a last row {labels[-1:]!r}; "
                f"{lo} to {hi} areas and a total row expected"
            )
        if len(set(labels)) != len(labels):
            raise Refused(f"sheet {i + 1}: an area label is repeated")
        sums = {}
        for r, label in zip(body, labels, strict=False):
            vals = {
                band: _number(
                    r[c - 1] if c - 1 < len(r) else None, f"sheet {i + 1}, {label!r}, column {c}"
                )
                for c, band, _ in cols
            }
            _compare(
                "bands",
                f"sheet {i + 1}, {label!r}, ge10kw",
                quantity,
                vals["ge10kw"],
                sum(vals[b] for b in _BANDS_GE10),
                found,
                gross,
            )
            for _c, band, of_which in cols:
                out.append(
                    (label, label == TOTAL_LABEL, measure, quantity, band, of_which, vals[band])
                )
                if label != TOTAL_LABEL:
                    sums[band] = sums.get(band, 0.0) + vals[band]
            if label == TOTAL_LABEL:
                for band, total in vals.items():
                    _compare(
                        "total", f"sheet {i + 1}, {band}", quantity, total, sums[band], found, gross
                    )
    return out, found


def prefectures(a_rows):
    """The prefecture names of a quarter's Table A, longest first (so a prefix match picks the whole name), ties by name."""
    prefs = sorted({r[0] for r in a_rows if not r[1]}, key=lambda p: (-len(p), p))
    if len(prefs) != AREAS["A"][0]:
        raise Refused(f"{len(prefs)} prefectures in Table A, {AREAS['A'][0]} expected")
    return prefs


def prefecture_of(label, is_total, prefs):
    """The prefecture a row belongs to: a Table B label starts with it, a Table A label is it. A total row has none;
    its prefecture_ja is its own label. Refused for a label that starts with no prefecture's name."""
    if is_total:
        return label
    pref = next((p for p in prefs if label.startswith(p)), None)
    if pref is None:
        raise Refused(f"row {label!r} names no Table A prefecture")
    return pref


def check_a_against_b(a_rows, b_rows, gross=None):
    """Each prefecture's Table A value against the sum of its Table B rows (whose labels start with the prefecture's
    name), for every measure, quantity and band. Returns (comparisons, discrepancies); refuses a gross one."""
    a = {(label, m, q, b): v for label, tot, m, q, b, _, v in a_rows if not tot}
    prefs = sorted({k[0] for k in a}, key=lambda p: (-len(p), p))
    sums, found = {}, []
    for label, tot, m, q, b, _, v in b_rows:
        if tot:
            continue
        pref = prefecture_of(label, tot, prefs)
        sums[(pref, m, q, b)] = sums.get((pref, m, q, b), 0.0) + v
    for k, v in a.items():
        _compare("a_vs_b", "/".join(k), k[2], v, sums.get(k, 0.0), found, gross)
    return len(a), found


def quarter_end(period):
    """'2026-03' -> 2026-03-31, refused unless the month ends a quarter."""
    m = re.fullmatch(r"(\d{4})-(03|06|09|12)", period or "")
    if not m:
        raise Refused(f"{period!r} is not a quarter-end month")
    y, mo = int(m.group(1)), int(m.group(2))
    return dt.date(y + (mo == 12), 1 if mo == 12 else mo + 1, 1) - dt.timedelta(days=1)


def read_workbook(path):
    """The six sheets' rows from an .xlsx file. An .xls file is refused: no reader for it is in requirements_lock.txt."""
    if not str(path).endswith(".xlsx"):
        raise Refused(f"{path}: only .xlsx is read")
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        return [list(ws.iter_rows(values_only=True)) for ws in wb.worksheets]
    finally:
        wb.close()


# ---- the load ------------------------------------------------------------------------------------
TABLE = "public_data.fit_area_pv"  # created by Platform's migration, never by this loader
RAW = ("fit_area_tables",)  # data/fit_area_tables/{A,B}/{A,B}_YYYY-MM.xlsx, untracked, pinned
SOURCE_ID = "anre_fit_area_tables"
OFFICIAL_URL = "https://www.fit-portal.go.jp/PublicInfoSummary"
LICENSE = (
    "Government Standard Terms of Use 2.0, usable under CC BY 4.0; source: Agency for Natural Resources and "
    "Energy, Renewable Energy Electronic Application site ("
    + OFFICIAL_URL
    + "); processed: the solar PV columns "
    "of Tables A and B only, reshaped to one row per area, measure and size band, values unchanged"
)
COLUMNS_SQL = (
    "snapshot_end",
    "table_code",
    "area_label_ja",
    "prefecture_ja",
    "is_total",
    "measure",
    "quantity",
    "size_band",
    "of_which",
    "value",
    "source_file",
    "source_sha256",
    "load_batch_id",
)


RAW_INGESTION_SQL = (
    "INSERT INTO metadata.raw_ingestion (source_id, target_schema, target_table, load_spec, loader_script, git_commit, "
    "status, loaded_by, notes) VALUES (%s, 'public_data', 'fit_area_pv', "
    "%s::jsonb, 'dt/ingest/fit_area_tables.py', %s, 'partial', "
    "'fit_area_tables', %s) RETURNING ingestion_id;\n"
)
BATCHES_SQL = (
    "SELECT r.ingestion_id, r.status, r.notes, coalesce(r.rows_loaded, 0), "
    "(SELECT count(*) FROM public_data.fit_area_pv f WHERE f.load_batch_id = r.ingestion_id) FROM metadata.raw_ingestion r "
    "WHERE r.loader_script = 'dt/ingest/fit_area_tables.py' ORDER BY r.ingestion_id"
)
COUNT_SQL = "SELECT count(*) FROM public_data.fit_area_pv"  # TABLE, written out (the proof test holds the two equal)


def catalogue_sql(periods, n_workbooks):
    """The catalogue row; every value from outside the statement is bound (dt.db.bind), none quoted by hand."""
    from dt.db import bind

    return bind(
        """
INSERT INTO metadata.source_catalog(source_id, dataset_name, provider, tier, category, official_url, license, data_period,
  original_format, file_name, local_path, encoding, registered_by, notes)
VALUES(%s, 'FIT/FIP area tables A and B, solar PV columns', 'Agency for Natural Resources and Energy', 'public',
  'pv_installation', %s, %s, %s,
  'xlsx', %s, %s, 'n/a', 'fit_area_tables',
  'observation (installed equipment, not output; Validator 2026-10-25, items 3-4): kept apart from every barred family; never fitted or scaled against a supply-demand PV actual on the estimating side. The C table is not loaded.')
ON CONFLICT (source_id) DO UPDATE SET license = EXCLUDED.license, data_period = EXCLUDED.data_period,
  file_name = EXCLUDED.file_name, notes = EXCLUDED.notes, registered_at = now();
""",
        [
            SOURCE_ID,
            OFFICIAL_URL,
            LICENSE,
            f"quarter-ends {min(periods)} to {max(periods)}",
            f"{n_workbooks} workbooks",
            "data/" + "/".join(RAW),
        ],
    )


def _csv_field(v):
    s = "t" if v is True else "f" if v is False else repr(v) if isinstance(v, float) else str(v)
    return '"' + s.replace('"', '""') + '"' if any(c in s for c in ',"\n\r') else s


def load_script(
    snapshot_end,
    table,
    rows,
    prefs,
    source_file,
    sha,
    batch_id,
    target=TABLE,
    meta_schema="metadata",
):
    """One transaction for one workbook: that quarter's rows of that table replaced by `rows` (from parse), each with
    its prefecture (prefecture_of, against `prefs` from the quarter's Table A), a count check, the batch marked
    successful. A refusal anywhere rolls all of it back."""
    if (
        not re.fullmatch(r"[a-z_]+\.[a-z_]+", target)
        or not re.fullmatch(r"[0-9a-f]{64}", sha)
        or table not in TABLES
    ):
        raise Refused("target, sha256 or table is not plain")
    if (
        not rows
        or not isinstance(snapshot_end, dt.date)
        or not re.fullmatch(r"[A-Za-z0-9_.-]+", source_file)
    ):
        raise Refused("no rows, or the quarter or the file name is not plain")
    b = int(batch_id)
    lines = "\n".join(
        ",".join(
            _csv_field(v)
            for v in (
                snapshot_end.isoformat(),
                table,
                r[0],
                prefecture_of(r[0], r[1], prefs),
                *r[1:],
                source_file,
                sha,
                b,
            )
        )
        for r in rows
    )
    from dt.db import bind, sql
    from dt.ingest.flow_reload import plain_name

    n = len(rows)
    names = {"target": plain_name(target), "batches": plain_name(f"{meta_schema}.raw_ingestion")}
    # The COPY data between the two halves is psql's, never parsed for placeholders.
    head = sql.SQL("""BEGIN;
DELETE FROM {target} WHERE snapshot_end = %(snapshot_end)s AND table_code = %(table)s;
COPY {target} ({columns}) FROM STDIN WITH (FORMAT csv);
""").format(columns=sql.SQL(", ".join(COLUMNS_SQL)), **names)
    tail = sql.SQL("""\\.
DO $count$ BEGIN
  IF (SELECT count(*) FROM {target} WHERE load_batch_id = %(b)s) <> %(n)s THEN
    RAISE EXCEPTION %(message)s,
      (SELECT count(*) FROM {target} WHERE load_batch_id = %(b)s);
  END IF;
END $count$;
UPDATE {batches} SET rows_loaded = %(n)s, status = 'success' WHERE ingestion_id = %(b)s;
COMMIT;
""").format(**names)
    message = f"fit area tables: % rows landed, {n} expected; rolled back"
    return (
        bind(head, {"snapshot_end": snapshot_end.isoformat(), "table": table})
        + lines
        + "\n"
        + bind(tail, {"b": b, "n": n, "message": message})
    )


BATCH_NOTE = re.compile(r"([AB]_\d{4}-\d{2}\.xlsx) sha256=([0-9a-f]{64})")


def resume_plan(parsed, batches, table_rows):
    """Which workbooks are already loaded, so a run that stopped part-way resumes and loads none twice.

    `parsed` is main's {(table, period): (path, sha, rows, found)}. `batches` are this loader's raw_ingestion rows,
    (ingestion_id, status, notes, rows_loaded, rows_landed), rows_landed being the table's rows that carry that
    load_batch_id. `table_rows` is the table's row count. Returns (done, left): done maps (table, period) to its
    success batch id; left lists the keys still to load, in main's order.

    Refused, before anything is written, when the table holds rows no success batch accounts for; when a success
    batch's landed rows differ from its rows_loaded; when two success batches name one workbook; when a success
    batch names a workbook that is not pinned and read here, or one with another sha256 or another row count than
    the pinned file parses to now. A batch that is not 'success' holds no rows (each load is one transaction,
    rolled back on failure); the first check proves it."""
    success = [b for b in batches if b[1] == "success"]
    stray = [b for b in batches if b[1] != "success" and int(b[4] or 0)]
    if stray:
        raise Refused(
            f"batches that did not succeed still hold rows: {[(b[0], b[1], b[4]) for b in stray]}"
        )
    accounted = sum(int(b[3] or 0) for b in success)
    if int(table_rows) != accounted:
        raise Refused(f"{TABLE} holds {table_rows} rows; success batches account for {accounted}")
    by_name = {f"{t}_{p}{v[0].suffix}": (t, p) for (t, p), v in parsed.items()}
    done = {}
    for bid, _, notes, loaded, landed in success:
        if int(loaded) != int(landed):
            raise Refused(f"batch {bid}: rows_loaded {loaded}, but {landed} rows carry it")
        m = BATCH_NOTE.fullmatch(notes or "")
        if not m or m.group(1) not in by_name:
            raise Refused(f"batch {bid} names {notes!r}, not a workbook read in this run")
        key = by_name[m.group(1)]
        _, sha, rows, _ = parsed[key]
        if key in done:
            raise Refused(f"{m.group(1)} has two success batches: {done[key]} and {bid}")
        if m.group(2) != sha or int(loaded) != len(rows):
            raise Refused(
                f"batch {bid} loaded {m.group(1)} with sha256 {m.group(2)[:12]} and {loaded} rows; "
                f"the pinned file is {sha[:12]} and parses to {len(rows)}"
            )
        done[key] = int(bid)
    left = [k for k in sorted(parsed, key=lambda k: (k[1], k[0])) if k not in done]
    return done, left


def pinned_workbooks(root):
    """{(table, period): path} for every workbook under data/fit_area_tables/{A,B}/, named {T}_{YYYY-MM}.{xlsx,xls}."""
    found = {}
    for t in TABLES:
        for p in sorted(root.joinpath("data", *RAW, t).glob(f"{t}_*.*")):
            m = re.fullmatch(rf"{t}_(\d{{4}}-\d{{2}})\.(xlsx|xls)", p.name)
            if m:
                found[(t, m.group(1))] = p
    return found


def published_name_matches(path, table, period):
    """The retrieval record beside the workbook names the file the server sent; its table and yyyymm must be these.
    The name may carry a prefix: 2018-09 was republished as a corrected edition, its name URL-encoded."""
    rec = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    if (
        not disposition_names(rec.get("content_disposition"), table, period)
        or rec.get("table") != table
    ):
        raise Refused(
            f"{path.name}: the retrieval record names {rec.get('content_disposition')!r}, not {table} {period}"
        )
    return rec


def disposition_names(content_disposition, table, period):
    """Whether a Content-Disposition names Table `table` at `period` ('YYYY-MM'), as A_prefYYYYMM or B_cityYYYYMM."""
    import urllib.parse

    name = urllib.parse.unquote(content_disposition or "")
    m = re.search(r'filename="[^"]*?([AB])_(?:pref|city)(\d{4})(\d{2})\.xlsx?"', name)
    return bool(m) and m.group(1) == table and f"{m.group(2)}-{m.group(3)}" == period


# ---- the fetch -----------------------------------------------------------------------------------
# An anchor's text, after html.unescape and NFKC: '<T> table ... (as at the end of month M of year YYYY)'.
LISTED = re.compile(r"([AB])\u8868.*?(\d{4})\u5e74(\d{1,2})\u6708\u672b\u6642\u70b9", re.S)
DOWNLOAD = re.compile(r"/servlet/servlet\.FileDownload\?file=[A-Za-z0-9]+")
FETCH_METHOD = "fit_area_tables --fetch"


def listed(markup, base=OFFICIAL_URL):
    """{(table, 'YYYY-MM'): url} of every Table A or B quarter-end workbook the page links. Table C never matches:
    the text must start with A or B and its table mark. Refused when one quarter's table is linked to two files."""
    import html
    import unicodedata
    import urllib.parse

    import lxml.html

    out = {}
    for a in lxml.html.fromstring(markup).iter("a"):
        url = urllib.parse.urljoin(base, a.get("href") or "")
        text = unicodedata.normalize("NFKC", html.unescape(a.text_content())).strip()
        m = LISTED.match(text)
        if not m or not DOWNLOAD.search(url) or not re.fullmatch(r"0?[369]|12", m.group(3)):
            continue
        key = (m.group(1), f"{m.group(2)}-{int(m.group(3)):02d}")
        if out.setdefault(key, url) != url:
            raise Refused(f"{key[0]} {key[1]} is linked to two files: {out[key]} and {url}")
    return out


def fetch(root, client=None, now=None):
    """Land every listed Table A or B workbook that data/fit_area_tables/<T>/ does not hold, each with its retrieval
    record, one request at a time through the polite client. A held file is never requested or overwritten. A body
    whose Content-Disposition names another table or month, or that is not a file, writes nothing. Returns
    (landed paths, refusals)."""
    import hashlib
    import pathlib

    if client is None:
        from dt.ingest.polite_http import PoliteClient

        client = PoliteClient()
    page, _ = client.get_page(OFFICIAL_URL)
    held = pinned_workbooks(pathlib.Path(root))
    landed, refused = [], []
    for (t, period), url in sorted(listed(page).items(), key=lambda kv: (kv[0][1], kv[0][0])):
        if (t, period) in held:
            continue
        path = pathlib.Path(root).joinpath("data", *RAW, t, f"{t}_{period}.xlsx")
        try:
            body, headers = client.get(url)
        except RuntimeError as e:
            refused.append(f"{path.name}: {e}")
            continue
        cd = headers.get("content-disposition")
        if not disposition_names(cd, t, period):
            refused.append(f"{path.name}: {url} sent {cd!r}, not {t} {period}; nothing written")
            continue
        record = {
            "table": t,
            "period": period,
            "url": url,
            "content_disposition": cd,
            "sha256": hashlib.sha256(body).hexdigest(),
            "size_bytes": len(body),
            "retrieved_at": (now or dt.datetime.now(dt.UTC)).isoformat(timespec="seconds"),
            "last_modified": headers.get("last-modified"),
            "etag": headers.get("etag"),
            "method": FETCH_METHOD,
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "xb") as fh:  # "x": a held file is never overwritten
            fh.write(body)
        with open(path.with_suffix(".json"), "x", encoding="utf-8") as fh:
            json.dump(record, fh, ensure_ascii=False, indent=2)
        landed.append(path)
    return landed, refused


def main(argv=None, client=None, root=None):
    """`--check` (the default) parses every pinned workbook, checks Table A against Table B per quarter and prints the
    discrepancies, with no database. `--fetch` first lands the workbooks the page lists and data/ lacks (fetch), and
    stops before any database write if one is refused. `--load` also writes, in an operator slot with
    ALLOW_DB_WRITE=1. A load resumes: a workbook that already has a success batch is skipped and reported, after
    resume_plan has checked that the table's rows are exactly those batches' rows."""
    import os
    import pathlib
    import sys

    argv = sys.argv[1:] if argv is None else argv
    if (
        "--load" in argv and os.environ.get("ALLOW_DB_WRITE") != "1"
    ):  # before anything is read or opened
        raise SystemExit("[fit-area] --load writes the database; set ALLOW_DB_WRITE=1 to mean it")
    checkout = pathlib.Path(__file__).resolve().parents[2]
    if str(checkout) not in sys.path:
        sys.path.insert(0, str(checkout))
    root = pathlib.Path(root) if root is not None else checkout
    from dt.ingest import flow_source_hash as fsh

    if "--fetch" in argv:
        landed, refused = fetch(root, client)
        for p in landed:
            print(f"[fit-area] landed {p.name} and its retrieval record")
        if refused:
            raise SystemExit("[fit-area] fetch refused, nothing loaded: " + "; ".join(refused))
    manifest = fsh.load_manifest(root)
    books = pinned_workbooks(root)
    if not books:
        raise SystemExit(f"[fit-area] no workbook under {root.joinpath('data', *RAW)}")
    unpinned = sorted(
        p.relative_to(root / "data").as_posix()
        for path in books.values()
        for p in (path, path.with_suffix(".json"))
        if p.relative_to(root / "data").as_posix() not in manifest
    )
    if unpinned:  # the manifest is the only voucher (SO-5): a landed file waits for a reviewed pin
        raise SystemExit(
            "[fit-area] nothing read or loaded: data/MANIFEST.yaml does not pin "
            + ", ".join(unpinned)
            + "; run `python governance/data_manifest.py --write` and merge the reviewed change"
        )
    parsed, skipped = {}, []
    for (t, period), path in sorted(books.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        sha = fsh.verified_sha256(path, root, manifest)  # refuses a file the manifest does not pin
        fsh.verified_sha256(path.with_suffix(".json"), root, manifest)
        published_name_matches(path, t, period)
        if path.suffix == ".xls":
            skipped.append(path.name)
            continue
        rows, found = parse(read_workbook(path), t)
        parsed[(t, period)] = (path, sha, rows, found)
    for period in sorted({p for _, p in parsed}):
        if ("A", period) in parsed and ("B", period) in parsed:
            n, found = check_a_against_b(parsed[("A", period)][2], parsed[("B", period)][2])
            parsed[("A", period)][3].extend(found)
    for (t, period), (_, _, rows, found) in sorted(
        parsed.items(), key=lambda kv: (kv[0][1], kv[0][0])
    ):
        print(f"[fit-area] {t} {period}: {len(rows)} rows, {len(found)} discrepancies within GROSS")
    print(f"[fit-area] {len(parsed)} workbooks read; not read (.xls): {skipped}")
    if "--load" not in argv:
        return 0
    import subprocess

    git = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--short", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    from dt import db
    from dt.db import lock
    from dt.ingest import flow_reload

    lock.acquire_for_process("fit_area_tables")
    if db.text("SELECT to_regclass(%s) IS NOT NULL", params=[TABLE]).strip() != "t":
        raise SystemExit(
            f"[fit-area] {TABLE} does not exist; it arrives with Platform's migration, never from this loader"
        )
    db.psql(
        ["-v", "ON_ERROR_STOP=1", "-q"],
        strict=True,
        input=catalogue_sql([p for _, p in parsed], len(parsed)).encode(),
        capture_output=True,
    )
    batches = [tuple(r.split("|")) for r in db.text(BATCHES_SQL).splitlines() if r.strip()]
    try:
        done, left = resume_plan(parsed, batches, db.text(COUNT_SQL).strip())
    except Refused as e:
        raise SystemExit(f"[fit-area] nothing loaded: {e}") from e
    for (t, period), bid in sorted(done.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        print(f"[fit-area] skipped, already loaded: {parsed[(t, period)][0].name} (batch {bid})")
    for b in batches:
        if b[1] != "success":
            print(f"[fit-area] batch {b[0]} is '{b[1]}' and holds no rows; left as it is")
    print(f"[fit-area] {len(done)} workbooks already loaded, {len(left)} to load")
    for t, period in left:
        path, sha, rows, found = parsed[(t, period)]
        if ("A", period) not in parsed:
            raise SystemExit(
                f"[fit-area] {path.name}: no readable Table A for {period}, so no prefecture list; nothing loaded after it"
            )
        prefs = prefectures(parsed[("A", period)][2])
        spec = {
            "table": t,
            "quarter": period,
            "rows": len(rows),
            "discrepancies": [list(d) for d in found],
        }
        # On stdin, not -c: a quarter's discrepancy list can pass Windows' 32,767-character command line (2026-10-29).
        out = db.psql(
            ["-v", "ON_ERROR_STOP=1", "-qtA"],
            strict=True,
            capture_output=True,
            input=db.bind(
                RAW_INGESTION_SQL,
                [
                    SOURCE_ID,
                    json.dumps(spec, ensure_ascii=False),
                    git,
                    path.name + " sha256=" + sha,
                ],
            ).encode(),
        ).stdout
        m = re.fullmatch(r"\s*(\d+)\s*", out.decode("utf-8", "replace"))
        if not m:
            raise SystemExit(
                f"[fit-area] {path.name}: the batch insert returned {out[:200]!r}, not one ingestion_id; nothing loaded after it"
            )
        bid = m.group(1)
        flow_reload.track_batch(
            db.text, bid
        )  # a batch that does not finish is marked 'failed' on the way out
        p = db.psql(
            ["-v", "ON_ERROR_STOP=1", "-q"],
            input=load_script(quarter_end(period), t, rows, prefs, path.name, sha, bid).encode(
                "utf-8"
            ),
            capture_output=True,
        )
        if p.returncode:
            raise SystemExit(
                f"[fit-area] {path.name} failed and was rolled back: "
                + p.stderr.decode("utf-8", "replace")[:600]
            )
        flow_reload.batch_succeeded(bid)
        print(f"[fit-area] batch {bid}: {path.name}, {len(rows)} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
