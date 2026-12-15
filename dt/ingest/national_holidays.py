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

import copy
import datetime as dt
import hashlib
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # dlt is imported where the load runs; --check needs none of it
    from dlt.common.schema.typing import TColumnSchema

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


# ---- the load, through dlt -----------------------------------------------------------------------
# The ingestion pilot (#1173, decision 0059): dlt writes the rows, with no SQL of ours. Its resource yields the classified rows; the
# write is `replace` by the strategy insert-from-staging, so the rows go to a staging copy of the table first and the table itself is
# emptied and filled from it in one statement batch, all or nothing. The schema contract is frozen: dlt adds no table and no column and
# changes no type; migrate_042 and migrate_202612152330 own the DDL. dlt's staging copy is in the project's scratch schema `staging`
# (layering.yaml), where its two tables were created by the migration too.
TABLE = "public_data.national_holiday"  # created by Platform's migration, never by this loader
DATASET, TABLE_NAME = TABLE.split(".")
STAGING_SCHEMA = "staging"
REPLACE_STRATEGY = "insert-from-staging"
PIPELINE = "national_holidays"  # dlt's pipeline name and the name of its schema, as _dlt_version and _dlt_loads record them
# Every relation the load touches; migrate_202612152330 creates all but the first, so the loader's role creates nothing.
RELATIONS = (
    TABLE,
    f"{DATASET}._dlt_loads",
    f"{DATASET}._dlt_version",
    f"{DATASET}._dlt_pipeline_state",
    f"{STAGING_SCHEMA}.{TABLE_NAME}",
    f"{STAGING_SCHEMA}._dlt_version",
)
# What the loader's role must hold on each, checked before any write: dlt reads and appends to all of them, and empties the table and its staging
# copy with TRUNCATE (insert-from-staging). The grant of TRUNCATE on the table is not migrate_202612152330's, which refuses to run without it.
TRUNCATED = (TABLE, f"{STAGING_SCHEMA}.{TABLE_NAME}")
PRIVILEGES = [(r, p) for r in RELATIONS for p in ("SELECT", "INSERT")]
PRIVILEGES += [(r, "TRUNCATE") for r in TRUNCATED]
# The columns dlt writes, with the types migrate_042 gave them. loaded_at is not here: the table's default fills it. The last two are
# dlt's own row columns (the load and the row), added by migrate_202612152330. Typed as dlt's column hints, each naming itself, so that
# the resource and the schema take them as they are.
COLUMNS: "dict[str, TColumnSchema]" = {
    "holiday_date": {"name": "holiday_date", "data_type": "date", "nullable": False},
    "name_ja": {"name": "name_ja", "data_type": "text", "nullable": False},
    "kind": {
        "name": "kind",
        "data_type": "text",
        "nullable": False,
        "description": "one of " + ", ".join(KINDS) + " (the table's CHECK)",
    },
    "source_id": {"name": "source_id", "data_type": "text", "nullable": False},
    "source_sha256": {"name": "source_sha256", "data_type": "text", "nullable": False},
    "load_batch_id": {"name": "load_batch_id", "data_type": "bigint", "nullable": False},
    "_dlt_load_id": {"name": "_dlt_load_id", "data_type": "text", "nullable": False},
    "_dlt_id": {"name": "_dlt_id", "data_type": "text", "nullable": False},
}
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
MISSING_SQL = "SELECT coalesce(string_agg(t, ', '), '') FROM unnest(%s::text[]) t WHERE to_regclass(t) IS NULL"
UNPRIVILEGED_SQL = (
    "SELECT coalesce(string_agg(t || ' ' || p, ', '), '') FROM unnest(%s::text[], %s::text[]) AS g(t, p) "
    "WHERE NOT has_table_privilege(t, p)"
)
LANDED_SQL = "SELECT count(*) FROM public_data.national_holiday WHERE _dlt_load_id = %s"
BATCH_DONE_SQL = (
    "UPDATE metadata.raw_ingestion SET rows_loaded = %s, status = 'success', notes = notes || ' ' || %s "
    "WHERE ingestion_id = %s"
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


def items(rows, sha, batch_id):
    """The rows dlt loads, one dict per day: classify's (date, name, kind) with the file's sha256, the source and the batch. Refused
    unless there are rows, every kind is one of KINDS and the sha256 is plain."""
    if not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise Refused("sha256 is not plain")
    bad = [k for _, _, k in rows if k not in KINDS]
    if bad or not rows:
        raise Refused(f"no rows, or kinds outside {KINDS}: {sorted(set(bad))}")
    b = int(batch_id)
    return [
        {
            "holiday_date": d,
            "name_ja": name,
            "kind": k,
            "source_id": SOURCE_ID,
            "source_sha256": sha,
            "load_batch_id": b,
        }
        for d, name, k in rows
    ]


def destination_options():
    """What every destination of this load is configured with: replace through a staging copy, and the staging copy in the scratch
    schema `staging` (a layout with no placeholder is the staging dataset's whole name)."""
    return {"replace_strategy": REPLACE_STRATEGY, "staging_dataset_name_layout": STAGING_SCHEMA}


def postgres_credentials(fields):
    """dlt's postgres credentials from libpq's fields of the session's DSN (dt.db.client.dsn_fields). The fields dlt names itself are
    mapped; any other (sslmode, connect_timeout, ...) goes in `query`, which dlt hands back to libpq. No DSN (dt/db's container
    route, which has no network address): stop, since dlt connects over the network."""
    if not fields:
        raise SystemExit(
            "[holidays] --load writes through dlt's postgres destination, which needs the session's DSN (DT_DSN, or a role's DSN file); "
            "dt/db's container route has none"
        )
    named = {"dbname": "database", "user": "username", "password": "password", "host": "host"}
    missing = [k for k in ("dbname", "user", "host") if not fields.get(k)]
    if missing:
        raise SystemExit(f"[holidays] the session's DSN names no {', '.join(missing)}")
    creds = {dlt_name: fields[k] for k, dlt_name in named.items() if fields.get(k)}
    if fields.get("port"):
        creds["port"] = int(fields["port"])
    query = {k: v for k, v in fields.items() if k not in named and k != "port"}
    if query:
        creds["query"] = query
    return creds


def postgres_destination():
    """dlt's postgres destination, connected as dt/db resolves the session's connection; no secrets.toml or config.toml is read."""
    from dt.db import client

    creds = postgres_credentials(client.dsn_fields())
    import dlt

    return dlt.destinations.postgres(
        credentials=creds, create_indexes=False, **destination_options()
    )


def resource(data):
    """The one dlt resource: `data` (from items()) into TABLE_NAME, replaced whole, under a frozen schema contract."""
    import dlt

    return dlt.resource(
        data,
        name=TABLE_NAME,
        table_name=TABLE_NAME,
        write_disposition="replace",
        columns=copy.deepcopy(COLUMNS),
        schema_contract="freeze",
    )


def schema():
    """dlt's schema with the table already in it, complete: a frozen contract refuses a table that is new to the schema, and this one
    is not new, it is migrate_042's."""
    import dlt
    from dlt.common.schema.utils import new_table

    s = dlt.Schema(PIPELINE)
    s.update_table(
        new_table(
            TABLE_NAME,
            write_disposition="replace",
            columns=list(copy.deepcopy(COLUMNS).values()),
        )
    )
    return s


def run(data, destination, pipelines_dir):
    """Load `data` (items()) into TABLE at `destination` through dlt, and return dlt's load id. dlt's local working state goes to
    `pipelines_dir` (a throwaway directory: dlt keeps its state in the destination, _dlt_pipeline_state). dlt's anonymous usage
    telemetry is off. Any failure raises (dlt's PipelineStepFailed); the staging copy is then all that was written."""
    import os

    os.environ["RUNTIME__DLTHUB_TELEMETRY"] = "false"
    import dlt

    pipeline = dlt.pipeline(
        pipeline_name=PIPELINE,
        destination=destination,
        dataset_name=DATASET,
        pipelines_dir=str(pipelines_dir),
    )
    info = pipeline.run(resource(data), schema=schema())
    info.raise_on_failed_jobs()
    (load_id,) = info.loads_ids
    return load_id


def preflight(query):
    """Stop before any write unless every relation of the load exists and the session's role holds PRIVILEGES on them. `query` is
    dt.db.text. Without TRUNCATE on the table, dlt would fail only at its copy from staging, after the catalogue and batch rows, its
    staging copy and its state were written."""
    missing = query(MISSING_SQL, params=[list(RELATIONS)]).strip()
    if missing:
        raise SystemExit(
            f"[holidays] missing: {missing}; they arrive with Platform's migrations (migrate_042, migrate_202612152330), never from this loader"
        )
    relations = [r for r, _ in PRIVILEGES]
    privileges = [p for _, p in PRIVILEGES]
    lacking = query(UNPRIVILEGED_SQL, params=[relations, privileges]).strip()
    if lacking:
        raise SystemExit(
            f"[holidays] the session's role does not hold: {lacking}; dlt's load runs them, and a grant is Platform's, by migration"
        )


def main(argv=None):
    """`--check` (the default) parses and classifies the pinned file and prints the counts, with no database.
    `--load` also writes, in an operator slot with ALLOW_DB_WRITE=1, over the session's DSN."""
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
    import tempfile

    destination = (
        postgres_destination()
    )  # stops here, before any write, when the session has no DSN
    git = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--short", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    from dt import db
    from dt.db import lock

    lock.acquire_for_process("national_holidays")
    preflight(db.text)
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
    with tempfile.TemporaryDirectory(prefix="pgdt-dlt-") as work:
        try:
            load_id = run(items(rows, sha, bid), destination, work)
        except Exception as e:  # dlt's PipelineStepFailed, or a refusal of items()
            raise SystemExit(f"[holidays] the load failed: {str(e)[:600]}") from e
    landed = db.text(LANDED_SQL, params=[load_id]).strip()
    if landed != str(len(rows)):
        raise SystemExit(
            f"[holidays] dlt load {load_id}: {landed} rows landed, {len(rows)} expected"
        )
    db.execute(BATCH_DONE_SQL, params=[len(rows), "dlt_load_id=" + load_id, int(bid)])
    flow_reload.batch_succeeded(bid)
    print(f"[holidays] batch {bid}, dlt load {load_id}: {len(rows)} days loaded into {TABLE}")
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
