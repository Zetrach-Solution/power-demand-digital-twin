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

Check mode is the default: it parses the newest edition held, prints the counts and the edition the tables' comments name, and writes nothing.
`--load` writes, and is refused without ALLOW_DB_WRITE=1: the rows go by COPY into the staging copies staging.isj_chomoku and staging.isj_city,
their counts are checked against the parse, and then one command (`swap_sql`), one transaction, deletes both tables' rows, inserts the staged ones
and sets both comments, bound, to name the edition. It skips when both comments already name the newest edition held. `main` is the entry point
the DAG's tasks call; there is no script guard.
"""

import argparse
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

from dt import db as _db

ROOT = pathlib.Path(__file__).resolve().parents[2]
FOLDER = ROOT / "data" / "isj"
PAGE = "https://nlftp.mlit.go.jp/isj/"
URL = "https://nlftp.mlit.go.jp/isj/dls/data/{ed}/{pref:02d}000-{ed}.zip"
FIRST = "24.0a"
EDITION = re.compile(r"(\d{2})\.0a")
PREFECTURES = range(1, 48)
RETRIEVAL = "retrieval.json"
FETCH_METHOD = "isj_location_reference --fetch"
TABLES = ("public_data.isj_chomoku", "public_data.isj_city")
# The staging copies the rows are copied into (COPY data, never SQL text), then the swap: one command, so one transaction (dt.db.execute sends
# it as one simple query) that deletes both tables' rows, inserts the staged ones and sets both comments, each comment a bound value.
STAGED = (
    "staging.isj_chomoku(pref,city,oaza,lat,lon,n)",
    "staging.isj_city(pref,city,lat,lon,n)",
)
TRUNCATE_SQL = "TRUNCATE staging.isj_chomoku, staging.isj_city"
STAGED_SQL = (
    "SELECT (SELECT count(*) FROM staging.isj_chomoku), (SELECT count(*) FROM staging.isj_city)"
)
SWAP_SQL = (
    "DELETE FROM public_data.isj_chomoku; DELETE FROM public_data.isj_city; "
    "INSERT INTO public_data.isj_chomoku(pref,city,oaza,lat,lon,n) SELECT pref,city,oaza,lat,lon,n FROM staging.isj_chomoku; "
    "INSERT INTO public_data.isj_city(pref,city,lat,lon,n) SELECT pref,city,lat,lon,n FROM staging.isj_city; "
    "COMMENT ON TABLE public_data.isj_chomoku IS %s; COMMENT ON TABLE public_data.isj_city IS %s; "
    "TRUNCATE staging.isj_chomoku, staging.isj_city"
)
WHAT = {
    "public_data.isj_chomoku": "one representative point per chome or oaza, the mean of its block points",
    "public_data.isj_city": "one representative point per municipality, the mean of its block points",
}
NAMED = re.compile(r"edition (\d{2}\.0a)\b")
STORED_SQL = (
    "SELECT coalesce(obj_description('public_data.isj_chomoku'::regclass, 'pg_class'), ''), "
    "coalesce(obj_description('public_data.isj_city'::regclass, 'pg_class'), '')"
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


def comment(table: str, ed: str) -> str:
    return (
        f"MLIT location reference information, edition {ed}: {WHAT[table]}. "
        "Loaded by dt/ingest/isj_location_reference.py (pgdt_load_fit_facilities, task isj)."
    )


def stored_edition(comments) -> str | None:
    """The edition both tables' comments name, or None when either names none or they differ."""
    named = {m.group(1) if (m := NAMED.search(c or "")) else None for c in comments}
    return named.pop() if len(named) == 1 else None


def swap_sql(ed: str) -> str:
    """The swap, the one command that changes the two tables: one transaction, both comments bound."""
    return _db.bind(SWAP_SQL, [comment(t, ed) for t in TABLES])


def load(ed: str, chome: list[tuple], city: list[tuple], db=_db) -> None:
    """The full refresh: the staging copies emptied and filled by COPY, their counts checked against the parse, then the swap. Refused, with
    the published tables untouched, when a count differs; a failed statement stops the process (dt.db)."""
    import tempfile

    db.execute(TRUNCATE_SQL)
    with tempfile.TemporaryDirectory() as tmp:
        for target, rows in zip(STAGED, (chome, city), strict=True):
            path = pathlib.Path(tmp) / "rows.csv"
            with open(path, "w", encoding="utf-8", newline="") as fh:
                csv.writer(fh).writerows(rows)
            db.copy_from_csv(target, path)
    staged = [int(v) for v in db.rows(STAGED_SQL)[0]]
    if staged != [len(chome), len(city)]:
        raise Refused(f"staged {staged} rows, parsed {[len(chome), len(city)]}; nothing swapped")
    db.execute(swap_sql(ed))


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
    from dt.db import lock as _dblock

    _dblock.acquire_for_process("isj_location_reference")  # held until the process exits
    try:
        load(ed, chome, city)
    except Refused as e:
        print(f"[isj] refused: {e}", file=sys.stderr)
        return 1
    print(f"[isj] loaded edition {ed}: {len(chome)} chome points, {len(city)} municipality points")
    return 0
