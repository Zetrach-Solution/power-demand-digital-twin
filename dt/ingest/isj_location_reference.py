#!/usr/bin/env python3
"""Land and load MLIT's location reference information (block level) into public_data.isj_chomoku and public_data.isj_city: one representative point
per chome or oaza and one per municipality, the geocoder of dt/foundation/build_pv_com_mesh.py (method C).

Source: nlftp.mlit.go.jp/isj (PAGE), one zip per prefecture and edition, URL. An edition is named `<yy>.0a` and follows the calendar year; the first
one the project used is FIRST. The edition is read from the folder the files were landed in and is written in no code but FIRST, the edition landed
when nothing is held.

Editions. A complete edition is a folder FOLDER/<edition> holding the 47 zips <NN>000-<edition>.zip and retrieval.json (`editions`, `held`).

Landing (`--fetch`), which reads no database: the edition after the newest one held (FIRST with none) is fetched through dt/ingest/polite_http.py,
one zip at a time, into a hidden folder `.landing-*` of FOLDER, with retrieval.json beside them; the folder is then renamed FOLDER/<edition>. A refused
first file means the edition is not published yet: nothing lands and the task is green. A refusal after it removes the folder and the task is red, so
an edition is all 47 files or nothing. A held edition is never fetched again. Run by pgdt_load_fit_facilities as `isj_land`, before `isj`.

Parsing, each prefecture's CSV (cp932): columns 0 prefecture, 1 municipality, 2 oaza or chome, 8 latitude, 9 longitude; a row shorter than ten columns,
an unreadable coordinate or a point outside 20 < lat < 46 and 122 < lon < 154 is left out. A chome's point is the mean of its block points, a
municipality's the mean of all its block points, each rounded to six decimals, with the count n of the points averaged.

Check mode is the default: it parses the newest edition held, prints the counts and the edition the tables' rows hold, and writes nothing.
`--load` writes, and is refused without ALLOW_DB_WRITE=1, over the session's DSN. The load is dlt's, as the ingestion pilot's
(dt/ingest/national_holidays.py, decision 0059) and dt/ingest/ksj_railway.py's: both tables are replaced whole by dlt's insert-from-staging, its
staging copies staging.isj_chomoku and staging.isj_city, under a frozen schema contract, with no SQL of ours; each row carries the edition in its
column `edition`. Each table's rows of the load are then counted by dlt's load id against the parse. It skips when every row of both tables already
holds the newest edition held. The edition is a column and not the tables' comment because COMMENT ON TABLE needs the table's owner: the loader
holds only pgdt_ingest's grants (migrate_202612242200), whoever owns the tables. `main` is the entry point the DAG's tasks call; there is no script
guard.
"""

import argparse
import copy
import csv
import datetime as dt
import hashlib
import io
import json
import os
import pathlib
import re
import sys
import zipfile
from collections import defaultdict
from decimal import Decimal
from typing import TYPE_CHECKING

from dt import db as _db

if TYPE_CHECKING:  # dlt is imported where the load runs; the check and the fetch need none of it
    from dlt.common.schema.typing import TColumnSchema

ROOT = pathlib.Path(__file__).resolve().parents[2]
FOLDER = ROOT / "data" / "isj"
PAGE = "https://nlftp.mlit.go.jp/isj/"
URL = "https://nlftp.mlit.go.jp/isj/dls/data/{ed}/{pref:02d}000-{ed}.zip"
FIRST = "24.0a"
EDITION = re.compile(r"(\d{2})\.0a")
PREFECTURES = range(1, 48)
RETRIEVAL = "retrieval.json"
FETCH_METHOD = "isj_location_reference --fetch"
# ---- the load, through dlt: insert-from-staging, a frozen schema, migrate_202612242200 owns the DDL ------------------------------------
DATASET = "public_data"
STAGING_SCHEMA = "staging"
REPLACE_STRATEGY = "insert-from-staging"
# dlt's pipeline and schema name, as _dlt_version and _dlt_loads record them.
PIPELINE = "isj_location_reference"
TABLES = ("isj_chomoku", "isj_city")


def _col(name, data_type, nullable=False, precision=None) -> "TColumnSchema":
    """One of dlt's column hints, naming itself; a precision of 32 on bigint is PostgreSQL's integer."""
    c: TColumnSchema = {"name": name, "data_type": data_type, "nullable": nullable}
    if precision:
        c["precision"] = precision
    return c


def _columns(*cols):
    """{name: hint}, in the order given."""
    return {str(c["name"]): c for c in cols}


_PLACE = [_col("pref", "text"), _col("city", "text")]
_POINT = [_col("lat", "double"), _col("lon", "double"), _col("n", "bigint", precision=32)]
_TAIL = [_col("edition", "text"), _col("_dlt_load_id", "text"), _col("_dlt_id", "text")]
# The columns dlt writes to each table, in the migration's order; the last two are dlt's own (the load and the row).
COLUMNS: "dict[str, dict[str, TColumnSchema]]" = {
    "isj_chomoku": _columns(*_PLACE, _col("oaza", "text"), *_POINT, *_TAIL),
    "isj_city": _columns(*_PLACE, *_POINT, *_TAIL),
}
# Every relation the load touches: the two tables and their staging copies (migrate_202612242200), and dlt's own (migrate_202612152330).
DLT_RELATIONS = (
    f"{DATASET}._dlt_loads",
    f"{DATASET}._dlt_version",
    f"{DATASET}._dlt_pipeline_state",
    f"{STAGING_SCHEMA}._dlt_version",
)
TRUNCATED = tuple(f"{s}.{t}" for s in (DATASET, STAGING_SCHEMA) for t in TABLES)
RELATIONS = TRUNCATED + DLT_RELATIONS
# dlt reads and appends to every relation, and empties each table and its staging copy with TRUNCATE (insert-from-staging).
PRIVILEGES = [(r, p) for r in RELATIONS for p in ("SELECT", "INSERT")] + [
    (r, "TRUNCATE") for r in TRUNCATED
]
MISSING_SQL = "SELECT coalesce(string_agg(t, ', '), '') FROM unnest(%s::text[]) t WHERE to_regclass(t) IS NULL"
UNPRIVILEGED_SQL = (
    "SELECT coalesce(string_agg(t || ' ' || p, ', '), '') FROM unnest(%s::text[], %s::text[]) AS g(t, p) "
    "WHERE NOT has_table_privilege(t, p)"
)
# The rows each table holds from dlt load %(load)s.
LANDED_SQL = (
    "SELECT (SELECT count(*) FROM public_data.isj_chomoku WHERE _dlt_load_id = %(load)s), "
    "(SELECT count(*) FROM public_data.isj_city WHERE _dlt_load_id = %(load)s)"
)
# Each table's distinct editions, joined by commas: a row with no edition adds the empty one, and an empty table gives NULL.
STORED_SQL = (
    "SELECT (SELECT string_agg(DISTINCT coalesce(edition, ''), ',') FROM public_data.isj_chomoku), "
    "(SELECT string_agg(DISTINCT coalesce(edition, ''), ',') FROM public_data.isj_city)"
)


class Refused(ValueError):
    """An edition or a file the loader will not land or load; the message names it."""


def zip_name(ed: str, pref: int) -> str:
    return f"{pref:02d}000-{ed}.zip"


def _year(ed: str) -> int:
    m = EDITION.fullmatch(ed)
    if m is None:
        raise Refused(f"{ed!r} is not an edition <yy>.0a")
    return int(m.group(1))


def editions(folder: pathlib.Path = FOLDER) -> dict[str, pathlib.Path]:
    """{edition: its folder} of every complete edition held, oldest first."""
    folder = pathlib.Path(folder)
    found = [
        p
        for p in (folder.iterdir() if folder.is_dir() else ())
        if p.is_dir()
        and EDITION.fullmatch(p.name)
        and (p / RETRIEVAL).is_file()
        and all((p / zip_name(p.name, n)).is_file() for n in PREFECTURES)
    ]
    return {p.name: p for p in sorted(found, key=lambda p: _year(p.name))}


def held(folder: pathlib.Path = FOLDER) -> list[str]:
    """The complete editions held, oldest first."""
    return list(editions(folder))


def next_edition(folder: pathlib.Path = FOLDER) -> str:
    """The edition after the newest one held, or FIRST when none is."""
    have = held(folder)
    return f"{_year(have[-1]) + 1}.0a" if have else FIRST


def _point(v: list) -> tuple[Decimal, Decimal, int]:
    """The mean point and its count: (lat, lon, n), the coordinates rounded to six decimals."""
    return Decimal(f"{v[0] / v[2]:.6f}"), Decimal(f"{v[1] / v[2]:.6f}"), v[2]


def parse(raw: bytes) -> tuple[list[tuple], list[tuple]]:
    """(chome rows (pref, city, oaza, lat, lon, n), municipality rows (pref, city, lat, lon, n)) of one prefecture's zip."""
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names = [n for n in z.namelist() if n.lower().endswith(".csv")]
        if not names:
            raise Refused("the zip holds no CSV")
        text = z.read(names[0]).decode("cp932", "replace")
    chome: dict[tuple, list] = defaultdict(lambda: [0.0, 0.0, 0])
    city: dict[tuple, list] = defaultdict(lambda: [0.0, 0.0, 0])
    reader = csv.reader(io.StringIO(text))
    next(reader, None)
    for row in reader:
        if len(row) < 10:
            continue
        try:
            lat, lon = float(row[8]), float(row[9])
        except ValueError:
            continue
        if not (20 < lat < 46 and 122 < lon < 154):
            continue
        for agg, key in ((chome, (row[0], row[1], row[2])), (city, (row[0], row[1]))):
            a = agg[key]
            a[0] += lat
            a[1] += lon
            a[2] += 1
    return [(*k, *_point(v)) for k, v in chome.items()], [(*k, *_point(v)) for k, v in city.items()]


def read_edition(where: pathlib.Path, ed: str) -> tuple[list[tuple], list[tuple]]:
    """(chome rows, municipality rows) of the 47 zips of edition `ed` in folder `where`."""
    chome: list[tuple] = []
    city: list[tuple] = []
    for pref in PREFECTURES:
        c, m = parse((pathlib.Path(where) / zip_name(ed, pref)).read_bytes())
        chome += c
        city += m
    return chome, city


def stored_edition(found) -> str | None:
    """The one edition every row of both tables holds (STORED_SQL's two values), or None when a table is empty, a row holds none, or the
    tables' editions differ."""
    named = {e if e and EDITION.fullmatch(e) else None for e in found}
    return named.pop() if len(named) == 1 else None


def items(ed: str, chome: list[tuple], city: list[tuple]) -> dict[str, list[dict]]:
    """{table: the rows dlt loads}, each with the edition. Refused when the edition is not one, or a table would be empty."""
    _year(ed)
    if not chome or not city:
        raise Refused(f"edition {ed}: a table would be empty")
    data: dict[str, list[dict]] = {}
    for t, rows in zip(TABLES, (chome, city), strict=True):
        names = [c for c in COLUMNS[t] if not c.startswith("_dlt_")]
        data[t] = [dict(zip(names, (*map(_plain, r), ed), strict=True)) for r in rows]
    return data


def _plain(v):
    """A coordinate as the float dlt writes to a double column; any other value as it is."""
    return float(v) if isinstance(v, Decimal) else v


def destination_options():
    """As the pilot's: replace through a staging copy, in the scratch schema `staging`."""
    return {"replace_strategy": REPLACE_STRATEGY, "staging_dataset_name_layout": STAGING_SCHEMA}


def postgres_destination():
    """dlt's postgres destination over the session's DSN, built as the pilot builds it."""
    from dt.db import client
    from dt.ingest import national_holidays

    creds = national_holidays.postgres_credentials(client.dsn_fields())
    import dlt

    return dlt.destinations.postgres(
        credentials=creds, create_indexes=False, **destination_options()
    )


def schema():
    """dlt's schema with both tables already in it, complete: a frozen contract refuses a table new to the schema, and these are the migration's."""
    import dlt
    from dlt.common.schema.utils import new_table

    s = dlt.Schema(PIPELINE)
    for t in TABLES:
        s.update_table(
            new_table(
                t, write_disposition="replace", columns=list(copy.deepcopy(COLUMNS[t]).values())
            )
        )
    return s


def source(data):
    """The dlt source: one resource per table of `data` ({table: rows}), each replaced whole, under a frozen schema contract."""
    import dlt

    if set(data) != set(TABLES):
        raise Refused(f"the load needs both tables, got {sorted(data)}")

    @dlt.source(schema=schema(), schema_contract="freeze")  # the source's name is its schema's
    def isj_location_reference():
        return [
            dlt.resource(
                data[t],
                name=t,
                table_name=t,
                write_disposition="replace",
                columns=copy.deepcopy(COLUMNS[t]),
                schema_contract="freeze",
            )
            for t in TABLES
        ]

    return isj_location_reference()


def load(data, destination, pipelines_dir) -> str:
    """Load `data` ({table: rows}) through dlt and return dlt's load id; dlt's working state goes to `pipelines_dir`, telemetry is off. Any
    failure raises (dlt's PipelineStepFailed): each table is replaced all or nothing."""
    os.environ["RUNTIME__DLTHUB_TELEMETRY"] = "false"
    import dlt

    pipeline = dlt.pipeline(
        pipeline_name=PIPELINE,
        destination=destination,
        dataset_name=DATASET,
        pipelines_dir=str(pipelines_dir),
    )
    info = pipeline.run(source(data))
    info.raise_on_failed_jobs()
    (load_id,) = info.loads_ids
    return load_id


def preflight(query):
    """Stop before any write unless every relation of the load exists and the session's role holds PRIVILEGES on them (`query` is dt.db.text)."""
    missing = query(MISSING_SQL, params=[list(RELATIONS)]).strip()
    if missing:
        raise SystemExit(
            f"[isj] missing: {missing}; they arrive with Platform's migrations, never from this loader"
        )
    lacking = query(
        UNPRIVILEGED_SQL, params=[[r for r, _ in PRIVILEGES], [p for _, p in PRIVILEGES]]
    ).strip()
    if lacking:
        raise SystemExit(
            f"[isj] the session's role does not hold: {lacking}; a grant is Platform's, by migration"
        )


# ---- the fetch: landing, not loading -----------------------------------------------------------------------------------
def fetch(folder: pathlib.Path = FOLDER, client=None, now: dt.datetime | None = None):
    """Land the edition after the newest one held as FOLDER/<edition>; returns (the landed folder or None, what was done). Refused, leaving no
    folder behind, when a file after the first is refused."""
    import shutil
    import tempfile

    if client is None:
        from dt.ingest.polite_http import PoliteClient

        client = PoliteClient()
    now = now or dt.datetime.now(dt.UTC)
    folder = pathlib.Path(folder)
    ed = next_edition(folder)
    target = folder / ed
    if target.exists():
        raise Refused(f"{target}: exists but is not a complete edition; nothing overwritten")
    folder.mkdir(parents=True, exist_ok=True)
    landing = pathlib.Path(tempfile.mkdtemp(dir=folder, prefix=".landing-"))
    try:
        records = []
        for pref in PREFECTURES:
            url = URL.format(ed=ed, pref=pref)
            try:
                body, headers = client.get(url)
                if parse(body)[0] == []:
                    raise Refused("no chome point in it")
            except (RuntimeError, OSError, Refused, zipfile.BadZipFile) as e:
                if pref == PREFECTURES[0]:
                    shutil.rmtree(landing)
                    return None, f"edition {ed} is not published yet ({e}): nothing landed"
                raise Refused(f"edition {ed}, prefecture {pref:02d}: {e}") from None
            (landing / zip_name(ed, pref)).write_bytes(body)
            records.append(
                {
                    "prefecture": pref,
                    "url": url,
                    "sha256": hashlib.sha256(body).hexdigest(),
                    "size_bytes": len(body),
                    "last_modified": headers.get("last-modified"),
                    "etag": headers.get("etag"),
                }
            )
        with open(landing / RETRIEVAL, "x", encoding="utf-8") as fh:
            json.dump(
                {
                    "page": PAGE,
                    "method": FETCH_METHOD,
                    "edition": ed,
                    "retrieved_at": now.isoformat(timespec="seconds"),
                    "files": records,
                },
                fh,
                indent=2,
            )
        os.replace(landing, target)
    except BaseException:
        shutil.rmtree(landing, ignore_errors=True)
        raise
    return target, f"landed edition {ed}, 47 zips and {RETRIEVAL}, in {target}"


def main(argv=None):
    """The entry point the DAG's tasks call (pgdt_pins.call): `--fetch`, `--load`, or the check."""
    return run(argv)


def run(argv=None, folder: pathlib.Path = FOLDER, client=None, now=None) -> int:
    """`folder` is the editions', `client` and `now` the fetch's (the tests pass their own)."""
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    mode = p.add_mutually_exclusive_group()
    mode.add_argument(
        "--fetch",
        action="store_true",
        help="land the next edition when it is published; no database",
    )
    mode.add_argument(
        "--load", action="store_true", help="replace both tables (needs ALLOW_DB_WRITE=1)"
    )
    args = p.parse_args(argv)
    if args.fetch:
        try:
            _, said = fetch(folder, client, now)
        except Refused as e:
            print(f"[isj] refused {e}; nothing landed", file=sys.stderr)
            return 1
        print(f"[isj] {said}")
        return 0
    if args.load and os.environ.get("ALLOW_DB_WRITE") != "1":  # before anything is read
        raise SystemExit("[isj] --load writes the database; set ALLOW_DB_WRITE=1 to mean it")
    found = editions(folder)
    if not found:
        raise SystemExit(f"[isj] refused: no complete edition is held in {folder}")
    ed, where = list(found.items())[-1]
    stored = stored_edition(_db.rows(STORED_SQL)[0])
    if args.load and stored == ed:
        print(f"[isj] both tables already hold edition {ed}: nothing to load")
        return 0
    try:
        chome, city = read_edition(where, ed)
    except (Refused, zipfile.BadZipFile) as e:
        raise SystemExit(f"[isj] refused: edition {ed}: {e}") from None
    print(
        f"[isj] edition {ed}: {len(chome)} chome points, {len(city)} municipality points; the tables hold {stored or 'no named edition'}"
    )
    if not args.load:
        return 0
    import tempfile

    from dt.db import lock as _dblock

    try:
        data = items(ed, chome, city)
    except Refused as e:
        print(f"[isj] refused: {e}", file=sys.stderr)
        return 1
    # stops here, before any write, when the session has no DSN
    destination = postgres_destination()
    _dblock.acquire_for_process("isj_location_reference")  # held until the process exits
    preflight(_db.text)
    with tempfile.TemporaryDirectory(prefix="pgdt-dlt-") as work:
        try:
            load_id = load(data, destination, work)
        except Exception as e:  # dlt's PipelineStepFailed
            raise SystemExit(f"[isj] the load failed: {str(e)[:600]}") from e
    landed = [int(v) for v in _db.rows(LANDED_SQL, params={"load": load_id})[0]]
    if landed != [len(chome), len(city)]:
        raise SystemExit(
            f"[isj] dlt load {load_id}: landed {landed}, parsed {[len(chome), len(city)]}"
        )
    print(
        f"[isj] dlt load {load_id}: edition {ed}, {len(chome)} chome points, {len(city)} municipality points"
    )
    return 0
