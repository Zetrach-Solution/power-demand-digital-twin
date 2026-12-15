"""JEPX day-ahead spot market summary: the system price and the nine area prices, per 30-minute slot.

Source: Japan Electric Power Exchange (JEPX), https://www.jepx.jp/electricpower/market-data/spot/, one file per fiscal
year, `spot_summary_<FY>.csv`, from the page's own download form. Terms: the site's conditions
(https://www.jepx.jp/disclaimer/, read 2026-10-27): copyright is JEPX's, use is permitted with the source stated, no
warranty is given, and the conditions may change without notice. Deep links other than to the top page are refused,
so a published page credits "Source: Japan Electric Power Exchange (JEPX)" and links only to https://www.jepx.jp/.

The file, as profiled on 2026-10-27 (FY2023 and FY2024): cp932, one header row and one row per delivery date and slot
number. The slot number runs 1-48, one per 30-minute slot of the delivery date in JST; slot 1 is 00:00-00:30. Nineteen
columns in a fixed order: the delivery date, the slot number, sell-bid volume, buy-bid volume and cleared volume (kWh), the
system price, nine area prices (yen/kWh), and four block-bid volumes (kWh). JEPX has no Okinawa area. Every day has its 48
slots, and no price is blank.

The table is long: one row per delivery date, slot and price area, area `system` holding the system price. The seven
volumes describe the whole market, so they are on the `system` row only and NULL on the area rows. Values are stored as
the file holds them. A price is a market observation, not a measurement of any grid quantity.

The `system` row is not any area's price. The system price and an area price can differ whether or not the nine area
prices are equal (2024-04-01 slot 38: system 15.00, every area 15.99). A consumer that needs an area's price reads
that area's row.

Named consumer: the estimation seat's battery value prototype (#251). No engine reads the table.
"""

import datetime as dt
import decimal
import hashlib
import re

# The file's own header, built from parts written as escapes so that no literal CJK character is in the code (the
# language rule). In English: delivery date, slot number, sell-bid volume, buy-bid volume and cleared volume (kWh),
# the system price (yen/kWh), the area price of each area in AREA_NAMES_JA order (yen/kWh), sell block bids, sell
# block cleared, buy block bids and buy block cleared (kWh). The area columns are named from AREA_NAMES_JA, so the
# order of AREAS is checked against the file's own header and cannot drift from it.
AREA_NAMES_JA = {
    "hokkaido": "\u5317\u6d77\u9053",
    "tohoku": "\u6771\u5317",
    "tokyo": "\u6771\u4eac",
    "chubu": "\u4e2d\u90e8",
    "hokuriku": "\u5317\u9678",
    "kansai": "\u95a2\u897f",
    "chugoku": "\u4e2d\u56fd",
    "shikoku": "\u56db\u56fd",
    "kyushu": "\u4e5d\u5dde",
}
_YEN = "(\u5186/kWh)"
HEADER = ",".join(
    (
        "\u53d7\u6e21\u65e5",
        "\u6642\u523b\u30b3\u30fc\u30c9",
        "\u58f2\u308a\u5165\u672d\u91cf(kWh)",
        "\u8cb7\u3044\u5165\u672d\u91cf(kWh)",
        "\u7d04\u5b9a\u7dcf\u91cf(kWh)",
        "\u30b7\u30b9\u30c6\u30e0\u30d7\u30e9\u30a4\u30b9(\u5186/kWh)",
        *(
            "\u30a8\u30ea\u30a2\u30d7\u30e9\u30a4\u30b9" + AREA_NAMES_JA[a] + _YEN
            for a in AREA_NAMES_JA
        ),
        "\u58f2\u308a\u30d6\u30ed\u30c3\u30af\u5165\u672d\u7dcf\u91cf(kWh)",
        "\u58f2\u308a\u30d6\u30ed\u30c3\u30af\u7d04\u5b9a\u7dcf\u91cf(kWh)",
        "\u8cb7\u3044\u30d6\u30ed\u30c3\u30af\u5165\u672d\u7dcf\u91cf(kWh)",
        "\u8cb7\u3044\u30d6\u30ed\u30c3\u30af\u7d04\u5b9a\u7dcf\u91cf(kWh)",
    )
)
ENCODING = "cp932"
SLOTS = 48
AREAS = ("system", *AREA_NAMES_JA)  # the price columns, in the file's order
VOLUMES = (
    "sell_bid_kwh",
    "buy_bid_kwh",
    "cleared_kwh",
    "block_sell_bid_kwh",
    "block_sell_cleared_kwh",
    "block_buy_bid_kwh",
    "block_buy_cleared_kwh",
)
_DATE = re.compile(r"^\d{4}/\d{2}/\d{2}$")
_PRICE = re.compile(r"^\d+(\.\d+)?$")
_VOLUME = re.compile(r"^\d+(\.\d+)?$")


class Refused(ValueError):
    pass


def fiscal_year(day):
    return day.year if day.month >= 4 else day.year - 1


def parse(raw, fy):
    """[(delivery_date, slot, prices, volumes)] from one fiscal year's file, prices a tuple over AREAS and volumes over
    VOLUMES, all as Decimal. Refused unless the file is exactly as profiled: the header, 19 fields, every day of fiscal
    year `fy` present with its slots 1-48 in order, each price a positive number and each volume a non-negative one."""
    try:
        text = raw.decode(ENCODING)
    except UnicodeDecodeError as e:
        raise Refused(f"not {ENCODING}: {e}") from e
    lines = text.splitlines()
    if not lines or lines[0].strip() != HEADER:
        raise Refused(f"unexpected header {lines[0][:60] if lines else ''!r}")
    rows = []
    for n, line in enumerate(lines[1:], start=2):
        if not line.strip():
            continue
        f = line.split(",")
        if len(f) != 19 or not _DATE.match(f[0]) or not f[1].isdigit():
            raise Refused(f"line {n}: not a date, a slot number and 17 values: {line[:80]!r}")
        prices, volumes = f[5:15], f[2:5] + f[15:19]
        if not all(_PRICE.match(v) for v in prices) or not all(_VOLUME.match(v) for v in volumes):
            raise Refused(f"line {n}: a price or a volume is blank or not a number: {line[:80]!r}")
        prices = tuple(decimal.Decimal(v) for v in prices)
        if min(prices) <= 0:
            raise Refused(f"line {n}: a price is not positive: {line[:80]!r}")
        rows.append(
            (
                dt.datetime.strptime(f[0], "%Y/%m/%d").date(),
                int(f[1]),
                prices,
                tuple(decimal.Decimal(v) for v in volumes),
            )
        )
    first, last = dt.date(fy, 4, 1), dt.date(fy + 1, 3, 31)
    expected = [
        (first + dt.timedelta(days=d), s)
        for d in range((last - first).days + 1)
        for s in range(1, SLOTS + 1)
    ]
    got = [(r[0], r[1]) for r in rows]
    if got != expected:
        bad = next(
            (i for i, (g, e) in enumerate(zip(got, expected, strict=False)) if g != e),
            min(len(got), len(expected)),
        )
        raise Refused(
            f"FY{fy}: {len(got)} slots where {len(expected)} are expected (every day 1-48 in order); "
            f"first difference at row {bad + 2}: {got[bad] if bad < len(got) else 'end of file'}"
        )
    return rows


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


# ---- the load ------------------------------------------------------------------------------------
TABLE = "public_data.jepx_spot"  # created by Platform's migration, never by this loader
RAW = ("jepx", "spot_summary")  # data/jepx/spot_summary/spot_summary_<FY>.csv, untracked, pinned
RETRIEVALS = "retrievals.jsonl"
SOURCE_ID = "jepx_spot_summary"
OFFICIAL_URL = "https://www.jepx.jp/electricpower/market-data/spot/"
DOWNLOAD_URL = (
    "https://www.jepx.jp/_download.php (POST dir=spot_summary, file=spot_summary_<FY>.csv)"
)
LICENSE = (
    "JEPX site conditions (https://www.jepx.jp/disclaimer/, read 2026-10-27): copyright JEPX; use permitted with the "
    "source stated; no warranty; may change without notice; deep links refused except to the top page. Source: Japan "
    "Electric Power Exchange (JEPX); processed: reshaped to one row per delivery date, slot and price area, values unchanged"
)
COLUMNS_SQL = (
    "delivery_date",
    "slot",
    "area",
    "price_yen_per_kwh",
    *VOLUMES,
    "source_file",
    "source_sha256",
    "load_batch_id",
)


NOTES = (
    "Market observation, not a measurement of any grid quantity. The system row is not any area's price; the two can "
    "differ whether or not the nine area prices are equal; a consumer reads the area's own row. Served pages that use "
    "these data state the source as Japan Electric Power Exchange (JEPX) and link only to the JEPX top page "
    "(https://www.jepx.jp/), as the site refuses deep links."
)


def catalogue_sql(years, n_files, retrieved):
    """The catalogue row, every value bound (dt.db.bind), none quoted by hand: a literal written into the SQL by hand once carried an apostrophe
    that would have ended its string at --load (Validator, Zetrach-Solution/power-grid-dt-history#932)."""
    years = sorted(years)
    values = (
        SOURCE_ID,
        "JEPX day-ahead spot market summary (system and area prices, 30-minute)",
        "Japan Electric Power Exchange (JEPX)",
        "public",
        "market_price",
        OFFICIAL_URL,
        DOWNLOAD_URL,
        LICENSE,
        f"FY{years[0]}-FY{years[-1]} ({years[0]}-04-01 to {years[-1] + 1}-03-31)",
        "csv",
        f"{n_files} files",
        "data/" + "/".join(RAW),
        ENCODING,
        retrieved,
        "jepx_spot",
        NOTES,
    )
    from dt.db import bind

    return bind(
        """
INSERT INTO metadata.source_catalog(source_id, dataset_name, provider, tier, category, official_url, download_url, license,
  data_period, original_format, file_name, local_path, encoding, download_date, registered_by, notes)
VALUES(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (source_id) DO UPDATE SET download_url = EXCLUDED.download_url, license = EXCLUDED.license, data_period = EXCLUDED.data_period,
  file_name = EXCLUDED.file_name, download_date = EXCLUDED.download_date, notes = EXCLUDED.notes, registered_at = now();
""",
        [str(v) for v in values],
    )


RAW_INGESTION_SQL = (
    "INSERT INTO metadata.raw_ingestion (source_id, target_schema, target_table, load_spec, loader_script, git_commit, "
    "status, loaded_by, notes) VALUES (%s, 'public_data', 'jepx_spot', %s::jsonb, "
    "'dt/ingest/jepx_spot.py', %s, 'partial', 'jepx_spot', %s) "
    "RETURNING ingestion_id;\n"
)
BATCHES_SQL = (
    "SELECT r.ingestion_id, r.status, r.notes, coalesce(r.rows_loaded, 0), "
    "(SELECT count(*) FROM public_data.jepx_spot f WHERE f.load_batch_id = r.ingestion_id) FROM metadata.raw_ingestion r "
    "WHERE r.loader_script = 'dt/ingest/jepx_spot.py' ORDER BY r.ingestion_id"
)
COUNT_SQL = "SELECT count(*) FROM public_data.jepx_spot"  # TABLE, written out (the proof test holds the two equal)


def long_rows(rows):
    """One tuple per delivery date, slot and area, in COLUMNS_SQL order up to the volumes; volumes on `system` only."""
    for day, slot, prices, volumes in rows:
        for area, price in zip(AREAS, prices, strict=False):
            yield (
                day.isoformat(),
                str(slot),
                area,
                str(price),
                *(str(v) if area == "system" else "" for v in volumes),
            )


def load_script(fy, rows, source_file, sha, batch_id, target=TABLE, meta_schema="metadata"):
    """One transaction for one fiscal year's file: that fiscal year's rows replaced by `rows` (from parse), a count
    check, the batch marked successful. A refusal anywhere rolls all of it back."""
    if not re.fullmatch(r"[a-z_]+\.[a-z_]+", target) or not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise Refused("target or sha256 is not plain")
    if (
        not rows
        or not re.fullmatch(r"spot_summary_\d{4}\.csv", source_file)
        or not isinstance(fy, int)
    ):
        raise Refused("no rows, or the file name or the fiscal year is not plain")
    from dt.db import bind, sql
    from dt.ingest.flow_reload import plain_name

    b = int(batch_id)
    lines = "\n".join(",".join((*r, source_file, sha, str(b))) for r in long_rows(rows))
    n = len(rows) * len(AREAS)
    names = {"target": plain_name(target), "batches": plain_name(f"{meta_schema}.raw_ingestion")}
    # The COPY data between the two halves is psql's, never parsed for placeholders.
    head = sql.SQL("""BEGIN;
DELETE FROM {target} WHERE delivery_date BETWEEN %(first)s AND %(last)s;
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
    first, last = f"{fy}-04-01", f"{fy + 1}-03-31"
    message = f"jepx spot: % rows landed, {n} expected; rolled back"
    return (
        bind(head, {"first": first, "last": last})
        + lines
        + "\n"
        + bind(tail, {"b": b, "n": n, "message": message})
    )


def resume_plan(files, batches, table_rows):
    """Which files are already loaded, so a run that stopped part-way loads none twice. `files` maps a file name to
    (sha256, rows landed when loaded); `batches` are this loader's raw_ingestion rows, (ingestion_id, status, notes,
    rows_loaded, rows_landed). Returns (done, left): done maps a file name to its success batch; left lists the rest in
    name order. Refused, before anything is written, when the table holds rows no success batch accounts for, a batch
    that did not succeed holds rows, a success batch's landed rows differ from its rows_loaded, or a success batch
    names a file that is not pinned and read here, with another sha256 or row count, or twice."""
    success = [b for b in batches if b[1] == "success"]
    stray = [b for b in batches if b[1] != "success" and int(b[4] or 0)]
    if stray:
        raise Refused(
            f"batches that did not succeed still hold rows: {[(b[0], b[1], b[4]) for b in stray]}"
        )
    accounted = sum(int(b[3] or 0) for b in success)
    if int(table_rows) != accounted:
        raise Refused(f"{TABLE} holds {table_rows} rows; success batches account for {accounted}")
    done = {}
    for bid, _, notes, loaded, landed in success:
        if int(loaded) != int(landed):
            raise Refused(f"batch {bid}: rows_loaded {loaded}, but {landed} rows carry it")
        m = re.fullmatch(r"(spot_summary_\d{4}\.csv) sha256=([0-9a-f]{64})", notes or "")
        if not m or m.group(1) not in files:
            raise Refused(f"batch {bid} names {notes!r}, not a file read in this run")
        if m.group(1) in done:
            raise Refused(f"{m.group(1)} has two success batches: {done[m.group(1)]} and {bid}")
        sha, n = files[m.group(1)]
        if m.group(2) != sha or int(loaded) != n:
            raise Refused(
                f"batch {bid} loaded {m.group(1)} with sha256 {m.group(2)[:12]} and {loaded} rows; "
                f"the pinned file is {sha[:12]} and gives {n}"
            )
        done[m.group(1)] = int(bid)
    return done, sorted(k for k in files if k not in done)


def pinned_files(root):
    """{fiscal year: path} for every data/jepx/spot_summary/spot_summary_<FY>.csv."""
    found = {}
    for p in sorted(root.joinpath("data", *RAW).glob("spot_summary_*.csv")):
        m = re.fullmatch(r"spot_summary_(\d{4})\.csv", p.name)
        if m:
            found[int(m.group(1))] = p
    return found


def retrieval_dates(root, shas):
    """{file name: UTC date fetched} from the pinned retrieval log, one record per file with its sha256; a file nobody
    recorded fetching, or one whose bytes differ from the record, has no provenance to load."""
    import json

    p = root.joinpath("data", *RAW, RETRIEVALS)
    recs = (
        [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
        if p.is_file()
        else []
    )
    out = {}
    for name, sha in shas.items():
        hits = [r for r in recs if r.get("saved_as") == name and r.get("status") == 200]
        if len(hits) != 1 or hits[0].get("sha256") != sha:
            raise Refused(
                f"{name}: the retrieval log has {len(hits)} record(s) for it, or one with another sha256"
            )
        out[name] = hits[0]["requested_at"][:10]
    return out


def main(argv=None):
    """`--check` (the default) parses every pinned file and prints its counts and price ranges, with no database.
    `--load` also writes, in an operator slot with ALLOW_DB_WRITE=1, resuming after any file already loaded."""
    import json
    import os
    import pathlib
    import sys

    argv = sys.argv[1:] if argv is None else argv
    if (
        "--load" in argv and os.environ.get("ALLOW_DB_WRITE") != "1"
    ):  # before anything is read or opened
        raise SystemExit("[jepx] --load writes the database; set ALLOW_DB_WRITE=1 to mean it")
    root = pathlib.Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from dt.ingest import flow_source_hash as fsh

    manifest = fsh.load_manifest(root)
    paths = pinned_files(root)
    if not paths:
        raise SystemExit(f"[jepx] no file under {root.joinpath('data', *RAW)}")
    fsh.verified_sha256(root.joinpath("data", *RAW, RETRIEVALS), root, manifest)
    parsed = {}
    for fy, path in paths.items():
        sha = fsh.verified_sha256(path, root, manifest)  # refuses a file the manifest does not pin
        rows = parse(path.read_bytes(), fy)
        parsed[path.name] = (fy, sha, rows)
        lo = [min(r[2][i] for r in rows) for i in range(len(AREAS))]
        hi = [max(r[2][i] for r in rows) for i in range(len(AREAS))]
        print(
            f"[jepx] FY{fy}: {len(rows)} slots, {len(rows) // SLOTS} days, {len(rows) * len(AREAS)} rows; "
            f"price {min(lo)}-{max(hi)} yen/kWh; sha256 {sha[:12]}"
        )
    dates = retrieval_dates(root, {k: v[1] for k, v in parsed.items()})
    if "--load" not in argv:
        return 0
    import subprocess

    git = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--short", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    from dt import db
    from dt.db import lock
    from dt.ingest import flow_reload

    lock.acquire_for_process("jepx_spot")
    if db.text("SELECT to_regclass(%s) IS NOT NULL", params=[TABLE]).strip() != "t":
        raise SystemExit(
            f"[jepx] {TABLE} does not exist; it arrives with Platform's migration, never from this loader"
        )
    years = sorted(v[0] for v in parsed.values())
    db.psql(
        ["-v", "ON_ERROR_STOP=1", "-q"],
        strict=True,
        capture_output=True,
        input=catalogue_sql(years, len(parsed), max(dates.values())).encode("utf-8"),
    )
    batches = [
        tuple(r.split("|"))
        for r in db.text(BATCHES_SQL).splitlines()
        if r.strip()
    ]
    try:
        done, left = resume_plan(
            {k: (v[1], len(v[2]) * len(AREAS)) for k, v in parsed.items()},
            batches,
            db.text(COUNT_SQL).strip(),
        )
    except Refused as e:
        raise SystemExit(f"[jepx] nothing loaded: {e}") from e
    for name, bid in sorted(done.items()):
        print(f"[jepx] skipped, already loaded: {name} (batch {bid})")
    for name in left:
        fy, sha, rows = parsed[name]
        spec = {
            "fiscal_year": fy,
            "slots": len(rows),
            "rows": len(rows) * len(AREAS),
            "retrieved": dates[name],
        }
        out = db.psql(
            ["-v", "ON_ERROR_STOP=1", "-qtA"],
            strict=True,
            capture_output=True,
            input=db.bind(
                RAW_INGESTION_SQL, [SOURCE_ID, json.dumps(spec), git, name + " sha256=" + sha]
            ).encode(),
        ).stdout
        m = re.fullmatch(r"\s*(\d+)\s*", out.decode("utf-8", "replace"))
        if not m:
            raise SystemExit(
                f"[jepx] {name}: the batch insert returned {out[:200]!r}, not one ingestion_id; nothing loaded after it"
            )
        bid = m.group(1)
        flow_reload.track_batch(
            db.text, bid
        )  # a batch that does not finish is marked 'failed' on the way out
        p = db.psql(
            ["-v", "ON_ERROR_STOP=1", "-q"],
            input=load_script(fy, rows, name, sha, bid).encode("utf-8"),
            capture_output=True,
        )
        if p.returncode:
            raise SystemExit(
                f"[jepx] {name} failed and was rolled back: "
                + p.stderr.decode("utf-8", "replace")[:600]
            )
        flow_reload.batch_succeeded(bid)
        print(f"[jepx] batch {bid}: {name}, {len(rows) * len(AREAS)} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
