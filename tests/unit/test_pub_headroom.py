"""The served headroom built by dbt (#1671, epic #1395, decision 0081 point 7): the stage dbt/models/pub_build/stg_pub__headroom.py (a Python model over
the base case's Iceberg table and dt/publish/headroom.py's map definitions, loaded by path), the models pub_station_headroom, pub_headroom_load and
pub_headroom_flags (incremental merges on their tables' keys), the headroom's definitions in pub_build_definition, the tests in dbt/tests/pub_build/ and
the migration that extends pub_build_w to the three tables. dbt is not in the engine's lock, so the SQL files are compiled here the way dbt renders them
and run in DuckDB, the merges as dbt-duckdb's merge strategy writes them from the models' merge_clauses, and the Python model is called with a DuckDB
session and without the dt package. The Iceberg table is PyIceberg's SqlCatalog on SQLite, read into DuckDB under the name the source renders to.

Parity: the stage's rows are the retired loader's (LOADER) over dt/publish/headroom.py at BASE, both read through git show. The loader's
main() is driven in its dry run, one chunk, with apply_pub.psql replaced by a fake database that answers from the fixture and reads back what it was sent,
and its three COPY blocks are decoded; its map definitions are the ones its dry run says it would record. On the stage's side the same build is planned
by dt.publish.headroom.plan_base_case and written with pddt_scenarios.lake.write_headroom, as the DAG scenario_run with base_run does. Every column of the
three tables is equal (the reals as float32, the duration curve byte for byte), and so are the definitions; both sides stop alike on a load value above
the map's scale. A clone without BASE skips."""
import ast
import contextlib
import hashlib
import importlib.util
import pathlib
import re
import subprocess
import sys
import types

import duckdb
import numpy as np
import pyarrow.compute as pc
import pytest
import yaml

pytest.importorskip("pyiceberg")
pytest.importorskip("sqlalchemy")

from pyiceberg.catalog.sql import SqlCatalog  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "db" / "pub"))
sys.path.insert(0, str(REPO / "db" / "flyway"))
sys.path.insert(0, str(REPO / "tests" / "unit"))
import apply_pub  # noqa: E402
import migrate  # noqa: E402
from pub_build_role import before_record  # noqa: E402
from test_pub_legend_scale import merge_sql as definition_merge_sql  # noqa: E402
from test_pub_station_roster import VARS, CompilerError, compiled, merge_sql  # noqa: E402

import dt.publish  # noqa: E402
from dt.core.fiscal_calendar import fiscal_year_hours  # noqa: E402
from dt.db import bind  # noqa: E402
from dt.publish import headroom  # noqa: E402
from pddt_scenarios import lake  # noqa: E402

DBT = REPO / "dbt"
PB = DBT / "models" / "pub_build"
STAGE, DEFINITION_STAGE, PROPS = PB / "stg_pub__headroom.py", PB / "stg_pub__headroom_definition.sql", PB / "pub_build.yml"
MODEL_FILES = {n: PB / f"{n}.sql" for n in ("pub_station_headroom", "pub_headroom_load", "pub_headroom_flags")}
DEFINITION_MODEL = PB / "pub_build_definition.sql"
TESTS = DBT / "tests" / "pub_build"
STOPS, SERVED, DEFINITIONS_SERVED = (TESTS / f"{n}.sql" for n in ("stg_pub__headroom_stops", "pub_headroom_is_the_stage", "pub_build_definition_is_the_stage"))
MIGRATION = REPO / "db" / "pub" / "migrate_pub_202612231301_headroom_build.sql"
PUB = VARS["pub_target"]
BASE = "fc2e38a5653266a2d9e6f3d481a7f6eb1975efa6"                              # main before #1671 retired the loader
LOADER = "db/pub/load_headroom.py"                                                # the retired loader, read at BASE through git show
HOURS = fiscal_year_hours(2024)                                                  # the fixtures' year, FY2024
RUN, VERSION, AS_OF = "r1", "estimate.3", "2026-10-23"
REALS, INTS, BOOLS = ("operating_capacity_mw", "reached90", "median", "lowest_value"), ("hours_above", "lowest_hour"), ("exceeds_capacity", "long_feeder_likely")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stage = _load("stg_pub__headroom", STAGE)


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


# ---- the fixture: layers z1, z1s and z2; a station with no load value (z1s, z2) and one whose load exceeds its capacity; a shared series with NaN
# ---- hours (noOwnSeries), a covariate-less fallback (noOwnSeries) and a negative-demand station (negativeDemand); two long feeders flagged at 4 km;
# ---- keys in mixed case, one not ASCII, listed out of byte order -------------------------------------------------------------------------------

DEFS = {"long_feeder_radius_km": "4", "long_feeder_flagged": "2", "headroom_claim_id": "headroom-indicative",
        "headroom_claim": "Indicative headroom is a screening value."}


def station(key, capacity, layer, basis, member, load, radius, reason=None):
    return {"key": key, "area": key.split("/")[0], "operating_capacity_mw": capacity, "operating_capacity_source": "opcap_mva", "member": member,
            "reverse_eligible": member, "load_eligible": load, "layer": layer, "series_basis": basis, "ineligible_reason": reason, "radius_km": radius}


ROSTER = [station("TEPCO/b2", 200.0, "z1", "own", True, True, 5.0), station("TEPCO/B1", 30.5, "z1", "own", True, True, 0.5),
          station("KANSAI/z9", 20.0, "z1s", "own", True, False, 1.0), station("KANSAI/Alpha", 15.0, "z2", "own", True, False, 4.0),
          station("KANSAI/beta", 12.0, "z1", "shared", False, False, 2.0, "no-own-series"),
          station("TOHOKU/fb", 10.0, "z2", "own", False, False, 3.99, "no-covariates"),
          station("TOHOKU/neg", 8.0, "z1", "own", False, False, 0.0, "negative-demand"), station("B/éz2", 9.0, "z2", "own", True, False, 1.5)]
MEANS = {"TEPCO/b2": (50, 10), "TEPCO/B1": (25, 5), "KANSAI/z9": (3, 10), "KANSAI/Alpha": (-20, 3), "KANSAI/beta": (1, 1), "TOHOKU/fb": (2, 1),
         "TOHOKU/neg": (-1, 2), "B/éz2": (1, 1)}
ORDER = ["B/éz2", "KANSAI/Alpha", "KANSAI/beta", "KANSAI/z9", "TEPCO/B1", "TEPCO/b2", "TOHOKU/fb", "TOHOKU/neg"]   # UTF-8 byte order


def nets(means=MEANS):
    rng = np.random.default_rng(1671)
    out = {}
    for key, (mean, spread) in means.items():
        net = rng.normal(mean, spread, HOURS)
        if key == "KANSAI/beta":
            net[[0, 100, 8759]] = np.nan                                         # hours with no value: the series is not the station's own, never read
        out[key] = net.astype("<f2").tobytes()
    return out


def inputs(roster=ROSTER, defs=DEFS, means=MEANS):
    """What PubBaseCaseSource.headroom_inputs gives the DAG for the build."""
    return {"model_version": VERSION, "as_of": AS_OF, "definitions": dict(defs), "roster": [dict(r) for r in roster], "nets": nets(means)}


def stop_case():
    """A build whose one z1 station has a load value far above its reverse value: the map's scale, set by the reverse kind, does not cover it."""
    return [station("TEPCO/up", 100.0, "z1", "own", True, True, 1.0)], {**DEFS, "long_feeder_flagged": "0"}, {"TEPCO/up": (-60, 1)}


# ---- the retired loader, at BASE, in its dry run --------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def base(tmp_path_factory):
    """The loader and its rule as they were at BASE, imported from copies; the loader imports the rule at BASE."""
    folder, files = tmp_path_factory.mktemp("base"), {}
    for name, path in (("headroom", "dt/publish/headroom.py"), ("loader", LOADER)):
        got = subprocess.run(["git", "-C", str(REPO), "show", f"{BASE}:{path}"], capture_output=True, text=True, encoding="utf-8")
        if got.returncode != 0:
            pytest.skip(f"this clone does not hold {BASE}")
        files[name] = folder / f"{name}_at_base.py"
        files[name].write_text(got.stdout, encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        rule = _load("headroom_at_base", files["headroom"])
        mp.setattr(dt.publish, "headroom", rule, raising=False)
        mp.setitem(sys.modules, "dt.publish.headroom", rule)
        loader = _load("loader_at_base", files["loader"])
    assert loader.headroom is rule
    return types.SimpleNamespace(rule=rule, loader=loader)


def copy_block(script, block, columns):
    """[{column: text or None}] of one COPY block of a script; the run id travels first."""
    body = re.search(rf"COPY {block} \([^)]*\) FROM STDIN;\n(.*?)\\\.\n", script, re.S)[1]
    rows = []
    for line in filter(None, body.split("\n")):
        fields = line.split("\t")
        assert fields[0] == RUN, fields[0]
        rows.append({c: None if f == "\\N" else f for c, f in zip(columns, fields[1:], strict=True)})
    return rows


def typed(row):
    """A row with each column as the table holds it: the reals as float32, the integers, the booleans, the duration curve's bytes, the date as text."""
    def one(c, v):
        if v is None:
            return None
        if c in REALS:
            return np.float32(v)
        if c in INTS:
            return int(v)
        if c in BOOLS:
            return v in ("t", True)
        if c == "duration_curve":
            return bytes.fromhex(v[3:]) if isinstance(v, str) else bytes(v)
        return str(v)
    return tuple(one(c, v) for c, v in row.items())


class Db:
    """The retired loader's database for one build: it answers from the fixture, and the read-back of a chunk is what the chunk sent."""

    def __init__(self, roster, defs, nets, base):
        self.roster, self.defs, self.nets, self.loader, self.scripts = roster, defs, nets, base.loader, []

    def __call__(self, name, sql=None, data=None, single_transaction=False, params=None):
        if data is not None:
            self.scripts.append(data.decode("utf-8"))
            return self.echo(self.scripts[-1])
        sql = sql if params is None else bind(sql, params)
        if "FROM metadata.build_info" in sql:
            return AS_OF + "\n"
        if "FROM metadata.build_definition" in sql and headroom.MAP_SCALE_NAME in sql:
            return ""                                                           # the run records no map definition yet
        if "FROM metadata.build_definition" in sql:
            return "".join(f"{n}\t{v}\n" for n, v in self.defs.items() if n in sql)
        if "i.series_basis" in sql:
            return "".join("\t".join([r["key"], r["area"], f"{r['operating_capacity_mw']:g}", r["operating_capacity_source"], str(int(r["member"])),
                                      str(int(r["reverse_eligible"])), str(int(r["load_eligible"])), r["layer"], r["series_basis"],
                                      r["ineligible_reason"] or "", f"{r['radius_km']!r}"]) + "\n" for r in self.roster)
        if "SELECT station_key FROM pub.station_series" in sql:
            return "".join(k + "\n" for k in self.nets)
        if re.match(r"SELECT station_key FROM pub\.(station_headroom|headroom_load|headroom_flags) ", sql):
            return ""                                                           # no stray station
        raise AssertionError(sql)

    def echo(self, script):
        """'loaded' and the P, L and F lines the tables would give back: each column as text, the duration curve by its md5."""
        blocks = (("P", "hp_in", self.loader.PUB_COLUMNS), ("L", "hl_in", self.loader.LOAD_COLUMNS), ("F", "hf_in", self.loader.FLAG_COLUMNS))
        got = {tag: copy_block(script, block, columns) for tag, block, columns in blocks}
        out = "loaded\t" + "\t".join(str(len(got[t])) for t in "PLF") + "\n"
        for tag, _, columns in blocks:
            for row in got[tag]:
                cells = ["" if row[c] is None else hashlib.md5(bytes.fromhex(row[c][3:])).hexdigest() if c == "duration_curve"
                         else {"t": "true", "f": "false"}[row[c]] if c in BOOLS else row[c] for c in columns]
                out += "\t".join([tag, *cells]) + "\n"
        return out


def old(base, tmp_path, monkeypatch, capsys, case=None):
    """({table: [typed rows]}, [(name, value, unit)]) of the retired loader's dry run for the build: one chunk, then what it says it would record."""
    roster, defs, means = case or (ROSTER, DEFS, MEANS)
    series = nets(means)
    notes = tmp_path / "tier_notes.json"
    notes.write_bytes(b"{}")
    (tmp_path / "manifest.json").write_text('{"tier_notes_sha256": "' + hashlib.sha256(b"{}").hexdigest() + '", "files": {}}', encoding="utf-8")
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    monkeypatch.setattr(base.loader.sc, "load_notes", lambda path: {"stations": {r["key"]: {} for r in roster}})
    monkeypatch.setattr(base.loader, "station_series", types.SimpleNamespace(plan=lambda notes, files, read: [{"key": k, "net": v} for k, v in series.items()]))
    fake = Db(roster, defs, series, base)
    monkeypatch.setattr(apply_pub, "psql", fake)
    capsys.readouterr()
    assert base.loader.main(["--run-id", RUN, "--export", str(tmp_path), "--tier-notes", str(notes), "--chunk", "1000"]) == 0
    (script,) = fake.scripts
    assert script.rstrip().endswith("ROLLBACK;")
    tables = {name: [typed(r) for r in copy_block(script, block, columns)]
              for name, block, columns in (("station_headroom", "hp_in", base.loader.PUB_COLUMNS), ("headroom_load", "hl_in", base.loader.LOAD_COLUMNS),
                                           ("headroom_flags", "hf_in", base.loader.FLAG_COLUMNS))}
    said = re.search(r"would record (.*?)(?: \(the run already records them, equal\))?\n", capsys.readouterr().out)[1]
    return tables, [tuple(re.fullmatch(r"(\w+) = (\S+) (\w+)", d).groups()) for d in said.split("; ")]


# ---- the stage, called as dbt calls it, on DuckDB tables standing for pgdt_pub and an Iceberg table written by the DAG's step --------------------------

def catalog_at(folder):
    (folder / "warehouse").mkdir(exist_ok=True)
    cat = SqlCatalog("test", uri=f"sqlite:///{folder / 'catalog.db'}", warehouse=(folder / "warehouse").as_uri())
    lake.ensure_tables(cat)
    return cat


def written(folder, case=None, plan=None, run=RUN, version=VERSION):
    """The lake's rows as Arrow: the build planned by plan_base_case (or the plan given) and written by lake.write_headroom, as the DAG's step does."""
    roster, defs, means = case or (ROSTER, DEFS, MEANS)
    cat = catalog_at(folder)
    lake.write_headroom(cat, run, version, plan if plan is not None else headroom.plan_base_case(inputs(roster, defs, means))[0])
    return cat.load_table(lake.HEADROOM_TABLE).scan().to_arrow()


class Config:                                                                       # dbt's `dbt.config`: called with the model's config, and read with get
    def __init__(self, run):
        self.seen, self.values = {}, {"run_id": run, "headroom_file": str(DBT / PUB["headroom_file"])}

    def __call__(self, **kw):
        self.seen.update(kw)

    def get(self, name):
        return self.values[name]


TABLES = {
    "station_headroom": ("run_id varchar not null, station_key varchar not null, kind varchar not null, operating_capacity_mw real, operating_capacity_source varchar,"
                         " reached90 real, exceeds_capacity boolean, long_feeder_likely boolean, median real, hours_above integer, lowest_hour integer,"
                         " lowest_value real, duration_curve blob, member_reason varchar, as_of date not null, claim_id varchar not null,"
                         " primary key (run_id, station_key, kind)"),
    "headroom_load": ("run_id varchar not null, station_key varchar not null, operating_capacity_mw real, operating_capacity_source varchar, reached90 real,"
                      " exceeds_capacity boolean, long_feeder_likely boolean, median real, hours_above integer, lowest_hour integer, lowest_value real,"
                      " duration_curve blob, as_of date not null, claim_id varchar not null, primary key (run_id, station_key)"),
    "headroom_flags": "run_id varchar not null, station_key varchar not null, kind varchar not null, basis varchar, reason varchar, primary key (run_id, station_key, kind)"}


def database(roster=None, build=True, version=VERSION):
    """An in-memory DuckDB with pgdt_pub attached as the pub target attaches it: the run r1's record and roster, and another run r0 with a station, its
    three tables' rows and its map scale; the other definition stages, empty here (each held by its own test)."""
    con = duckdb.connect()
    con.execute("attach ':memory:' as pgdt_pub")
    for schema in ("pub", "metadata"):
        con.execute(f"create schema pgdt_pub.{schema}")
    con.execute("create table pgdt_pub.metadata.build_info (run_id varchar primary key, estimate_version varchar, fiscal_year integer default 2024)")  # the fixtures' year
    con.execute("create table pgdt_pub.metadata.build_definition (run_id varchar, name varchar, value varchar, unit varchar, primary key (run_id, name))")
    con.execute("create table pgdt_pub.pub.station (run_id varchar, station_key varchar, primary key (run_id, station_key))")
    for name, columns in TABLES.items():
        con.execute(f"create table pgdt_pub.pub.{name} ({columns})")
    con.execute("insert into pgdt_pub.metadata.build_info (run_id, estimate_version) values ('r0', 'estimate.2')" + (f", ('r1', '{version}')" if build else ""))
    con.executemany("insert into pgdt_pub.pub.station values (?, ?)", [("r0", "Z/9")] + [("r1", r["key"]) for r in (roster or ROSTER)])
    con.execute("insert into pgdt_pub.pub.station_headroom values ('r0', 'Z/9', 'reverse', 5, 'opcap_mva', 1.5, false, false, 2, 0, 3, 0.5, from_hex('003c'),"
                " null, '2026-10-22', 'c')")
    con.execute("insert into pgdt_pub.pub.headroom_load values ('r0', 'Z/9', 5, 'opcap_mva', 1, false, false, 2, 0, 3, 0.5, from_hex('003c'), '2026-10-22', 'c')")
    con.execute("insert into pgdt_pub.pub.headroom_flags values ('r0', 'Z/9', 'load', 'model estimate', null), ('r0', 'Z/9', 'reverse', 'model estimate', null)")
    con.execute("insert into pgdt_pub.metadata.build_definition values ('r0', 'headroom_map_scale_mw', '2', 'MW')")
    for name in ("stg_pub__legend_scale", "stg_pub__service_area_definition", "stg_pub__frames_definition", "stg_pub__lens_definition", "stg_pub__build_values"):
        con.execute(f"create table {name} (name varchar, value varchar, unit varchar)")
    return con


def run_stage(con, arrow, run=RUN):
    con.register("lake_headroom", arrow)
    sources = {("pgdt_pub", "build_info"): "pgdt_pub.metadata.build_info", ("scenario_lake", "base_case_headroom"): "lake_headroom"}
    dbt = types.SimpleNamespace(config=Config(run), ref=lambda name: con.table({"pub_station": "pgdt_pub.pub.station"}[name]),
                                source=lambda s, t: con.sql(f"select * from {sources[s, t]}"))  # noqa: S608 (the test's tables)
    with without_dt():
        return stage.model(dbt, con), dbt.config


def new(arrow, **kw):
    """({table: [typed rows]}, [(name, value, unit)]) of the stage, in the loader's columns and order."""
    con = database(**kw)
    relation, _ = run_stage(con, arrow)
    got = [dict(zip(stage.COLUMNS, r, strict=True)) for r in relation.fetchall()]
    columns = {"station_headroom": headroom.PUB_COLUMNS, "headroom_load": headroom.LOAD_COLUMNS, "headroom_flags": headroom.FLAG_COLUMNS}
    tables = {name: [typed({c: r[c] for c in cs}) for r in got if r["tbl"] == name] for name, cs in columns.items()}
    return tables, con.execute(f"select name, value, unit from {stage.DEFINITIONS}").fetchall()  # noqa: S608 (a constant)


# ---- parity with the retired loader -----------------------------------------------------------------------------------------------------------

def test_the_stage_is_the_retired_loaders_three_tables_and_map_definitions_on_every_fixture_case(base, tmp_path, monkeypatch, capsys):
    want, want_defs = old(base, tmp_path, monkeypatch, capsys)
    got, got_defs = new(written(tmp_path))
    assert got == want and got_defs == want_defs
    pub, load, flags = ({r[0]: r for r in got[t]} for t in ("station_headroom", "headroom_load", "headroom_flags"))
    assert list(pub) == ORDER and len(got["headroom_flags"]) == 2 * len(ORDER)            # byte order of the key, two flags a station
    assert set(load) == {"TEPCO/b2", "TEPCO/B1"}                                          # z1 with a value: z1s, z2 and the members without one have none
    columns = dict(enumerate(headroom.PUB_COLUMNS))
    member = {k: r[list(columns.values()).index("member_reason")] for k, r in pub.items()}
    assert (member["KANSAI/beta"], member["TOHOKU/fb"], member["TOHOKU/neg"]) == ("noOwnSeries", "noOwnSeries", "negativeDemand")
    reasons = {(r[0], r[1]): r[3] for r in got["headroom_flags"]}
    assert reasons[("TOHOKU/fb", "reverse")] == "no-covariates" and reasons[("KANSAI/z9", "load")] == "no-published-flow"
    feeder = list(columns.values()).index("long_feeder_likely")
    assert [k for k, r in pub.items() if r[feeder]] == ["KANSAI/Alpha", "TEPCO/b2"]           # at and above 4 km; 3.99 is not
    exceeds = list(columns.values()).index("exceeds_capacity")
    assert pub["KANSAI/Alpha"][exceeds] is True and load["TEPCO/B1"][3] == np.float32(0)    # floored at zero, flagged
    assert all(len(r[list(columns.values()).index("duration_curve")] or b"\0" * 2 * HOURS) == 2 * HOURS for r in pub.values())


def test_both_stop_alike_on_a_load_value_above_the_maps_scale(base, tmp_path, monkeypatch, capsys):
    roster, defs, means = stop_case()
    with pytest.raises(SystemExit) as was:
        old(base, tmp_path, monkeypatch, capsys, case=stop_case())
    with pytest.raises(headroom.HeadroomStop):                                            # the DAG's step refuses it before the lake
        headroom.plan_base_case(inputs(roster, defs, means))
    plan, _, _ = headroom.plan_rows(roster, nets(means), {"TEPCO/up": False}, AS_OF, defs["headroom_claim_id"])
    with pytest.raises(ValueError) as now:                                                # a lake row written past it stops the stage the same way
        new(written(tmp_path, plan=plan), roster=roster)
    assert re.fullmatch(r"stop: a load reached90 of [0-9.]+ MW is above the map's scale of \d+ MW .*", str(now.value))
    assert str(now.value) == str(was.value)


def test_the_stage_alone_stops_on_a_missing_record_an_empty_lake_another_version_another_roster_and_a_missing_kind(tmp_path):
    arrow = written(tmp_path)
    with pytest.raises(ValueError, match="run r1 is not in metadata.build_info: load the build record first"):
        new(arrow, build=False)
    with pytest.raises(ValueError, match=r"holds no rows of run r1: trigger scenario_run with base_run \(RUNBOOK.md, \"The headroom of a build\"\)"):
        new(arrow.filter(pc.equal(arrow["base_run"], "r9")))
    with pytest.raises(ValueError, match="holds run r1 of model_version estimate.3 and the build records estimate_version estimate.4"):
        new(arrow, version="estimate.4")
    with pytest.raises(ValueError, match="holds 8 stations of run r1 and its pub.station 9, first difference 'X/1'"):
        new(arrow, roster=[*ROSTER, station("X/1", 1.0, "z2", "own", False, False, 0.0)])
    without = arrow.filter(pc.invert(pc.and_(pc.equal(arrow["station_key"], "KANSAI/z9"), pc.equal(arrow["kind"], "load"))))
    with pytest.raises(ValueError, match=r"KANSAI/z9 has the rows \['reverse'\] in scenario.base_case_headroom, not one per kind"):
        new(without)


def test_the_python_model_its_config_its_columns_and_its_imports(tmp_path):
    arrow = written(tmp_path)
    relation, config = run_stage(database(), arrow)
    assert config.seen == {"materialized": "table", "database": "memory"}
    assert relation.columns == list(stage.COLUMNS) and [str(t) for t in relation.types] == [t.upper() for t in stage.TYPES]
    assert sys.modules["dt.publish.headroom"] is headroom                                  # the stage's empty dt modules did not stay
    assert stage.LAKE_NAME == lake._PLAN_NAME and stage.VALUES == tuple(n for n, _ in lake._HEADROOM_VALUES)
    models = {m["name"]: m["config"] for m in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["models"]}
    assert models["stg_pub__headroom"]["headroom_file"] == "{{ var('pub_target').headroom_file }}" and (DBT / PUB["headroom_file"]).resolve() == REPO / "dt" / "publish" / "headroom.py"
    assert models["stg_pub__headroom"]["run_id"] == "{{ env_var(var('pub_target').run_id_var, '') }}" and stage.RUN_ID.pattern == PUB["run_id_pattern"].strip("^$")
    assert all(models[n]["tags"] == ["pub_after_headroom"] for n in ("stg_pub__headroom", "stg_pub__headroom_definition", *MODEL_FILES, "pub_build_definition"))
    for path in (STAGE, DBT / PUB["headroom_file"]):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        imported |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
        assert imported <= set(sys.stdlib_module_names) | {"numpy"}, (path.name, imported)
    with pytest.raises(ValueError, match="not a publication run id"):
        run_stage(database(), arrow, run="r1'; drop")


# ---- the models and their tests, compiled and run in DuckDB --------------------------------------------------------------------------------------

REFS = {"stg_pub__headroom": "stg_pub__headroom", "stg_pub__headroom_definition": "stg_pub__headroom_definition",
        **{n: f"pgdt_pub.pub.{n.removeprefix('pub_')}" for n in MODEL_FILES}, "pub_build_definition": "pgdt_pub.metadata.build_definition",
        **{n: n for n in ("stg_pub__legend_scale", "stg_pub__service_area_definition", "stg_pub__frames_definition", "stg_pub__lens_definition",
                          "stg_pub__build_values")}}


def model_config(name):
    captured = {}
    compiled(MODEL_FILES.get(name, DEFINITION_MODEL), REFS, captured=captured)
    return captured | next(m["config"] for m in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["models"] if m["name"] == name)


def build(con, arrow, run=RUN):
    """Step 6 for the run: the stage, then each model's merge as dbt-duckdb runs it, the definitions last. Returns the merge counts."""
    run_stage(con, arrow, run)
    con.execute("create or replace table stg_pub__headroom as select * from stg_pub__headroom_rows")
    con.execute("create or replace table stg_pub__headroom_definition as " + compiled(DEFINITION_STAGE, REFS))
    counts = {}
    for name, path in MODEL_FILES.items():
        con.execute(f"create or replace temp table {name}__dbt_tmp as " + compiled(path, REFS, run))
        counts[name] = con.execute(merge_sql(REFS[name], f"{name}__dbt_tmp", model_config(name))).fetchone()[0]
    con.execute("create or replace temp table pub_build_definition__dbt_tmp as " + compiled(DEFINITION_MODEL, REFS, run))
    counts["pub_build_definition"] = con.execute(definition_merge_sql(REFS["pub_build_definition"], "pub_build_definition__dbt_tmp",
                                                                      model_config("pub_build_definition"))).fetchone()[0]
    return counts


def tables(con, run=None):
    where = "" if run is None else f" where run_id = '{run}'"
    return {t: con.execute(f"select * from pgdt_pub.{t}{where} order by all").fetchall()  # noqa: S608 (the test's tables)
            for t in ("pub.station_headroom", "pub.headroom_load", "pub.headroom_flags", "metadata.build_definition")}


def problems(con, *tests):
    return sorted(r for t in tests for r in con.execute(compiled(t, REFS)).fetchall())


def test_the_merge_inserts_a_second_build_changes_nothing_and_the_other_run_stays_equal(tmp_path):
    arrow = written(tmp_path)
    con = database()
    other = tables(con, "r0")
    assert build(con, arrow) == {"pub_station_headroom": 8, "pub_headroom_load": 2, "pub_headroom_flags": 16, "pub_build_definition": 2}
    assert problems(con, STOPS, SERVED, DEFINITIONS_SERVED) == []
    served = tables(con, RUN)
    assert [r[1] for r in served["pub.station_headroom"]] == sorted(ORDER) and len(served["pub.headroom_flags"]) == 16
    assert [r[1:] for r in served["metadata.build_definition"]] == sorted(new(arrow)[1])
    after = tables(con)
    assert build(con, arrow)["pub_build_definition"] == 0 and tables(con) == after             # a second build changes nothing
    assert tables(con, "r0") == other


def test_the_stops_catch_a_stray_row_and_a_curve_of_the_wrong_length_and_the_served_test_a_changed_row(tmp_path):
    con = database()
    build(con, written(tmp_path))
    con.execute("insert into pgdt_pub.pub.headroom_load select * replace ('KANSAI/z9' as station_key) from pgdt_pub.pub.headroom_load"
                " where run_id = 'r1' and station_key = 'TEPCO/b2'")
    assert problems(con, STOPS) == [("the run's pub.headroom_load holds a row the stage does not", "KANSAI/z9")]
    assert ("headroom: served, not staged", "headroom_load", "KANSAI/z9") in problems(con, SERVED)
    con.execute("delete from pgdt_pub.pub.headroom_load where station_key = 'KANSAI/z9'")
    con.execute("update stg_pub__headroom set duration_curve = from_hex('00') where tbl = 'station_headroom' and station_key = 'TEPCO/B1'")
    assert problems(con, STOPS) == [("stg_pub__headroom: a duration curve is not the year's hours of two-byte values", "TEPCO/B1")]
    con.execute("delete from stg_pub__headroom where tbl = 'headroom_flags' and station_key = 'B/éz2' and kind = 'load'")
    assert ("stg_pub__headroom: a station has other than one reverse row and two flag rows, one per kind", "B/éz2") in problems(con, STOPS)
    con.execute("create or replace table stg_pub__headroom as select * from stg_pub__headroom_rows")
    con.execute("update pgdt_pub.pub.station_headroom set reached90 = reached90 + 1 where run_id = 'r1' and station_key = 'TEPCO/b2'")
    con.execute("update pgdt_pub.pub.headroom_flags set reason = null where run_id = 'r1' and station_key = 'KANSAI/z9' and kind = 'load'")
    assert problems(con, SERVED) == [("headroom: served, not staged", "headroom_flags", "KANSAI/z9"), ("headroom: served, not staged", "station_headroom", "TEPCO/b2"),
                                     ("headroom: staged, not served", "headroom_flags", "KANSAI/z9"), ("headroom: staged, not served", "station_headroom", "TEPCO/b2")]


def test_the_models_merge_on_their_keys_in_step_6_and_never_create_their_tables():
    keys = {"pub_station_headroom": ["run_id", "station_key", "kind"], "pub_headroom_load": ["run_id", "station_key"],
            "pub_headroom_flags": ["run_id", "station_key", "kind"]}
    for name, path in MODEL_FILES.items():
        config = model_config(name)
        assert (config["materialized"], config["incremental_strategy"], config["alias"], config["unique_key"]) == ("incremental", "merge", name.removeprefix("pub_"), keys[name])
        assert config["full_refresh"] is False and "schema" not in config and config["grants"] == {"select": ["pub_api_internal", "pub_api_ro"]}
        (updated,) = config["merge_clauses"]["when_matched"]
        table = yaml.safe_load((REPO / "db" / "pub" / "grants.yml").read_text(encoding="utf-8"))["roles"]["pub_build_w"]["update"][REFS[name].removeprefix("pgdt_pub.")]
        assert list(updated["update"]) == table and not set(table) & set(keys[name])     # what pub_build_w may set, never a key
        with pytest.raises(CompilerError, match="never creates the table"):
            compiled(path, REFS, incremental=False)
        with pytest.raises(CompilerError, match="not a publication run id"):
            compiled(path, REFS, run="r1'; drop")
    assert "ref('stg_pub__headroom_definition')" in DEFINITION_MODEL.read_text(encoding="utf-8")
    for test in (STOPS, SERVED, DEFINITIONS_SERVED):
        assert "config(tags=['pub_after_headroom'])" in test.read_text(encoding="utf-8"), test.name


def test_every_reader_of_the_build_definitions_runs_in_step_6_with_them():
    # pub_build_definition writes in step 6, so a dbt test that read it in step 5 would find a fresh run's definitions missing and stop the build;
    # no model refs it (the finding stage reads its definitions from their stage, stg_pub__build_values, #1791)
    texts = {p: p.read_text(encoding="utf-8") for p in (*TESTS.glob("*.sql"), *(DBT / "models").rglob("*.sql"), *(DBT / "models").rglob("*.py"))}
    readers = {p.name: text for p, text in texts.items() if re.search(r"""ref\(\s*['"]pub_build_definition['"]\s*\)""", text)}
    assert set(readers) == {"pub_build_definition_is_the_stage.sql", "pub_frames_hash_is_recorded.sql", "stg_pub__build_values_stops.sql"}
    for name, text in readers.items():
        assert "config(tags=['pub_after_headroom'])" in text, name


def test_the_runbook_builds_the_headroom_in_step_6_and_the_build_records_rollback_removes_it():
    text = (REPO / "RUNBOOK.md").read_text(encoding="utf-8")
    section = text[text.index("## Building pub.key_number"):text.index("## Warehouse of record on ESI")]
    steps = dict(re.findall(r"(?ms)^# (\d)\. (.*?)(?=^# \d\. |^```)", section))
    assert "--exclude tag:pub_after_series tag:pub_after_headroom" in steps["4"] and "--exclude tag:pub_after_headroom" in steps["5"]
    assert "--select tag:pub_after_headroom" in steps["6"] and "base_run" in steps["6"] and MIGRATION.name in section
    assert pathlib.Path(LOADER).stem not in text and "parallel run" not in text[text.index("### The headroom of a build"):][:2000]
    record = (REPO / "db" / "pub" / "seal_run.py").read_text(encoding="utf-8")           # the run's discard (--discard)
    order = ["DELETE FROM pub.station_headroom ", "DELETE FROM pub.headroom_load ", "DELETE FROM pub.headroom_flags ", "DELETE FROM pub.station_rank ",
             "DELETE FROM metadata.build_info "]
    assert [record.index(d) for d in order] == sorted(record.index(d) for d in order)
    assert not (REPO / LOADER).exists()


# ---- the migration, as text ---------------------------------------------------------------------------------------------------------------------

SQL = MIGRATION.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", x) for x in SQL.splitlines())
FLAT = " ".join(CODE.split())
FUNCTION = "metadata.key_number_build_refuses_sealed_run()"
HEADROOM = ("pub.station_headroom", "pub.headroom_load", "pub.headroom_flags")


def test_the_migration_is_the_newest_of_both_databases_and_runs_only_in_pgdt_pub_without_transaction_control():
    # a later migration's pull request bounds this to the versions below its own: pub_202612231500 (#1704) came after it
    assert apply_pub.version_of(MIGRATION) == "pub_202612231301" == [v for v in (apply_pub.version_of(p) for p in apply_pub.files()) if v < "pub_202612231500"][-1]
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert [n for n in above if n < "migrate_pub_202612231500"][-1] == MIGRATION.name and migrate.TARGETS["pub"]["pattern"].match(MIGRATION.name)
    assert max(n for p in (REPO / "db").glob("migrate_*.sql") if (n := int(re.match(r"migrate_(\d+)_", p.name)[1])) < 202612231400) < 202612231301  # migrate_202612231400 (#1684) came after it
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == "" and "current_database() <> 'pgdt_pub'" in CODE[first:first + 300]
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE) and not re.search(r"(?i)WITH +PASSWORD|ENCRYPTED +PASSWORD|PASSWORD +'", CODE)


def test_it_grants_select_insert_and_the_value_columns_never_a_key_nor_delete_and_adds_three_triggers_on_the_existing_function():
    role = yaml.safe_load((REPO / "db" / "pub" / "grants.yml").read_text(encoding="utf-8"))["roles"]["pub_build_w"]
    grants = [" ".join(g.split()) for g in re.findall(r"(?ms)^GRANT .*?;", CODE)]
    assert grants[0] == "GRANT SELECT, INSERT ON pub.station_headroom, pub.headroom_load, pub.headroom_flags TO pub_build_w;"
    assert grants[1:] == [f"GRANT UPDATE ({', '.join(role['update'][t])}) ON {t} TO pub_build_w;" for t in HEADROOM]
    assert "DELETE ON" not in FLAT and "FUNCTION metadata" not in FLAT.replace(f"EXECUTE FUNCTION {FUNCTION}", "") and "CREATE ROLE" not in FLAT
    for t in HEADROOM:
        assert (f"CREATE OR REPLACE TRIGGER {t.split('.')[1]}_build_refuses_sealed_run BEFORE INSERT OR UPDATE ON {t} FOR EACH ROW "
                f"WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION {FUNCTION};") in FLAT
        assert t in role["select"] and t in role["insert"] and t not in role["delete"]
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("GRANT") < FLAT.index("CREATE OR REPLACE TRIGGER") < FLAT.index("RESET ROLE;")
    assert "COMMENT ON ROLE pub_build_w IS" in FLAT and "202612231301.'" in FLAT


def test_the_closing_assertions_read_the_roles_exact_holdings_in_grants_yml_and_twenty_triggers_and_the_reversal_is_written():
    tail = FLAT[FLAT.index("RESET ROLE;"):]
    role = before_record()                                                      # grants.yml less what migrate_pub_202612232330 added
    held = {(t, p.upper()) for p in ("select", "insert", "delete", "update") for t in role[p]}
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([A-Z]+)'\)", tail[tail.index("NOT IN"):])) == held
    updated = tail[:tail.index("may not update a column")]
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([a-z_0-9]+)'\)", updated)) == {(t, c) for t, cs in role["update"].items() for c in cs}
    triggered = re.search(r"unnest\(ARRAY\[([^\]]*)\]\) t WHERE NOT EXISTS \(SELECT 1 FROM pg_trigger", tail)[1]
    assert len(re.findall(r"'[a-z_.]+'", triggered)) == 20 and all(f"'{t}'" in triggered for t in HEADROOM) and "tgenabled = 'O'" in tail
    keys = tail[tail.index("may not update a column"):tail.index("may update a key column")]
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([a-z_]+)'\)", keys)) == {(t, c) for t in HEADROOM for c in ("run_id", "station_key")} | {
        ("pub.station_headroom", "kind"), ("pub.headroom_flags", "kind")}
    reversal = " ".join(x.removeprefix("--").strip() for x in SQL[SQL.index("-- Reversal"):].split("\n\n", 1)[0].splitlines())
    for t in HEADROOM:
        assert f"DROP TRIGGER {t.split('.')[1]}_build_refuses_sealed_run ON {t};" in reversal
    assert "REVOKE UPDATE ON pub.station_headroom, pub.headroom_load, pub.headroom_flags FROM pub_build_w;" in reversal
    assert "REVOKE SELECT, INSERT ON pub.station_headroom, pub.headroom_load, pub.headroom_flags FROM pub_build_w;" in reversal
