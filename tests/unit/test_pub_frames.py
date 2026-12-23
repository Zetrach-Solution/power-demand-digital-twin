"""The member frames built by dbt (#1591, epic #1395): the stage dbt/models/pub_build/stg_pub__frames.py (a Python model over dt/publish/station_frames.py,
loaded by path with hourly_export and disclosure_rules), its definition stage, the model pub_frames (an incremental merge on run_id and variable that
updates frame and column_order), the definitions' union in pub_build_definition, the tests in dbt/tests/pub_build/ and the migration that extends
pub_build_w to pub.frames. dbt is not in the engine's lock, so the SQL files are compiled here the way dbt renders them and run in DuckDB, the merges as
dbt-duckdb's merge strategy writes them from the models' merge_clauses, and the Python model is called with a DuckDB session and without the dt package.

Parity: the stage's frames and definitions are the retired loader's, db/pub/load_frames.py over the rule at BASE, both read through git show. The
loader's main() is driven in its dry run with apply_pub.psql replaced by a fake that answers from the fixture, and the frame is decoded from the hex
of the COPY it sent; on the stage's side the same fixture sits in DuckDB tables. Frames, column orders and definitions are equal for net, pv and
demand. A clone without BASE skips."""
import contextlib
import hashlib
import importlib.util
import json
import pathlib
import re
import subprocess
import sys
import types

import duckdb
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
from test_pub_legend_scale import merge_sql as definition_merge_sql  # noqa: E402
from test_pub_station_roster import VARS, CompilerError, compiled, merge_sql  # noqa: E402

import dt.publish  # noqa: E402
from dt.db import bind  # noqa: E402

DBT = REPO / "dbt"
STAGE = DBT / "models" / "pub_build" / "stg_pub__frames.py"
DEFINITION_STAGE = DBT / "models" / "pub_build" / "stg_pub__frames_definition.sql"
MODEL = DBT / "models" / "pub_build" / "pub_frames.sql"
DEFINITION_MODEL = DBT / "models" / "pub_build" / "pub_build_definition.sql"
PROPS = DBT / "models" / "pub_build" / "pub_build.yml"
TESTS = DBT / "tests" / "pub_build"
STOPS, SERVED, HASH = (TESTS / f"{n}.sql" for n in ("stg_pub__frames_stops", "pub_frames_is_the_stage", "pub_frames_hash_is_recorded"))
DEFINITIONS_SERVED = TESTS / "pub_build_definition_is_the_stage.sql"
MIGRATION = REPO / "db" / "pub" / "migrate_pub_202612230400_frames_build.sql"
PUB = VARS["pub_target"]
BASE = "2aba68c878c273195c01cf38221077deb9c8dd60"                              # main before #1591 retired the loader
FILES = {"hourly_export_file": DBT / PUB["hourly_export_file"], "disclosure_rules_file": DBT / PUB["disclosure_rules_file"],
         "station_frames_file": DBT / PUB["station_frames_file"], "fiscal_calendar_file": DBT / PUB["fiscal_calendar_file"]}
FY, HOURS = 2024, 8760                                                          # the fixtures' year, as the run's record holds it
VARIABLES = ("net", "pv", "demand")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stage = _load("stg_pub__frames", STAGE)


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


# ---- the fixture: eight units in frame_col order (not the keys' byte order), their geometry types and series --------------------------------------

def _row(key, rng, nan=False):
    arrays = {f: rng.uniform(-50, 50, HOURS).astype("<f2") for f in ("net", "pv", "gross")}
    for a in arrays.values():
        if nan:
            a[100:110] = np.nan                                                 # NaN hours inside the series
    return {"key": key, **{f: a.tobytes() for f, a in arrays.items()}}


def _fixture():
    rng = np.random.default_rng(1591)
    units = [("TEPCO/t2", "MultiPolygon"), ("TEPCO/t10", "MultiPolygon"), ("KANSAI/k1", "MultiPolygon"), ("A/1", "Point"), ("A/0", None),
             ("CHUBU/c'1", "MultiPolygon"), ("a/1", "MultiPolygon"), ("B/2", "MultiPolygon")]
    series = [_row(k, rng, nan=(k == "A/0")) for k, _ in units if k != "CHUBU/c'1"]   # CHUBU/c'1 has no series; A/0 (a JSON null) has NaN hours
    return {"units": [(k, i, t) for i, (k, t) in enumerate(units)], "series": series, "roster": [k for k, _ in units]}


FIXTURE = _fixture()
GAP = {**FIXTURE, "units": [(k, i + 1, t) for k, i, t in FIXTURE["units"]]}
NAN = {**FIXTURE, "series": [_row("B/2", np.random.default_rng(1), nan=True) if r["key"] == "B/2" else r for r in FIXTURE["series"]]}


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    """The loader and its rule as they were at BASE, imported from copies; the loader imports the rule at BASE."""
    folder, files = tmp_path_factory.mktemp("base"), {}
    for name, path in (("hourly_export", "dt/publish/hourly_export.py"), ("station_frames", "dt/publish/station_frames.py"), ("load_frames", "db/pub/load_frames.py")):
        got = subprocess.run(["git", "-C", str(REPO), "show", f"{BASE}:{path}"], capture_output=True, text=True, encoding="utf-8")
        if got.returncode != 0:
            pytest.skip(f"this clone does not hold {BASE}")
        files[name] = folder / f"{name}_at_base.py"
        files[name].write_text(got.stdout, encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        export = _load("hourly_export_at_base", files["hourly_export"])            # BASE's rule read the year's hours from BASE's export (#1924 removed them)
        mp.setattr(dt.publish, "hourly_export", export, raising=False)
        mp.setitem(sys.modules, "dt.publish.hourly_export", export)
        rule = _load("station_frames_at_base", files["station_frames"])
        mp.setattr(dt.publish, "station_frames", rule, raising=False)
        mp.setitem(sys.modules, "dt.publish.station_frames", rule)
        loader = _load("load_frames_at_base", files["load_frames"])
    assert loader.station_frames is rule
    return types.SimpleNamespace(rule=rule, loader=loader)


def uncopy(text):
    return re.sub(r"\\(.)", lambda m: {"t": "\t", "n": "\n", "r": "\r"}.get(m[1], m[1]), text)


def sent(script):
    """(frame, column order, [(name, value, unit)]) from the loader's script: the COPY row's hex and text[] literal, and the definitions' COPY block."""
    hexed, order = script.split("COPY fr_in (frame, column_order) FROM STDIN;\n", 1)[1].split("\n", 1)[0].split("\t")
    assert hexed.startswith(chr(92) * 2 + "x")
    keys = [re.sub(r"\\(.)", r"\1", k) for k in re.findall(r'"((?:[^"\\]|\\.)*)"', uncopy(order))]
    body = script.split("COPY fd_in (name, value, unit) FROM STDIN;\n", 1)[1].split("\\.\n", 1)[0]
    defs = [tuple(None if v == chr(92) + "N" else uncopy(v) for v in r.split("\t")) for r in body.splitlines()]
    return bytes.fromhex(hexed[3:]), keys, sorted(defs)


class Fake:
    """apply_pub.psql answering the loader's reads from a case; the scripts it is sent are kept."""

    def __init__(self, case, recorded=None):
        self.case, self.recorded, self.scripts = case, recorded, []

    def __call__(self, name, sql=None, data=None, single_transaction=False, params=None):
        if data is not None:
            self.scripts.append(data.decode("utf-8"))
            frame, order, _ = sent(self.scripts[-1])
            return f"loaded\t{len(frame)}\t{len(order)}\n"
        sql = sql if params is None else bind(sql, params)
        if "FROM metadata.build_info" in sql:
            return "1\n"
        if "SELECT station_key FROM pub.station WHERE" in sql:
            return "".join(k + "\n" for k in self.case["roster"])
        if "FROM pub.service_area" in sql:
            return "".join(f"{k}\t{c}\t{t or ''}\n" for k, c, t in self.case["units"])
        if "FROM pub.station_series" in sql:
            field = sql.split("md5(")[1].split(")")[0]
            return "".join(f"{r['key']}\t{hashlib.md5(r[field]).hexdigest()}\n" for r in self.case["series"])
        if "name = 'frames_sha256'" in sql:
            return f"{self.recorded}\n"
        raise AssertionError(sql)


def old(base, case, tmp_path, monkeypatch):
    """{variable: (frame, column order, definitions)} as the retired loader sent them in its dry run: net first, then pv and demand on its hash."""
    notes = tmp_path / "tier_notes.json"
    notes.write_bytes(b"{}")
    (tmp_path / "manifest.json").write_text(json.dumps({"tier_notes_sha256": hashlib.sha256(b"{}").hexdigest(), "files": {}}), encoding="utf-8")
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.setattr(base.loader.sc, "load_notes", lambda path: {"stations": {k: {} for k in case["roster"]}})
    monkeypatch.setattr(base.loader.station_series, "plan", lambda notes, files, read: [dict(r) for r in case["series"]])
    monkeypatch.setattr(base.loader.service_areas, "register_count", lambda: len(case["units"]))
    out, recorded = {}, None
    for variable in VARIABLES:
        fake = Fake(case, recorded)
        monkeypatch.setattr(apply_pub, "psql", fake)
        assert base.loader.main(["--run-id", "r1", "--export", str(tmp_path), "--tier-notes", str(notes), "--variable", variable]) == 0
        (script,) = fake.scripts
        out[variable] = sent(script)
        recorded = recorded or dict((n, v) for n, v, _ in out["net"][2])["frames_sha256"]
    return out


# ---- the stage, called as dbt calls it, on DuckDB tables standing for pgdt_pub ----------------------------------------------------------------------

class Config:                                                                       # dbt's `dbt.config`: called with the model's config, and read with get
    def __init__(self, run="r1"):
        self.seen, self.values = {}, {"run_id": run, **{k: str(p) for k, p in FILES.items()}}

    def __call__(self, **kw):
        self.seen.update(kw)

    def get(self, name):
        return self.values[name]


def geometry(kind):
    return "null" if kind is None else json.dumps({"type": kind, "coordinates": [135.5, 34.7]})


def database(case=FIXTURE, coverage=None):
    """An in-memory DuckDB with pgdt_pub attached as the pub target attaches it: run r1 from the case, and another run r0 with a frame, its hash and a
    series of a station that is no unit of r1."""
    con = duckdb.connect()
    con.execute("attach ':memory:' as pgdt_pub")
    for schema in ("pub", "metadata"):
        con.execute(f"create schema pgdt_pub.{schema}")
    con.execute("create table pgdt_pub.pub.station (run_id varchar, station_key varchar, primary key (run_id, station_key))")
    con.execute("create table pgdt_pub.pub.service_area (run_id varchar, station_key varchar, geometry json not null, frame_col integer, primary key (run_id, station_key))")
    con.execute("create table pgdt_pub.pub.station_series (run_id varchar, station_key varchar, net blob, gross blob, pv blob, primary key (run_id, station_key))")
    con.execute("create table pgdt_pub.pub.frames (run_id varchar not null, variable varchar not null, frame blob not null, column_order varchar[] not null,"
                " primary key (run_id, variable))")
    con.execute("create table pgdt_pub.metadata.build_definition (run_id varchar, name varchar, value varchar, unit varchar, primary key (run_id, name))")
    con.execute("create table pgdt_pub.metadata.build_info (run_id varchar primary key, fiscal_year integer not null)")
    con.execute(f"insert into pgdt_pub.metadata.build_info values ('r0', {FY}), ('r1', {FY})")
    con.executemany("insert into pgdt_pub.pub.station values ('r1', ?)", [[k] for k in case["roster"]])
    con.executemany("insert into pgdt_pub.pub.service_area values ('r1', ?, ?, ?)", [[k, geometry(t), c] for k, c, t in case["units"]])
    con.executemany("insert into pgdt_pub.pub.station_series values (?, ?, ?, ?, ?)", [["r1", r["key"], r["net"], r["gross"], r["pv"]] for r in case["series"]]
                    + [["r0", "Z/9", b"\0\0", b"\0\0", b"\0\0"]])
    con.execute("insert into pgdt_pub.pub.frames values ('r0', 'net', from_hex('00ff00ff'), ['Z/9'])")
    con.execute("insert into pgdt_pub.metadata.build_definition values ('r0', 'frames_sha256', sha256(from_hex('00ff00ff')), 'sha256')")
    con.execute("create table key_number_stage (key varchar, value varchar)")
    con.execute("insert into key_number_stage values ('stations.headline', ?), ('stations.estimated', '1')", [str(coverage or len(case["units"]))])
    for name in ("stg_pub__legend_scale", "stg_pub__service_area_definition", "stg_pub__lens_definition",     # the other definitions: empty here, held by
                 "stg_pub__headroom_definition", "stg_pub__build_values"):                                    # their own tests (#1671, #1791)
        con.execute(f"create table {name} (name varchar, value varchar, unit varchar)")
    return con


def run_stage(con, run="r1"):
    refs = {"stg_pub__key_number": "key_number_stage", "pub_service_area": "pgdt_pub.pub.service_area", "pub_station": "pgdt_pub.pub.station"}
    dbt = types.SimpleNamespace(config=Config(run), ref=lambda name: con.table(refs[name]),
                                source=lambda s, t: con.table({("pgdt_pub", "estimated_net_flow"): "pgdt_pub.pub.station_series",
                                                               ("pgdt_pub", "build_info"): "pgdt_pub.metadata.build_info"}[s, t]))
    with without_dt():
        return stage.model(dbt, con), dbt.config


def new(case, **kw):
    con = database(case, **kw)
    relation, _ = run_stage(con)
    frames = {v: (bytes(f), list(o)) for v, f, o in relation.fetchall()}
    return frames, sorted(con.execute("select name, value, unit from memory.main.stg_pub__frames_definition_rows").fetchall())


# ---- parity with the retired loader -----------------------------------------------------------------------------------------------------------

def test_the_stage_is_the_retired_loaders_three_frames_byte_for_byte_with_their_column_order_and_definitions(base, tmp_path, monkeypatch):
    want = old(base, FIXTURE, tmp_path, monkeypatch)
    got, defs = new(FIXTURE)
    assert sorted(got) == sorted(VARIABLES)
    for v in VARIABLES:
        frame, order, definitions = want[v]
        assert got[v][0] == frame and len(frame) == 2 * HOURS * 8, v
        assert got[v][1] == order == FIXTURE["roster"], v
        assert set(definitions) <= set(defs), v
    assert defs == sorted(d for v in VARIABLES for d in want[v][2]) and len(defs) == 15
    named = {n: val for n, val, _ in defs}
    assert named["frames_hourly_units"] == named["frames_pv_hourly_units"] == named["frames_demand_hourly_units"] == "6"   # the Point unit is hourly
    assert named["frames_blank_units"] == "2" and named["frames_sha256"] == hashlib.sha256(got["net"][0]).hexdigest()       # JSON null and no series
    m = np.frombuffer(got["net"][0], dtype="<f2").reshape(HOURS, 8)
    assert np.isnan(m[:, 4]).all() and np.isnan(m[:, 5]).all() and np.isfinite(m[:, [0, 1, 2, 3, 6, 7]]).all()


def test_both_stop_on_a_frame_col_gap_and_on_nan_hours_of_a_placed_unit(base, tmp_path, monkeypatch):
    with pytest.raises(SystemExit, match="load the service areas first"):
        old(base, GAP, tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="frame_col is not 0 to n-1"):
        new(GAP)
    with pytest.raises(SystemExit) as was:
        old(base, NAN, tmp_path, monkeypatch)
    with pytest.raises(ValueError) as now:
        new(NAN)
    assert str(was.value) == str(now.value) == "stop: B/2 has a series that is not 8760 finite values"


def test_both_stop_on_a_pv_frame_whose_counts_differ_from_the_net_frames(base, tmp_path, monkeypatch):
    def short(build):
        def wrapped(keys, series_by_key, placed_by_key, *year, variable="net"):                  # BASE's build had no year (#1924)
            return build(keys, {k: s for k, s in series_by_key.items() if variable != "pv" or k != "B/2"}, placed_by_key, *year, variable=variable)
        return wrapped
    monkeypatch.setattr(base.rule, "build", short(base.rule.build))
    with pytest.raises(SystemExit) as was:
        old(base, FIXTURE, tmp_path, monkeypatch)
    with without_dt():
        rule = stage.rule(*(str(FILES[k]) for k in ("hourly_export_file", "disclosure_rules_file", "station_frames_file", "fiscal_calendar_file")))
    by_field = {f: {r["key"]: r[f] for r in FIXTURE["series"]} for f in ("net", "pv", "gross")}
    keys, placed = stage.units([(k, c, t or "") for k, c, t in FIXTURE["units"]], 8, FIXTURE["roster"])     # as the stage reads them: '' for a JSON null
    with pytest.raises(ValueError) as now:
        stage.frames(types.SimpleNamespace(**{**vars(rule), "build": short(rule.build)}), keys, placed, by_field, FY)
    assert str(was.value) == str(now.value) == "stop: the pv frame and the net frame differ in their blank units, which one rule over the same units cannot produce"


def test_the_stage_alone_stops_on_the_headline_the_roster_and_a_series_of_no_unit():
    with pytest.raises(ValueError, match="8 units of the run, but the register has 9"):
        new(FIXTURE, coverage=9)
    with pytest.raises(ValueError, match="not the same stations"):
        new({**FIXTURE, "roster": FIXTURE["roster"][:-1] + ["X/1"]})
    with pytest.raises(ValueError, match="1 stations of the run that are not units of pub.service_area, first 'B/2'"):
        new({**FIXTURE, "units": FIXTURE["units"][:-1], "roster": FIXTURE["roster"][:-1]})
    for values in ([], ["8", "8"], ["8.0"]):
        with pytest.raises(ValueError, match="stations.headline"):
            stage.headline(values)


def test_the_series_are_read_in_chunks_in_key_order_for_the_run_alone():
    con = database()
    run_stage(con)
    got = stage.series(con, "r1", chunk=2)
    assert sorted(got["net"]) == sorted(r["key"] for r in FIXTURE["series"]) and "Z/9" not in got["net"] and stage.CHUNK == 250
    assert all(got[f][r["key"]] == r[f] for r in FIXTURE["series"] for f in ("net", "pv", "gross"))


def test_the_rule_is_bases_but_the_runs_year_and_the_stage_loads_on_the_standard_library_and_numpy():
    got = subprocess.run(["git", "-C", str(REPO), "show", f"{BASE}:dt/publish/station_frames.py"], capture_output=True, text=True, encoding="utf-8")
    if got.returncode == 0:                                                     # #1924: the hours are the run's recorded year's, not hourly_export's constant;
        new = FILES["station_frames_file"].read_text(encoding="utf-8")          # the parity tests above hold the bytes BASE's rule gave
        assert "he.HOURS" in got.stdout and "HOURS" not in new and "def build(keys, series_by_key, placed_by_key, year, variable=\"net\"):" in new
    for path in (STAGE, *FILES.values()):
        imported = set(re.findall(r"(?m)^(?:import|from) (\w+)", path.read_text(encoding="utf-8")))
        assert imported <= set(sys.stdlib_module_names) | {"numpy", "dt"}, (path.name, imported)
    text = STAGE.read_text(encoding="utf-8")
    assert not re.search(r"\{[{%#]|[#}%]\}", text)          # one of dbt's render characters and dbt parse renders it as Jinja, which drops its last newline


def test_the_python_model_its_config_and_its_columns():
    relation, config = run_stage(database())
    assert config.seen == {"materialized": "table", "database": "memory"}
    assert relation.columns == ["variable", "frame", "column_order"] and [str(t) for t in relation.types] == ["VARCHAR", "BLOB", "VARCHAR[]"]
    assert "dt" in sys.modules and sys.modules["dt"] is dt                         # the stage's empty dt modules did not stay
    models = {m["name"]: m["config"] for m in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["models"]}
    assert {k: models["stg_pub__frames"][k] for k in FILES} == {k: "{{ var('pub_target')." + k + " }}" for k in FILES}
    assert {k: p.resolve() for k, p in FILES.items()} == {"hourly_export_file": REPO / "dt" / "publish" / "hourly_export.py",
                                                         "disclosure_rules_file": REPO / "dt" / "core" / "disclosure_rules.py",
                                                         "station_frames_file": REPO / "dt" / "publish" / "station_frames.py",
                                                         "fiscal_calendar_file": REPO / "dt" / "core" / "fiscal_calendar.py"}
    assert models["stg_pub__frames"]["run_id"] == "{{ env_var(var('pub_target').run_id_var, '') }}"
    assert all(models[n]["tags"] == ["pub_after_series"] for n in ("stg_pub__frames", "stg_pub__frames_definition", "pub_frames"))
    with pytest.raises(ValueError, match="not a publication run id"):
        run_stage(database(), run="r1'; drop")


# ---- the models and their tests, compiled and run in DuckDB --------------------------------------------------------------------------------------

REFS = {"stg_pub__frames": "stg_pub__frames", "stg_pub__frames_definition": "stg_pub__frames_definition", "pub_frames": "pgdt_pub.pub.frames",
        "pub_service_area": "pgdt_pub.pub.service_area", "pub_build_definition": "pgdt_pub.metadata.build_definition",
        "stg_pub__legend_scale": "stg_pub__legend_scale", "stg_pub__service_area_definition": "stg_pub__service_area_definition",
        "stg_pub__lens_definition": "stg_pub__lens_definition", "stg_pub__headroom_definition": "stg_pub__headroom_definition",
        "stg_pub__build_values": "stg_pub__build_values"}


def model_config(path=MODEL, name="pub_frames"):
    captured = {}
    compiled(path, REFS, captured=captured)
    return captured | next(m["config"] for m in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["models"] if m["name"] == name)


def build(con, run="r1"):
    """Step 5 for the run: the stages, pub_frames and pub_build_definition, each merge as dbt-duckdb runs it. Returns the frames' merge count."""
    run_stage(con, run)
    con.execute("create or replace table stg_pub__frames as select * from stg_pub__frames_rows")
    con.execute("create or replace table stg_pub__frames_definition as " + compiled(DEFINITION_STAGE, REFS))
    con.execute("create or replace temp table pub_frames__dbt_tmp as " + compiled(MODEL, REFS, run))
    n = con.execute(merge_sql("pgdt_pub.pub.frames", "pub_frames__dbt_tmp", model_config())).fetchone()[0]
    con.execute("create or replace temp table pub_build_definition__dbt_tmp as " + compiled(DEFINITION_MODEL, REFS, run))
    con.execute(definition_merge_sql("pgdt_pub.metadata.build_definition", "pub_build_definition__dbt_tmp", model_config(DEFINITION_MODEL, "pub_build_definition")))
    return n


def table(con, run=None):
    where = "" if run is None else f" where run_id = '{run}'"
    return con.execute(f"select run_id, variable, md5(frame), column_order from pgdt_pub.pub.frames{where} order by run_id, variable").fetchall()  # noqa: S608


def problems(con, *tests):
    return sorted(r for t in tests for r in con.execute(compiled(t, REFS)).fetchall())


def test_the_merge_inserts_a_second_build_changes_nothing_a_changed_series_is_updated_and_the_other_run_stays_byte_equal():
    con = database()
    other = con.execute("select * from pgdt_pub.pub.frames where run_id = 'r0'").fetchall()
    assert build(con) == 3 and problems(con, STOPS, SERVED, HASH, DEFINITIONS_SERVED) == []
    stored = dict(con.execute("select variable, frame from pgdt_pub.pub.frames where run_id = 'r1'").fetchall())
    assert {v: bytes(f) for v, f in stored.items()} == {v: bytes(f) for v, f, _ in con.execute("select * from stg_pub__frames").fetchall()}
    after = table(con)
    build(con)
    assert table(con) == after and con.execute("select * from pgdt_pub.pub.frames where run_id = 'r0'").fetchall() == other     # a second build changes nothing
    con.execute("update pgdt_pub.pub.station_series set pv = ? where run_id = 'r1' and station_key = 'B/2'", [np.ones(HOURS, dtype="<f2").tobytes()])
    build(con)
    changed = table(con, "r1")
    assert [r[1] for r in changed if r not in after] == ["pv"] and con.execute("select * from pgdt_pub.pub.frames where run_id = 'r0'").fetchall() == other
    assert problems(con, STOPS, SERVED) == []
    assert problems(con, HASH, DEFINITIONS_SERVED) == [("build_definition: the run records another value than the stage", "frames_pv_sha256"),
                                                       ("pub.frames: the frame's sha256 is not the one the run records", "pv")]      # the stale hash


def test_the_tests_catch_a_served_frame_that_is_not_the_stages_a_stray_variable_and_a_column_order_out_of_line():
    con = database()
    build(con)
    con.execute("update pgdt_pub.pub.frames set frame = from_hex('00') where run_id = 'r1' and variable = 'demand'")
    assert problems(con, SERVED) == [("pub.frames: served, not staged", "demand"), ("pub.frames: staged, not served", "demand")]
    assert ("pub.frames: the column order is not the run's service areas by frame_col, or the length is not 2 x the year's hours x n", "demand") in problems(con, STOPS)
    assert problems(con, HASH) == [("pub.frames: the frame's sha256 is not the one the run records", "demand")]
    con.execute("delete from stg_pub__frames where variable = 'pv'")
    con.execute("update pgdt_pub.pub.service_area set frame_col = 9 - frame_col where run_id = 'r1' and station_key in ('TEPCO/t2', 'B/2')")
    got = problems(con, STOPS)
    assert ("stg_pub__frames: the variables are not exactly net, pv and demand", "pv") in got
    assert ("stg_pub__frames: the column order is not the run's service areas by frame_col, or the length is not 2 x the year's hours x n", "net") in got


def test_the_model_merges_on_the_variable_after_the_series_and_never_creates_its_table():
    config = model_config()
    assert (config["materialized"], config["incremental_strategy"], config["alias"]) == ("incremental", "merge", "frames")
    assert config["unique_key"] == ["run_id", "variable"] and config["full_refresh"] is False and "schema" not in config
    assert config["tags"] == ["pub_after_series"] and config["grants"] == {"select": ["pub_api_internal", "pub_api_ro"]}
    assert config["merge_clauses"]["when_matched"] == [{"action": "update", "mode": "explicit",
                                                        "update": {"frame": "DBT_INTERNAL_SOURCE.frame", "column_order": "DBT_INTERNAL_SOURCE.column_order"}}]
    with pytest.raises(CompilerError, match="never creates the table"):
        compiled(MODEL, REFS, incremental=False)
    with pytest.raises(CompilerError, match="not a publication run id"):
        compiled(MODEL, REFS, run="r1'; drop")
    for test in (STOPS, SERVED):
        assert "config(tags=['pub_after_series'])" in test.read_text(encoding="utf-8"), test.name
    for test in (HASH, DEFINITIONS_SERVED):                                                     # they read pub_build_definition: step 6 (#1671)
        assert "config(tags=['pub_after_headroom'])" in test.read_text(encoding="utf-8"), test.name


def test_the_runbook_builds_the_frames_in_step_5_and_names_the_migration():
    text = (REPO / "RUNBOOK.md").read_text(encoding="utf-8")
    section = text[text.index("## Building pub.key_number"):text.index("## Warehouse of record on ESI")]
    assert "pub_frames" in section and "stg_pub__frames_stops" in section and MIGRATION.name in section and "load_frames" not in text
    assert "stg_pub__frames" in section[section.index("# 5. each run"):]


# ---- the migration, as text ---------------------------------------------------------------------------------------------------------------------

SQL = MIGRATION.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", x) for x in SQL.splitlines())
FLAT = " ".join(CODE.split())
FUNCTION = "metadata.key_number_build_refuses_sealed_run()"


def test_the_migration_is_the_newest_of_both_databases_and_runs_only_in_pgdt_pub_without_transaction_control():
    # a later migration's pull request bounds this to the versions below its own: pub_202612230500 (#1598) came after it
    assert apply_pub.version_of(MIGRATION) == "pub_202612230400" == [v for v in map(apply_pub.version_of, apply_pub.files()) if v < "pub_202612230500"][-1]
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above.index(MIGRATION.name) == above.index("migrate_pub_202612230500_station_rank_build.sql") - 1 and migrate.TARGETS["pub"]["pattern"].match(MIGRATION.name)
    assert max(n for p in (REPO / "db").glob("migrate_*.sql") if (n := int(re.match(r"migrate_(\d+)_", p.name)[1])) < 202612231100) < 202612230400  # migrate_202612231100 (#1629) came after it
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == "" and "current_database() <> 'pgdt_pub'" in CODE[first:first + 300]
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE) and not re.search(r"(?i)WITH +PASSWORD|ENCRYPTED +PASSWORD|PASSWORD +'", CODE)


def test_it_grants_select_insert_and_the_two_columns_never_delete_and_adds_the_trigger_on_the_existing_function():
    assert re.findall(r"(?m)^GRANT .*$", CODE) == ["GRANT SELECT, INSERT ON pub.frames TO pub_build_w;",
                                                    "GRANT UPDATE (frame, column_order) ON pub.frames TO pub_build_w;"]
    assert "DELETE ON" not in FLAT and "FUNCTION metadata" not in FLAT.replace(f"EXECUTE FUNCTION {FUNCTION}", "") and "CREATE ROLE" not in FLAT
    assert ("CREATE OR REPLACE TRIGGER frames_build_refuses_sealed_run BEFORE INSERT OR UPDATE ON pub.frames FOR EACH ROW "
            f"WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION {FUNCTION};") in FLAT
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("GRANT") < FLAT.index("CREATE OR REPLACE TRIGGER") < FLAT.index("RESET ROLE;")
    assert "COMMENT ON ROLE pub_build_w IS" in FLAT


def test_the_closing_assertions_read_the_roles_exact_holdings_in_grants_yml_and_nine_triggers_and_the_reversal_is_written():
    tail = FLAT[FLAT.index("RESET ROLE;"):]
    role = before_series()                                                       # grants.yml without migrate_pub_202612230900 (#1613)
    ranks = ("pub.station_rank", "pub_internal.station_rank_strict", "pub.finding", "pub_internal.finding", "pub.lens_unit", "pub.lens_frame")                                     # migrate_pub_202612230500 (#1598)
    held = {(t, p.upper()) for p in ("select", "insert", "delete", "update") for t in role[p]} - {(t, p) for t in ranks for p in ("SELECT", "INSERT", "UPDATE")}
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([A-Z]+)'\)", tail[tail.index("NOT IN"):])) == held
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([a-z_]+)'\)", tail)) == {(t, c) for t, cs in role["update"].items() if t not in ranks for c in cs}
    assert role["update"]["pub.frames"] == ["frame", "column_order"] and "pub.frames" not in role["delete"]
    assert "pub.frames" in role["select"] and "pub.frames" in role["insert"]
    assert ("unnest(ARRAY['pub.key_number', 'pub.product_copy', 'pub.station', 'pub_internal.station_internal', 'pub.area', 'metadata.build_definition', "
            "'pub.station_typical', 'pub.service_area', 'pub.frames'])" in tail and "tgenabled = 'O'" in tail)
    assert "unnest(ARRAY['run_id', 'variable'])" in tail                                                 # no key column may be updated
    reversal = " ".join(x.removeprefix("--").strip() for x in SQL[SQL.index("-- Reversal"):].split("\n\n", 1)[0].splitlines())
    for step in ("DROP TRIGGER frames_build_refuses_sealed_run ON pub.frames;", "REVOKE UPDATE (frame, column_order) ON pub.frames FROM pub_build_w;",
                 "REVOKE SELECT, INSERT ON pub.frames FROM pub_build_w;"):
        assert step in reversal, step
