"""The hourly series built by dbt (#1613, epic #1395): the stage dbt/models/pub_build/stg_pub__station_series.py (a Python model over
dt/publish/station_series.py's plan, loaded by path with product_text, station_card and hourly_export), the models pub_station_series and pub_station_mean
(incremental merges on run_id and station_key), the tests in dbt/tests/pub_build/ and the migration that extends pub_build_w to both tables. dbt is not in
the engine's lock, so the SQL files are compiled here the way dbt renders them and run in DuckDB, the merges as dbt-duckdb's merge strategy writes them
from the models' merge_clauses, and the Python model is called with a DuckDB session and without the dt package.

Parity: the stage's rows are the retired loader's, db/pub/load_station_series.py over dt/publish/station_series.py at BASE, both read through git show.
The loader's main() is driven in its dry run, one chunk, with apply_pub.psql replaced by a fake database that answers from the fixture, and the COPY
block of ss_in it sent is decoded; on the stage's side the same export folder and tier file are read, the run's record and roster sit in DuckDB. Keys,
bytes, md5 and both means (as float32) are equal, and both sides stop alike. A clone without BASE skips."""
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
from pub_build_role import before_headroom  # noqa: E402
from test_pub_station_roster import VARS, CompilerError, compiled, merge_sql  # noqa: E402

import dt.publish  # noqa: E402
from dt.db import bind  # noqa: E402
from dt.publish import hourly_export as he  # noqa: E402
from dt.publish import station_series  # noqa: E402

DBT = REPO / "dbt"
PB = DBT / "models" / "pub_build"
STAGE, SERIES_MODEL, MEAN_MODEL, PROPS = PB / "stg_pub__station_series.py", PB / "pub_station_series.sql", PB / "pub_station_mean.sql", PB / "pub_build.yml"
TESTS = DBT / "tests" / "pub_build"
STOPS, SERVED = TESTS / "stg_pub__station_series_stops.sql", TESTS / "pub_station_series_is_the_stage.sql"
MIGRATION = REPO / "db" / "pub" / "migrate_pub_202612230900_station_series_build.sql"
PUB = VARS["pub_target"]
BASE = "d3675558ebfc599122770db554f6285ebcac5cea"                              # main before #1613 retired the loader
FILES = {k: DBT / PUB[k] for k in ("product_text_file", "station_card_file", "hourly_export_file", "station_series_file", "fiscal_calendar_file")}
FY = 2024                                                                       # the fixtures' year, the export's and the record's
HOURS = he.fiscal_year_hours(FY)


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stage = _load("stg_pub__station_series", STAGE)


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


# ---- the fixture: keys out of byte order and in mixed case, a station whose card draws no line (not available) and one drawn as a sum (two engine
# ---- ids, never summed), two register stations sharing one engine file, and float16 extremes (65504, the smallest subnormal, negative zero) -------

def t(en):
    return {"en": en, "ja": en}


NOTES = {"version": 1, "stations": {
    "TEPCO/b2": {"tier": t("x"), "series": "own", "flag": None, "engine_ids": ["e2"]},
    "KANSAI/z9": {"tier": t("x"), "series": "own", "flag": None, "engine_ids": ["ez"]},
    "TEPCO/B1": {"tier": t("x"), "series": "own", "flag": None, "engine_ids": ["e1"]},
    "KANSAI/beta": {"tier": t("y"), "series": "shared", "flag": t("norm2 key collision"), "engine_ids": ["es"], "shared_with_count": 1},
    "TEPCO/none": {"tier": t("y"), "series": "not_available", "flag": None, "engine_ids": ["e3"]},
    "KANSAI/Alpha": {"tier": t("y"), "series": "shared", "flag": t("norm2 key collision"), "engine_ids": ["es"], "shared_with": ["beta"]},
    "TEPCO/multi": {"tier": t("x"), "series": "own", "flag": None, "engine_ids": ["e4", "e5"]},
}}
DRAWN = ["KANSAI/Alpha", "KANSAI/beta", "KANSAI/z9", "TEPCO/B1", "TEPCO/b2"]                                  # byte order


def block(base, extremes=False, hours=HOURS):
    """A station file: net, gross and pv, each one float16 value per hour of the year."""
    ramp = np.arange(hours, dtype=np.float64) / 100.0
    net = ramp - base
    if extremes:
        net[:3] = (65504.0, 2.0 ** -24, -0.0)
    return np.stack([net, ramp + 2 * base, ramp * 0 + base / 10]).astype("<f2").tobytes()


def write_export(folder, files=None, notes_bytes=None, manifest_files=None, tier_sha=None, year=FY):
    """The export folder as dt/publish/hourly_export.py writes it, and the tier file beside it: (export folder, tier file)."""
    files = files if files is not None else {he.station_path("TEPCO", "e1"): block(1.0, extremes=True), he.station_path("TEPCO", "e2"): block(2.0),
                                             he.station_path("KANSAI", "ez"): block(3.0), he.station_path("KANSAI", "es"): block(4.0),
                                             he.station_path("TEPCO", "e3"): block(5.0)}
    notes_bytes = notes_bytes if notes_bytes is not None else json.dumps(NOTES).encode("utf-8")
    export = folder / "export"
    for path, data in files.items():
        (export / path).parent.mkdir(parents=True, exist_ok=True)
        (export / path).write_bytes(data)
    manifest = {n: {"sha256": hashlib.sha256(b).hexdigest(), "bytes": len(b)} for n, b in files.items()} if manifest_files is None else manifest_files
    notes = folder / "tier_notes.json"
    notes.write_bytes(notes_bytes)
    (export / "manifest.json").write_text(json.dumps({"tier_notes_sha256": tier_sha or hashlib.sha256(notes_bytes).hexdigest(), "files": manifest,
                                                      "fiscal_year": year}), encoding="utf-8")
    return export, notes


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    """The loader and its rule as they were at BASE, imported from copies; the loader imports the rule at BASE."""
    folder, files = tmp_path_factory.mktemp("base"), {}
    for name, path in (("hourly_export", "dt/publish/hourly_export.py"), ("station_series", "dt/publish/station_series.py"),
                       ("load_station_series", "db/pub/load_station_series.py")):
        got = subprocess.run(["git", "-C", str(REPO), "show", f"{BASE}:{path}"], capture_output=True, text=True, encoding="utf-8")
        if got.returncode != 0:
            pytest.skip(f"this clone does not hold {BASE}")
        files[name] = folder / f"{name}_at_base.py"
        files[name].write_text(got.stdout, encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        export = _load("hourly_export_at_base", files["hourly_export"])            # BASE's rule read the year's hours from BASE's export (#1924 removed them)
        mp.setattr(dt.publish, "hourly_export", export, raising=False)
        mp.setitem(sys.modules, "dt.publish.hourly_export", export)
        rule = _load("station_series_at_base", files["station_series"])
        mp.setattr(dt.publish, "station_series", rule, raising=False)
        mp.setitem(sys.modules, "dt.publish.station_series", rule)
        loader = _load("load_station_series_at_base", files["load_station_series"])
    assert loader.station_series is rule
    return types.SimpleNamespace(rule=rule, loader=loader)


def sent(script):
    """[(key, net, gross, pv, md5, mean_net as float32, mean_pv as float32)] of the ss_in COPY block of the loader's script."""
    body = script.split("COPY ss_in (", 1)[1].split(") FROM STDIN;\n", 1)[1].split("\\.\n", 1)[0]
    rows = []
    for line in body.split("\n"):
        if line:
            key, net, gross, pv, md5, mean_net, mean_pv = line.split("\t")
            rows.append((key, *(bytes.fromhex(f.removeprefix("\\\\x")) for f in (net, gross, pv)), md5, np.float32(mean_net), np.float32(mean_pv)))
    return rows


class Db:
    """The retired loader's database, answering from a roster; each script sent is kept, and its read-back reports what it carried."""

    def __init__(self, roster):
        self.roster, self.scripts = roster, []

    def __call__(self, name, sql=None, data=None, single_transaction=False, params=None):
        if data is not None:
            self.scripts.append(data.decode("utf-8"))
            rows = sent(self.scripts[-1])
            return f"loaded\t{len(rows)}\n" + "".join(f"stored\t{r[0]}\t{hashlib.md5(r[1] + r[2] + r[3]).hexdigest()}\t{r[5]}\t{r[6]}\n" for r in rows)
        sql = sql if params is None else bind(sql, params)
        if "FROM metadata.build_info" in sql:
            return "1\n"
        if "SELECT station_key FROM pub.station WHERE" in sql:
            return "".join(k + "\n" for k in self.roster)
        if "SELECT station_key FROM pub.station_series WHERE" in sql:
            return ""
        raise AssertionError(sql)


def old(base, folder, monkeypatch, roster=None):
    """The rows the retired loader sent in its dry run, one chunk."""
    export, notes = folder / "export", folder / "tier_notes.json"
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    fake = Db(list(NOTES["stations"]) if roster is None else roster)
    monkeypatch.setattr(apply_pub, "psql", fake)
    assert base.loader.main(["--run-id", "r1", "--export", str(export), "--tier-notes", str(notes), "--chunk", "2000"]) == 0
    (script,) = fake.scripts
    assert script.rstrip().endswith("ROLLBACK;")
    return sent(script)


# ---- the stage, called as dbt calls it, on DuckDB tables and files standing for pgdt_pub and the Operator's files ------------------------------------

class Config:                                                                       # dbt's `dbt.config`: called with the model's config, and read with get
    def __init__(self, run, export):
        self.seen, self.values = {}, {"run_id": run, "export_dir": export, **{k: str(p) for k, p in FILES.items()}}

    def __call__(self, **kw):
        self.seen.update(kw)

    def get(self, name):
        return self.values[name]


def database(roster=None, build=True, year=FY):
    """An in-memory DuckDB with pgdt_pub attached as the pub target attaches it: the run r1's record (of fiscal year `year`) and roster (out of key
    order), and another run r0 of FY2024 with a station, its series and its mean."""
    con = duckdb.connect()
    con.execute("attach ':memory:' as pgdt_pub")
    for schema in ("pub", "metadata"):
        con.execute(f"create schema pgdt_pub.{schema}")
    con.execute("create table pgdt_pub.metadata.build_info (run_id varchar primary key, fiscal_year integer not null)")
    con.execute("create table pgdt_pub.pub.station (run_id varchar, station_key varchar, primary key (run_id, station_key))")
    con.execute("create table pgdt_pub.pub.station_series (run_id varchar not null, station_key varchar not null, net blob not null, gross blob not null,"
                " pv blob not null, primary key (run_id, station_key))")
    con.execute("create table pgdt_pub.pub.station_mean (run_id varchar not null, station_key varchar not null, mean_net_mw real not null,"
                " mean_pv_mw real not null, primary key (run_id, station_key))")
    con.execute("insert into pgdt_pub.metadata.build_info values ('r0', 2024)" + (f", ('r1', {int(year)})" if build else ""))
    con.executemany("insert into pgdt_pub.pub.station values (?, ?)", [("r0", "Z/9")] + [("r1", k) for k in (roster or list(NOTES["stations"]))])
    zero = bytes(2 * HOURS)
    con.execute("insert into pgdt_pub.pub.station_series values ('r0', 'Z/9', ?, ?, ?)", [zero, zero, zero])
    con.execute("insert into pgdt_pub.pub.station_mean values ('r0', 'Z/9', 0.5, 0.25)")
    return con


def run_stage(con, folder, run="r1", export=None):
    sources = {("pgdt_pub", "build_info"): "pgdt_pub.metadata.build_info", ("pub_inputs", "tier_notes_bytes"): f"read_blob('{folder / 'tier_notes.json'}')"}
    dbt = types.SimpleNamespace(config=Config(run, str(folder / "export") if export is None else export),
                                ref=lambda name: con.table({"pub_station": "pgdt_pub.pub.station"}[name]),
                                source=lambda s, t: con.sql(f"select * from {sources[s, t]}"))  # noqa: S608 (the test's tables)
    with without_dt():
        return stage.model(dbt, con), dbt.config


def new(folder, **kw):
    """The stage's rows as the loader's: [(key, net, gross, pv, md5, mean_net as float32, mean_pv as float32)]."""
    relation, _ = run_stage(database(**kw), folder)
    return [(k, bytes(n), bytes(g), bytes(p), m, np.float32(a), np.float32(b)) for k, n, g, p, m, a, b in relation.fetchall()]


# ---- parity with the retired loader -----------------------------------------------------------------------------------------------------------

def test_the_stage_is_the_retired_loaders_keys_bytes_md5_and_means_on_the_fixture(base, tmp_path, monkeypatch):
    write_export(tmp_path)
    want, got = old(base, tmp_path, monkeypatch), new(tmp_path)
    assert got == want and [r[0] for r in got] == DRAWN                         # byte order; no row for TEPCO/none nor TEPCO/multi
    rows = {r[0]: r for r in got}
    assert rows["KANSAI/Alpha"][1:] == rows["KANSAI/beta"][1:]                  # one engine file, stored once per register station
    net = np.frombuffer(rows["TEPCO/B1"][1], dtype="<f2")
    assert net[0] == 65504 and net[1] == np.float16(2.0 ** -24) and net[1] != 0 and net[2] == 0 and np.signbit(net[2])
    assert all(len(r[i]) == 2 * HOURS for r in got for i in (1, 2, 3)) and all(r[4] == hashlib.md5(r[1] + r[2] + r[3]).hexdigest() for r in got)
    assert rows["TEPCO/B1"][5] == np.float32(station_series.mean(rows["TEPCO/B1"][1]))


def _case(name, tmp_path):
    """The export of a stop case: (folder, kwargs for the stage's database, roster for the loader)."""
    good = {he.station_path("TEPCO", "e1"): block(1.0), he.station_path("TEPCO", "e2"): block(2.0), he.station_path("KANSAI", "ez"): block(3.0),
            he.station_path("KANSAI", "es"): block(4.0)}
    manifest = {n: {"sha256": hashlib.sha256(b).hexdigest(), "bytes": len(b)} for n, b in good.items()}
    e2 = he.station_path("TEPCO", "e2")
    roster = None
    if name == "missing from the manifest":
        write_export(tmp_path, good, manifest_files={n: e for n, e in manifest.items() if n != e2})
    elif name == "a wrong size":
        write_export(tmp_path, {**good, e2: good[e2][:-2]}, manifest_files=manifest)
    elif name == "a wrong sha256":
        changed = bytearray(good[e2])
        changed[10] ^= 1
        write_export(tmp_path, {**good, e2: bytes(changed)}, manifest_files=manifest)
    elif name == "a NaN":
        nan = bytearray(good[e2])
        nan[0:2] = np.array([np.nan], dtype="<f2").tobytes()
        write_export(tmp_path, {**good, e2: bytes(nan)}, manifest_files={**manifest, e2: {"sha256": hashlib.sha256(bytes(nan)).hexdigest(), "bytes": len(nan)}})
    elif name == "another tier file":
        write_export(tmp_path, good, tier_sha="0" * 64)
    elif name == "another roster":
        write_export(tmp_path, good)
        roster = [k for k in NOTES["stations"] if k != "TEPCO/none"]
    return roster


@pytest.mark.parametrize("name, message", [
    ("missing from the manifest", r"^stop: TEPCO/b2 needs tepco/6532\.f16, which is not in the export's manifest$"),
    ("a wrong size", r"^stop: tepco/6532\.f16 has 52558 bytes, expected 52560$"),
    ("a wrong sha256", r"^stop: tepco/6532\.f16 does not match the manifest sha256$"),
    ("a NaN", r"^stop: tepco/6532\.f16 holds a value that is not finite$"),
    ("another tier file", r"^stop: these tier notes are not the ones the export was built with \(sha256 differs\)$"),
    ("another roster", r"^pub\.station holds 6 stations of run r1 and the tier file 7: ")])
def test_both_stop_alike(base, tmp_path, monkeypatch, name, message):
    roster = _case(name, tmp_path)
    with pytest.raises(SystemExit) as was:
        old(base, tmp_path, monkeypatch, roster=roster)
    with pytest.raises(ValueError) as now:
        new(tmp_path, roster=roster)
    assert re.search(message, str(was.value)) and re.search(message, str(now.value)), (str(was.value), str(now.value))
    if name != "another roster":                                                # the loader's remedy named its own order; the stage's names dbt's
        assert str(now.value) == str(was.value)


def test_a_two_station_fy2027_export_builds_series_of_8784_hours_and_its_stops_hold_them_to_the_records_year(tmp_path):
    notes = {"version": 1, "stations": {k: NOTES["stations"][k] for k in ("TEPCO/B1", "TEPCO/b2")}}
    write_export(tmp_path, {he.station_path("TEPCO", "e1"): block(1.0, hours=8784), he.station_path("TEPCO", "e2"): block(2.0, hours=8784)},
                 notes_bytes=json.dumps(notes).encode("utf-8"), year=2027)
    con = database(roster=list(notes["stations"]), year=2027)
    assert build(con, tmp_path) == {"pub_station_series": 2, "pub_station_mean": 2} and problems(con, STOPS, SERVED) == []
    assert [(r[1], len(r[2])) for r in tables(con, "r1")] == [("TEPCO/B1", 2 * 8784), ("TEPCO/b2", 2 * 8784)]
    con.execute("update pgdt_pub.metadata.build_info set fiscal_year = 2024 where run_id = 'r1'")                 # a record of another year
    assert problems(con, STOPS) == [("stg_pub__station_series: net, gross or pv is not the year's hours of two-byte values", k) for k in ("TEPCO/B1", "TEPCO/b2")]
    with pytest.raises(ValueError, match="the export is of fiscal year 2027 and run r1's build record of 2024"):
        run_stage(con, tmp_path)


def test_the_stage_alone_stops_on_a_run_without_a_record_no_export_and_a_tier_file_the_card_cannot_read(tmp_path):
    write_export(tmp_path)
    with pytest.raises(ValueError, match="run r1 is not in metadata.build_info"):
        new(tmp_path, build=False)
    with pytest.raises(ValueError, match="PGDT_PUB_EXPORT names no export folder"):
        run_stage(database(), tmp_path, export="")
    write_export(tmp_path, notes_bytes=json.dumps({"version": 2, "stations": {}}).encode("utf-8"))
    with pytest.raises(ValueError, match="must be an object with version 1"):
        new(tmp_path)


def test_the_python_model_its_config_its_columns_and_its_imports(tmp_path):
    write_export(tmp_path)
    relation, config = run_stage(database(), tmp_path)
    assert config.seen == {"materialized": "table", "database": "memory"}
    assert relation.columns == list(stage.COLUMNS) == ["station_key", "net", "gross", "pv", "md5", "mean_net_mw", "mean_pv_mw"]
    assert [str(t) for t in relation.types] == ["VARCHAR", "BLOB", "BLOB", "BLOB", "VARCHAR", "FLOAT", "FLOAT"]
    assert sys.modules["dt.publish.station_series"] is station_series                                    # the stage's empty dt modules did not stay
    models = {m["name"]: m["config"] for m in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["models"]}
    assert {k: models["stg_pub__station_series"][k] for k in FILES} == {k: "{{ var('pub_target')." + k + " }}" for k in FILES}
    assert {k: p.resolve() for k, p in FILES.items()} == {k: REPO / "dt" / ("core" if k == "fiscal_calendar_file" else "publish") / (k.removesuffix("_file") + ".py")
                                                         for k in FILES}
    assert models["stg_pub__station_series"]["export_dir"] == "{{ env_var('PGDT_PUB_EXPORT', '') }}"
    assert models["stg_pub__station_series"]["run_id"] == "{{ env_var(var('pub_target').run_id_var, '') }}" and stage.RUN_ID.pattern == PUB["run_id_pattern"].strip("^$")
    assert all("tags" not in models[n] for n in ("stg_pub__station_series", "pub_station_series", "pub_station_mean"))   # pub_build alone: step 4
    (src,) = [s for s in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["sources"] if s["name"] == "pub_inputs"]
    tables = {t["name"]: t["config"]["meta"]["external_location"] for t in src["tables"]}
    assert tables["tier_notes_bytes"] == "read_blob('{{ env_var('PGDT_PUB_TIER_NOTES', '') }}')"
    for path in (STAGE, *FILES.values()):
        imported = set(re.findall(r"(?m)^(?:import|from) (\w+)", path.read_text(encoding="utf-8")))
        assert imported <= set(sys.stdlib_module_names) | {"numpy", "dt"}, (path.name, imported)
    assert "dbt.ref(\"pub_station\")" in STAGE.read_text(encoding="utf-8")                                 # after the roster, in step 4
    with pytest.raises(ValueError, match="not a publication run id"):
        run_stage(database(), tmp_path, run="r1'; drop")


# ---- the models and their tests, compiled and run in DuckDB --------------------------------------------------------------------------------------

REFS = {"stg_pub__station_series": "stg_pub__station_series", "pub_station_series": "pgdt_pub.pub.station_series", "pub_station_mean": "pgdt_pub.pub.station_mean"}
MODELS = {"pub_station_series": (SERIES_MODEL, "pgdt_pub.pub.station_series"), "pub_station_mean": (MEAN_MODEL, "pgdt_pub.pub.station_mean")}


def model_config(name):
    captured = {}
    compiled(MODELS[name][0], REFS, captured=captured)
    return captured | next(m["config"] for m in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["models"] if m["name"] == name)


def build(con, folder, run="r1"):
    """Step 4's series for the run: the stage, then each model's merge as dbt-duckdb runs it. Returns the two merge counts."""
    run_stage(con, folder, run)
    con.execute("create or replace table stg_pub__station_series as select * from stg_pub__station_series_rows")
    counts = {}
    for name, (path, table) in MODELS.items():
        con.execute(f"create or replace temp table {name}__dbt_tmp as " + compiled(path, REFS, run))
        counts[name] = con.execute(merge_sql(table, f"{name}__dbt_tmp", model_config(name))).fetchone()[0]
    return counts


def tables(con, run=None):
    where = "" if run is None else f" where s.run_id = '{run}'"
    return con.execute("select s.run_id, s.station_key, s.net, s.gross, s.pv, m.mean_net_mw, m.mean_pv_mw from pgdt_pub.pub.station_series s"  # noqa: S608
                       f" join pgdt_pub.pub.station_mean m using (run_id, station_key){where} order by all").fetchall()


def problems(con, *tests):
    return sorted(r for t in tests for r in con.execute(compiled(t, REFS)).fetchall())


def test_the_merge_inserts_a_second_build_changes_nothing_and_a_changed_file_updates_that_runs_row_and_mean_alone(tmp_path):
    write_export(tmp_path)
    con = database()
    other = tables(con, "r0")
    assert build(con, tmp_path) == {"pub_station_series": 5, "pub_station_mean": 5} and problems(con, STOPS, SERVED) == []
    got = tables(con, "r1")
    assert [r[1] for r in got] == DRAWN and all(len(r[i]) == 17520 for r in got for i in (2, 3, 4))       # a bytea of 17,520 bytes, written whole
    assert [r[1:5] for r in got] == [(k, bytes(n), bytes(g), bytes(p)) for k, n, g, p, *_ in con.execute("select * from stg_pub__station_series order by station_key").fetchall()]
    after = tables(con)
    assert build(con, tmp_path) == {"pub_station_series": 5, "pub_station_mean": 5} and tables(con) == after   # a second build changes nothing
    files = {he.station_path("TEPCO", "e1"): block(1.0, extremes=True), he.station_path("TEPCO", "e2"): block(7.0),
             he.station_path("KANSAI", "ez"): block(3.0), he.station_path("KANSAI", "es"): block(4.0)}
    write_export(tmp_path, files)
    build(con, tmp_path)
    changed = [r for r in tables(con) if r not in after]
    assert [r[:2] for r in changed] == [("r1", "TEPCO/b2")] and changed[0][2] == block(7.0)[:17520]
    assert changed[0][5] == pytest.approx(station_series.mean(block(7.0)[:17520])) and tables(con, "r0") == other
    assert problems(con, STOPS, SERVED) == []


def test_the_stops_catch_a_stray_station_and_a_run_of_the_wrong_length_and_the_served_test_a_changed_row_or_mean(tmp_path):
    write_export(tmp_path)
    con = database()
    build(con, tmp_path)
    zero = bytes(2 * HOURS)
    con.execute("insert into pgdt_pub.pub.station_series values ('r1', 'TEPCO/stray', ?, ?, ?)", [zero, zero, zero])
    con.execute("insert into pgdt_pub.pub.station_mean values ('r1', 'TEPCO/stray', 0, 0)")
    assert problems(con, STOPS) == [("the run's pub.station_mean holds a station the stage does not", "TEPCO/stray"),
                                    ("the run's pub.station_series holds a station the stage does not", "TEPCO/stray")]
    assert ("station_series: served, not staged", "TEPCO/stray") in problems(con, SERVED)
    con.execute("delete from pgdt_pub.pub.station_series where station_key = 'TEPCO/stray'")
    con.execute("delete from pgdt_pub.pub.station_mean where station_key = 'TEPCO/stray'")
    con.execute("update stg_pub__station_series set pv = from_hex('00') where station_key = 'KANSAI/z9'")
    assert problems(con, STOPS) == [("stg_pub__station_series: net, gross or pv is not the year's hours of two-byte values", "KANSAI/z9")]
    con.execute("create or replace table stg_pub__station_series as select * from stg_pub__station_series_rows")
    con.execute("update pgdt_pub.pub.station_mean set mean_pv_mw = mean_pv_mw + 1 where run_id = 'r1' and station_key = 'TEPCO/B1'")
    con.execute("update pgdt_pub.pub.station_series set gross = pv where run_id = 'r1' and station_key = 'KANSAI/beta'")
    assert problems(con, SERVED) == [("station_series: served, not staged", "KANSAI/beta"), ("station_series: served, not staged", "TEPCO/B1"),
                                     ("station_series: staged, not served", "KANSAI/beta"), ("station_series: staged, not served", "TEPCO/B1")]


def test_the_models_merge_on_their_keys_in_step_4_and_never_create_their_tables():
    series, mean = model_config("pub_station_series"), model_config("pub_station_mean")
    for config, alias in ((series, "station_series"), (mean, "station_mean")):
        assert (config["materialized"], config["incremental_strategy"], config["alias"], config["unique_key"]) == ("incremental", "merge", alias, ["run_id", "station_key"])
        assert config["full_refresh"] is False and "schema" not in config and "tags" not in config
    assert series["grants"] == {"select": ["pub_api_internal", "pub_api_ro", "pub_scenario_runner"]} and mean["grants"] == {"select": ["pub_api_internal", "pub_api_ro"]}
    assert series["merge_clauses"]["when_matched"] == [{"action": "update", "mode": "explicit", "update": {c: f"DBT_INTERNAL_SOURCE.{c}" for c in ("net", "gross", "pv")}}]
    assert mean["merge_clauses"]["when_matched"] == [{"action": "update", "mode": "explicit",
                                                      "update": {c: f"DBT_INTERNAL_SOURCE.{c}" for c in ("mean_net_mw", "mean_pv_mw")}}]
    for path in (SERIES_MODEL, MEAN_MODEL):
        with pytest.raises(CompilerError, match="never creates the table"):
            compiled(path, REFS, incremental=False)
        with pytest.raises(CompilerError, match="not a publication run id"):
            compiled(path, REFS, run="r1'; drop")
    for test in (STOPS, SERVED):
        assert "config(" not in test.read_text(encoding="utf-8"), test.name                           # pub_build alone, with the models: step 4


def test_the_runbook_builds_the_series_in_step_4_and_the_build_records_rollback_removes_them():
    text = (REPO / "RUNBOOK.md").read_text(encoding="utf-8")
    section = text[text.index("## Building pub.key_number"):text.index("## Warehouse of record on ESI")]
    assert "pub_station_series" in section and "stg_pub__station_series_stops" in section and MIGRATION.name in section and "load_station_series" not in text
    steps = dict(re.findall(r"(?ms)^# (\d)\. (.*?)(?=^# \d\. |^```)", section))
    for step in ("2", "4"):
        assert "PGDT_PUB_EXPORT=" in steps[step] and "PGDT_PUB_TIER_NOTES=" in steps[step], step
    assert "stg_pub__station_series" in steps["2"] and "load_station" not in steps["5"]
    record = (REPO / "db" / "pub" / "seal_run.py").read_text(encoding="utf-8")           # the run's discard (--discard)
    order = ["DELETE FROM pub.station_rank ", "DELETE FROM pub_internal.station_rank_strict ", "DELETE FROM pub.station_typical ", "DELETE FROM pub.station_mean ",
             "DELETE FROM pub.station_series ", "DELETE FROM pub.lens_frame ", "DELETE FROM metadata.build_info "]
    assert [record.index(d) for d in order] == sorted(record.index(d) for d in order)
    assert "'station_typical', 'station_mean', 'station_series', 'station_headroom', 'headroom_load'," in record      # the headroom's too (#1671)


# ---- the migration, as text ---------------------------------------------------------------------------------------------------------------------

SQL = MIGRATION.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", x) for x in SQL.splitlines())
FLAT = " ".join(CODE.split())
FUNCTION = "metadata.key_number_build_refuses_sealed_run()"
SERIES = ("pub.station_series", "pub.station_mean")


def test_the_migration_is_the_newest_of_both_databases_and_runs_only_in_pgdt_pub_without_transaction_control():
    # a later migration's pull request bounds this to the versions below its own: pub_202612231301 (#1671) came after it
    assert apply_pub.version_of(MIGRATION) == "pub_202612230900" == [v for v in (apply_pub.version_of(p) for p in apply_pub.files()) if v < "pub_202612231301"][-1]
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert [n for n in above if n < "migrate_pub_202612231301"][-1] == MIGRATION.name and migrate.TARGETS["pub"]["pattern"].match(MIGRATION.name)
    assert max(n for p in (REPO / "db").glob("migrate_*.sql") if (n := int(re.match(r"migrate_(\d+)_", p.name)[1])) < 202612231100) < 202612230900  # migrate_202612231100 (#1629) came after it
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == "" and "current_database() <> 'pgdt_pub'" in CODE[first:first + 300]
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE) and not re.search(r"(?i)WITH +PASSWORD|ENCRYPTED +PASSWORD|PASSWORD +'", CODE)


def test_it_grants_select_insert_and_the_value_columns_never_a_key_nor_delete_and_adds_both_triggers_on_the_existing_function():
    assert re.findall(r"(?m)^GRANT .*$", CODE) == ["GRANT SELECT, INSERT ON pub.station_series, pub.station_mean TO pub_build_w;",
                                                    "GRANT UPDATE (net, gross, pv) ON pub.station_series TO pub_build_w;",
                                                    "GRANT UPDATE (mean_net_mw, mean_pv_mw) ON pub.station_mean TO pub_build_w;"]
    assert "DELETE ON" not in FLAT and "FUNCTION metadata" not in FLAT.replace(f"EXECUTE FUNCTION {FUNCTION}", "") and "CREATE ROLE" not in FLAT
    for t in SERIES:
        assert (f"CREATE OR REPLACE TRIGGER {t.split('.')[1]}_build_refuses_sealed_run BEFORE INSERT OR UPDATE ON {t} FOR EACH ROW "
                f"WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION {FUNCTION};") in FLAT
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("GRANT") < FLAT.index("CREATE OR REPLACE TRIGGER") < FLAT.index("RESET ROLE;")
    assert "COMMENT ON ROLE pub_build_w IS" in FLAT and "202612230900.'" in FLAT


def test_the_closing_assertions_read_the_roles_exact_holdings_in_grants_yml_and_seventeen_triggers_and_the_reversal_is_written():
    tail = FLAT[FLAT.index("RESET ROLE;"):]
    role = before_headroom()                                                    # grants.yml less what migrate_pub_202612231301 (#1671) added
    held = {(t, p.upper()) for p in ("select", "insert", "delete", "update") for t in role[p]}
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([A-Z]+)'\)", tail[tail.index("NOT IN"):])) == held
    updated = tail[:tail.index("may not update a column")]
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([a-z_]+)'\)", updated)) == {(t, c) for t, cs in role["update"].items() for c in cs}
    assert role["update"]["pub.station_series"] == ["net", "gross", "pv"] and role["update"]["pub.station_mean"] == ["mean_net_mw", "mean_pv_mw"]
    for t in SERIES:
        assert t not in role["delete"] and t in role["select"] and t in role["insert"]
    triggered = re.search(r"unnest\(ARRAY\[([^\]]*)\]\) t WHERE NOT EXISTS \(SELECT 1 FROM pg_trigger", tail)[1]
    assert len(re.findall(r"'[a-z_.]+'", triggered)) == 17 and all(f"'{t}'" in triggered for t in SERIES) and "tgenabled = 'O'" in tail
    keys = tail[tail.index("may not update a column"):tail.index("may update a key column")]
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([a-z_]+)'\)", keys)) == {(t, c) for t in SERIES for c in ("run_id", "station_key")}
    reversal = " ".join(x.removeprefix("--").strip() for x in SQL[SQL.index("-- Reversal"):].split("\n\n", 1)[0].splitlines())
    for step in ("DROP TRIGGER station_series_build_refuses_sealed_run ON pub.station_series;", "DROP TRIGGER station_mean_build_refuses_sealed_run ON pub.station_mean;",
                 "REVOKE UPDATE (net, gross, pv) ON pub.station_series FROM pub_build_w;", "REVOKE UPDATE (mean_net_mw, mean_pv_mw) ON pub.station_mean FROM pub_build_w;",
                 "REVOKE INSERT ON pub.station_series FROM pub_build_w;", "REVOKE SELECT, INSERT ON pub.station_mean FROM pub_build_w;"):
        assert step in reversal, step
