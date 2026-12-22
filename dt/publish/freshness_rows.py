"""Data freshness as key numbers and check results: docs/key_numbers.json `freshness.<UTILITY>.*`, and the rows `GET /v1/checks` serves (pgdt_check_results, daily).

Nothing is typed here. Per utility, five integers (pub.key_number holds numbers and booleans, so a date is a number YYYYMMDD):

    loaded_through_fy     the latest fiscal year the project holds flow rows for (public_data.input_coverage, read through the view, so Kyushu's
                          January-March rows land in the right year); left out when the view could not be read or the utility has no row, never written as a guess
    loaded_on             the date the rows of that year were last loaded (JST)
    published_through_fy  the latest fiscal year the utility's own page listed when the Control Plane read it, from the catalogue (`published_through()`)
    checked_on            the date that page was read by hand (the utility's own `checked`, else the record's)
    status                0 unknown, 1 ok, 2 neutral, 3 warn, 4 critical; one of the five integers EDGES gives, in the order it gives them

The status is one reading of the two columns the page shows apart (loaded by the project, published by the utility). It reconciles nothing the page does not: the page says a year
may be published and not loaded, and that is "neutral" here, never an error. EDGES holds every band edge with the reason for it; the Validator rules on it before any of these keys
is published (they are held back in dt/core/disclosure_rules.py until then). There is no age threshold on `checked_on`: the Lead ruled on 2026-10-20 that the page has none.

The statement it runs is one SELECT of public_data.input_coverage, as the default read-only role through dt.db. `rows()` is pure. The age of the load itself is dbt source
freshness on input_coverage (`pgdt_verify`, task source_freshness, daily); a new year on a utility's page is the release watcher's (`pgdt_release_check`).
"""

import datetime
import pathlib
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
# The one record of what each utility has published: the `published_through` meta of the flow source in the dbt catalogue (decision 0049, dataset definition).
CATALOGUE = ROOT / "dbt" / "models" / "sources.yml"
FLOW_SOURCE = ("public_data", "flow_estimation_input")
VIEW = "public_data.input_coverage"
SELECT = (  # VIEW spelled out: the statement is one literal, nothing is formatted into it
    "SELECT utility, fiscal_year, n_rows, n_devices, min_ts, max_ts, loaded_at "
    "FROM public_data.input_coverage ORDER BY utility, fiscal_year"
)
COLUMNS = ("utility", "fiscal_year", "n_rows", "n_devices", "min_ts", "max_ts", "loaded_at")
ESTIMATION_FY = 2024  # the estimate is of FY2024 (docs/key_numbers.json hours_fy2024); an earlier or a partial year under it is a defect, a later one is news
EDGE = datetime.timedelta(days=1)  # a year is whole within this of both its ends
FIELDS = ("loaded_through_fy", "loaded_on", "published_through_fy", "checked_on", "status")
UNKNOWN, OK, NEUTRAL, WARN, CRITICAL = 0, 1, 2, 3, 4

# Every band edge, in the order it is tried, with the reason for it. The first edge that applies sets the status. A change of an edge is the Validator's ruling, not a code change.
EDGES = (
    (
        UNKNOWN,
        "a record is missing or the two columns cannot be compared",
        "the view could not be read, the utility has no hand-checked record, or the project holds a year the last hand check did not list (the page is behind the load): "
        "no honest comparison exists, so the status says so and the page's own words stand",
    ),
    (
        CRITICAL,
        "there is no FY2024 row, or the FY2024 row is not whole, whatever later year is loaded",
        "the estimate is of FY2024 and is read against FY2024 itself: no FY2024 flow, or part of it, means the engine's input is not what the estimate says it is, and a later year loaded "
        "beside it does not repair that; the one case that is a defect",
    ),
    (
        WARN,
        "the latest loaded year is not whole, or the utility has published two or more years beyond it",
        "a later year half loaded would be read as complete if shown beside the others; two years of published flow not loaded is more than the usual area-by-area intake",
    ),
    (
        NEUTRAL,
        "the utility has published exactly one year beyond the latest loaded one",
        "the intake is by area and unscheduled, and the page says so (copy 'FY2025 load order'): a published year not yet loaded is the normal state, not a fault",
    ),
    (
        OK,
        "the latest loaded year is whole and is the latest the utility has published",
        "the year's span is whole (its first and last hour are within a day of both ends of the fiscal year), not every hour present: gaps inside are not checked, and the two columns agree",
    ),
)


def _parse_ts(v):
    """A datetime from the first 19 characters of a timestamp as the view or a JSON file gives it, or None (naive: the +09 suffix is dropped)."""
    t = str(v)[:19].replace("T", " ") if v not in (None, "") else ""
    for fmt, n in (("%Y-%m-%d %H:%M:%S", 19), ("%Y-%m-%d %H:%M", 16), ("%Y-%m-%d", 10)):
        try:
            return datetime.datetime.strptime(t[:n], fmt)
        except ValueError:
            continue
    return None


def is_whole(d, fy):
    """True when the first and last hour of the loaded row are within a day of both ends of the fiscal year; False when not or when the span cannot be read."""
    lo, hi = _parse_ts(d.get("min_ts")), _parse_ts(d.get("max_ts"))
    if lo is None or hi is None:
        return False
    start, end = datetime.datetime(fy, 4, 1, 0), datetime.datetime(fy + 1, 3, 31, 23)
    return lo <= start + EDGE and hi >= end - EDGE


def _yyyymmdd(value):
    """An integer YYYYMMDD from a date, a datetime or ISO text; ValueError when it is none of those."""
    if isinstance(value, datetime.datetime):
        value = value.date()
    if isinstance(value, datetime.date):
        return int(value.strftime("%Y%m%d"))
    text = str(value)[:10]
    return int(datetime.date.fromisoformat(text).strftime("%Y%m%d"))


def _record_date(value, where):
    """An ISO date (YYYY-MM-DD) given as text, or ValueError: a date of the record is never defaulted or coerced."""
    try:
        ok = isinstance(value, str) and datetime.date.fromisoformat(value).isoformat() == value
    except ValueError:
        ok = False
    if not ok:
        raise ValueError(f"{where}: `checked` must be a quoted date (YYYY-MM-DD), got {value!r}")
    return value


def published_through(catalogue=CATALOGUE):
    """(checked, {UTILITY: {"published_through": year[, "checked": date]}}) from `config.meta.published_through` of the flow source in `catalogue`
    (dbt/models/sources.yml), the one record of the latest fiscal year each utility's own page lists. It is a fact about the publisher's site, so it is
    declared there and never derived from the loaded rows. A missing source, block, date or year, a year that is not an integer, and a key the record
    does not define are refused, never filled in."""
    schema, table = FLOW_SOURCE
    where = f"{pathlib.Path(catalogue).name}, source {schema}.{table}"
    data = yaml.safe_load(pathlib.Path(catalogue).read_text(encoding="utf-8")) or {}
    found = [
        t
        for s in data.get("sources") or []
        if s.get("name") == schema
        for t in s.get("tables") or []
        if t.get("name") == table
    ]
    if len(found) != 1:
        raise ValueError(f"{where}: declared {len(found)} times, expected once")
    block = ((found[0].get("config") or {}).get("meta") or {}).get("published_through")
    if (
        not isinstance(block, dict)
        or set(block) != {"checked", "utilities"}
        or not block["utilities"]
    ):
        raise ValueError(
            f"{where}: `config.meta.published_through` must hold `checked` and a non-empty `utilities`, got {block!r}"
        )
    checked = _record_date(block["checked"], where)
    out = {}
    for u, info in block["utilities"].items():
        if (
            not isinstance(info, dict)
            or "fiscal_year" not in info
            or set(info) - {"fiscal_year", "checked"}
        ):
            raise ValueError(
                f"{where}, {u}: a utility holds `fiscal_year` and an optional `checked`, got {info!r}"
            )
        year = info["fiscal_year"]
        if type(year) is not int:
            raise ValueError(f"{where}, {u}: `fiscal_year` must be an integer, got {year!r}")
        out[u] = {"published_through": year}
        if "checked" in info:
            out[u]["checked"] = _record_date(info["checked"], f"{where}, {u}")
    return checked, out


def normalise(raw):
    """{(UTILITY, fiscal_year): row dict} from rows as dicts or as sequences in COLUMNS order; a row that cannot be keyed is dropped."""
    out = {}
    for r in raw:
        d = dict(zip(COLUMNS, r, strict=False)) if isinstance(r, (list, tuple)) else dict(r)
        try:
            out[(str(d["utility"]).upper(), int(d["fiscal_year"]))] = d
        except (KeyError, TypeError, ValueError):
            continue
    return out


def status_of(loaded_through, whole, published_through, estimation_whole=True):
    """(status, index of the edge that set it). `loaded_through` and `published_through` are None when that figure is missing. `whole` is whether the latest loaded year is whole.
    `estimation_whole` is the FY2024 row itself: True (whole), False (not whole) or None (no FY2024 row); it is read apart from the latest year, so a later year loaded does not
    stand in for it."""
    if published_through is None or (
        loaded_through is not None and loaded_through > published_through
    ):
        return UNKNOWN, 0
    if estimation_whole is not True:
        return CRITICAL, 1
    if loaded_through is None:
        return UNKNOWN, 0
    lag = published_through - loaded_through
    if not whole or lag >= 2:
        return WARN, 2
    if lag == 1:
        return NEUTRAL, 3
    return OK, 4


def rows(raw, published, checked):
    """{UTILITY: {field: int}} for every utility in `published`, from the coverage rows `raw` (None when the view could not be read). A field that cannot be stated is left out; the
    status is then 0 (view not read) or 4 (view read, no FY2024 row). Never a guess: loaded_* come from the view, published_* and checked_on from the catalogue's record."""
    got = normalise(raw) if raw is not None else {}
    out = {}
    for u in sorted(published):
        info = published[u]
        mine = sorted(fy for (name, fy) in got if name == u)
        top = mine[-1] if mine else None
        d = got.get((u, top)) if top is not None else None
        pub = info.get("published_through")
        row = {}
        if top is not None:
            row["loaded_through_fy"] = top
            stamp = _parse_ts(d.get("loaded_at"))
            if stamp is not None:
                row["loaded_on"] = _yyyymmdd(stamp)
        if pub is not None:
            row["published_through_fy"] = int(pub)
        row["checked_on"] = _yyyymmdd(info.get("checked", checked))
        est = got.get((u, ESTIMATION_FY))
        pubint = int(pub) if pub is not None else None
        if raw is None:
            row["status"] = UNKNOWN  # the view was not read: nothing to compare
        else:
            row["status"] = status_of(
                top,
                bool(d) and is_whole(d, top),
                pubint,
                None if est is None else is_whole(est, ESTIMATION_FY),
            )[0]
        out[u] = row
    return out


def fetch_rows():
    """The one SELECT, as the default read-only role. (rows, None), or (None, why) when the view cannot be read."""
    import sys

    sys.path.insert(0, str(ROOT))
    try:
        from dt import db

        raw = db.rows(SELECT)
    except Exception as e:
        return None, f"{VIEW} could not be read ({type(e).__name__}: {str(e)[-160:]})"
    if any(len(r) != len(COLUMNS) for r in raw if isinstance(r, (list, tuple))):
        return None, f"a row of {VIEW} does not have the columns {COLUMNS}"
    return raw, None


def load(catalogue=CATALOGUE):
    """The block for docs/key_numbers.json, and why the view was not read (or None). The caller decides what an unreadable view means for the file."""
    checked, published = published_through(catalogue)
    raw, why = fetch_rows()
    return rows(raw, published, checked), why


def main(argv=None):
    """`python dt/publish/freshness_rows.py --results-jsonl PATH [--run-id R]`: the freshness rows as check-result rows (dt/publish/check_result.py), one per utility, written to a
    JSON lines file that db/pub/load_check_results.py appends to the check-result table. Reads the database as the default read-only role and writes the one file; nothing else.
    It writes every row first, then names each `fail` row's area and detail on stderr and returns check_result.exit_code(): 1 when a row is `fail`, so the run is red."""
    import argparse

    from dt.publish import check_result

    ap = argparse.ArgumentParser(description=main.__doc__.split("\n")[0])
    ap.add_argument("--results-jsonl", required=True)
    ap.add_argument("--run-id", default=None)
    args = ap.parse_args(argv)
    block, why = load()
    if why:
        print(f"the view was not read: {why}")
    results = check_result.freshness_results(
        block, check_result.producer("freshness_rows"), args.run_id
    )
    pathlib.Path(args.results_jsonl).write_text(
        check_result.dumps(results), encoding="utf-8", newline="\n"
    )
    print(f"{len(results)} freshness rows written to {args.results_jsonl}")
    for row in results:
        if row["status"] == "fail":
            print(f"fail: {row['scope'].get('area')}: {row['detail']}", file=sys.stderr)
    return check_result.exit_code(results)


if __name__ == "__main__":
    raise SystemExit(main())
