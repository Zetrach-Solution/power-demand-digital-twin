"""The typical days built by dbt (#1569, epic #1395): the stage dbt/models/pub_build/stg_pub__station_typical.py (a Python model over
dt/publish/station_typical.py and dt/publish/hourly_export.py, loaded by path), the model pub_station_typical (an incremental merge on run_id, station_key,
month and daytype that updates the three arrays), its tests in dbt/tests/pub_build/ and the migration that extends pub_build_w to pub.station_typical.
dbt is not in the engine's lock, so the SQL files are compiled here the way dbt renders them and run in DuckDB, the merge as dbt-duckdb's merge strategy
writes it from the model's merge_clauses, and the Python model is called with a DuckDB session and without the dt package, as dbt's environment has none.

Parity: the stage's rows are the retired loader's, db/pub/load_station_typical.py over the rule at BASE, both read through git show. On the loader's side
the rows of station_typical.rows are written as the COPY text it sent (apply_pub.format_real) and read back as float32, as Postgres reads real[]; on the
stage's side the same fixture is read from DuckDB tables (BLOB columns). The arrays are equal value for value as float32, case by case. A clone without
BASE skips."""
import ast
import contextlib
import importlib.util
import pathlib
import re
import subprocess
import sys
import types

import duckdb
import jinja2
import numpy as np
import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "db" / "pub"))
sys.path.insert(0, str(REPO / "db" / "flyway"))
sys.path.insert(0, str(REPO / "tests" / "unit"))
import apply_pub  # noqa: E402
import migrate  # noqa: E402
from pub_build_role import before_series  # noqa: E402
from test_pub_station_roster import VARS, CompilerError, compiled, merge_sql  # noqa: E402

import dt.publish  # noqa: E402

DBT = REPO / "dbt"
STAGE = DBT / "models" / "pub_build" / "stg_pub__station_typical.py"
MODEL = DBT / "models" / "pub_build" / "pub_station_typical.sql"
PROPS = DBT / "models" / "pub_build" / "pub_build.yml"
SERVED = DBT / "tests" / "pub_build" / "pub_station_typical_is_the_stage.sql"
STOPS = DBT / "tests" / "pub_build" / "stg_pub__station_typical_stops.sql"
MIGRATION = REPO / "db" / "pub" / "migrate_pub_202612230100_station_typical_build.sql"
PUB = VARS["pub_target"]
BASE = "03b3782524725f7b35c242e42c9dbb10b0e5d8a8"                              # main before #1569 retired the loader
RULES = {"hourly_export": DBT / PUB["hourly_export_file"], "station_typical": DBT / PUB["station_typical_file"]}
CALENDAR = DBT / PUB["fiscal_calendar_file"]
HOURS = 8760
VARIABLES = ("net", "gross", "pv")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stage = _load("stg_pub__station_typical", STAGE)


@contextlib.contextmanager
def without_dt():
    """sys.modules without the dt package, as in dbt's environment; what was there is put back after."""
    def ours():
        return [k for k in sys.modules if k == "dt" or k.startswith("dt.")]
    saved = {k: sys.modules.pop(k) for k in ours()}
    try:
        yield
    finally:
        for k in ours():
            del sys.modules[k]
        sys.modules.update(saved)


# ---- the fixture: eight stations of float16 series over three finite cases, and a non-finite one ------------------------------------------------------

def _station(key, rng, scale, offset=0.0):
    return {"key": key, **{v: (offset + rng.normal(0, scale, HOURS)).astype("<f2").tobytes() for v in VARIABLES}}


def _cases():
    rng = np.random.default_rng(1569)
    limit = {"key": "L/1", "net": rng.uniform(60000, 65504, HOURS).astype("<f2").tobytes(),
             "gross": np.full(HOURS, 65504, dtype="<f2").tobytes(), "pv": rng.uniform(-65504, -60000, HOURS).astype("<f2").tobytes()}
    gap = _station("G/1", rng, 4.0)
    net = np.frombuffer(gap["net"], dtype="<f2").copy()
    net[4000] = np.nan
    inf = _station("G/2", rng, 4.0)
    pv = np.frombuffer(inf["pv"], dtype="<f2").copy()
    pv[17] = np.inf
    return {
        # mixed scales, keys out of order, a lower-case key and one with an apostrophe
        "mixed": [_station("TEPCO/t2", rng, 30.0, 5.0), _station("A/01", rng, 0.3), _station("a/1", rng, 11.0, -2.0),
                  _station("K/it's", rng, 2.0), _station("C/3", rng, 0.01, 0.5)],
        # two stations near the float16 limit: the means stay finite and must be the same float32
        "limit": [limit, {"key": "L/2", **{v: np.clip(65000 + rng.normal(0, 200, HOURS), -65504, 65504).astype("<f2").tobytes() for v in VARIABLES}}],
        # one station whose three series are zero for every hour
        "zero": [{"key": "Z/0", **{v: np.zeros(HOURS, dtype="<f2").tobytes() for v in VARIABLES}}],
        # a non-finite hour (NaN in net, +inf in pv): both sides stop
        "nonfinite": [_station("A/1", rng, 1.0), {**gap, "net": net.tobytes()}, {**inf, "pv": pv.tobytes()}],
    }


CASES = _cases()
FINITE = ("mixed", "limit", "zero")


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    """The loader and the two rule files as they were at BASE, imported from copies; the loader imports the rule at BASE, the rule hourly_export at BASE."""
    folder, files = tmp_path_factory.mktemp("base"), {}
    for name, path in (("hourly_export", "dt/publish/hourly_export.py"), ("station_typical", "dt/publish/station_typical.py"),
                       ("load_station_typical", "db/pub/load_station_typical.py")):
        got = subprocess.run(["git", "-C", str(REPO), "show", f"{BASE}:{path}"], capture_output=True, text=True, encoding="utf-8")
        if got.returncode != 0:
            pytest.skip(f"this clone does not hold {BASE}")
        files[name] = folder / f"{name}_at_base.py"
        files[name].write_text(got.stdout, encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        export = _load("hourly_export_at_base", files["hourly_export"])
        mp.setattr(dt.publish, "hourly_export", export, raising=False)
        mp.setitem(sys.modules, "dt.publish.hourly_export", export)
        rule = _load("station_typical_at_base", files["station_typical"])
        mp.setattr(dt.publish, "station_typical", rule, raising=False)
        mp.setitem(sys.modules, "dt.publish.station_typical", rule)
        loader = _load("load_station_typical_at_base", files["load_station_typical"])
    assert loader.station_typical is rule and rule.he is export
    return types.SimpleNamespace(rule=rule, loader=loader)


def old_rows(base, case):
    """{(key, month, daytype): {variable: float32 array}} as the retired loader stored them: the COPY text it sent, read back as real[]."""
    out = {}
    for r in base.loader.station_typical.rows(case):
        out[r["key"], r["month"], r["daytype"]] = {v: np.array(base.loader.array_text(r[v]).strip("{}").split(","), dtype=np.float32) for v in VARIABLES}
    return out


class Config:                                                                       # dbt's `dbt.config`: called with the model's config, and read with get
    def __init__(self, run="r1"):
        self.seen = {}
        self.values = {"run_id": run, "hourly_export_file": str(RULES["hourly_export"]), "station_typical_file": str(RULES["station_typical"]),
                       "fiscal_calendar_file": str(CALENDAR)}

    def __call__(self, **kw):
        self.seen.update(kw)

    def get(self, name):
        return self.values[name]


def database(case=None):
    """An in-memory DuckDB with pgdt_pub attached as the pub target attaches it: pub.station_series of run r1 (the case) and of run r0 (another run, at
    the float16 limit), and pub.station_typical with r0's 24 rows of its station."""
    con = duckdb.connect()
    con.execute("attach ':memory:' as pgdt_pub")
    con.execute("create schema pgdt_pub.pub")
    con.execute("create schema pgdt_pub.metadata")
    con.execute("create table pgdt_pub.metadata.build_info (run_id varchar primary key, fiscal_year integer not null)")
    con.execute("insert into pgdt_pub.metadata.build_info values ('r0', 2024), ('r1', 2024)")          # the fixtures' year, FY2024
    con.execute("create table pgdt_pub.pub.station_series (run_id varchar, station_key varchar, net blob, gross blob, pv blob, primary key (run_id, station_key))")
    con.execute("create table pgdt_pub.pub.station_typical (run_id varchar not null, station_key varchar not null, month smallint not null, daytype varchar not null,"
                " net float[] not null, gross float[] not null, pv float[] not null, primary key (run_id, station_key, month, daytype))")
    other = {"key": "A/01", **{v: np.full(HOURS, 30000.0, dtype="<f2").tobytes() for v in VARIABLES}}
    for run, rows in (("r1", CASES["mixed"] if case is None else case), ("r0", [other])):
        for r in rows:
            con.execute("insert into pgdt_pub.pub.station_series values (?, ?, ?, ?, ?)", [run, r["key"], r["net"], r["gross"], r["pv"]])
    for month in range(1, 13):
        for daytype in ("weekday", "weekend"):
            con.execute("insert into pgdt_pub.pub.station_typical values ('r0', 'A/01', ?, ?, ?, ?, ?)", [month, daytype] + [[30000.0] * 24] * 3)
    return con


def run_stage(con, run="r1"):
    """The Python model with dbt's object, without the dt package: source resolves to the attached table, as the pub target resolves it."""
    dbt = types.SimpleNamespace(config=Config(run), source=lambda s, t: con.table({("pgdt_pub", "estimated_net_flow"): "pgdt_pub.pub.station_series",
                                                                                   ("pgdt_pub", "build_info"): "pgdt_pub.metadata.build_info"}[s, t]))
    with without_dt():
        return stage.model(dbt, con), dbt.config


def new_rows(case):
    relation = run_stage(database(case))[0]
    return {(k, m, d): dict(zip(VARIABLES, (np.array(x, dtype=np.float32) for x in arrays), strict=True)) for k, m, d, *arrays in relation.fetchall()}


# ---- parity with the retired loader -----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", FINITE)
def test_the_stage_is_the_retired_loaders_rows_value_for_value_as_float32_case_by_case(name, base):
    case = CASES[name]
    old, new = old_rows(base, case), new_rows(case)
    assert sorted(old) == sorted(new) and len(new) == 24 * len(case)
    for cell, arrays in old.items():
        for v in VARIABLES:
            assert arrays[v].tobytes() == new[cell][v].tobytes(), (name, cell, v)
    if name == "zero":
        assert all(not a.any() for arrays in new.values() for a in arrays.values())
    if name == "limit":
        assert all(np.isfinite(a).all() and abs(a).max() > 60000 for arrays in new.values() for a in arrays.values())


def test_both_stop_alike_on_a_non_finite_hour(base):
    for station in CASES["nonfinite"][1:]:
        with pytest.raises(SystemExit) as old:
            base.loader.station_typical.rows([station])
        with pytest.raises(RuntimeError) as new:
            run_stage(database([CASES["nonfinite"][0], station]))
        assert str(old.value) == str(new.value) and "not finite" in str(new.value), station["key"]


def test_the_chunks_are_read_in_key_order_and_the_run_alone():
    con = database()
    run_stage(con)
    got = [r["key"] for part in stage.series(con, "r1", chunk=2) for r in part]
    assert got == sorted(r["key"] for r in CASES["mixed"]) and len(got) == 5              # "a/1" sorts after the capitals; run r0 is not read
    assert [len(p) for p in stage.series(con, "r1", chunk=5)] == [5, 0] and stage.CHUNK == 250


def test_a_run_without_a_record_stops_and_an_fy2027_record_takes_its_own_calendar():
    with pytest.raises(ValueError, match="run r9 is not in metadata.build_info"):
        run_stage(database(), run="r9")
    leap = [{"key": "A/1", **{v: np.ones(8784, dtype="<f2").tobytes() for v in VARIABLES}}]
    con = database(leap)
    con.execute("update pgdt_pub.metadata.build_info set fiscal_year = 2027 where run_id = 'r1'")
    assert len(run_stage(con)[0].fetchall()) == 24
    with pytest.raises(RuntimeError, match="shape"):
        run_stage(database(leap))                                               # an 8,784-hour series under an FY2024 record


def test_the_rules_are_bases_but_the_runs_year_and_load_on_the_standard_library_and_numpy():
    """station_typical is BASE's but the run's year (#1924), which it passes to hourly_export.typical_days. hourly_export is not since #1397: its hours
    and its first hour come from dt/core/fiscal_calendar.py, the same FY2024 calendar, which the parity tests above hold value for value."""
    got = subprocess.run(["git", "-C", str(REPO), "show", f"{BASE}:dt/publish/station_typical.py"], capture_output=True, text=True, encoding="utf-8")
    if got.returncode == 0:
        new = RULES["station_typical"].read_text(encoding="utf-8")
        assert "he.typical_days(decode(r[v]))" in got.stdout and "he.typical_days(decode(r[v]), year)" in new and "def rows(series_rows, year):" in new
    own = {"dt.core.fiscal_calendar"}                                             # the one dt module hourly_export imports, which the stage places first
    for path in (STAGE, RULES["hourly_export"], CALENDAR):                        # what a module imports when it loads: its top-level statements
        body = ast.parse(path.read_text(encoding="utf-8")).body
        imported = {a.name for n in body if isinstance(n, ast.Import) for a in n.names} | {
            n.module for n in body if isinstance(n, ast.ImportFrom) and n.module}
        assert {m.split(".")[0] for m in imported - own} <= set(sys.stdlib_module_names) | {"numpy"}, (path.name, imported)


def test_the_python_model_returns_the_columns_from_the_files_and_run_its_config_names():
    relation, config = run_stage(database())
    assert config.seen == {"materialized": "table", "database": "memory"}
    assert relation.columns == ["station_key", "month", "daytype", "net", "gross", "pv"]
    assert [str(t) for t in relation.types] == ["VARCHAR", "SMALLINT", "VARCHAR", "FLOAT[]", "FLOAT[]", "FLOAT[]"]
    assert "dt" in sys.modules and sys.modules["dt"] is dt                         # the stage's empty dt modules did not stay
    cfg = next(m["config"] for m in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["models"] if m["name"] == "stg_pub__station_typical")
    assert cfg["hourly_export_file"] == "{{ var('pub_target').hourly_export_file }}" and cfg["station_typical_file"] == "{{ var('pub_target').station_typical_file }}"
    assert {k: p.resolve() for k, p in RULES.items()} == {k: REPO / "dt" / "publish" / f"{k}.py" for k in RULES}
    assert cfg["fiscal_calendar_file"] == "{{ var('pub_target').fiscal_calendar_file }}" and CALENDAR.resolve() == REPO / "dt" / "core" / "fiscal_calendar.py"
    assert cfg["run_id"] == "{{ env_var(var('pub_target').run_id_var, '') }}" and cfg["tags"] == ["pub_after_series"]
    assert stage.RUN_ID.pattern == PUB["run_id_pattern"].strip("^$")
    with pytest.raises(ValueError, match="not a publication run id"):
        run_stage(database(), run="r1'; drop")


# ---- the model and its tests, compiled and run in DuckDB --------------------------------------------------------------------------------------

REFS = {"stg_pub__station_typical": "stg_pub__station_typical", "pub_station_typical": "pgdt_pub.pub.station_typical"}


def render(path, run="r1"):
    """A data test as dbt renders it: compiled's context, and source() resolving to the attached table."""
    return jinja2.Environment().from_string(path.read_text(encoding="utf-8")).render(
        var=VARS.__getitem__, config=lambda **kw: "", ref=REFS.get, env_var=lambda k, d="": {PUB["run_id_var"]: run}.get(k, d),
        source=lambda s, t: {("pgdt_pub", "estimated_net_flow"): "pgdt_pub.pub.station_series"}[s, t])


def model_config():
    captured = {}
    compiled(MODEL, REFS, captured=captured)
    return captured | next(m["config"] for m in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["models"] if m["name"] == "pub_station_typical")


def stage_table(con, run="r1"):
    run_stage(con, run)
    con.execute("create or replace table stg_pub__station_typical as select * from stg_pub__station_typical_rows")


def build(con, run="r1"):
    stage_table(con, run)
    con.execute("create or replace temp table pub_station_typical__dbt_tmp as " + compiled(MODEL, REFS, run))
    return con.execute(merge_sql("pgdt_pub.pub.station_typical", "pub_station_typical__dbt_tmp", model_config())).fetchone()[0]


def table(con, run=None):
    where = "" if run is None else f" where run_id = '{run}'"
    return con.execute(f"select * from pgdt_pub.pub.station_typical{where} order by run_id, station_key, month, daytype").fetchall()  # noqa: S608 (the test's runs)


def test_the_merge_inserts_the_runs_rows_a_second_build_changes_nothing_and_the_other_run_stays_byte_equal():
    con = database()
    other = con.execute("select * from pgdt_pub.pub.station_typical where run_id = 'r0' order by month, daytype").fetchall()
    stage_table(con)
    assert len(con.execute(render(SERVED)).fetchall()) == 24 * 5                                         # nothing served yet: every staged row
    assert build(con) == 24 * 5 and len(table(con, "r1")) == 24 * 5
    assert con.execute(render(SERVED)).fetchall() == [] and con.execute(render(STOPS)).fetchall() == []
    after = table(con)
    build(con)
    assert table(con) == after and table(con, "r0") == other                                             # a second build changes nothing


def test_a_changed_value_is_updated_and_caught_by_the_test_until_then():
    con = database()
    build(con)
    want = table(con, "r1")
    con.execute("update pgdt_pub.pub.station_typical set gross = list_transform(gross, lambda x: x + 1)"
                " where run_id = 'r1' and station_key = 'C/3' and month = 7 and daytype = 'weekend'")
    assert sorted(con.execute(render(SERVED)).fetchall()) == [("pub.station_typical: served, not staged", "C/3", 7, "weekend"),
                                                              ("pub.station_typical: staged, not served", "C/3", 7, "weekend")]
    build(con)
    assert table(con, "r1") == want and con.execute(render(SERVED)).fetchall() == []


def test_the_stops_catch_a_stray_station_of_the_run_and_a_station_without_its_24_rows():
    con = database()
    build(con)
    con.execute("insert into pgdt_pub.pub.station_typical select 'r1', 'X/9', month, daytype, net, gross, pv from pgdt_pub.pub.station_typical"
                " where run_id = 'r1' and station_key = 'C/3'")
    assert con.execute(render(STOPS)).fetchall() == [("the run's pub.station_typical holds a station without a series", "X/9")]
    con.execute("delete from pgdt_pub.pub.station_typical where station_key = 'X/9'")
    con.execute("delete from stg_pub__station_typical where station_key = 'A/01' and month = 2 and daytype = 'weekday'")
    con.execute("insert into stg_pub__station_typical select 'Y/1', month, daytype, net, gross, pv from stg_pub__station_typical where station_key = 'C/3'")
    assert sorted(con.execute(render(STOPS)).fetchall()) == [("stg_pub__station_typical: a station of the series has not its 24 rows", "A/01"),
                                                             ("stg_pub__station_typical: a station without a series has rows", "Y/1")]


def test_the_model_merges_on_the_rows_key_after_the_series_and_never_creates_its_table():
    config = model_config()
    assert (config["materialized"], config["incremental_strategy"], config["alias"]) == ("incremental", "merge", "station_typical")
    assert config["unique_key"] == ["run_id", "station_key", "month", "daytype"] and config["full_refresh"] is False and "schema" not in config
    assert config["tags"] == ["pub_after_series"] and config["grants"] == {"select": ["pub_api_internal", "pub_api_ro"]}
    assert config["merge_clauses"]["when_matched"] == [{"action": "update", "mode": "explicit",
                                                        "update": {v: f"DBT_INTERNAL_SOURCE.{v}" for v in VARIABLES}}]
    with pytest.raises(CompilerError, match="never creates the table"):
        compiled(MODEL, REFS, incremental=False)
    with pytest.raises(CompilerError, match="not a publication run id"):
        compiled(MODEL, REFS, run="r1'; drop")
    for test in (SERVED, STOPS):
        assert "config(tags=['pub_after_series'])" in test.read_text(encoding="utf-8"), test.name


def test_the_runbook_builds_the_typical_days_in_step_5_and_names_the_migration():
    text = (REPO / "RUNBOOK.md").read_text(encoding="utf-8")
    section = text[text.index("## Building pub.key_number"):text.index("## Warehouse of record on ESI")]
    assert "pub_station_typical" in section and "stg_pub__station_typical" in section and MIGRATION.name in section
    assert "typical days" in section[section.index("# 5. each run"):] and "load_station_typical" not in text


# ---- the migration, as text ---------------------------------------------------------------------------------------------------------------------

SQL = MIGRATION.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", line) for line in SQL.splitlines())
FLAT = " ".join(CODE.split())
FUNCTION = "metadata.key_number_build_refuses_sealed_run()"


def test_the_migration_is_the_newest_of_both_databases_and_runs_only_in_pgdt_pub_without_transaction_control():
    # a later migration's pull request bounds this to the versions below its own: pub_202612230200 (#1564) came after it
    assert apply_pub.version_of(MIGRATION) == "pub_202612230100" == [v for v in map(apply_pub.version_of, apply_pub.files()) if v < "pub_202612230200"][-1]
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above.index(MIGRATION.name) == above.index("migrate_pub_202612230200_scenario_result_hourly.sql") - 1 and migrate.TARGETS["pub"]["pattern"].match(MIGRATION.name)
    assert max(n for p in (REPO / "db").glob("migrate_*.sql") if (n := int(re.match(r"migrate_(\d+)_", p.name)[1])) < 202612231100) < 202612230100  # migrate_202612231100 (#1629) came after it
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == "" and "current_database() <> 'pgdt_pub'" in CODE[first:first + 300]
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE) and not re.search(r"(?i)WITH +PASSWORD|ENCRYPTED +PASSWORD|PASSWORD +'", CODE)


def test_it_grants_select_insert_and_the_three_arrays_never_delete_and_adds_the_trigger_on_the_existing_function():
    assert re.findall(r"(?m)^GRANT .*$", CODE) == ["GRANT SELECT, INSERT ON pub.station_typical TO pub_build_w;",
                                                    "GRANT UPDATE (net, gross, pv) ON pub.station_typical TO pub_build_w;"]
    assert "DELETE ON" not in FLAT and "FUNCTION metadata" not in FLAT.replace(f"EXECUTE FUNCTION {FUNCTION}", "") and "CREATE ROLE" not in FLAT
    assert ("CREATE OR REPLACE TRIGGER station_typical_build_refuses_sealed_run BEFORE INSERT OR UPDATE ON pub.station_typical FOR EACH ROW "
            f"WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION {FUNCTION};") in FLAT
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("GRANT") < FLAT.index("CREATE OR REPLACE TRIGGER") < FLAT.index("RESET ROLE;")
    assert "COMMENT ON ROLE pub_build_w IS" in FLAT


def test_the_closing_assertions_read_the_roles_exact_holdings_in_grants_yml_and_seven_triggers_and_the_reversal_is_written():
    tail = FLAT[FLAT.index("RESET ROLE;"):]
    role = before_series()                                                       # grants.yml without migrate_pub_202612230900 (#1613)
    later = {(t, p) for t in ("pub.service_area", "pub.frames", "pub.station_rank", "pub_internal.station_rank_strict", "pub.finding", "pub_internal.finding", "pub.lens_unit", "pub.lens_frame") for p in ("SELECT", "INSERT", "UPDATE")}   # 202612230300, 0400, 0500
    held = {(t, p.upper()) for p in ("select", "insert", "delete", "update") for t in role[p]} - later
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([A-Z]+)'\)", tail[tail.index("NOT IN"):])) == held
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([a-z_]+)'\)", tail)) == {(t, c) for t, cs in role["update"].items() if t not in ("pub.service_area", "pub.frames", "pub.station_rank", "pub_internal.station_rank_strict", "pub.finding", "pub_internal.finding", "pub.lens_unit", "pub.lens_frame") for c in cs}
    assert role["update"]["pub.station_typical"] == list(VARIABLES) and "pub.station_typical" not in role["delete"]
    assert "pub.station_typical" in role["select"] and "pub.station_typical" in role["insert"]
    assert ("unnest(ARRAY['pub.key_number', 'pub.product_copy', 'pub.station', 'pub_internal.station_internal', 'pub.area', 'metadata.build_definition', "
            "'pub.station_typical'])" in tail and "tgenabled = 'O'" in tail)
    assert "unnest(ARRAY['run_id', 'station_key', 'month', 'daytype'])" in tail                        # no key column may be updated
    reversal = " ".join(line.removeprefix("--").strip() for line in SQL[SQL.index("-- Reversal"):].split("\n\n", 1)[0].splitlines())
    for step in ("DROP TRIGGER station_typical_build_refuses_sealed_run ON pub.station_typical;",
                 "REVOKE UPDATE (net, gross, pv) ON pub.station_typical FROM pub_build_w;", "REVOKE SELECT, INSERT ON pub.station_typical FROM pub_build_w;"):
        assert step in reversal, step
