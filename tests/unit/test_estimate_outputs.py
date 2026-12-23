"""The checks of one estimate run's output (#1389): dbt's estimate target and the tests of dbt/models/estimate_outputs/, without dbt or Airflow.

dbt is not in the engine's lock, so these tests render the project's own macros with jinja2 and run the SQL they produce on DuckDB (the estimate
target's engine, in the engine's lock): the PV shape test on a fixture of one area whose stations share one shape fails and names the area, and on a
fixture of distinct shapes passes. The pins the tests read are held equal to the engine's.
"""
import math
import pathlib
import re
import types

import duckdb
import jinja2
import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
DBT = REPO / "dbt"
HOURS = 48                                                     # two days of the fixture: enough for a shape, small enough to be quick


def _text(path):
    return (DBT / path).read_text(encoding="utf-8")


def _pins():
    return yaml.safe_load(_text("dbt_project.yml"))["vars"]


class _Refused(Exception):
    pass


def _raise(msg):
    raise _Refused(msg)


# --- the tests' SQL, rendered and run on DuckDB ----------------------------------------------------------------------------------------------------

def _pv_shape_sql(area, relation="fixture"):
    """macros/estimate_outputs.sql's generic test, rendered for one area as dbt renders it: the test block as a macro, `model` the relation."""
    text = _text("macros/estimate_outputs.sql")
    text = re.sub(r"\{%\s*test\s+", "{% macro ", text).replace("{% endtest %}", "{% endmacro %}")
    return jinja2.Environment().from_string(text + "{{ pv_shape_is_station_specific(model='" + relation + "', area='" + area + "') }}").render()


def _fixture(rows):
    con = duckdb.connect()
    con.execute("create table fixture (utility varchar, substation varchar, hour integer, pv_mw double)")
    con.executemany("insert into fixture values (?, ?, ?, ?)", rows)
    return con


def _sun(h, shift=0.0, width=1.0):
    """A day's PV shape: zero at night, a sine over the day, shifted by `shift` hours and widened by `width`."""
    x = ((h % 24) - 6 - shift) / (12 * width)
    return max(0.0, math.sin(math.pi * x)) if 0 <= x <= 1 else 0.0


def _area(area, stations, shape, decimals=None):
    """`stations` stations of `area`, station i with capacity i + 1 MW and the hourly shape `shape(i, h)`, rounded as the engine rounds, if asked."""
    out = []
    for i in range(stations):
        for h in range(HOURS):
            v = (i + 1) * shape(i, h)
            out.append((area, f"{area}/S{i:03d}", h, round(v, decimals) if decimals is not None else v))
    return out


def _failures(con, area):
    return con.execute(_pv_shape_sql(area)).fetchall()


def test_one_area_of_identical_pv_shapes_fails_and_names_the_area():
    con = _fixture(_area("KANSAI", 12, lambda i, h: _sun(h)) + _area("TEPCO", 12, lambda i, h: _sun(h, shift=i / 6)))
    (row,) = _failures(con, "KANSAI")
    assert row[0] == "KANSAI" and row[1] == 12 and row[2] == 1                       # the area, its stations with PV, one profile
    assert round(row[3], 6) == 1.0                                                   # and a median pairwise correlation of one
    assert _failures(con, "TEPCO") == []                                             # the other area's shapes are its stations' own


def test_an_area_wide_shape_is_found_by_the_correlation_when_the_rounding_makes_the_profiles_differ():
    """The engine writes MW to 3 decimals, so scaled copies of one shape need not normalise to one profile; the correlation still finds them."""
    con = _fixture(_area("CHUBU", 12, lambda i, h: 40 * _sun(h), decimals=3))
    (row,) = _failures(con, "CHUBU")
    assert row[0] == "CHUBU" and round(row[3], 6) == 1.0


def test_distinct_pv_shapes_pass():
    con = _fixture(_area("TOHOKU", 12, lambda i, h: _sun(h, shift=(i % 4) / 2, width=1 + i / 20), decimals=3))
    assert _failures(con, "TOHOKU") == []


def test_an_area_with_fewer_than_ten_stations_with_pv_is_not_judged():
    con = _fixture(_area("OKINAWA", 9, lambda i, h: _sun(h)))
    assert _failures(con, "OKINAWA") == []


def test_stations_without_pv_are_not_counted_and_an_absent_area_passes():
    zero = [("HOKKAIDO", f"HOKKAIDO/Z{i}", h, 0.0) for i in range(20) for h in range(HOURS)]
    con = _fixture(_area("HOKKAIDO", 5, lambda i, h: _sun(h)) + zero)
    assert _failures(con, "HOKKAIDO") == [] and _failures(con, "SHIKOKU") == []


def _hours_sql():
    """The hour test as dbt renders it: the project's macro fiscal_year_hours (macros/fiscal_calendar.sql) defined, `ref` the fixture."""
    sql = _text("macros/fiscal_calendar.sql") + _text("tests/estimate_outputs/estimate_run_hourly_has_every_hour_of_every_station.sql")
    return jinja2.Environment().from_string(sql).render(ref=lambda name: "fixture", var=lambda key: _pins()[key])


def _year_fixture(fy, stations=2):
    """`stations` stations of KYUSHU with every hour of fiscal year `fy` as a timestamp (the engine's own grid), PV zero."""
    from substation_load.inputs import hours

    con = duckdb.connect()
    con.execute("create table fixture (utility varchar, substation varchar, hour timestamp, pv_mw double)")
    stamps = [t.to_pydatetime() for t in hours(fy)]
    con.executemany("insert into fixture values (?, ?, ?, ?)", [("KYUSHU", f"KYUSHU/S{i:03d}", t, 0.0) for i in range(stations) for t in stamps])
    return con, stamps


@pytest.mark.parametrize("fy, year_hours", [(2024, 24 * 365), (2027, 24 * 366)])
def test_every_hour_of_the_runs_own_year_passes_and_a_station_missing_an_hour_is_returned(fy, year_hours):
    con, stamps = _year_fixture(fy)
    assert len(stamps) == year_hours and con.execute(_hours_sql()).fetchall() == []                  # FY2027 holds 29 February 2028: 8,784 hours
    con.execute("delete from fixture where substation = 'KYUSHU/S001' and hour = ?", [stamps[1000]])
    assert con.execute(_hours_sql()).fetchall() == [("KYUSHU", "KYUSHU/S001", year_hours - 1)]


def test_a_year_of_8760_hours_is_short_in_a_leap_fiscal_year():
    """The year is the run's, read from its hours: FY2027's hours cut at the length of FY2024 are a short station, not a pass."""
    con, stamps = _year_fixture(2027, stations=1)
    con.execute("delete from fixture where hour >= ?", [stamps[24 * 365]])
    assert con.execute(_hours_sql()).fetchall() == [("KYUSHU", "KYUSHU/S000", 24 * 365)]


def test_net_flow_is_demand_less_pv_within_the_rounding_of_three_values():
    yml = yaml.safe_load(_text("models/estimate_outputs/_estimate_outputs.yml"))
    model = next(m for m in yml["models"] if m["name"] == "estimate_run_hourly")
    (body,) = [t["dbt_utils.expression_is_true"] for t in model["data_tests"] if "dbt_utils.expression_is_true" in t]
    expression = jinja2.Environment().from_string(body["arguments"]["expression"]).render(var=lambda key: _pins()[key])
    con = duckdb.connect()
    con.execute("create table h (net_load_mw double, gross_demand_mw double, pv_mw double)")
    con.executemany("insert into h values (?, ?, ?)", [(round(5.0004 - 1.2344, 3), 5.0, 1.234),   # each value rounded: within the rounding
                                                         (3.767, 5.0, 1.234), (3.769, 5.0, 1.234)])        # one kW off, then three
    assert [r[0] for r in con.execute(f"select {expression} from h").fetchall()] == [True, True, False]


# --- the pins, held equal to the engine's ----------------------------------------------------------------------------------------------------------

def test_the_pin_is_the_engines_rounding_and_the_year_is_no_pin():
    from substation_load.estimator import OUTPUT_DECIMALS

    pins = _pins()["estimate_target"]
    assert pins["output_decimals"] == OUTPUT_DECIMALS and "hours_per_station" not in pins                  # the hours come from the run's year


def test_there_is_one_pv_shape_test_per_area_of_the_engine_each_named_for_its_area_and_of_severity_error():
    from substation_load.config import AREAS

    yml = yaml.safe_load(_text("models/estimate_outputs/_estimate_outputs.yml"))
    model = next(m for m in yml["models"] if m["name"] == "estimate_run_hourly")
    shape = [t["pv_shape_is_station_specific"] for t in model["data_tests"] if "pv_shape_is_station_specific" in t]
    assert [t["arguments"]["area"] for t in shape] == list(AREAS)
    for t in shape:
        assert t["name"] == f"pv_shape_is_station_specific_{t['arguments']['area'].lower()}" and t["config"] == {"severity": "error"}
        assert t["description"].strip()


def test_the_output_tests_read_the_runs_scratch_folder_and_are_the_estimate_targets_alone():
    yml = yaml.safe_load(_text("models/estimate_outputs/_estimate_outputs.yml"))
    (source,) = yml["sources"]
    switch = "{{ (target.name == 'estimate') | as_bool }}"
    assert source["config"]["enabled"] == switch
    location = source["tables"][0]["config"]["meta"]["external_location"]
    assert "env_var('PGDT_STATE_DIR', '')" in location and "/estimate_run/current/out/hourly_*.parquet" in location   # estimate_job.current()/out
    project = yaml.safe_load(_text("dbt_project.yml"))
    assert project["models"]["pgdt"]["estimate_outputs"] == {"+tags": ["estimate_outputs"], "+enabled": switch}
    assert project["data_tests"]["pgdt"]["estimate_outputs"] == {"+tags": ["estimate_outputs"], "+enabled": switch}
    totals = _text("models/estimate_outputs/estimate_run_area_totals.sql")
    assert "materialized='incremental', incremental_strategy='append', full_refresh=false" in totals                 # the history is never replaced
    assert "reverse_flow_hours" in totals and "net_load_mw < 0" in totals                                            # counted, never dropped


def test_the_estimate_target_is_a_duckdb_file_of_the_state_folder_beside_the_scratch_folder():
    est = yaml.safe_load(_text("profiles.yml"))["pgdt"]["outputs"]["estimate"]
    assert est["type"] == "duckdb" and est["schema"] == _pins()["estimate_target"]["schema"]
    assert est["path"] == "{{ env_var('PGDT_STATE_DIR', '') }}/estimate_run/observability.duckdb"            # outside current/, which plan empties
    assert not {"user", "password", "attach", "host"} & set(est)


# --- the guard, rendered --------------------------------------------------------------------------------------------------------------------------

ENV = {"AIRFLOW_CTX_DAG_ID": "estimate_run", "PGDT_STATE_DIR": "/srv/pgdt_state"}
NODES = {
    "model.pgdt.estimate_run_hourly": {"tags": ["estimate_outputs"], "package_name": "pgdt", "resource_type": "model", "depends_on": {"nodes": []}},
    "model.elementary.data_monitoring_metrics": {"tags": [], "package_name": "elementary", "resource_type": "model", "depends_on": {"nodes": []}},
    "test.pgdt.not_null_estimate_run_hourly_pv_mw": {"tags": [], "package_name": "pgdt", "resource_type": "test",
                                                     "depends_on": {"nodes": ["model.pgdt.estimate_run_hourly"]}},
    "model.pgdt.substation_pv": {"tags": [], "package_name": "pgdt", "resource_type": "model", "depends_on": {"nodes": []}},
    "test.pgdt.not_null_substation_pv_utility": {"tags": [], "package_name": "pgdt", "resource_type": "test",
                                                 "depends_on": {"nodes": ["model.pgdt.substation_pv"]}},
}
SELECTED = ("model.pgdt.estimate_run_hourly", "model.elementary.data_monitoring_metrics", "test.pgdt.not_null_estimate_run_hourly_pv_mw")


def _render(which="build", full_refresh=False, environ=ENV, schema="estimate_outputs", selected=SELECTED, execute=True):
    pins = _pins()
    jinja2.Environment().from_string(_text("macros/guards.sql") + "{{ pgdt_assert_safe_target() }}").render(
        target=types.SimpleNamespace(name="estimate", schema=schema, host=None, port=None, user=None),
        var=lambda key: pins[key], env_var=lambda key, default=None: environ.get(key, default), execute=execute,
        flags=types.SimpleNamespace(WHICH=which, STORE_FAILURES=False, FULL_REFRESH=full_refresh), selected_resources=list(selected),
        graph={"nodes": NODES}, exceptions=types.SimpleNamespace(raise_compiler_error=_raise),
        run_query=lambda sql: pytest.fail(f"the estimate target asked a server: {sql}"))


def test_the_estimate_target_builds_its_tag_and_elementarys_models_inside_the_dag():
    _render()
    _render(execute=False, selected=("model.pgdt.substation_pv",))                     # a parse judges no selection


@pytest.mark.parametrize("kw, refusal", [
    ({"which": "run"}, "the estimate target runs `dbt build` alone"), ({"which": "test"}, "the estimate target runs `dbt build` alone"),
    ({"full_refresh": True}, "never --full-refresh"),
    ({"environ": {"PGDT_STATE_DIR": "/srv/pgdt_state"}}, "runs only in the Airflow DAG estimate_run"),
    ({"environ": {**ENV, "AIRFLOW_CTX_DAG_ID": "pgdt_dbt"}}, "runs only in the Airflow DAG estimate_run"),
    ({"environ": {"AIRFLOW_CTX_DAG_ID": "estimate_run"}}, "PGDT_STATE_DIR is not set"),
    ({"schema": "dbt_prod"}, "writes only estimate_outputs, not dbt_prod"),
    ({"selected": (*SELECTED, "model.pgdt.substation_pv")}, "builds only tag:estimate_outputs and elementary's models, not model.pgdt.substation_pv"),
    ({"selected": ("test.pgdt.not_null_substation_pv_utility",)}, "not test.pgdt.not_null_substation_pv_utility"),
    ({"selected": ("seed.pgdt.area_aggregates",)}, "not seed.pgdt.area_aggregates"),
])
def test_the_estimate_target_refuses_anything_but_its_one_build(kw, refusal):
    with pytest.raises(_Refused, match=re.escape(refusal)):
        _render(**kw)


def _schema_for(custom=None, package="pgdt", resource_type="model"):
    pins = _pins()
    template = jinja2.Environment().from_string(_text("macros/guards.sql") + "{{ generate_schema_name(custom, node) }}")
    return template.render(target=types.SimpleNamespace(name="estimate", schema="ignored"), var=lambda key: pins[key], custom=custom,
                           node=types.SimpleNamespace(name="x", resource_type=resource_type, package_name=package, fqn=["pgdt", "x"],
                                                      config=types.SimpleNamespace(store_failures=None, store_failures_as=None)),
                           exceptions=types.SimpleNamespace(raise_compiler_error=_raise)).strip()


def test_the_estimate_target_names_its_own_schema_and_elementarys_beside_it():
    assert _schema_for() == "estimate_outputs" and _schema_for(custom="dbt_test__audit", resource_type="test") == "estimate_outputs"
    assert _schema_for(custom="elementary", package="elementary") == "estimate_outputs_elementary"
