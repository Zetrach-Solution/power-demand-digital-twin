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

`--report-sources <sources.json>` (#1816) is that task's second step: it reports each errored partition of dbt's result file to the metrics store as one gauge,
`pgdt.source_stale.<source>.<table>.<utility>.<period>`, which conf/observability/statsd-mapping.yml maps and the rule PgdtSourceStale turns into one issue per source.
dbt stays the judge; `report()` only names the partitions behind its verdict (see its docstring).

`--report-warnings <run_results.json> --dag <id>` (#2019) does the same for a DAG's dbt tests: each `warn` result is one gauge,
`pgdt.dbt_test_warned.<dag_id>.<test>`, which the rule PgdtDbtTestWarned turns into one issue per DAG (`report_warnings()`).
"""

import datetime
import json
import os
import pathlib
import re
import sys
import zoneinfo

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


def rows(raw, published, checked, fiscal_year):
    """{UTILITY: {field: int}} for every utility in `published`, from the coverage rows `raw` (None when the view could not be read). A field that cannot be stated is left out; the
    status is then 0 (view not read) or 4 (view read, no row of `fiscal_year`, the estimate's year: an earlier or a partial year under it is a defect, a later one is news).
    Never a guess: loaded_* come from the view, published_* and checked_on from the catalogue's record."""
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
        est = got.get((u, fiscal_year))
        pubint = int(pub) if pub is not None else None
        if raw is None:
            row["status"] = UNKNOWN  # the view was not read: nothing to compare
        else:
            row["status"] = status_of(
                top,
                bool(d) and is_whole(d, top),
                pubint,
                None if est is None else is_whole(est, fiscal_year),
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


def load(fiscal_year, catalogue=CATALOGUE):
    """The block of the year's key numbers, and why the view was not read (or None). The caller decides what an unreadable view means for the file."""
    checked, published = published_through(catalogue)
    raw, why = fetch_rows()
    return rows(raw, published, checked, fiscal_year), why


# ---- the per-partition report of dbt source freshness (#1816) ------------------------------------------------------------------------------------------
# The two files that declare dbt's sources, each freshness block among them (the rule is at the top of sources_inputs.yml), and dbt's own connection settings.
SOURCE_FILES = (
    ROOT / "dbt" / "models" / "sources.yml",
    ROOT / "dbt" / "models" / "sources_inputs.yml",
)
DBT_PROJECT = ROOT / "dbt" / "dbt_project.yml"
DBT_PROFILES = ROOT / "dbt" / "profiles.yml"
# The zone the completeness queries end their periods in, and a monthly query's shape (the rule's); any other is yearly.
JST = zoneinfo.ZoneInfo("Asia/Tokyo")
MONTHLY = "date_trunc('month'"
# The file is written by the same task's dbt run, limited to 10 minutes: an older one is an earlier run's.
STALE_AFTER = datetime.timedelta(hours=1)
# source, table, utility, period: statsd-mapping.yml's pgdt_source_stale. Each part matches LABEL, so no StatsD separator (. : |) reaches the exporter's glob.
GAUGE = "pgdt.source_stale.{}.{}.{}.{}"
LABEL = re.compile(r"[A-Za-z0-9_-]+")


class ReportError(Exception):
    """A pipeline fault, never a data verdict: the task is red."""


def source_blocks(files=SOURCE_FILES):
    """{(source, table): (the table's declaration, (schema, identifier))} for every source table the dbt catalogue's files declare."""
    out = {}
    for f in files:
        for s in (yaml.safe_load(pathlib.Path(f).read_text(encoding="utf-8")) or {}).get(
            "sources"
        ) or []:
            for t in s.get("tables") or []:
                out[(s["name"], t["name"])] = (
                    t,
                    (s.get("schema", s["name"]), t.get("identifier", t["name"])),
                )
    return out


def area_query(query):
    """A completeness block's `loaded_at_query` per area: `utility,` prepended to its select list and `newest` where it says `min(newest)`, so each row is
    one area and the end of the period after that area's newest. Nothing is typed: the block's own text, whitespace collapsed. `{{ this }}` stays for the
    caller to bind as an identifier. ValueError when the query is not of the rule's shape (one select over {{ this }}, one min(newest) in its select list)."""
    text = " ".join(str(query).split())
    head, sep, rest = text.partition(" from ")
    if (
        not head.startswith("select ")
        or head.count("min(newest)") != 1
        or text.count("{{ this }}") != 1
        or not sep
    ):
        raise ValueError(f"not a completeness query of the rule's shape: {text!r}")
    return "select utility, " + head[len("select ") :].replace("min(newest)", "newest") + sep + rest


def first_missing(end, monthly):
    """The first period missing in an area, from the end of the period after its newest (the per-area query's value): `<YYYY-MM>` for a monthly block,
    `FY<N>` for a yearly one. The period after the newest is the first missing one, and it ended at `end`."""
    end = end.astimezone(JST)
    if monthly:
        year, month = (end.year, end.month - 1) if end.month > 1 else (end.year - 1, 12)
        return f"{year:04d}-{month:02d}"
    return f"FY{end.year - 1}"


def _limit(block):
    """The block's `error_after` as a duration (count and period, as dbt reads it)."""
    after = block["freshness"]["error_after"]
    return datetime.timedelta(**{f"{after['period']}s": after["count"]})


def _aware(text, what):
    """An aware datetime from ISO text, or ReportError."""
    try:
        stamp = datetime.datetime.fromisoformat(str(text))
    except ValueError:
        stamp = None
    if stamp is None or stamp.tzinfo is None:
        raise ReportError(f"{what}: {text!r} is not a timestamp with a time zone")
    return stamp


def stale_partitions(results, blocks, read, now):
    """(gauges, faults) for dbt's `results`: each gauge (source, table, utility, period). pass and warn send nothing. An error on a load-time source is one
    gauge, utility ALL, period loaded-<YYYYMMDD> (the date of max_loaded_at, JST). An error on a completeness source reads the block's query per area
    (`read(statement)` gives rows of [utility, end]) and gives one gauge per area whose end is older than the block's own error_after. A runtime error,
    or any status dbt does not define, is a fault."""
    from dt.db import sql

    gauges, faults = [], []
    for r in results:
        status, uid = r.get("status"), str(r.get("unique_id"))
        if status in ("pass", "warn"):
            continue
        if status != "error":
            faults.append(f"{uid}: {status}: {str(r.get('error') or r.get('message') or '')[:300]}")
            continue
        parts = uid.split(".")
        if len(parts) != 4 or parts[0] != "source" or (parts[2], parts[3]) not in blocks:
            raise ReportError(f"{uid}: no source of the catalogue's files")
        source, table = parts[2], parts[3]
        block, (schema, identifier) = blocks[(source, table)]
        if "loaded_at_query" not in block:
            loaded = _aware(r.get("max_loaded_at"), uid).astimezone(JST)
            gauges.append((source, table, "ALL", f"loaded-{loaded:%Y%m%d}"))
            continue
        text = area_query(block["loaded_at_query"]).replace("{{ this }}", "{}")
        statement = sql.SQL(text).format(sql.Identifier(schema, identifier))
        limit, monthly = _limit(block), MONTHLY in block["loaded_at_query"]
        behind = 0
        for row in read(statement):
            if len(row) != 2:
                raise ReportError(f"{uid}: a per-area row is not [utility, end]: {len(row)} fields")
            utility, end = row[0], _aware(row[1], f"{uid}, {row[0]}")
            if now - end > limit:
                gauges.append((source, table, utility, first_missing(end, monthly)))
                behind += 1
        if not behind:
            print(f"{uid}: dbt says error, and no area is past {limit.days} days now; nothing sent")
    return gauges, faults


def report(path, read, send, now=None, files=SOURCE_FILES):
    """The exit code of the task source_freshness: dbt's result file at `path` reported, one gauge per errored partition through `send(name)`.
    0 when every result was reported, errors included: the data verdict is the store's alert, not the task's. 1 for a pipeline fault: the file missing,
    unreadable or older than STALE_AFTER, a result of `runtime error`, a source the catalogue does not declare, or a query or row of the wrong shape."""
    now = now or datetime.datetime.now(datetime.UTC)
    try:
        doc = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        generated = _aware(doc["metadata"]["generated_at"], f"{path}: generated_at")
        if now - generated > STALE_AFTER:
            raise ReportError(
                f"{path} was written at {generated:%Y-%m-%d %H:%M} UTC: an earlier run's, not this one's"
            )
        gauges, faults = stale_partitions(doc["results"], source_blocks(files), read, now)
        for gauge in gauges:
            if not all(LABEL.fullmatch(str(p)) for p in gauge):
                raise ReportError(f"a label of {gauge} is not [A-Za-z0-9_-]+")
    except (OSError, ValueError, KeyError, TypeError, ReportError) as e:
        print(f"the freshness report failed: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    for gauge in gauges:
        name = GAUGE.format(*gauge)
        send(name)
        print(f"stale: {name}")
    for fault in faults:
        print(f"dbt could not judge {fault}", file=sys.stderr)
    print(f"{len(gauges)} stale partitions reported from {len(doc['results'])} results")
    return 1 if faults else 0


# A dbt test of severity warn (#2019): dag_id and the test's name, statsd-mapping.yml's pgdt_dbt_test_warned. A blocking result fails the task.
WARNED = "pgdt.dbt_test_warned.{}.{}"
BLOCKING = ("fail", "error", "runtime error")


def warned_gauge(dag_id, unique_id):
    """The gauge of one warned test: its name is the third part of `unique_id` (test.<package>.<name>.<hash>). ReportError when a label is not LABEL."""
    parts = str(unique_id).split(".")
    labels = (dag_id, parts[2] if len(parts) > 2 else "")
    if not all(LABEL.fullmatch(str(p)) for p in labels):
        raise ReportError(f"a label of {labels} (from {unique_id}) is not [A-Za-z0-9_-]+")
    return WARNED.format(*labels)


def report_warnings(path, dag_id, send, now=None):
    """The exit code of a dbt task's `then`: dbt's run_results.json at `path`, each `warn` result sent as one gauge through `send(name)`. A warn is the
    store's alert, never a red task: 0. 1 when a result is fail, error or runtime error (after the warns are sent), so a blocking test still fails the
    task; and 1 for a pipeline fault: the file missing, unreadable or older than STALE_AFTER, or a label that is not LABEL."""
    now = now or datetime.datetime.now(datetime.UTC)
    try:
        doc = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        generated = _aware(doc["metadata"]["generated_at"], f"{path}: generated_at")
        if now - generated > STALE_AFTER:
            raise ReportError(
                f"{path} was written at {generated:%Y-%m-%d %H:%M} UTC: an earlier run's, not this one's"
            )
        results = doc["results"]
        gauges = [
            warned_gauge(dag_id, r.get("unique_id")) for r in results if r.get("status") == "warn"
        ]
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ReportError) as e:
        print(f"the warning report failed: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    for name in gauges:
        send(name)
        print(f"warned: {name}")
    blocking = [r for r in results if r.get("status") in BLOCKING]
    for r in blocking:
        print(
            f"{r.get('unique_id')}: {r.get('status')}: {str(r.get('message') or '')[:300]}",
            file=sys.stderr,
        )
    print(f"{len(gauges)} warned and {len(blocking)} blocking of {len(results)} results")
    return 1 if blocking else 0


def dbt_reader(target):
    """`read(statement)` as `target` of dbt/profiles.yml logs in (the prod target's dbt_runner in pgdt_verify), through dt/db's driver route: the profile is
    rendered from this environment as dbt renders it (its env_var calls), its host, port, database and user become DT_DSN and its password PGPASSWORD, both of
    this process alone. The session options are the task's own PGOPTIONS (read only, pgdt_pins.dbt_task), which libpq sends with the login."""
    import jinja2

    from dt.db import conninfo

    def env_var(name, default=None):
        return os.environ.get(name, default)

    profile = yaml.safe_load(DBT_PROJECT.read_text(encoding="utf-8"))["profile"]
    env = jinja2.Environment(autoescape=False)  # noqa: S701 - the profile is YAML, never HTML
    env.filters["as_number"] = lambda v: v
    rendered = env.from_string(DBT_PROFILES.read_text(encoding="utf-8")).render(env_var=env_var)
    out = yaml.safe_load(rendered)[profile]["outputs"][target]
    os.environ["DT_DB_ROLE"] = (
        ""  # a role of dt/db's DSN files would move the read to another login
    )
    os.environ["DT_DSN"] = conninfo(
        host=str(out["host"]),
        port=str(out["port"]),
        dbname=str(out["dbname"]),
        user=str(out["user"]),
    )
    if out.get("password"):
        os.environ["PGPASSWORD"] = str(out["password"])
    from dt import db

    return lambda statement: db.rows(statement)


def statsd_sender():
    """`send(name)`: a gauge of 1 to the StatsD host and port of Airflow's own [metrics] settings, which orchestration/wsl/airflow_env.sh exports and every
    task inherits. UDP, as Airflow's own client sends. ReportError when either setting is unset."""
    host = os.environ.get("AIRFLOW__METRICS__STATSD_HOST")
    port = os.environ.get("AIRFLOW__METRICS__STATSD_PORT")
    if not host or not port:
        raise ReportError(
            "AIRFLOW__METRICS__STATSD_HOST and _PORT (orchestration/wsl/airflow_env.sh) are not both set"
        )
    import statsd

    client = statsd.StatsClient(host, int(port))
    return lambda name: client.gauge(name, 1)


def main(argv=None):
    """`python dt/publish/freshness_rows.py --results-jsonl PATH [--run-id R]`: the freshness rows as check-result rows (dt/publish/check_result.py), one per utility, written to a
    JSON lines file that db/pub/load_check_results.py appends to the check-result table. Reads the database as the default read-only role and writes the one file; nothing else.
    It writes every row first, then names each `fail` row's area and detail on stderr and returns check_result.exit_code(): 1 when a row is `fail`, so the run is red.
    `--report-sources PATH --dbt-target T` instead reports dbt's freshness results (`report()`), reading as dbt's target T logs in.
    `--report-warnings PATH --dag ID` reports the warned tests of dbt's run_results.json (`report_warnings()`)."""
    import argparse

    from dt.publish import check_result

    ap = argparse.ArgumentParser(description=main.__doc__.split("\n")[0])
    what = ap.add_mutually_exclusive_group(required=True)
    what.add_argument("--results-jsonl")
    what.add_argument("--report-sources")
    what.add_argument("--report-warnings")
    ap.add_argument("--dbt-target", default=None)
    ap.add_argument("--dag", default=None)
    ap.add_argument("--run-id", default=None)
    args = ap.parse_args(argv)
    if args.report_warnings:
        if not args.dag:
            ap.error("--report-warnings needs --dag, the DAG whose dbt tests warned")
        try:
            send = statsd_sender()
        except ReportError as e:
            print(f"the warning report failed: {e}", file=sys.stderr)
            return 1
        return report_warnings(args.report_warnings, args.dag, send)
    if args.report_sources:
        if not args.dbt_target:
            ap.error(
                "--report-sources needs --dbt-target, the dbt target whose login reads the sources"
            )
        try:
            send = statsd_sender()
        except ReportError as e:
            print(f"the freshness report failed: {e}", file=sys.stderr)
            return 1
        return report(args.report_sources, dbt_reader(args.dbt_target), send)
    # the year of the published estimate, as before; the key-number generator passes its own
    block, why = load(2024)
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
