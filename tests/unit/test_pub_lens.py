"""The lenses built by dbt (#1609, epic #1395): the stage dbt/models/pub_build/stg_pub__lens.py (a Python model over dt/publish/lens.py's prepare, loaded
by path with hourly_export, service_areas and lens_geometry), its two SQL stages of frames and definitions, the models pub_lens_unit and pub_lens_frame
(incremental merges on run_id, lens and unit_index or variable), the definitions' union in pub_build_definition, the tests in dbt/tests/pub_build/ and the
migration that extends pub_build_w to both tables. dbt is not in the engine's lock, so the SQL files are compiled here the way dbt renders them and run in
DuckDB, the merges as dbt-duckdb's merge strategy writes them from the models' merge_clauses, and the Python model is called with a DuckDB session and
without the dt package.

Parity: the stage's units, frames and definitions are the retired loader's, db/pub/load_lens.py over dt/publish/lens.py and lens_geometry.py at BASE, all
read through git show. The loader's main() is driven in its dry run with apply_pub.psql replaced by a fake database that answers from the fixture, and the
COPY blocks of lu_in, lf_in and ld_in it sent are decoded; on the stage's side the same fixture sits in DuckDB tables and files. Units are equal with the
geometry as parsed JSON, frames byte for byte, definitions with lens_inputs_sha256. A clone without BASE skips."""
import contextlib
import hashlib
import importlib.util
import inspect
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
from dt.publish import lens  # noqa: E402

DBT = REPO / "dbt"
PB = DBT / "models" / "pub_build"
STAGE, FRAME_STAGE, DEFINITION_STAGE = PB / "stg_pub__lens.py", PB / "stg_pub__lens_frame.sql", PB / "stg_pub__lens_definition.sql"
UNIT_MODEL, FRAME_MODEL, DEFINITION_MODEL = PB / "pub_lens_unit.sql", PB / "pub_lens_frame.sql", PB / "pub_build_definition.sql"
PROPS = PB / "pub_build.yml"
TESTS = DBT / "tests" / "pub_build"
STOPS, SERVED, DEFINITIONS_SERVED = (TESTS / f"{n}.sql" for n in ("stg_pub__lens_stops", "pub_lens_is_the_stage", "pub_build_definition_is_the_stage"))
MIGRATION = REPO / "db" / "pub" / "migrate_pub_202612230800_lens_build.sql"
PUB = VARS["pub_target"]
BASE = "f4fde15b6caf1be44f2b001619b7bc807ba7f070"                              # main before #1609 retired the loader
FILES = {k: DBT / PUB[k] for k in ("hourly_export_file", "service_areas_file", "lens_geometry_file", "lens_file", "fiscal_calendar_file")}
HOURS = 8760
COLUMNS = ("lens", "unit_index", "unit_key", "name_ja", "parent", "grain", "coverage_demand", "coverage_pv", "centre_lon", "centre_lat", "geometry")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stage = _load("stg_pub__lens", STAGE)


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


# ---- the fixture: two prefectures, municipality keys out of byte order, a unit with no polygon, a blank unit, a station split over two units, an
# ---- allocated station outside the register, an island MultiPolygon and a self-intersecting polygon that the rule repairs --------------------------

# the units' and prefectures' public names, in kana and kanji, from their code points (the language rule keeps the characters out of the file)
JA = ["".join(map(chr, points)) for points in ((0x30BC, 0x30FC, 0x30BF, 0x5E02), (0x30A2, 0x30EB, 0x30D5, 0x30A1, 0x533A), (0x30D9, 0x30FC, 0x30BF, 0x5E02),
                                               (0x5CF6, 0x5DBC, 0x753A), (0x7A7A, 0x6751), (0x5927, 0x962A, 0x5E9C), (0x6771, 0x4EAC, 0x90FD))]


def ring(x0, y0, s):
    return [[x0, y0], [x0 + s, y0], [x0 + s, y0 + s], [x0, y0 + s], [x0, y0]]


def _series(rng, scale):
    gross = rng.uniform(0.5, 1.0, HOURS) * scale
    pv = rng.uniform(0.0, 0.3, HOURS) * scale
    g, p = gross.astype("<f2"), pv.astype("<f2")
    return {"gross": g.tobytes(), "pv": p.tobytes(), "net": (g.astype(np.float64) - p.astype(np.float64)).astype("<f2").tobytes()}


def _fixture():
    rng = np.random.default_rng(1609)
    units = [("13 zeta", "13", JA[0]), ("13 alpha", "13", JA[1]), ("27 beta", "27", JA[2]), ("13 nopoly", "13", JA[3]), ("27 blank", "27", JA[4])]
    inputs = {"version": 1, "meshes": 10,
              "units": [{"key": k, "pref_code": p, "name_ja": n, "city_codes": 1, "meshes": 2} for k, p, n in units],
              "prefectures": [{"code": "27", "name_ja": JA[5]}, {"code": "13", "name_ja": JA[6]}],
              "pairs": [["TEPCO/s1", "13 zeta", 2, 3.0, 1.0], ["TEPCO/s1", "13 alpha", 1, 1.0, 2.0],      # split over two units
                        ["KANSAI/s2", "27 beta", 3, 2.0, 2.0],
                        ["TEPCO/s4", "13 nopoly", 1, 1.0, 1.0],                                            # a register station with no series
                        ["X/ghost", "13 alpha", 2, 4.0, 0.0],                                              # allocated, outside the register
                        ["KANSAI/s5", "13 nopoly", 1, 0.0, 0.0]]}                                          # no weight: the mesh-count fallback
    geometry = {"version": 1,
                "municipality": {"13 zeta": {"type": "MultiPolygon", "coordinates": [[ring(139.0, 35.0, 0.1)], [ring(139.15, 35.0, 0.02)]]},   # an island
                                 "13 alpha": {"type": "Polygon", "coordinates": [[[139.3, 35.0], [139.4, 35.1], [139.4, 35.0], [139.3, 35.1],    # a bowtie
                                                                                  [139.3, 35.0]]]},
                                 "27 beta": {"type": "Polygon", "coordinates": [ring(135.5, 34.6, 0.1)]},
                                 "27 blank": {"type": "Polygon", "coordinates": [ring(135.7, 34.6, 0.1)]}},
                "prefecture": {"13": {"type": "Polygon", "coordinates": [ring(139.0, 35.0, 0.5)]},
                               "27": {"type": "Polygon", "coordinates": [ring(135.4, 34.5, 0.5)]}}}
    series = [{"key": k, **_series(rng, s)} for k, s in (("TEPCO/s1", 40.0), ("KANSAI/s2", 20.0), ("TEPCO/s3", 10.0), ("KANSAI/s5", 5.0))]   # s3: in no unit
    return {"inputs": inputs, "geometry": geometry, "series": series, "roster": ["TEPCO/s1", "KANSAI/s2", "TEPCO/s3", "TEPCO/s4", "KANSAI/s5"]}


FIXTURE = _fixture()


def case_with(inputs=None, geometry=None, **changes):
    return {**FIXTURE, "inputs": {**FIXTURE["inputs"], **(inputs or {})}, "geometry": {**FIXTURE["geometry"], **(geometry or {})}, **changes}


def write(tmp_path, case):
    """The two input files as dt/publish/lens_inputs.py writes them (UTF-8, names unescaped): (inputs path, geometry path)."""
    paths = (tmp_path / "lens_inputs.json", tmp_path / "lens_geometry.json")
    for path, body in zip(paths, (case["inputs"], case["geometry"]), strict=True):
        path.write_bytes(json.dumps(body, ensure_ascii=False).encode("utf-8"))
    return paths


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    """The loader and its rules as they were at BASE, imported from copies; the loader imports the rules at BASE."""
    folder, files = tmp_path_factory.mktemp("base"), {}
    for name, path in (("hourly_export", "dt/publish/hourly_export.py"), ("lens", "dt/publish/lens.py"), ("lens_geometry", "dt/publish/lens_geometry.py"),
                       ("load_lens", "db/pub/load_lens.py")):
        got = subprocess.run(["git", "-C", str(REPO), "show", f"{BASE}:{path}"], capture_output=True, text=True, encoding="utf-8")
        if got.returncode != 0:
            pytest.skip(f"this clone does not hold {BASE}")
        files[name] = folder / f"{name}_at_base.py"
        files[name].write_text(got.stdout, encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        export = _load("hourly_export_at_base", files["hourly_export"])            # BASE's rule read the year's hours from BASE's export (#1924 removed them)
        mp.setattr(dt.publish, "hourly_export", export, raising=False)
        mp.setitem(sys.modules, "dt.publish.hourly_export", export)
        geometry_rule = _load("lens_geometry_at_base", files["lens_geometry"])
        mp.setattr(dt.publish, "lens_geometry", geometry_rule, raising=False)
        mp.setitem(sys.modules, "dt.publish.lens_geometry", geometry_rule)
        rule = _load("lens_at_base", files["lens"])
        mp.setattr(dt.publish, "lens", rule, raising=False)
        mp.setitem(sys.modules, "dt.publish.lens", rule)
        loader = _load("load_lens_at_base", files["load_lens"])
    assert loader.lens is rule and loader.lens_geometry is geometry_rule
    return types.SimpleNamespace(rule=rule, geometry_rule=geometry_rule, loader=loader)


def unescape(text):
    return text.replace("\\\\", "\x00").replace("\\t", "\t").replace("\\n", "\n").replace("\\r", "\r").replace("\x00", "\\")


def copied(script, table):
    """The rows of a COPY block of the script, each a list of fields (None for \\N), unescaped."""
    body = script.split(f"COPY {table} (", 1)[1].split(") FROM STDIN;\n", 1)[1].split("\\.\n", 1)[0]
    return [[None if f == "\\N" else unescape(f) for f in line.split("\t")] for line in body.split("\n") if line]


def f32(value):
    return None if value is None else float(np.float32(value))


def unit_row(values):
    """A unit row as values to compare: the integers and floats as numbers, real columns as float32, the geometry as parsed JSON."""
    out = dict(zip(COLUMNS, values, strict=True))
    out["unit_index"] = int(out["unit_index"])
    for c in ("coverage_demand", "coverage_pv"):
        out[c] = f32(None if out[c] is None else float(out[c]))
    for c in ("centre_lon", "centre_lat"):
        out[c] = None if out[c] is None else float(out[c])
    out["geometry"] = None if out["geometry"] is None else json.loads(out["geometry"])
    return out


def sent(script):
    """(units, {(lens, variable): frame}, [(name, value, unit)]) of the loader's script."""
    units = [unit_row(r) for r in copied(script, "lu_in")]
    frames = {}
    for name, variable, hexed in copied(script.replace("\\\\x", "HEX:"), "lf_in"):
        frames[(name, variable)] = bytes.fromhex(hexed.removeprefix("HEX:"))
    return units, frames, sorted(tuple(r) for r in copied(script, "ld_in"))


class Db:
    """The retired loader's database, answering from a case; each script sent is kept, and its read-back reports what it carried."""

    def __init__(self, case):
        self.case, self.scripts = case, []

    def __call__(self, name, sql=None, data=None, single_transaction=False, params=None):
        if data is not None:
            self.scripts.append(data.decode("utf-8"))
            units, frames, _ = sent(self.scripts[-1])
            return f"loaded\t{len(units)}\t{len(frames)}\n"
        sql = sql if params is None else bind(sql, params)
        if "FROM metadata.build_info" in sql:
            return "1\n"
        if "SELECT station_key FROM pub.station WHERE" in sql:
            return "".join(k + "\n" for k in self.case["roster"])
        if "FROM pub.station_series" in sql:
            return "".join(f"{r['key']}\t{hashlib.md5(r['gross']).hexdigest()}\t{hashlib.md5(r['pv']).hexdigest()}\t{hashlib.md5(r['net']).hexdigest()}\n"
                           for r in self.case["series"])
        raise AssertionError(sql)


def old(base, case, tmp_path, monkeypatch):
    """(units, frames, definitions) as the retired loader sent them in its dry run."""
    inputs, geometry = write(tmp_path, case)
    notes = tmp_path / "tier_notes.json"
    notes.write_bytes(b"{}")
    (tmp_path / "manifest.json").write_text(json.dumps({"tier_notes_sha256": hashlib.sha256(b"{}").hexdigest(), "files": {}}), encoding="utf-8")
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    monkeypatch.setattr(base.loader.sc, "load_notes", lambda path: {"stations": {k: {} for k in case["roster"]}})
    monkeypatch.setattr(base.loader.station_series, "plan", lambda notes, files, read: [dict(r) for r in case["series"]])
    fake = Db(case)
    monkeypatch.setattr(apply_pub, "psql", fake)
    assert base.loader.main(["--run-id", "r1", "--export", str(tmp_path), "--tier-notes", str(notes), "--inputs", str(inputs), "--geometry", str(geometry)]) == 0
    (script,) = fake.scripts
    assert script.rstrip().endswith("ROLLBACK;")
    return sent(script)


# ---- the stage, called as dbt calls it, on DuckDB tables and files standing for pgdt_pub and the Operator's files ------------------------------------

class Config:                                                                       # dbt's `dbt.config`: called with the model's config, and read with get
    def __init__(self, run="r1"):
        self.seen, self.values = {}, {"run_id": run, **{k: str(p) for k, p in FILES.items()}}

    def __call__(self, **kw):
        self.seen.update(kw)

    def get(self, name):
        return self.values[name]


def database(tmp_path, case=FIXTURE, build=True):
    """An in-memory DuckDB with pgdt_pub attached as the pub target attaches it, the run r1 from the case and another run r0 with a station, its series,
    a lens unit, a frame and a definition; the case's two files are written to tmp_path."""
    con = duckdb.connect()
    con.execute("attach ':memory:' as pgdt_pub")
    for schema in ("pub", "metadata"):
        con.execute(f"create schema pgdt_pub.{schema}")
    con.execute("create table pgdt_pub.metadata.build_info (run_id varchar primary key, fiscal_year integer not null)")
    con.execute("create table pgdt_pub.metadata.build_definition (run_id varchar, name varchar, value varchar, unit varchar, primary key (run_id, name))")
    con.execute("create table pgdt_pub.pub.station (run_id varchar, station_key varchar, primary key (run_id, station_key))")
    con.execute("create table pgdt_pub.pub.station_series (run_id varchar, station_key varchar, net blob, gross blob, pv blob, primary key (run_id, station_key))")
    con.execute("create table pgdt_pub.pub.lens_unit (run_id varchar not null, lens varchar not null, unit_index integer not null, unit_key varchar not null,"
                " name_ja varchar not null, parent varchar, grain varchar, coverage_demand real, coverage_pv real, centre_lon double, centre_lat double,"
                " geometry json, primary key (run_id, lens, unit_index))")
    con.execute("create table pgdt_pub.pub.lens_frame (run_id varchar not null, lens varchar not null, variable varchar not null, frame blob not null,"
                " primary key (run_id, lens, variable))")
    con.execute("insert into pgdt_pub.metadata.build_info values ('r0', 2024)" + (", ('r1', 2024)" if build else ""))      # the fixtures' year
    con.execute("insert into pgdt_pub.metadata.build_definition values ('r0', 'lens_inputs_sha256', 'ab', 'sha256')")
    con.executemany("insert into pgdt_pub.pub.station values (?, ?)", [("r0", "Z/9")] + [("r1", k) for k in case["roster"]])
    for run, r in [("r0", {"key": "Z/9", "net": b"\0\0", "gross": b"\0\0", "pv": b"\0\0"})] + [("r1", r) for r in reversed(case["series"])]:   # out of key order
        con.execute("insert into pgdt_pub.pub.station_series values (?, ?, ?, ?, ?)", [run, r["key"], r["net"], r["gross"], r["pv"]])
    con.execute("""insert into pgdt_pub.pub.lens_unit values ('r0', 'prefecture', 0, '99', 'Z', null, 'hourly', 1.0, 1.0, 1.0, 2.0,
                   '{"type": "Point", "coordinates": [1.0, 2.0]}')""")
    con.execute("insert into pgdt_pub.pub.lens_frame values ('r0', 'prefecture', 'net', from_hex('00ff'))")
    for name in ("stg_pub__legend_scale", "stg_pub__service_area_definition", "stg_pub__frames_definition",    # the other definitions: their own tests'
                 "stg_pub__headroom_definition", "stg_pub__build_values"):
        con.execute(f"create table {name} (name varchar, value varchar, unit varchar)")
    write(tmp_path, case)
    return con


def run_stage(con, tmp_path, run="r1"):
    sources = {("pgdt_pub", "build_info"): "pgdt_pub.metadata.build_info", ("pgdt_pub", "estimated_net_flow"): "pgdt_pub.pub.station_series",
               ("pub_inputs", "lens_inputs"): f"read_blob('{tmp_path / 'lens_inputs.json'}')",
               ("pub_inputs", "lens_geometry"): f"read_blob('{tmp_path / 'lens_geometry.json'}')"}
    dbt = types.SimpleNamespace(config=Config(run), ref=lambda name: con.table({"pub_station": "pgdt_pub.pub.station"}[name]),
                                source=lambda s, t: con.sql(f"select * from {sources[s, t]}"))  # noqa: S608 (the test's tables)
    with without_dt():
        return stage.model(dbt, con), dbt.config


def new(tmp_path, case=FIXTURE, **kw):
    """(units, frames, definitions) as the stage builds them."""
    con = database(tmp_path, case, **kw)
    relation, _ = run_stage(con, tmp_path)
    units = [unit_row(r) for r in relation.fetchall()]
    frames = {(n, v): bytes(f) for n, v, f in con.execute("select lens, variable, frame from memory.main.stg_pub__lens_frame_rows").fetchall()}
    return units, frames, sorted(con.execute("select name, value, unit from memory.main.stg_pub__lens_definition_rows").fetchall())


# ---- parity with the retired loader -----------------------------------------------------------------------------------------------------------

def test_the_stage_is_the_retired_loaders_units_frames_and_definitions_on_every_fixture_case(base, tmp_path, monkeypatch):
    (tmp_path / "old").mkdir()
    (tmp_path / "new").mkdir()
    want, got = old(base, FIXTURE, tmp_path / "old", monkeypatch), new(tmp_path / "new")
    assert got[0] == want[0] and got[1] == want[1] and got[2] == want[2]
    units, frames, defs = got
    named = {n: v for n, v, _ in defs}
    assert named["lens_inputs_sha256"] == hashlib.sha256((tmp_path / "new" / "lens_inputs.json").read_bytes()).hexdigest()
    assert set(named) == set(lens.run_definition_names())
    municipal = {u["unit_key"]: u for u in units if u["lens"] == "municipality"}
    assert [u["unit_key"] for u in units if u["lens"] == "municipality"] == ["13 zeta", "13 alpha", "27 beta", "13 nopoly", "27 blank"]   # not byte order
    assert [u["unit_key"] for u in units if u["lens"] == "prefecture"] == ["13", "27"] and municipal["13 zeta"]["parent"] == "13"
    assert municipal["13 nopoly"]["geometry"] is None and municipal["13 nopoly"]["centre_lon"] is None and municipal["13 nopoly"]["grain"] == "hourly"
    assert municipal["27 blank"]["grain"] is None and municipal["27 blank"]["geometry"]["type"] == "MultiPolygon"                     # blank, drawn
    assert len(municipal["13 zeta"]["geometry"]["coordinates"]) == 2                                                                  # the island stays
    assert len(municipal["13 alpha"]["geometry"]["coordinates"]) == 2                                                                 # the bowtie repaired
    assert municipal["13 alpha"]["coverage_demand"] == f32(round(1.0 / 5.0, 4))                     # the ghost's weight is in the denominator alone
    assert (named["lens_unregistered_stations"], named["lens_unserved_stations"], named["lens_residual_stations"]) == ("1", "1", "1")
    assert named["lens_weight_fallback_stations_demand"] == "1" and named["lens_municipality_polygons"] == "4"
    assert sorted(frames) == sorted((n, v) for n in lens.LENSES for v in lens.VARIABLES)
    assert len(frames[("municipality", "net")]) == 2 * HOURS * 5 and len(frames[("prefecture", "pv")]) == 2 * HOURS * 2
    blank = np.frombuffer(frames[("municipality", "demand")], dtype="<f2").reshape(HOURS, 5)
    assert np.isnan(blank[:, 4]).all() and np.isfinite(blank[:, :4]).all()


@pytest.mark.parametrize("change, message", [
    ({"inputs": {"prefectures": [{"code": "13", "name_ja": JA[6]}]}}, "stop: a prefecture code has no name in the inputs"),
    ({"geometry": {"municipality": {**FIXTURE["geometry"]["municipality"], "13 ghost": {"type": "Polygon", "coordinates": [ring(140.0, 36.0, 0.1)]}}}},
     "stop: 1 polygons belong to no unit (for example '13 ghost')")])
def test_both_stop_alike_on_a_prefecture_with_no_name_and_a_polygon_of_no_unit(base, tmp_path, monkeypatch, change, message):
    case = case_with(**change)
    (tmp_path / "old").mkdir()
    (tmp_path / "new").mkdir()
    with pytest.raises(SystemExit) as was:
        old(base, case, tmp_path / "old", monkeypatch)
    with pytest.raises(ValueError) as now:
        new(tmp_path / "new", case)
    assert str(was.value).startswith(message) and str(now.value) == str(was.value)


def test_the_stage_alone_stops_on_a_run_without_a_record_a_series_outside_the_roster_and_an_input_that_is_not_one_file(tmp_path):
    with pytest.raises(ValueError, match="run r1 is not in metadata.build_info"):
        new(tmp_path, build=False)
    stray = case_with(series=FIXTURE["series"] + [{"key": "Q/1", **_series(np.random.default_rng(1), 1.0)}])
    with pytest.raises(ValueError, match="1 stations of the run that are not in its pub.station, first 'Q/1'"):
        new(tmp_path, stray)
    for contents in ([], [b""], [b"{}", b"{}"]):
        with pytest.raises(ValueError, match="the lens inputs file is not one file"):
            stage.one_file("inputs", contents)


def test_the_series_are_read_in_chunks_in_key_order_for_the_run_alone(tmp_path):
    con = database(tmp_path)
    run_stage(con, tmp_path)
    got = stage.series(con, "r1", chunk=2)
    assert [r["key"] for r in got] == sorted((r["key"] for r in FIXTURE["series"]), key=str.encode) and stage.CHUNK == 250
    assert all(r == next(s for s in FIXTURE["series"] if s["key"] == r["key"]) for r in got)                     # r0's Z/9 is not read


def test_the_rules_are_base_and_prepare_moved_unchanged_and_the_stage_loads_on_the_standard_library_numpy_and_shapely(base):
    got = subprocess.run(["git", "-C", str(REPO), "show", f"{BASE}:dt/publish/lens_geometry.py"], capture_output=True, text=True, encoding="utf-8")
    assert got.stdout == FILES["lens_geometry_file"].read_text(encoding="utf-8")
    for name in ("shares", "weight_by_unit", "definition_names", "stop"):          # build and accumulate take the run's year since #1924; the parity tests hold their bytes
        assert inspect.getsource(getattr(base.rule, name)) == inspect.getsource(getattr(lens, name)), name
    assert lens.run_definition_names() == base.loader.definition_names() and base.loader.lens.LensStop.__name__ == lens.LensStop.__name__
    for path in (STAGE, *FILES.values()):
        imported = set(re.findall(r"(?m)^(?:import|from) (\w+)", path.read_text(encoding="utf-8")))
        assert imported <= set(sys.stdlib_module_names) | {"numpy", "shapely", "dt"}, (path.name, imported)


def test_the_python_model_its_config_and_its_columns(tmp_path):
    relation, config = run_stage(database(tmp_path), tmp_path)
    assert config.seen == {"materialized": "table", "database": "memory"}
    assert relation.columns == list(COLUMNS)
    assert [str(t) for t in relation.types] == ["VARCHAR", "INTEGER", "VARCHAR", "VARCHAR", "VARCHAR", "VARCHAR", "FLOAT", "FLOAT", "DOUBLE", "DOUBLE", "JSON"]
    assert "dt" in sys.modules and sys.modules["dt"] is dt and sys.modules["dt.publish.lens"] is lens         # the stage's empty dt modules did not stay
    for (geometry,) in relation.project("geometry").fetchall():                                                  # jsonb's key order, as jsonb stores it
        assert geometry is None or list(json.loads(geometry)) == ["type", "coordinates"]
    models = {m["name"]: m["config"] for m in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["models"]}
    assert {k: models["stg_pub__lens"][k] for k in FILES} == {k: "{{ var('pub_target')." + k + " }}" for k in FILES}
    assert {k: p.resolve() for k, p in FILES.items()} == {"hourly_export_file": REPO / "dt" / "publish" / "hourly_export.py",
                                                         "service_areas_file": REPO / "dt" / "publish" / "service_areas.py",
                                                         "lens_geometry_file": REPO / "dt" / "publish" / "lens_geometry.py",
                                                         "lens_file": REPO / "dt" / "publish" / "lens.py",
                                                         "fiscal_calendar_file": REPO / "dt" / "core" / "fiscal_calendar.py"}
    assert models["stg_pub__lens"]["run_id"] == "{{ env_var(var('pub_target').run_id_var, '') }}" and stage.RUN_ID.pattern == PUB["run_id_pattern"].strip("^$")
    assert all(models[n]["tags"] == ["pub_after_series"] for n in ("stg_pub__lens", "stg_pub__lens_frame", "stg_pub__lens_definition", "pub_lens_unit", "pub_lens_frame"))
    (src,) = [s for s in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["sources"] if s["name"] == "pub_inputs"]
    tables = {t["name"]: t["config"]["meta"]["external_location"] for t in src["tables"]}
    assert tables["lens_inputs"] == "read_blob('{{ env_var('PGDT_PUB_LENS_INPUTS', '') }}')"
    assert tables["lens_geometry"] == "read_blob('{{ env_var('PGDT_PUB_LENS_GEOMETRY', '') }}')"
    with pytest.raises(ValueError, match="not a publication run id"):
        run_stage(database(tmp_path), tmp_path, run="r1'; drop")


# ---- the models and their tests, compiled and run in DuckDB --------------------------------------------------------------------------------------

REFS = {"stg_pub__lens": "stg_pub__lens", "stg_pub__lens_frame": "stg_pub__lens_frame", "stg_pub__lens_definition": "stg_pub__lens_definition",
        "pub_lens_unit": "pgdt_pub.pub.lens_unit", "pub_lens_frame": "pgdt_pub.pub.lens_frame", "pub_build_definition": "pgdt_pub.metadata.build_definition",
        **{n: n for n in ("stg_pub__legend_scale", "stg_pub__service_area_definition", "stg_pub__frames_definition", "stg_pub__headroom_definition",
                          "stg_pub__build_values")}}
MODELS = {"pub_lens_unit": (UNIT_MODEL, "pgdt_pub.pub.lens_unit"), "pub_lens_frame": (FRAME_MODEL, "pgdt_pub.pub.lens_frame")}


def model_config(name):
    captured = {}
    compiled(MODELS[name][0] if name in MODELS else DEFINITION_MODEL, REFS, captured=captured)
    return captured | next(m["config"] for m in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["models"] if m["name"] == name)


def build(con, tmp_path, run="r1"):
    """Step 5's lenses for the run: the stages, then each model's merge as dbt-duckdb runs it. Returns the two merge counts."""
    run_stage(con, tmp_path, run)
    con.execute("create or replace table stg_pub__lens as select * from stg_pub__lens_rows")
    for path, name in ((FRAME_STAGE, "stg_pub__lens_frame"), (DEFINITION_STAGE, "stg_pub__lens_definition")):
        con.execute(f"create or replace table {name} as " + compiled(path, REFS))
    counts = {}
    for name, (path, table) in MODELS.items():
        con.execute(f"create or replace temp table {name}__dbt_tmp as " + compiled(path, REFS, run))
        counts[name] = con.execute(merge_sql(table, f"{name}__dbt_tmp", model_config(name))).fetchone()[0]
    con.execute("create or replace temp table pub_build_definition__dbt_tmp as " + compiled(DEFINITION_MODEL, REFS, run))
    con.execute(definition_merge_sql("pgdt_pub.metadata.build_definition", "pub_build_definition__dbt_tmp", model_config("pub_build_definition")))
    return counts


def tables(con, run=None):
    where = "" if run is None else f" where run_id = '{run}'"
    return (con.execute(f"select * exclude (geometry), cast(geometry as varchar) from pgdt_pub.pub.lens_unit{where} order by all").fetchall(),  # noqa: S608
            con.execute(f"select run_id, lens, variable, md5(frame) from pgdt_pub.pub.lens_frame{where} order by all").fetchall())  # noqa: S608


def problems(con, *tests):
    return sorted(r for t in tests for r in con.execute(compiled(t, REFS)).fetchall())


def test_the_merge_inserts_a_second_build_changes_nothing_a_changed_weight_updates_the_runs_frames_alone_and_the_definition_is_caught(tmp_path):
    con = database(tmp_path)
    other = tables(con, "r0")
    assert build(con, tmp_path) == {"pub_lens_unit": 7, "pub_lens_frame": 6} and problems(con, STOPS, SERVED, DEFINITIONS_SERVED) == []
    stored = {(n, v): bytes(f) for n, v, f in con.execute("select lens, variable, frame from pgdt_pub.pub.lens_frame where run_id = 'r1'").fetchall()}
    assert stored == {(n, v): bytes(f) for n, v, f in con.execute("select * from stg_pub__lens_frame").fetchall()}
    recorded = dict(con.execute("select name, value from pgdt_pub.metadata.build_definition where run_id = 'r1'").fetchall())
    assert set(recorded) == set(lens.run_definition_names())
    after = tables(con)
    build(con, tmp_path)
    assert tables(con) == after and tables(con, "r0") == other                                     # a second build changes nothing
    pairs = [["TEPCO/s1", "13 zeta", 2, 1.0, 1.0] if p[:2] == ["TEPCO/s1", "13 zeta"] else p for p in FIXTURE["inputs"]["pairs"]]
    write(tmp_path, case_with(inputs={"pairs": pairs}))
    build(con, tmp_path)
    changed = [r for r in tables(con)[1] if r not in after[1]]
    assert changed and {r[0] for r in changed} == {"r1"} and ("r1", "municipality", "demand") in {r[:3] for r in changed}
    assert tables(con, "r0") == other and problems(con, STOPS, SERVED) == []
    caught = problems(con, DEFINITIONS_SERVED)
    assert ("build_definition: the run records another value than the stage", "lens_inputs_sha256") in caught
    assert ("build_definition: the run records another value than the stage", "lens_municipality_demand_sha256") in caught
    assert dict(con.execute("select name, value from pgdt_pub.metadata.build_definition where run_id = 'r1'").fetchall()) == recorded     # never overwritten


def test_the_served_test_reads_geometry_as_json_and_catches_a_changed_unit_and_frame(tmp_path):
    con = database(tmp_path)
    build(con, tmp_path)
    for index, geometry in con.execute("select unit_index, cast(geometry as varchar) from pgdt_pub.pub.lens_unit where run_id = 'r1' and geometry is not null").fetchall():
        con.execute("update pgdt_pub.pub.lens_unit set geometry = ? where run_id = 'r1' and unit_index = ? and cast(geometry as varchar) = ?",
                    [json.dumps(json.loads(geometry)), index, geometry])                                # as jsonb prints it: with spaces
    assert problems(con, SERVED) == []
    con.execute("update pgdt_pub.pub.lens_unit set coverage_pv = 0.5 where run_id = 'r1' and lens = 'prefecture' and unit_index = 1")
    con.execute("update pgdt_pub.pub.lens_frame set frame = from_hex('00') where run_id = 'r1' and lens = 'municipality' and variable = 'pv'")
    assert problems(con, SERVED) == [("pub.lens_frame: served, not staged", "municipality", "pv"), ("pub.lens_frame: staged, not served", "municipality", "pv"),
                                     ("pub.lens_unit: served, not staged", "prefecture", "1"), ("pub.lens_unit: staged, not served", "prefecture", "1")]


def test_the_stops_catch_a_stray_unit_a_gap_a_repeated_key_and_a_frame_of_the_wrong_length(tmp_path):
    con = database(tmp_path)
    build(con, tmp_path)
    con.execute("insert into pgdt_pub.pub.lens_unit (run_id, lens, unit_index, unit_key, name_ja) values ('r1', 'municipality', 9, 'stray', 'x')")
    assert problems(con, STOPS) == [("the run's pub.lens_unit holds a unit the stage does not", "municipality", "9")]
    con.execute("update stg_pub__lens set unit_index = 7 where lens = 'prefecture' and unit_index = 1")
    con.execute("update stg_pub__lens set unit_key = '13 zeta' where lens = 'municipality' and unit_key = '13 alpha'")
    con.execute("update stg_pub__lens_frame set frame = from_hex('0000') where lens = 'prefecture' and variable = 'net'")
    con.execute("delete from stg_pub__lens_frame where lens = 'municipality' and variable = 'pv'")
    got = problems(con, STOPS)
    assert ("stg_pub__lens: unit_index is not 0 to n-1, each once", "prefecture", None) in got
    assert ("stg_pub__lens: a unit_key is held twice", "municipality", "13 zeta") in got
    assert ("stg_pub__lens_frame: the length is not 2 x the year's hours x the lens's units", "prefecture", "net") in got
    assert ("stg_pub__lens_frame: the frames are not exactly two lenses by net, pv and demand", "municipality", "pv") in got
    assert ("the run's pub.lens_unit holds a unit the stage does not", "prefecture", "1") in got


def test_the_models_merge_on_their_keys_after_the_series_and_never_create_their_tables():
    unit, frame = model_config("pub_lens_unit"), model_config("pub_lens_frame")
    for config, alias, key in ((unit, "lens_unit", ["run_id", "lens", "unit_index"]), (frame, "lens_frame", ["run_id", "lens", "variable"])):
        assert (config["materialized"], config["incremental_strategy"], config["alias"], config["unique_key"]) == ("incremental", "merge", alias, key)
        assert config["full_refresh"] is False and "schema" not in config and config["tags"] == ["pub_after_series"]
        assert config["grants"] == {"select": ["pub_api_internal", "pub_api_ro"]}
    (updated,) = unit["merge_clauses"]["when_matched"]
    assert list(updated["update"]) == ["name_ja", "parent", "grain", "coverage_demand", "coverage_pv", "centre_lon", "centre_lat", "geometry"]   # never unit_key
    assert frame["merge_clauses"]["when_matched"] == [{"action": "update", "mode": "explicit", "update": {"frame": "DBT_INTERNAL_SOURCE.frame"}}]
    for path in (UNIT_MODEL, FRAME_MODEL):
        with pytest.raises(CompilerError, match="never creates the table"):
            compiled(path, REFS, incremental=False)
        with pytest.raises(CompilerError, match="not a publication run id"):
            compiled(path, REFS, run="r1'; drop")
    assert "ref('stg_pub__lens_definition')" in DEFINITION_MODEL.read_text(encoding="utf-8")
    for test in (STOPS, SERVED):
        assert "config(tags=['pub_after_series'])" in test.read_text(encoding="utf-8"), test.name
    assert "config(tags=['pub_after_headroom'])" in DEFINITIONS_SERVED.read_text(encoding="utf-8")       # with pub_build_definition, step 6 (#1671)


def test_the_runbook_builds_the_lenses_in_step_5_from_the_two_files_and_the_build_records_rollback_removes_them():
    text = (REPO / "RUNBOOK.md").read_text(encoding="utf-8")
    section = text[text.index("## Building pub.key_number"):text.index("## Warehouse of record on ESI")]
    assert "pub_lens_unit" in section and "stg_pub__lens_stops" in section and MIGRATION.name in section and "load_lens" not in text
    steps = dict(re.findall(r"(?ms)^# (\d)\. (.*?)(?=^# \d\. |^```)", section))
    for step in ("2", "4", "5"):
        assert "PGDT_PUB_LENS_INPUTS=" in steps[step] and "PGDT_PUB_LENS_GEOMETRY=" in steps[step], step
    assert "stg_pub__lens" in section[section.index("# 5. each run"):]
    record = (REPO / "db" / "pub" / "seal_run.py").read_text(encoding="utf-8")           # the run's discard (--discard)
    assert "'lens_frame', 'lens_unit'," in record                                                 # the series' tables follow (#1613)
    stops = (DBT / "tests" / "pub_build" / "stg_pub__build_values_stops.sql").read_text(encoding="utf-8")
    assert "ref('stg_pub__lens_definition')" in stops                                              # the lens_* rows are a stage's, not strays (#1791)
    assert record.index("DELETE FROM pub.lens_frame ") < record.index("DELETE FROM pub.lens_unit ") < record.index("DELETE FROM pub.finding ")


# ---- the migration, as text ---------------------------------------------------------------------------------------------------------------------

SQL = MIGRATION.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", x) for x in SQL.splitlines())
FLAT = " ".join(CODE.split())
FUNCTION = "metadata.key_number_build_refuses_sealed_run()"
LENSES = ("pub.lens_unit", "pub.lens_frame")
VALUES = ["name_ja", "parent", "grain", "coverage_demand", "coverage_pv", "centre_lon", "centre_lat", "geometry"]


def test_the_migration_is_the_newest_of_both_databases_and_runs_only_in_pgdt_pub_without_transaction_control():
    # a later migration's pull request bounds this to the versions below its own: pub_202612230900 (#1613) came after it
    assert apply_pub.version_of(MIGRATION) == "pub_202612230800" == [v for v in map(apply_pub.version_of, apply_pub.files()) if v < "pub_202612230900"][-1]
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above.index(MIGRATION.name) == above.index("migrate_pub_202612230900_station_series_build.sql") - 1 and migrate.TARGETS["pub"]["pattern"].match(MIGRATION.name)
    assert max(n for p in (REPO / "db").glob("migrate_*.sql") if (n := int(re.match(r"migrate_(\d+)_", p.name)[1])) < 202612231100) < 202612230800  # migrate_202612231100 (#1629) came after it
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == "" and "current_database() <> 'pgdt_pub'" in CODE[first:first + 300]
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE) and not re.search(r"(?i)WITH +PASSWORD|ENCRYPTED +PASSWORD|PASSWORD +'", CODE)


def test_it_grants_select_insert_and_the_value_columns_never_unit_key_nor_delete_and_adds_both_triggers_on_the_existing_function():
    assert re.findall(r"(?m)^GRANT .*$", CODE) == ["GRANT SELECT, INSERT ON pub.lens_unit, pub.lens_frame TO pub_build_w;",
                                                    f"GRANT UPDATE ({', '.join(VALUES)}) ON pub.lens_unit TO pub_build_w;",
                                                    "GRANT UPDATE (frame) ON pub.lens_frame TO pub_build_w;"]
    assert "DELETE ON" not in FLAT and "FUNCTION metadata" not in FLAT.replace(f"EXECUTE FUNCTION {FUNCTION}", "") and "CREATE ROLE" not in FLAT
    for t in LENSES:
        assert (f"CREATE OR REPLACE TRIGGER {t.split('.')[1]}_build_refuses_sealed_run BEFORE INSERT OR UPDATE ON {t} FOR EACH ROW "
                f"WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION {FUNCTION};") in FLAT
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("GRANT") < FLAT.index("CREATE OR REPLACE TRIGGER") < FLAT.index("RESET ROLE;")
    assert "COMMENT ON ROLE pub_build_w IS" in FLAT and "202612230800.'" in FLAT


def test_the_closing_assertions_read_the_roles_exact_holdings_in_grants_yml_and_fifteen_triggers_and_the_reversal_is_written():
    tail = FLAT[FLAT.index("RESET ROLE;"):]
    role = before_series()                                                       # grants.yml without migrate_pub_202612230900 (#1613)
    held = {(t, p.upper()) for p in ("select", "insert", "delete", "update") for t in role[p]}
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([A-Z]+)'\)", tail[tail.index("NOT IN"):])) == held
    updated = tail[:tail.index("may not update a column")]
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([a-z_]+)'\)", updated)) == {(t, c) for t, cs in role["update"].items() for c in cs}
    assert role["update"]["pub.lens_unit"] == VALUES and role["update"]["pub.lens_frame"] == ["frame"]
    for t in LENSES:
        assert t not in role["delete"] and t in role["select"] and t in role["insert"]
    triggered = re.search(r"unnest\(ARRAY\[([^\]]*)\]\) t WHERE NOT EXISTS \(SELECT 1 FROM pg_trigger", tail)[1]
    assert len(re.findall(r"'[a-z_.]+'", triggered)) == 15 and all(f"'{t}'" in triggered for t in LENSES) and "tgenabled = 'O'" in tail
    keys = tail[tail.index("may not update a column"):tail.index("may update a key column")]
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([a-z_]+)'\)", keys)) == {("pub.lens_unit", c) for c in ("run_id", "lens", "unit_index", "unit_key")} | {
        ("pub.lens_frame", c) for c in ("run_id", "lens", "variable")}                                # no key column may be updated, unit_key among them
    reversal = " ".join(x.removeprefix("--").strip() for x in SQL[SQL.index("-- Reversal"):].split("\n\n", 1)[0].splitlines())
    for step in ("DROP TRIGGER lens_unit_build_refuses_sealed_run ON pub.lens_unit;", "DROP TRIGGER lens_frame_build_refuses_sealed_run ON pub.lens_frame;",
                 f"REVOKE UPDATE ({', '.join(VALUES)}) ON pub.lens_unit FROM pub_build_w;", "REVOKE UPDATE (frame) ON pub.lens_frame FROM pub_build_w;",
                 "REVOKE SELECT, INSERT ON pub.lens_unit, pub.lens_frame FROM pub_build_w;"):
        assert step in reversal, step
