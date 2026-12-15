"""Japan's national holidays from the Cabinet Office's published list, with the kind of each day.

Source: https://www8.cao.go.jp/chosei/shukujitsu/gaiyou.html, file `syukujitsu.csv`. The Cabinet Office's
site terms (https://www.cao.go.jp/notice/rule.html) apply the Public Data License 1.0, compatible with
CC BY 4.0: the source must be cited, and any processing stated. The `kind` column below is our
processing, and the catalogue row says so. The Validator labels the series observation (a calendar
fact), not an examiner statistic (2026-10-25).

The file, as profiled on 2026-10-25: cp932, CRLF, a two-column header (date, name) and one row per day,
1955-01-01 to 2027-11-23. A year is added each February. The names are the published Japanese names,
kept verbatim as data values.

What the file does not say. It names a national holiday by its name, but it labels two different
kinds of non-working day with the same label (the word for 'holiday', `SUBSTITUTE_OR_CITIZENS`). The Act on
National Holidays defines both:
  - a substitute holiday (Art. 3(2)): when a national holiday falls on a Sunday, the nearest
    following day that is not a national holiday is a holiday;
  - a citizens' holiday (Art. 3(3)): a day that falls between two national holidays.
`classify` derives which rule makes each such day a holiday, and refuses a day that neither explains.
Days made holidays by an act of their own (the imperial wedding and funeral ceremonies, the 2019
enthronement) are `special_by_act`. They count as holidays for the two rules, as the 2019 act says.

No engine reads this table. Whether a forecast or the typical-day summary uses it is the estimation
seat's decision; this module only states the calendar.
"""

import datetime as dt
import hashlib
import re

# The values below are the file's own Japanese text, written as escapes so that no literal CJK character is in the
# code (the language rule). In English, in order: the header 'national holiday or holiday: date, name'; the label
# 'holiday' that the file gives both a substitute holiday and a citizens' holiday; and the four names of days made
# holidays by their own act: 'the wedding ceremony', 'the funeral ceremony', 'the enthronement ceremony', and
# 'holiday (treated as a national holiday)', the 2019 enthronement-year days.
HEADER = "\u56fd\u6c11\u306e\u795d\u65e5\u30fb\u4f11\u65e5\u6708\u65e5,\u56fd\u6c11\u306e\u795d\u65e5\u30fb\u4f11\u65e5\u540d\u79f0"
ENCODING = "cp932"
SUBSTITUTE_OR_CITIZENS = "\u4f11\u65e5"
SPECIAL_BY_ACT = frozenset(
    {
        "\u7d50\u5a5a\u306e\u5100",
        "\u5927\u55aa\u306e\u793c",
        "\u5373\u4f4d\u793c\u6b63\u6bbf\u306e\u5100",
        "\u4f11\u65e5\uff08\u795d\u65e5\u6271\u3044\uff09",
    }
)
KINDS = ("national_holiday", "substitute_holiday", "citizens_holiday", "special_by_act")
_DATE = re.compile(r"^\d{4}/\d{1,2}/\d{1,2}$")


class Refused(ValueError):
    pass


def parse(raw):
    """[(date, name)] from the file's bytes, refused unless the file is exactly as profiled: the header,
    two fields per row, dates unique and strictly increasing."""
    try:
        text = raw.decode(ENCODING)
    except UnicodeDecodeError as e:
        raise Refused(f"not {ENCODING}: {e}") from e
    lines = text.splitlines()
    if not lines or lines[0].strip() != HEADER:
        raise Refused(f"unexpected header {lines[0] if lines else ''!r}")
    rows, last = [], None
    for n, line in enumerate(lines[1:], start=2):
        if not line.strip():
            continue
        fields = line.split(",")
        if len(fields) != 2 or not _DATE.match(fields[0]) or not fields[1].strip():
            raise Refused(f"line {n}: {line!r} is not a date and a name")
        day = dt.datetime.strptime(fields[0], "%Y/%m/%d").date()
        if last is not None and day <= last:
            raise Refused(f"line {n}: {day} does not follow {last}")
        rows.append((day, fields[1].strip()))
        last = day
    if not rows:
        raise Refused("no rows")
    return rows


def classify(rows):
    """[(date, name, kind)]. A named day is a national holiday, or special_by_act. A day labelled
    SUBSTITUTE_OR_CITIZENS is a substitute
    holiday when a national holiday on a Sunday is followed by an unbroken run of holidays up to it, or a
    citizens' holiday when the days before and after it are both holidays with a name of their own. Anything else
    is refused."""
    names = dict(rows)
    out = []
    for day, name in rows:
        if name in SPECIAL_BY_ACT:
            kind = "special_by_act"
        elif name != SUBSTITUTE_OR_CITIZENS:
            kind = "national_holiday"
        elif _is_substitute(day, names):
            kind = "substitute_holiday"
        elif _named(day - dt.timedelta(days=1), names) and _named(
            day + dt.timedelta(days=1), names
        ):
            kind = "citizens_holiday"
        else:
            raise Refused(
                f"{day} is labelled {SUBSTITUTE_OR_CITIZENS}, but neither Art. 3(2) nor 3(3) explains it"
            )
        out.append((day, name, kind))
    return out


def _named(day, names):
    """A holiday with a name of its own: a national holiday or a day made a holiday by its own act."""
    return day in names and names[day] != SUBSTITUTE_OR_CITIZENS


def _is_substitute(day, names):
    d = day - dt.timedelta(days=1)
    while d in names:
        if d.weekday() == 6 and _named(d, names):
            return True
        d -= dt.timedelta(days=1)
    return False


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


# ---- the load ------------------------------------------------------------------------------------
TABLE = "public_data.national_holiday"  # created by Platform's migration, never by this loader
RAW = (
    "calendar",
    "cabinet_office",
    "syukujitsu.csv",
)  # under data/, untracked, pinned in data/MANIFEST.yaml
SOURCE_ID = "cao_national_holidays"
OFFICIAL_URL = "https://www8.cao.go.jp/chosei/shukujitsu/gaiyou.html"
FILE_URL = "https://www8.cao.go.jp/chosei/shukujitsu/syukujitsu.csv"
LICENSE = (
    "Public Data License 1.0 (Digital Agency), compatible with CC BY 4.0; source: Cabinet Office, "
    "national holidays ("
    + OFFICIAL_URL
    + "); processed: the kind of each day derived from Art. 3(2) and 3(3)"
)


RAW_INGESTION_SQL = (
    "INSERT INTO metadata.raw_ingestion (source_id, target_schema, target_table, loader_script, git_commit, status, "
    "loaded_by, notes) VALUES (%s, 'public_data', 'national_holiday', 'dt/ingest/national_holidays.py', "
    "%s, 'partial', 'national_holidays', %s) RETURNING ingestion_id"
)


def catalogue_sql(period, n_bytes, retrieved):
    """The catalogue row; every value from outside the statement is bound (dt.db.bind), none quoted by hand."""
    from dt.db import bind

    return bind(
        """
INSERT INTO metadata.source_catalog(source_id, dataset_name, provider, tier, category, official_url, download_url, license,
  data_period, original_format, file_name, local_path, file_size_bytes, encoding, download_date, registered_by, notes)
VALUES(%s, 'National holidays', 'Cabinet Office', 'public', 'calendar', %s, %s, %s,
  %s, 'csv', %s, %s, %s, %s,
  %s, 'national_holidays', 'observation (calendar fact; Validator 2026-10-25); kind derived, not published')
ON CONFLICT (source_id) DO UPDATE SET download_url = EXCLUDED.download_url, license = EXCLUDED.license, data_period = EXCLUDED.data_period,
  file_size_bytes = EXCLUDED.file_size_bytes, download_date = EXCLUDED.download_date, notes = EXCLUDED.notes, registered_at = now();
""",
        [
            SOURCE_ID,
            OFFICIAL_URL,
            FILE_URL,
            LICENSE,
            period,
            RAW[-1],
            "data/" + "/".join(RAW),
            int(n_bytes),
            ENCODING,
            str(retrieved),
        ],
    )


def load_script(rows, sha, batch_id, table=TABLE, meta_schema="metadata"):
    """One transaction: the table replaced whole by `rows` (from classify), the batch marked successful with
    its row count, and a check that the count landed. A refusal anywhere rolls all of it back."""
    if not re.fullmatch(r"[a-z_]+\.[a-z_]+", table) or not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise Refused("table or sha256 is not plain")
    bad = [k for _, _, k in rows if k not in KINDS]
    if bad or not rows:
        raise Refused(f"no rows, or kinds outside {KINDS}: {sorted(set(bad))}")
    from dt.db import bind, sql
    from dt.ingest.flow_reload import plain_name

    b, n = int(batch_id), len(rows)
    values = ",\n".join(
        bind("  (%s, %s, %s, %s, %s, %s)", [d.isoformat(), name, k, SOURCE_ID, sha, b])
        for d, name, k in rows
    )
    names = {"table": plain_name(table), "batches": plain_name(f"{meta_schema}.raw_ingestion")}
    head = sql.SQL("""BEGIN;
DELETE FROM {table};
INSERT INTO {table} (holiday_date, name_ja, kind, source_id, source_sha256, load_batch_id) VALUES
""").format(**names)
    tail = sql.SQL(""";
DO $count$ BEGIN
  IF (SELECT count(*) FROM {table} WHERE load_batch_id = %(b)s) <> %(n)s THEN
    RAISE EXCEPTION %(message)s,
      (SELECT count(*) FROM {table} WHERE load_batch_id = %(b)s);
  END IF;
END $count$;
UPDATE {batches} SET rows_loaded = %(n)s, status = 'success' WHERE ingestion_id = %(b)s;
COMMIT;
""").format(**names)
    message = f"national holidays: % rows landed, {n} expected; rolled back"
    return bind(head) + values + bind(tail, {"b": b, "n": n, "message": message})


def main(argv=None):
    """`--check` (the default) parses and classifies the pinned file and prints the counts, with no database.
    `--load` also writes, in an operator slot with ALLOW_DB_WRITE=1."""
    import os
    import pathlib
    import sys

    argv = sys.argv[1:] if argv is None else argv
    if (
        "--load" in argv and os.environ.get("ALLOW_DB_WRITE") != "1"
    ):  # before anything is read or opened
        raise SystemExit("[holidays] --load writes the database; set ALLOW_DB_WRITE=1 to mean it")
    root = pathlib.Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))  # run as a script, not only with -m
    from dt.ingest import flow_source_hash as fsh

    path = root.joinpath("data", *RAW)
    sha = fsh.verified_sha256(
        path, root, fsh.load_manifest(root)
    )  # refuses a file the manifest does not pin
    raw = path.read_bytes()
    rows = classify(parse(raw))
    counts = {k: sum(1 for *_, kk in rows if kk == k) for k in KINDS}
    print(f"[holidays] {len(rows)} days {rows[0][0]} to {rows[-1][0]}; {counts}; sha256 {sha[:12]}")
    if "--load" not in argv:
        return 0
    import subprocess

    git = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--short", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    from dt import db
    from dt.db import lock

    lock.acquire_for_process("national_holidays")
    if db.text("SELECT to_regclass(%s) IS NOT NULL", params=[TABLE]).strip() != "t":
        raise SystemExit(
            f"[holidays] {TABLE} does not exist; it arrives with Platform's migration, never from this loader"
        )
    retrieved = retrieval_date(root)
    db.psql(
        ["-v", "ON_ERROR_STOP=1", "-q"],
        strict=True,
        input=catalogue_sql(f"{rows[0][0]} to {rows[-1][0]}", len(raw), retrieved).encode(),
        capture_output=True,
    )
    bid = re.search(
        r"\d+",
        db.text(RAW_INGESTION_SQL, params=[SOURCE_ID, git, "sha256=" + sha]),
    ).group(0)
    from dt.ingest import flow_reload

    flow_reload.track_batch(
        db.text, bid
    )  # a batch that does not finish is marked 'failed' on the way out
    p = db.psql(
        ["-v", "ON_ERROR_STOP=1", "-q"],
        input=load_script(rows, sha, bid).encode("utf-8"),
        capture_output=True,
    )
    if p.returncode:
        raise SystemExit(
            "[holidays] the load failed and was rolled back: "
            + p.stderr.decode("utf-8", "replace")[:600]
        )
    flow_reload.batch_succeeded(bid)
    print(f"[holidays] batch {bid}: {len(rows)} days loaded into {TABLE}")
    return 0


def retrieval_date(root):
    """The UTC date the pinned file was fetched, from data/calendar/cabinet_office/retrieval.json (written when it was
    fetched, and pinned beside it), or SystemExit: a file nobody recorded fetching has no provenance to load."""
    import json

    p = root.joinpath("data", *RAW[:-1], "retrieval.json")
    if not p.is_file():
        raise SystemExit(f"[holidays] no retrieval record at {p}")
    return json.loads(p.read_text(encoding="utf-8"))["retrieved_at"][:10]


if __name__ == "__main__":
    raise SystemExit(main())
