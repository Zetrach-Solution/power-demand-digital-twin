"""The service areas built by dbt (#1580, epic #1395): the stage dbt/models/pub_build/stg_pub__service_area.py (a Python model over
dt/publish/service_areas.py, loaded by path), its definition stage, the model pub_service_area (an incremental merge on run_id and station_key that
updates the geometry, the label point and the frame column), the definitions' union in pub_build_definition, the tests in dbt/tests/pub_build/ and the
migration that extends pub_build_w to pub.service_area. dbt is not in the engine's lock, so the SQL files are compiled here the way dbt renders them and
run in DuckDB, the merges as dbt-duckdb's merge strategy writes them from the models' merge_clauses, and the Python model is called with a DuckDB
session and without the dt package, as dbt's environment has none.

Parity: the stage's rows and definitions are the retired loader's, db/pub/load_service_areas.py over the rule at BASE, both read through git show. On
the loader's side the rows are the COPY blocks its script sent (json.dumps of each geometry); on the stage's side the same export is read by the
source's reader. Rows, definitions and the content hash of the served body are equal case by case. A clone without BASE skips."""
import contextlib
import importlib.util
import json
import pathlib
import re
import subprocess
import sys
import types

import duckdb
import jinja2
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
from test_pub_legend_scale import merge_sql as definition_merge_sql  # noqa: E402
from test_pub_station_roster import VARS, CompilerError, compiled, merge_sql  # noqa: E402

import dt.publish  # noqa: E402
from dt.publish import service_areas as rule_now  # noqa: E402

DBT = REPO / "dbt"
STAGE = DBT / "models" / "pub_build" / "stg_pub__service_area.py"
DEFINITION_STAGE = DBT / "models" / "pub_build" / "stg_pub__service_area_definition.sql"
MODEL = DBT / "models" / "pub_build" / "pub_service_area.sql"
DEFINITION_MODEL = DBT / "models" / "pub_build" / "pub_build_definition.sql"
PROPS = DBT / "models" / "pub_build" / "pub_build.yml"
SERVED = DBT / "tests" / "pub_build" / "pub_service_area_is_the_stage.sql"
STOPS = DBT / "tests" / "pub_build" / "stg_pub__service_area_stops.sql"
DEFINITIONS_SERVED = DBT / "tests" / "pub_build" / "pub_build_definition_is_the_stage.sql"
MIGRATION = REPO / "db" / "pub" / "migrate_pub_202612230300_service_area_build.sql"
PUB = VARS["pub_target"]
BASE = "b949012cd482cddb55b1da5a0d52150e95a9d3d3"                              # main before #1580 retired the loader
RULE = DBT / PUB["service_areas_file"]
COLUMNS = ("station_key", "geometry", "label_lon", "label_lat", "frame_col")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stage = _load("stg_pub__service_area", STAGE)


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


# ---- the fixture: the export's lines, as db/pub/service_area_input.sql writes them -------------------------------------------------------------

def square(x, y, size=0.02):
    return [[[x, y], [x + size, y], [x + size, y + size], [x, y + size], [x, y]]]


def line(key, parts=None, lon=None, lat=None):
    g = None if parts is None else {"type": "MultiPolygon", "coordinates": parts}
    c = None if parts is None else [round(parts[0][0][0][0] + 0.005, 4), round(parts[0][0][0][1] + 0.005, 4)]
    return json.dumps({"key": key, "g": g, "c": c, "lon": lon, "lat": lat})


FIXTURE = [                                                                     # file order: not the keys' byte order
    line("TEPCO/t2", [square(139.70, 35.60)], 139.71, 35.61),                   # two neighbours sharing an edge
    line("TEPCO/t10", [square(139.72, 35.60)], 139.73, 35.61),
    line("KANSAI/k1", [square(135.40, 34.60), square(135.50, 34.70, 0.01)], 135.41, 34.61),   # an island: two parts
    line("A/1", None, 135.1234567, 35.5),                                       # no polygon: a Point at the register's coordinates
    line("A/0"),                                                                # neither: the JSON value null
    line("CHUBU/c'1", [square(136.90, 35.10)], 136.91, 35.11),
    line("a/1", [square(130.40, 33.50)], 130.41, 33.51),
    line("B/2", [square(141.30, 43.00, 0.03)], 141.31, 43.01),
]
CASES = {
    "fixture": FIXTURE,
    "overlap": [line("A/1", [square(139.70, 35.60)]), line("A/2", [[[[139.71, 35.60], [139.73, 35.60], [139.73, 35.62], [139.71, 35.62], [139.71, 35.60]]]])],
    "repeated": [FIXTURE[0], FIXTURE[3], FIXTURE[0]],
}


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    """The loader and its rule as they were at BASE, imported from copies; the loader imports the rule at BASE."""
    folder, files = tmp_path_factory.mktemp("base"), {}
    for name, path in (("service_areas", "dt/publish/service_areas.py"), ("load_service_areas", "db/pub/load_service_areas.py")):
        got = subprocess.run(["git", "-C", str(REPO), "show", f"{BASE}:{path}"], capture_output=True, text=True, encoding="utf-8")
        if got.returncode != 0:
            pytest.skip(f"this clone does not hold {BASE}")
        files[name] = folder / f"{name}_at_base.py"
        files[name].write_text(got.stdout, encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        rule = _load("service_areas_at_base", files["service_areas"])
        mp.setattr(dt.publish, "service_areas", rule, raising=False)
        mp.setitem(sys.modules, "dt.publish.service_areas", rule)
        loader = _load("load_service_areas_at_base", files["load_service_areas"])
    assert loader.service_areas is rule
    return types.SimpleNamespace(rule=rule, loader=loader)


def copy_rows(script, table, columns):
    body = script.split(f"COPY {table} ({', '.join(columns)}) FROM STDIN;\n", 1)[1].split("\\.\n", 1)[0]
    return [tuple(None if v == chr(92) + "N" else v for v in r.split("\t")) for r in body.splitlines()]


def old(base, lines, monkeypatch):
    """(rows, definitions) as the retired loader sent them: its steps from parse_input to the script, the rows and definitions read off its COPY blocks."""
    geo, units = base.rule.parse_input(lines)
    monkeypatch.setattr(base.rule, "register_count", lambda: len(units))       # the loader's build reads the register count of docs/key_numbers.json
    rows, definitions = base.rule.build(geo, units, base.loader.TOLERANCE_DEG)
    assert sum(r["geometry"] is None for r in rows) == int(definitions["service_area_unplaced"][0])
    script = base.loader.script("r1", rows, definitions, commit=False)
    areas = [(k, g, None if lon is None else float(lon), None if lat is None else float(lat), int(i))
             for k, g, lon, lat, i in copy_rows(script, "sa_in", base.loader.AREA_COLUMNS)]
    return areas, copy_rows(script, "sd_in", ("name", "value", "unit"))


class Config:                                                                       # dbt's `dbt.config`: called with the model's config, and read with get
    def __init__(self):
        self.seen = {}

    def __call__(self, **kw):
        self.seen.update(kw)

    def get(self, name):
        return {"service_areas_file": str(RULE)}[name]


def source_table():
    (src,) = [s for s in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["sources"] if s["name"] == "pub_inputs"]
    return next(t for t in src["tables"] if t["name"] == "service_area")


def run_stage(path, session=None, coverage=None):
    """The Python model called as dbt calls it, without the dt package: the source is its external_location rendered with the file in the environment,
    and stg_pub__key_number a table holding stations.headline."""
    session = session or duckdb.connect()
    session.execute("create or replace table key_number_stage (key varchar, value varchar)")
    session.execute("insert into key_number_stage values ('stations.headline', ?), ('stations.estimated', '1')", [str(coverage)])
    location = jinja2.Environment().from_string(source_table()["config"]["meta"]["external_location"]).render(
        env_var=lambda k, d="": {"PGDT_PUB_SERVICE_AREA_INPUT": str(path)}.get(k, d))
    dbt = types.SimpleNamespace(config=Config(), source=lambda s, t: session.sql(f"select * from {location}"),
                                ref=lambda name: session.table({"stg_pub__key_number": "key_number_stage"}[name]))
    with without_dt():
        return stage.model(dbt, session), dbt.config


def write(tmp_path, lines):
    path = tmp_path / "service_area_input.jsonl"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def new(tmp_path, lines, session=None):
    session = session or duckdb.connect()
    relation, _ = run_stage(write(tmp_path, lines), session, coverage=len(lines))
    return relation.fetchall(), session.execute("select name, value, unit from memory.main.stg_pub__service_area_definition_rows").fetchall()


# ---- parity with the retired loader -----------------------------------------------------------------------------------------------------------

def test_the_stage_is_the_retired_loaders_rows_definitions_and_content_hash(base, tmp_path, monkeypatch):
    want_rows, want_defs = old(base, FIXTURE, monkeypatch)
    got_rows, got_defs = new(tmp_path, FIXTURE)
    assert got_rows == want_rows and len(got_rows) == 8                          # value for value, the geometry's text included, in the file's order
    assert sorted(got_defs) == sorted(want_defs) and len(got_defs) == 24
    assert [r[0] for r in got_rows] == [json.loads(x)["key"] for x in FIXTURE] and [r[4] for r in got_rows] == list(range(8))
    defs = {n: v for n, v, _ in got_defs}
    body = rule_now.collection([{"frame_col": r[4], "geometry": json.loads(r[1])} for r in got_rows], defs)
    assert rule_now.content_hash(body) == dict((n, v) for n, v, _ in want_defs)["service_area_content_hash"] == defs["service_area_content_hash"]
    kinds = {r[0]: json.loads(r[1]) and json.loads(r[1])["type"] for r in got_rows}
    assert kinds["KANSAI/k1"] == "MultiPolygon" and kinds["A/1"] == "Point" and kinds["A/0"] is None
    assert [r for r in got_rows if r[0] == "A/0"] == [("A/0", "null", None, None, 4)] and defs["service_area_unplaced"] == "1"
    assert all(list(json.loads(r[1])) == ["type", "coordinates"] for r in got_rows if r[1] != "null")    # jsonb's key order: the shorter key first


@pytest.mark.parametrize(("name", "words"), [("overlap", "two service areas overlap by"), ("repeated", "appears twice in the input")])
def test_both_stop_alike_on_an_overlap_above_the_limit_and_on_a_repeated_key(name, words, base, tmp_path, monkeypatch):
    with pytest.raises(SystemExit) as was:
        old(base, CASES[name], monkeypatch)
    with pytest.raises(ValueError) as now:
        new(tmp_path, CASES[name])
    assert str(was.value) == str(now.value) and words in str(now.value)


def test_a_register_count_other_than_the_headline_and_a_gap_in_the_row_numbers_stop_the_stage(tmp_path):
    with pytest.raises(ValueError, match="8 units, but the register has 9"):
        run_stage(write(tmp_path, FIXTURE), coverage=9)
    with pytest.raises(ValueError, match="row numbers are not 1 to n"):
        stage.in_file_order([("{}", 1), ("{}", 3)])
    assert stage.in_file_order([("b", 2), ("a", 1)]) == ["a", "b"]
    for values in ([], ["8", "8"], ["8.0"]):
        with pytest.raises(ValueError, match="stations.headline"):
            stage.headline(values)


def test_an_unplaced_count_that_differs_from_the_rules_stops_the_stage(tmp_path, monkeypatch):
    real = rule_now.build

    def wrong(*args, **kw):
        rows, definitions = real(*args, **kw)
        return rows, {**definitions, "service_area_unplaced": ("0", "units")}
    module = types.SimpleNamespace(parse_input=rule_now.parse_input, build=wrong, TOLERANCE_DEG=rule_now.TOLERANCE_DEG)
    monkeypatch.setattr(stage, "_module", lambda name, path: module)
    with pytest.raises(ValueError, match="1 units have no geometry, but the build records service_area_unplaced = 0"):
        stage.rows(FIXTURE, 8, str(RULE))


def test_the_rule_is_base_with_the_tolerance_moved_in_and_the_stage_loads_without_dt(base):
    text = RULE.read_text(encoding="utf-8")
    moved = [x for x in text.splitlines() if x.startswith("TOLERANCE_DEG = ")]
    assert moved == ["TOLERANCE_DEG = 0.003  # the grid db/pub/service_area_input.sql snaps to, recorded as service_area_tolerance_deg (a test holds the two equal)"]
    got = subprocess.run(["git", "-C", str(REPO), "show", f"{BASE}:dt/publish/service_areas.py"], capture_output=True, text=True, encoding="utf-8")
    assert got.stdout == text.replace(moved[0] + "\n", "") and rule_now.TOLERANCE_DEG == base.loader.TOLERANCE_DEG
    imported = set(re.findall(r"(?m)^(?:import|from) (\w+)", text + STAGE.read_text(encoding="utf-8")))
    assert imported <= set(sys.stdlib_module_names) | {"numpy", "shapely"}, imported
    stage_text = STAGE.read_text(encoding="utf-8")
    assert not re.search(r"\{[{%#]|[#}%]\}", stage_text)          # one of dbt's render characters and dbt parse renders it as Jinja, which drops its last newline


def test_the_python_model_its_config_and_its_source(tmp_path):
    relation, config = run_stage(write(tmp_path, FIXTURE), coverage=8)
    assert config.seen == {"materialized": "table", "database": "memory"}
    assert relation.columns == list(COLUMNS) and [str(t) for t in relation.types] == ["VARCHAR", "JSON", "DOUBLE", "DOUBLE", "INTEGER"]
    assert "dt" in sys.modules and sys.modules["dt"] is dt
    models = {m["name"]: m for m in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["models"]}
    assert models["stg_pub__service_area"]["config"]["service_areas_file"] == "{{ var('pub_target').service_areas_file }}"
    assert RULE.resolve() == REPO / "dt" / "publish" / "service_areas.py"
    assert "tags" not in models["stg_pub__service_area"]["config"] and "tags" not in models["pub_service_area"]["config"]
    assert source_table()["config"]["meta"]["external_location"] == "read_ndjson_objects('{{ env_var('PGDT_PUB_SERVICE_AREA_INPUT', '') }}') with ordinality"
    assert "service_area_input.sql" in source_table()["description"] and "pgdt_ops_ro" in source_table()["description"]


# ---- the models and their tests, compiled and run in DuckDB --------------------------------------------------------------------------------------

REFS = {"stg_pub__service_area": "stg_pub__service_area", "stg_pub__service_area_definition": "stg_pub__service_area_definition",
        "stg_pub__legend_scale": "stg_pub__legend_scale", "pub_service_area": "pgdt_pub.pub.service_area", "pub_station": "pgdt_pub.pub.station",
        "pub_build_definition": "pgdt_pub.metadata.build_definition", "stg_pub__frames_definition": "stg_pub__frames_definition",
        "stg_pub__lens_definition": "stg_pub__lens_definition", "stg_pub__headroom_definition": "stg_pub__headroom_definition",
        "stg_pub__build_values": "stg_pub__build_values"}


def database(tmp_path, lines=FIXTURE):
    """An in-memory DuckDB with pgdt_pub attached as the pub target attaches it: the run r1's stations, another run r0's service area, and the stages."""
    con = duckdb.connect()
    con.execute("attach ':memory:' as pgdt_pub")
    for schema in ("pub", "metadata"):
        con.execute(f"create schema pgdt_pub.{schema}")
    con.execute("create table pgdt_pub.pub.station (run_id varchar, station_key varchar, primary key (run_id, station_key))")
    con.execute("create table pgdt_pub.pub.service_area (run_id varchar not null, station_key varchar not null, geometry json not null, label_lon double,"
                " label_lat double, frame_col integer, primary key (run_id, station_key))")
    con.execute("create table pgdt_pub.metadata.build_definition (run_id varchar, name varchar, value varchar, unit varchar, primary key (run_id, name))")
    con.executemany("insert into pgdt_pub.pub.station values ('r1', ?)", [[json.loads(x)["key"]] for x in lines])
    con.execute("""insert into pgdt_pub.pub.service_area values ('r0', 'A/0', '{"type": "Point", "coordinates": [1.0, 2.0]}', 1.0, 2.0, 0)""")
    con.execute("insert into pgdt_pub.metadata.build_definition values ('r0', 'service_area_unplaced', '7', 'units')")
    run_stage(write(tmp_path, lines), con, coverage=len(lines))
    con.execute("create or replace table stg_pub__service_area as select * from stg_pub__service_area_rows")
    con.execute("create or replace table stg_pub__service_area_definition as " + compiled(DEFINITION_STAGE, REFS))
    for name in ("stg_pub__legend_scale", "stg_pub__frames_definition", "stg_pub__lens_definition",   # empty here, held by their own tests
                 "stg_pub__headroom_definition", "stg_pub__build_values"):                            # (#1591, #1609, #1671, #1791)
        con.execute(f"create or replace table {name} (name varchar, value varchar, unit varchar)")
    return con


def model_config(path=MODEL, name="pub_service_area"):
    captured = {}
    compiled(path, REFS, captured=captured)
    return captured | next(m["config"] for m in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["models"] if m["name"] == name)


def build(con, run="r1"):
    con.execute("create or replace temp table pub_service_area__dbt_tmp as " + compiled(MODEL, REFS, run))
    return con.execute(merge_sql("pgdt_pub.pub.service_area", "pub_service_area__dbt_tmp", model_config())).fetchone()[0]


def table(con, run=None):
    where = "" if run is None else f" where run_id = '{run}'"
    return con.execute(f"select run_id, station_key, cast(geometry as varchar), label_lon, label_lat, frame_col from pgdt_pub.pub.service_area{where}"  # noqa: S608
                       " order by run_id, station_key").fetchall()


def test_the_merge_inserts_a_second_build_changes_nothing_a_change_is_updated_and_the_other_run_stays_byte_equal(tmp_path):
    con = database(tmp_path)
    other = table(con, "r0")
    assert len(con.execute(compiled(SERVED, REFS)).fetchall()) == 8                                     # nothing served yet: every staged row
    assert con.execute(compiled(STOPS, REFS)).fetchall() == []
    assert build(con) == 8 and con.execute(compiled(SERVED, REFS)).fetchall() == []
    after = table(con)
    assert con.execute("select count(*) from pgdt_pub.pub.service_area where run_id = 'r1' and station_key = 'A/0' and geometry is not null"
                       " and cast(geometry as varchar) = 'null' and label_lon is null").fetchone()[0] == 1             # the JSON value null, not an SQL null
    build(con)
    assert table(con) == after and table(con, "r0") == other                                            # a second build changes nothing
    con.execute("""update pgdt_pub.pub.service_area set geometry = '{"type":"Point","coordinates":[0.0,0.0]}', frame_col = 9 where run_id = 'r1' and station_key = 'B/2'""")
    assert sorted(con.execute(compiled(SERVED, REFS)).fetchall()) == [("pub.service_area: served, not staged", "B/2"), ("pub.service_area: staged, not served", "B/2")]
    build(con)
    assert table(con) == after and table(con, "r0") == other and con.execute(compiled(SERVED, REFS)).fetchall() == []


def test_a_geometry_as_jsonb_prints_it_passes_the_is_the_stage_test(tmp_path):
    con = database(tmp_path)
    build(con)
    for key, text in con.execute("select station_key, cast(geometry as varchar) from pgdt_pub.pub.service_area where run_id = 'r1'").fetchall():
        jsonb = json.dumps(json.loads(text))                                                            # jsonb's spacing: ", " and ": "
        assert text == "null" or (jsonb != text and ", " in jsonb)
        con.execute("update pgdt_pub.pub.service_area set geometry = ? where run_id = 'r1' and station_key = ?", [jsonb, key])
    assert con.execute(compiled(SERVED, REFS)).fetchall() == []


def test_the_stops_catch_a_stray_a_roster_that_differs_and_a_frame_column_out_of_line(tmp_path):
    con = database(tmp_path)
    build(con)
    con.execute("""insert into pgdt_pub.pub.service_area values ('r1', 'X/9', 'null', null, null, 8)""")
    assert con.execute(compiled(STOPS, REFS)).fetchall() == [("the run's pub.service_area holds a station the stage does not", "X/9")]
    con.execute("delete from pgdt_pub.pub.service_area where station_key = 'X/9'")
    con.execute("delete from pgdt_pub.pub.station where station_key = 'a/1'")
    con.execute("insert into pgdt_pub.pub.station values ('r1', 'Z/1')")
    con.execute("update stg_pub__service_area set frame_col = 9 where station_key = 'B/2'")
    assert sorted(con.execute(compiled(STOPS, REFS)).fetchall()) == [
        ("frame_col is not 0 to n-1, each once", None), ("the run's pub.station holds a station the stage does not", "Z/1"),
        ("the stage holds a station the run's pub.station does not", "a/1")]


def test_the_definitions_are_recorded_with_the_legend_scale_and_never_overwritten(tmp_path):
    con = database(tmp_path)
    con.execute("insert into stg_pub__legend_scale values ('legend_scale_mw', '11.5000', 'MW')")
    con.execute("create or replace temp table pub_build_definition__dbt_tmp as " + compiled(DEFINITION_MODEL, REFS))
    merge = definition_merge_sql("pgdt_pub.metadata.build_definition", "pub_build_definition__dbt_tmp", model_config(DEFINITION_MODEL, "pub_build_definition"))
    assert con.execute(merge).fetchone()[0] == 25 and con.execute(compiled(DEFINITIONS_SERVED, REFS)).fetchall() == []
    held = con.execute("select name, value, unit from pgdt_pub.metadata.build_definition where run_id = 'r1' and name like 'service_area_%'").fetchall()
    assert sorted(held) == sorted(con.execute("select * from stg_pub__service_area_definition").fetchall())
    assert ("r0", "service_area_unplaced", "7", "units") in con.execute("select * from pgdt_pub.metadata.build_definition").fetchall()
    con.execute("update pgdt_pub.metadata.build_definition set value = '0' where run_id = 'r1' and name = 'service_area_content_hash'")
    assert con.execute(merge).fetchone()[0] == 0
    assert con.execute(compiled(DEFINITIONS_SERVED, REFS)).fetchall() == [("build_definition: the run records another value than the stage", "service_area_content_hash")]


def test_the_model_merges_on_the_station_and_never_creates_its_table():
    config = model_config()
    assert (config["materialized"], config["incremental_strategy"], config["alias"]) == ("incremental", "merge", "service_area")
    assert config["unique_key"] == ["run_id", "station_key"] and config["full_refresh"] is False and "schema" not in config
    assert config["grants"] == {"select": ["pub_api_internal", "pub_api_ro"]}
    assert config["merge_clauses"]["when_matched"] == [{"action": "update", "mode": "explicit",
                                                        "update": {c: f"DBT_INTERNAL_SOURCE.{c}" for c in COLUMNS[1:]}}]
    with pytest.raises(CompilerError, match="never creates the table"):
        compiled(MODEL, REFS, incremental=False)
    with pytest.raises(CompilerError, match="not a publication run id"):
        compiled(MODEL, REFS, run="r1'; drop")


def test_the_runbook_builds_the_service_areas_in_step_4_and_their_definitions_in_step_5():
    text = (REPO / "RUNBOOK.md").read_text(encoding="utf-8")
    section = text[text.index("## Building pub.key_number"):text.index("## Warehouse of record on ESI")]
    assert "pub_service_area" in section and "stg_pub__service_area_stops" in section and MIGRATION.name in section and "load_service_areas" not in text
    step2, step4, step5 = (section[section.index(f"# {n}."):] for n in (2, 4, 5))
    assert step2.index("PGDT_PUB_SERVICE_AREA_INPUT") < step2.index("stg_pub__service_area stg_pub__service_area_definition") < step2.index("# 3.")
    assert step4.index("PGDT_PUB_SERVICE_AREA_INPUT") < step4.index("# 5.")
    assert "PGDT_PUB_SERVICE_AREA_INPUT" in step5 and "--select tag:pub_after_series stg_pub__key_number stg_pub__service_area stg_pub__service_area_definition" in step5


# ---- the migration, as text ---------------------------------------------------------------------------------------------------------------------

SQL = MIGRATION.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", x) for x in SQL.splitlines())
FLAT = " ".join(CODE.split())
FUNCTION = "metadata.key_number_build_refuses_sealed_run()"


def test_the_migration_is_the_newest_of_both_databases_and_runs_only_in_pgdt_pub_without_transaction_control():
    # a later migration's pull request bounds this to the versions below its own: pub_202612230400 (#1591) came after it
    assert apply_pub.version_of(MIGRATION) == "pub_202612230300" == [v for v in map(apply_pub.version_of, apply_pub.files()) if v < "pub_202612230400"][-1]
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above.index(MIGRATION.name) == above.index("migrate_pub_202612230400_frames_build.sql") - 1 and migrate.TARGETS["pub"]["pattern"].match(MIGRATION.name)
    assert max(n for p in (REPO / "db").glob("migrate_*.sql") if (n := int(re.match(r"migrate_(\d+)_", p.name)[1])) < 202612231100) < 202612230300  # migrate_202612231100 (#1629) came after it
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == "" and "current_database() <> 'pgdt_pub'" in CODE[first:first + 300]
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE) and not re.search(r"(?i)WITH +PASSWORD|ENCRYPTED +PASSWORD|PASSWORD +'", CODE)


def test_it_grants_select_insert_and_the_four_columns_never_delete_and_adds_the_trigger_on_the_existing_function():
    assert re.findall(r"(?m)^GRANT .*$", CODE) == ["GRANT SELECT, INSERT ON pub.service_area TO pub_build_w;",
                                                    "GRANT UPDATE (geometry, label_lon, label_lat, frame_col) ON pub.service_area TO pub_build_w;"]
    assert "DELETE ON" not in FLAT and "FUNCTION metadata" not in FLAT.replace(f"EXECUTE FUNCTION {FUNCTION}", "") and "CREATE ROLE" not in FLAT
    assert ("CREATE OR REPLACE TRIGGER service_area_build_refuses_sealed_run BEFORE INSERT OR UPDATE ON pub.service_area FOR EACH ROW "
            f"WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION {FUNCTION};") in FLAT
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("GRANT") < FLAT.index("CREATE OR REPLACE TRIGGER") < FLAT.index("RESET ROLE;")
    assert "COMMENT ON ROLE pub_build_w IS" in FLAT


def test_the_closing_assertions_read_the_roles_exact_holdings_in_grants_yml_and_eight_triggers_and_the_reversal_is_written():
    tail = FLAT[FLAT.index("RESET ROLE;"):]
    role = before_series()                                                       # grants.yml without migrate_pub_202612230900 (#1613)
    later = {(t, p) for t in ("pub.frames", "pub.station_rank", "pub_internal.station_rank_strict", "pub.finding", "pub_internal.finding", "pub.lens_unit", "pub.lens_frame") for p in ("SELECT", "INSERT", "UPDATE")}   # 202612230400 (#1591), 202612230500 (#1598)
    held = {(t, p.upper()) for p in ("select", "insert", "delete", "update") for t in role[p]} - later
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([A-Z]+)'\)", tail[tail.index("NOT IN"):])) == held
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([a-z_]+)'\)", tail)) == {(t, c) for t, cs in role["update"].items() if t not in ("pub.frames", "pub.station_rank", "pub_internal.station_rank_strict", "pub.finding", "pub_internal.finding", "pub.lens_unit", "pub.lens_frame") for c in cs}
    assert role["update"]["pub.service_area"] == list(COLUMNS[1:]) and "pub.service_area" not in role["delete"]
    assert "pub.service_area" in role["select"] and "pub.service_area" in role["insert"]
    assert ("unnest(ARRAY['pub.key_number', 'pub.product_copy', 'pub.station', 'pub_internal.station_internal', 'pub.area', 'metadata.build_definition', "
            "'pub.station_typical', 'pub.service_area'])" in tail and "tgenabled = 'O'" in tail)
    assert "unnest(ARRAY['run_id', 'station_key'])" in tail                                             # no key column may be updated
    reversal = " ".join(x.removeprefix("--").strip() for x in SQL[SQL.index("-- Reversal"):].split("\n\n", 1)[0].splitlines())
    for step in ("DROP TRIGGER service_area_build_refuses_sealed_run ON pub.service_area;",
                 "REVOKE UPDATE (geometry, label_lon, label_lat, frame_col) ON pub.service_area FROM pub_build_w;",
                 "REVOKE SELECT, INSERT ON pub.service_area FROM pub_build_w;"):
        assert step in reversal, step
