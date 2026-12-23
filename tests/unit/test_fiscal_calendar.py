"""The hours of a fiscal year come from the calendar, never a constant (#1397): dt/core/fiscal_calendar.py, the dbt macro fiscal_year_hours
(dbt/macros/fiscal_calendar.sql) run in DuckDB, the engine's own hour grid (substation_load.inputs.hours) and the scenario engine's base case, all
held equal; the FY2024 figures that stay (docs/key_numbers.json, conf/run/fy2024.yaml) are the calendar's."""
import ast
import datetime
import json
import pathlib

import duckdb
import jinja2
import numpy as np
import pytest
import yaml

from dt.core import fiscal_calendar
from dt.core.fiscal_calendar import fiscal_year_hours, fiscal_year_start
from dt.publish import findings, headroom, hourly_export, station_rank

REPO = pathlib.Path(__file__).resolve().parents[2]
MACRO = REPO / "dbt" / "macros" / "fiscal_calendar.sql"


@pytest.mark.parametrize("fy, days", [(2023, 366), (2024, 365), (2025, 365), (2027, 366)])
def test_the_hours_are_24_times_the_days_from_april_to_march(fy, days):
    assert fiscal_year_hours(fy) == 24 * days                                  # FY2023 and FY2027 hold 29 February 2024 and 2028


def test_the_first_hour_is_the_first_of_april_at_midnight_japan_time():
    start = fiscal_year_start(2027)
    assert (start.year, start.month, start.day, start.hour) == (2027, 4, 1, 0) and start.utcoffset() == datetime.timedelta(hours=9)
    last = start + datetime.timedelta(hours=fiscal_year_hours(2027) - 1)
    assert (last.year, last.month, last.day, last.hour) == (2028, 3, 31, 23)


@pytest.mark.parametrize("fy", range(2020, 2031))
def test_the_helper_is_the_engines_hour_grid(fy):
    from substation_load.inputs import hours

    grid = hours(fy)
    assert fiscal_year_hours(fy) == len(grid) and grid[0].to_pydatetime() == fiscal_year_start(fy).replace(tzinfo=None)


def test_the_helper_imports_the_standard_library_alone_and_nothing_of_dt():
    """dbt's pub target loads it by path, without the dt package (pub_target.fiscal_calendar_file)."""
    body = ast.parse(pathlib.Path(fiscal_calendar.__file__).read_text(encoding="utf-8")).body
    imported = {a.name for n in body if isinstance(n, ast.Import) for a in n.names} | {n.module for n in body if isinstance(n, ast.ImportFrom)}
    assert imported == {"datetime"}


def _macro(fy):
    return jinja2.Environment().from_string(MACRO.read_text(encoding="utf-8") + "{{ fiscal_year_hours(fy) }}").render(fy=fy).strip()


@pytest.mark.parametrize("fy", [2024, 2027])
def test_the_dbt_macro_run_in_duckdb_is_the_helper_for_a_literal_and_a_column(fy):
    con = duckdb.connect()
    assert con.execute(f"select {_macro(str(fy))}").fetchone()[0] == fiscal_year_hours(fy)
    con.execute("create table t (declared_fiscal_year integer)")
    con.execute("insert into t values (?)", [fy])
    assert con.execute(f"select {_macro('declared_fiscal_year')} from t").fetchone()[0] == fiscal_year_hours(fy)


def test_the_published_and_configured_fy2024_hours_are_the_calendars():
    keys = json.loads((REPO / "docs" / "key_numbers.json").read_text(encoding="utf-8"))
    run = yaml.safe_load((REPO / "conf" / "run" / "fy2024.yaml").read_text(encoding="utf-8"))
    assert keys["hours_fy2024"] == fiscal_year_hours(2024) == run["period"]["hours"]


def test_the_export_and_the_base_case_take_their_year_from_the_calendar():
    from pddt_scenarios import base_case, spec

    assert not hasattr(hourly_export, "FISCAL_YEAR") and not hasattr(hourly_export, "HOURS")   # the export's year is its runs' own (#1924)
    assert all(hourly_export.block_bytes(fy) == fiscal_year_hours(fy) * len(hourly_export.VARIABLES) * 2 for fy in (2024, 2027))
    assert base_case.HOURS == fiscal_year_hours(spec.PUBLISHED_WEATHER_YEAR)


# ---- the numpy-only rules take the year's length from their input ---------------------------------------------------------------------------------

LEAP, ODD = fiscal_year_hours(2027), 8770


def test_headroom_accepts_a_leap_year_and_refuses_another_length():
    net = np.linspace(-5.0, 5.0, LEAP, dtype=np.float32)
    got = headroom.headroom_of(10.0, "z1", net, "reverse")
    assert len(got["duration"]) == LEAP and len(headroom.hourly(10.0, net, "reverse")) == LEAP
    assert got["median"] == pytest.approx(max(0.0, float(np.sort((10.0 + net.astype(np.float64)).astype(np.float32))[LEAP // 2])))
    for call in (lambda: headroom.headroom_of(10.0, "z1", np.zeros(ODD), "load"), lambda: headroom.hourly(10.0, np.zeros(ODD), "load")):
        with pytest.raises(ValueError, match="fiscal year"):
            call()


def _rank_station(key, hours):
    return {"key": key, "area": "A", "member": True, "strict": True, "net": np.arange(hours, dtype="<f2").tobytes()}


def test_station_rank_accepts_a_leap_year_and_refuses_another_length_or_a_mix():
    member, strict, _ = station_rank.plan([_rank_station("A/1", LEAP), _rank_station("A/2", LEAP)])
    assert len(member["A/1"]) == 2 * LEAP and len(strict["A/2"]) == 2 * LEAP
    with pytest.raises(SystemExit, match=f"holds {ODD} values"):
        station_rank.plan([_rank_station("A/1", ODD)])
    with pytest.raises(SystemExit, match="different numbers of hours"):
        station_rank.plan([_rank_station("A/1", LEAP), {**_rank_station("A/2", fiscal_year_hours(2024)), "area": "B"}])


def _entry(key, hours, value=-1.0):
    return {"key": key, "area": "A", "values": np.full(hours, value)}


def test_findings_accept_a_leap_year_and_refuse_another_length_or_a_mix():
    entries = [_entry("A/1", LEAP), _entry("A/2", LEAP, 2.0)]
    share = findings.share_below_zero(entries, ["A", "B"], register_count=2, agreed=True, build_id="r1")
    assert len(share["areas"]["A"]) == len(share["areas"]["B"]) == LEAP and share["areas"]["A"][LEAP - 1] == 0.5
    assert findings.peak_finder(entries, build_id="r1")["lowest"] == {"hour": 0, "sum_mw": 1.0}
    assert findings.share_below_zero_range(entries, ["A"], first_hour=0, last_hour=LEAP - 1)["A"] == {"n": 2, "share": 0.5}
    with pytest.raises(SystemExit, match="last < 8784"):
        findings.share_below_zero_range(entries, ["A"], first_hour=0, last_hour=LEAP)
    with pytest.raises(SystemExit, match=f"\\({ODD},\\) values"):
        findings.opening_finding([_entry("A/1", ODD)], ["A"], margin_pp=2, agreed=True, build_id="r1")
    with pytest.raises(SystemExit, match="as A/1 does"):
        findings.peak_finder([_entry("A/1", LEAP), _entry("A/2", fiscal_year_hours(2024))], build_id="r1")
