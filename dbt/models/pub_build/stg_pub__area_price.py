"""JEPX's area prices of the run's fiscal year (source pub_inputs.area_price, the output of db/pub/area_price_input.sql) as pub.area_price's rows
(#2082): (utility, price_area, delivery_date, slot, price_yen_per_kwh), one per area and 30-minute slot. A table of the pub target's in-memory catalog
(database memory): nothing of it reaches pgdt_pub; pub_area_price replaces the run's rows with it.

The rule is not restated here: dt/publish/price_areas.py (utility) is loaded by file path, as dbt's lock has not the dt package, and so is
dt/core/fiscal_calendar.py (fiscal_year_start), both the standard library alone. The run's fiscal year is metadata.build_info's (#1924). The source hands
over each line as its JSON text, read with the price as a decimal, so the price is the stored value as JEPX publishes it, never a float: a line that is
not {"area", "date", "slot", "price"}, an area that is not one of the nine (the system price among them), a date that is not one, a slot outside 1 to
48 and a price that is not above zero or not of numeric(12,4) raise, `dbt build` fails at this stage with its message, and nothing is written. The
completeness, the key and the areas are tests/pub_build/stg_pub__area_price_stops.sql's, which run before the model. The files are the config values
price_areas_file and fiscal_calendar_file (pub_build.yml), relative to dbt/."""

import datetime
import decimal
import importlib.util
import json
import re
import sys

RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
KEYS = {"area", "date", "slot", "price"}
LIMIT = decimal.Decimal("1e8")          # numeric(12,4): eight digits before the point and four after


def _module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _line(number, line, rule):
    """(utility, price area, date, slot, price text) of one export line. Raises ValueError, naming the line, on every stop."""
    try:
        row = json.loads(line, parse_float=decimal.Decimal)
    except ValueError:
        raise ValueError(f"area-price export, line {number}: not JSON") from None
    if not isinstance(row, dict) or set(row) != KEYS:
        raise ValueError(f"area-price export, line {number}: not a " + '{"area", "date", "slot", "price"}' + " line")
    area, day, slot, price = row["area"], row["date"], row["slot"], row["price"]
    try:
        utility = rule.utility(area)
    except ValueError as e:
        raise ValueError(f"area-price export, line {number}: {e}") from None
    if not isinstance(day, str) or not DATE.fullmatch(day):
        raise ValueError(f"area-price export, line {number}: date {day!r} is not YYYY-MM-DD")
    try:
        date = datetime.date.fromisoformat(day)
    except ValueError:
        raise ValueError(f"area-price export, line {number}: date {day!r} is not a date") from None
    if isinstance(slot, bool) or not isinstance(slot, int) or not 1 <= slot <= 48:
        raise ValueError(f"area-price export, line {number}: slot {slot!r} is not an integer from 1 to 48")
    value = decimal.Decimal(price) if isinstance(price, (int, decimal.Decimal)) and not isinstance(price, bool) else None
    if value is None or not 0 < value < LIMIT or int(value.as_tuple().exponent) < -4:
        raise ValueError(f"area-price export, line {number}: price {price!r} is not above zero, or not of numeric(12,4)")
    return utility, area, date, slot, f"{value:f}"


def rows(lines, rule, fiscal_year_start, year):
    """The export's rows whose delivery date is in fiscal year `year`, in area, date and slot order. Raises on every stop of any line, and on no line."""
    first, end = fiscal_year_start(year).date(), fiscal_year_start(year + 1).date()
    out, seen = [], 0
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        seen += 1
        r = _line(number, line, rule)
        if first <= r[2] < end:
            out.append(r)
    if not seen:
        raise ValueError("the area-price export holds no line: PGDT_PUB_AREA_PRICE_INPUT names the output of db/pub/area_price_input.sql")
    return sorted(out, key=lambda r: (r[1], r[2], r[3]))


def model(dbt, session):
    dbt.config(materialized='table', database='memory')
    run_id = dbt.config.get("run_id")
    if not RUN_ID.fullmatch(run_id or ""):
        raise ValueError(f"run id {run_id!r} is not a publication run id (seal.RUN_ID)")
    rule = _module("pgdt_price_areas", dbt.config.get("price_areas_file"))
    calendar = _module("pgdt_fiscal_calendar", dbt.config.get("fiscal_calendar_file"))
    dbt.source("pgdt_pub", "build_info").create_view("stg_pub__area_price_build", replace=True)
    recorded = session.execute("select fiscal_year from stg_pub__area_price_build where run_id = ?", [run_id]).fetchall()
    if len(recorded) != 1:
        raise ValueError(f"run {run_id} is not in metadata.build_info: load the build record first")
    lines = [r[0] for r in dbt.source("pub_inputs", "area_price").fetchall()]
    got = rows(lines, rule, calendar.fiscal_year_start, recorded[0][0])
    columns = [list(c) for c in zip(*got, strict=True)] if got else [[]] * 5
    # one statement over five lists: the dates and the prices go over as text and are read as DATE and DECIMAL(12,4), exactly
    session.execute("create or replace temp table stg_pub__area_price_rows as select unnest(?::varchar[]) as utility, unnest(?::varchar[]) as price_area,"
                    " unnest(?::date[]) as delivery_date, unnest(?::smallint[]) as slot, unnest(?::varchar[])::decimal(12,4) as price_yen_per_kwh",
                    [columns[0], columns[1], [d.isoformat() for d in columns[2]], columns[3], columns[4]])
    return session.table("stg_pub__area_price_rows")
