"""The hourly ranks built by dbt (#1598, epic #1395): the stage dbt/models/pub_build/stg_pub__station_rank.py (a Python model over dt/publish/station_rank.py,
loaded by path), the models pub_station_rank and pub_station_rank_strict (incremental merges on run_id and station_key that update rank), their tests in
dbt/tests/pub_build/ and the migration that extends pub_build_w to both tables. dbt is not in the engine's lock, so the SQL files are compiled here the way
dbt renders them and run in DuckDB, the merges as dbt-duckdb's merge strategy writes them from the models' merge_clauses, and the Python model is called
with a DuckDB session and without the dt package.

Parity: the stage's rows are the retired loader's, db/pub/load_station_rank.py over the rule at BASE, both read through git show. The loader's main() is
driven in its dry run (--chunk 1000) with apply_pub.psql replaced by the fake database of its retired test (tests/unit/test_station_rank_loader.py at BASE),
which answers from the fixture, and each table's rank is decoded from the hex of the COPY it sent; on the stage's side the same fixture sits in DuckDB
tables. Both tables are equal byte for byte, in the same order. A clone without BASE skips."""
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
from dt.db import bind  # noqa: E402

DBT = REPO / "dbt"
STAGE = DBT / "models" / "pub_build" / "stg_pub__station_rank.py"
MODELS = {"member": DBT / "models" / "pub_build" / "pub_station_rank.sql", "strict": DBT / "models" / "pub_build" / "pub_station_rank_strict.sql"}
NAMES = {"member": "pub_station_rank", "strict": "pub_station_rank_strict"}
TABLES = {"member": "pgdt_pub.pub.station_rank", "strict": "pgdt_pub.pub_internal.station_rank_strict"}
PROPS = DBT / "models" / "pub_build" / "pub_build.yml"
STOPS = DBT / "tests" / "pub_build" / "stg_pub__station_rank_stops.sql"
SERVED = DBT / "tests" / "pub_build" / "pub_station_rank_is_the_stage.sql"
MIGRATION = REPO / "db" / "pub" / "migrate_pub_202612230500_station_rank_build.sql"
PUB = VARS["pub_target"]
BASE = "dfed4dcd324d009880864c5e82839048343887aa"                              # main before #1598 retired the loader
RULE = DBT / PUB["station_rank_file"]
HOURS = 8760


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stage = _load("stg_pub__station_rank", STAGE)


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


# ---- the fixture: two areas, keys out of byte order and in lower case, ties, NaN hours, a member-only station, non-members -------------------------

def _fixture():
    rng = np.random.default_rng(1598)

    def spread():
        return rng.uniform(-50, 50, HOURS).astype("<f2")

    def steps():                                                                # few values: ties at almost every hour
        return rng.integers(-3, 3, HOURS).astype("<f2")
    t2 = spread()
    t2[182:191] = np.nan                                                        # NaN hours (rank 0), one of them a reference hour of the direct count
    t3 = spread()
    k1 = steps()
    k1[0] = np.nan
    # key: (utility, member, strict, net or None for no series)
    return {"TEPCO/t2": ("TEPCO", 1, 1, t2), "TEPCO/t10": ("TEPCO", 1, 1, t3.copy()), "TEPCO/T3": ("TEPCO", 1, 1, t3),   # t10 ties with T3 every hour
            "TEPCO/t1": ("TEPCO", 1, 0, spread()), "TEPCO/x9": ("TEPCO", 0, 0, spread()),                                 # held back; not a member
            "KANSAI/k'1": ("KANSAI", 1, 1, k1), "KANSAI/K2": ("KANSAI", 1, 1, steps()), "kansai/a1": ("KANSAI", 1, 1, steps()),
            "KANSAI/k3": ("KANSAI", 1, 0, steps()), "KANSAI/k4": ("KANSAI", 0, 0, None)}


FIXTURE = _fixture()


def case_with(**changes):
    return {**FIXTURE, **{k.replace("__", "/"): v for k, v in changes.items()}}


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    """The loader and its rule as they were at BASE, imported from copies; the loader imports the rule at BASE."""
    folder, files = tmp_path_factory.mktemp("base"), {}
    for name, path in (("station_rank", "dt/publish/station_rank.py"), ("load_station_rank", "db/pub/load_station_rank.py")):
        got = subprocess.run(["git", "-C", str(REPO), "show", f"{BASE}:{path}"], capture_output=True, text=True, encoding="utf-8")
        if got.returncode != 0:
            pytest.skip(f"this clone does not hold {BASE}")
        files[name] = folder / f"{name}_at_base.py"
        files[name].write_text(got.stdout, encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        rule = _load("station_rank_at_base", files["station_rank"])
        mp.setattr(dt.publish, "station_rank", rule, raising=False)
        mp.setitem(sys.modules, "dt.publish.station_rank", rule)
        loader = _load("load_station_rank_at_base", files["load_station_rank"])
    assert loader.station_rank is rule
    return types.SimpleNamespace(rule=rule, loader=loader)


class Db:
    """The retired loader test's fake database (test_station_rank_loader.py at BASE), answering from a case: the record, the roster's flags, the series'
    keys and no stray; each script sent is kept, and its read-back echoes the md5 and length of the COPY block it carried."""

    def __init__(self, case):
        self.case, self.scripts = case, []

    def __call__(self, name, sql=None, data=None, single_transaction=False, params=None):
        sql = sql if params is None else bind(sql, params)
        if data is not None:
            self.scripts.append(data.decode("utf-8"))
            sent = copied(self.scripts[-1])
            return f"loaded\t{len(sent)}\n" + "".join(f"stored\t{k}\t{hashlib.md5(r).hexdigest()}\t{len(r)}\n" for k, r in sent)
        if "FROM metadata.build_info" in sql:
            return "1\n"
        if "rank_eligible_strict::int" in sql:
            return "".join(f"{k}\t{u}\t{m}\t{s}\n" for k, (u, m, s, _) in self.case.items())
        if "SELECT station_key FROM pub.station_series" in sql:
            return "".join(f"{k}\n" for k, (*_, net) in self.case.items() if net is not None)
        if re.match(r"SELECT station_key FROM (pub\.station_rank|pub_internal\.station_rank_strict) ", sql):
            return "\n"
        raise AssertionError(sql)


def copied(script):
    """[(key, bytes)] of the COPY block of a script, in its order."""
    body = script.split("FROM STDIN;\n", 1)[1].split("\\.\n", 1)[0]
    return [(line.split("\t")[0], bytes.fromhex(line.split("\t")[1][3:])) for line in body.split("\n") if line]


def old(base, case, tmp_path, monkeypatch):
    """{set: [(key, rank)]} as the retired loader sent them in its dry run, one chunk per table."""
    notes = tmp_path / "tier_notes.json"
    notes.write_bytes(b"{}")
    (tmp_path / "manifest.json").write_text(json.dumps({"tier_notes_sha256": hashlib.sha256(b"{}").hexdigest(), "files": {}}), encoding="utf-8")
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    monkeypatch.setattr(base.loader.sc, "load_notes", lambda path: {"stations": {k: {} for k in case}})
    monkeypatch.setattr(base.loader.station_series, "plan", lambda notes, files, read: [{"key": k, "net": net.tobytes()}
                                                                                           for k, (*_, net) in case.items() if net is not None])
    fake = Db(case)
    monkeypatch.setattr(apply_pub, "psql", fake)
    assert base.loader.main(["--run-id", "r1", "--export", str(tmp_path), "--tier-notes", str(notes), "--chunk", "1000"]) == 0
    member, strict = fake.scripts
    assert "INSERT INTO pub.station_rank " in member and "INSERT INTO pub_internal.station_rank_strict " in strict
    return {"member": copied(member), "strict": copied(strict)}


# ---- the stage, called as dbt calls it, on DuckDB tables standing for pgdt_pub ----------------------------------------------------------------------

class Config:                                                                       # dbt's `dbt.config`: called with the model's config, and read with get
    def __init__(self, run="r1"):
        self.seen, self.values = {}, {"run_id": run, "station_rank_file": str(RULE)}

    def __call__(self, **kw):
        self.seen.update(kw)

    def get(self, name):
        return self.values[name]


def database(case=FIXTURE):
    """An in-memory DuckDB with pgdt_pub attached as the pub target attaches it: run r1 from the case, and another run r0 with a station, its series and
    its ranks in both tables."""
    con = duckdb.connect()
    con.execute("attach ':memory:' as pgdt_pub")
    for schema in ("pub", "pub_internal", "metadata"):
        con.execute(f"create schema pgdt_pub.{schema}")
    con.execute("create table pgdt_pub.metadata.build_info (run_id varchar primary key, fiscal_year integer not null)")    # the stop tests' year
    con.execute("insert into pgdt_pub.metadata.build_info values ('r0', 2024), ('r1', 2024)")
    con.execute("create table pgdt_pub.pub.station (run_id varchar, station_key varchar, utility varchar, rank_eligible_member boolean, primary key (run_id, station_key))")
    con.execute("create table pgdt_pub.pub_internal.station_internal (run_id varchar, station_key varchar, rank_eligible_strict boolean, primary key (run_id, station_key))")
    con.execute("create table pgdt_pub.pub.station_series (run_id varchar, station_key varchar, net blob, gross blob, pv blob, primary key (run_id, station_key))")
    for table in TABLES.values():
        con.execute(f"create table {table} (run_id varchar not null, station_key varchar not null, rank blob not null, primary key (run_id, station_key))")
    other = np.zeros(HOURS, dtype="<f2").tobytes()
    rows = [("r0", "TEPCO/t2", "TEPCO", 1, 1, other)] + [("r1", k, u, m, s, None if net is None else net.tobytes()) for k, (u, m, s, net) in case.items()]
    for run, key, utility, member, strict, net in reversed(rows):                  # inserted out of key order
        con.execute("insert into pgdt_pub.pub.station values (?, ?, ?, ?)", [run, key, utility, bool(member)])
        con.execute("insert into pgdt_pub.pub_internal.station_internal values (?, ?, ?)", [run, key, bool(strict)])
        if net is not None:
            con.execute("insert into pgdt_pub.pub.station_series values (?, ?, ?, ?, ?)", [run, key, net, net, net])
    for table in TABLES.values():
        con.execute(f"insert into {table} values ('r0', 'TEPCO/t2', ?)", [np.ones(HOURS, dtype="<u2").tobytes()])  # noqa: S608 (the test's tables)
    return con


def run_stage(con, run="r1"):
    refs = {"pub_station": "pgdt_pub.pub.station", "pub_station_internal": "pgdt_pub.pub_internal.station_internal"}
    dbt = types.SimpleNamespace(config=Config(run), ref=lambda name: con.table(refs[name]),
                                source=lambda s, t: con.table({("pgdt_pub", "estimated_net_flow"): "pgdt_pub.pub.station_series"}[s, t]))
    with without_dt():
        return stage.model(dbt, con), dbt.config


def new(case):
    relation, _ = run_stage(database(case))
    out = {"member": [], "strict": []}
    for rank_set, key, rank in relation.fetchall():
        out[rank_set].append((key, bytes(rank)))
    return out


# ---- parity with the retired loader -----------------------------------------------------------------------------------------------------------

def test_the_stage_is_the_retired_loaders_ranks_byte_for_byte_in_its_order_for_both_tables(base, tmp_path, monkeypatch):
    want, got = old(base, FIXTURE, tmp_path, monkeypatch), new(FIXTURE)
    assert got == want
    member, strict = dict(got["member"]), dict(got["strict"])
    assert [k for k, _ in got["member"]] == sorted((k for k, (_, m, *_) in FIXTURE.items() if m), key=str.encode)
    assert set(member) - set(strict) == {"TEPCO/t1", "KANSAI/k3"} and "TEPCO/x9" not in member and "KANSAI/k4" not in member   # held back; not members
    ranks = {k: np.frombuffer(r, dtype="<u2") for k, r in strict.items()}
    assert (ranks["TEPCO/t10"] == ranks["TEPCO/T3"]).all() and len(set(np.frombuffer(member["TEPCO/t10"], dtype="<u2"))) > 1   # ties share a rank
    assert (ranks["TEPCO/t2"][182:191] == 0).all() and ranks["KANSAI/k'1"][0] == 0 and (ranks["TEPCO/t2"][:182] > 0).all()      # NaN hours rank 0
    assert all(len(r) == 2 * HOURS for r in member.values()) and ranks["kansai/a1"].max() <= 3


@pytest.mark.parametrize("change, message", [
    ({"KANSAI__k4": ("KANSAI", 0, 1, None)}, "stop: KANSAI/k4 is in the strict set but not in the member set"),
    ({"KANSAI__k4": ("KANSAI", 1, 0, None)}, "KANSAI/k4 is in the member set and "),
    ({"TEPCO__t1": ("TEPCO", 1, 0, np.zeros(3, dtype="<f2"))}, "stop: a series holds 3 values, not ")])     # the retired loader: "not 8760"; the rule: not the hours of a fiscal year
def test_both_stop_alike_on_a_strict_station_outside_the_member_set_a_member_without_a_series_and_a_short_series(base, tmp_path, monkeypatch, change, message):
    with pytest.raises(SystemExit) as was:
        old(base, case_with(**change), tmp_path, monkeypatch)
    with pytest.raises(ValueError) as now:
        new(case_with(**change))
    assert message in str(was.value) and message in str(now.value)


def test_a_rank_rule_that_differs_from_the_direct_count_stops_and_the_count_tells_a_competition_rank_from_an_ordinal_one(monkeypatch):
    rule = stage.rule(str(RULE))
    nets = {k: net.tobytes() for k, (*_, net) in FIXTURE.items() if net is not None}
    flags = [(k, u, bool(m), bool(s)) for k, (u, m, s, _) in FIXTURE.items()]
    real = rule.competition_ranks
    monkeypatch.setattr(rule, "competition_ranks", lambda values: (real(values) + 1).astype("<u2"))      # every rank one too high
    with pytest.raises(ValueError, match="stop: the ranks differ from a direct count: member KANSAI/K2 hour 0"):
        stage.ranks(rule, flags, nets)
    flat = [{"key": f"A/{i}", "area": "A", "member": True, "strict": True, "net": np.full(HOURS, v, dtype="<f2").tobytes()} for i, v in ((1, -3), (2, -3), (3, 0))]
    ordinal = {"A/1": np.full(HOURS, 1, "<u2").tobytes(), "A/2": np.full(HOURS, 2, "<u2").tobytes(), "A/3": np.full(HOURS, 3, "<u2").tobytes()}
    assert "member A/2 hour 0: rank 2, direct count 1" in stage.reference_problems(rule, flat, ordinal, {})[0]


def test_the_series_are_read_in_chunks_in_key_order_for_the_run_alone():
    con = database()
    run_stage(con)
    got = stage.series(con, "r1", chunk=2)
    assert list(got) == sorted((k for k, (*_, net) in FIXTURE.items() if net is not None), key=str.encode) and stage.CHUNK == 250
    assert all(got[k] == FIXTURE[k][3].tobytes() for k in got)                       # r0's TEPCO/t2 is not read


def test_the_reference_hours_are_48_evenly_spaced_over_the_series_own_year():
    assert stage.reference_hours(HOURS) == tuple(range(0, HOURS, HOURS // 48))[:48] and stage.reference_hours(HOURS)[-1] == 47 * 182   # FY2024, as before
    leap = stage.reference_hours(HOURS + 24)                                                                                        # a year with 29 February
    assert len(leap) == 48 and leap[1] == 183 and leap[-1] < HOURS + 24


def test_the_stage_loads_on_the_standard_library_and_numpy():
    """The rule is not BASE's byte for byte since #1397: it takes the year's length from its series rather than a constant. The parity tests above
    run the retired loader at BASE beside the stage on the same FY2024 fixture and hold the ranks and the stops equal."""
    for path in (STAGE, RULE):
        imported = set(re.findall(r"(?m)^(?:import|from) (\w+)", path.read_text(encoding="utf-8")))
        assert imported <= set(sys.stdlib_module_names) | {"numpy"}, (path.name, imported)
    text = STAGE.read_text(encoding="utf-8")
    assert jinja2.Environment(keep_trailing_newline=True).from_string(text).render() == text          # dbt renders a Python model as Jinja


def test_the_python_model_its_config_and_its_columns():
    relation, config = run_stage(database())
    assert config.seen == {"materialized": "table", "database": "memory"}
    assert relation.columns == ["rank_set", "station_key", "rank"] and [str(t) for t in relation.types] == ["VARCHAR", "VARCHAR", "BLOB"]
    assert "dt" in sys.modules and sys.modules["dt"] is dt
    models = {m["name"]: m["config"] for m in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["models"]}
    assert models["stg_pub__station_rank"]["station_rank_file"] == "{{ var('pub_target').station_rank_file }}"
    assert RULE.resolve() == REPO / "dt" / "publish" / "station_rank.py"
    assert models["stg_pub__station_rank"]["run_id"] == "{{ env_var(var('pub_target').run_id_var, '') }}"
    assert all(models[n]["tags"] == ["pub_after_series"] for n in ("stg_pub__station_rank", *NAMES.values()))
    assert stage.RUN_ID.pattern == PUB["run_id_pattern"].strip("^$")
    with pytest.raises(ValueError, match="not a publication run id"):
        run_stage(database(), run="r1'; drop")


# ---- the models and their tests, compiled and run in DuckDB --------------------------------------------------------------------------------------

REFS = {"stg_pub__station_rank": "stg_pub__station_rank", **{NAMES[s]: TABLES[s] for s in TABLES}}


def model_config(rank_set):
    captured = {}
    compiled(MODELS[rank_set], REFS, captured=captured)
    return captured | next(m["config"] for m in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["models"] if m["name"] == NAMES[rank_set])


def stage_table(con, run="r1"):
    run_stage(con, run)
    con.execute("create or replace table stg_pub__station_rank as select * from stg_pub__station_rank_rows")


def build(con, run="r1"):
    """Step 5's ranks for the run: the stage, then each model's merge as dbt-duckdb runs it. Returns the merge counts."""
    stage_table(con, run)
    counts = {}
    for rank_set, table in TABLES.items():
        con.execute(f"create or replace temp table {NAMES[rank_set]}__dbt_tmp as " + compiled(MODELS[rank_set], REFS, run))
        counts[rank_set] = con.execute(merge_sql(table, f"{NAMES[rank_set]}__dbt_tmp", model_config(rank_set))).fetchone()[0]
    return counts


def table(con, rank_set, run=None):
    where = "" if run is None else f" where run_id = '{run}'"
    return con.execute(f"select run_id, station_key, rank from {TABLES[rank_set]}{where} order by run_id, station_key").fetchall()  # noqa: S608


def problems(con, *tests):
    return sorted(r for t in tests for r in con.execute(compiled(t, REFS)).fetchall())


def test_the_merge_inserts_a_second_build_changes_nothing_a_changed_series_updates_its_area_alone_and_the_other_run_stays_byte_equal():
    con = database()
    other = {s: table(con, s, "r0") for s in TABLES}
    stage_table(con)
    assert len(problems(con, SERVED)) == 8 + 6                                                      # nothing served yet: every staged row
    assert build(con) == {"member": 8, "strict": 6} and problems(con, STOPS, SERVED) == []
    after = {s: table(con, s) for s in TABLES}
    build(con)
    assert {s: table(con, s) for s in TABLES} == after                                               # a second build changes nothing
    con.execute("update pgdt_pub.pub.station_series set net = ? where run_id = 'r1' and station_key = 'TEPCO/T3'", [np.full(HOURS, -60000, dtype="<f2").tobytes()])
    build(con)
    for s in TABLES:
        was, now = ({k: r for run, k, r in rows if run == "r1"} for rows in (after[s], table(con, s)))
        changed = {k for k in now if now[k] != was[k]}
        assert set(now) == set(was) and changed and all(k.startswith("TEPCO/") for k in changed), (s, changed)   # TEPCO's ranks alone moved
        assert table(con, s, "r0") == other[s]
    assert problems(con, STOPS, SERVED) == []


def test_the_tests_catch_a_stray_station_a_served_rank_that_is_not_the_stages_and_a_short_rank():
    con = database()
    build(con)
    con.execute("insert into pgdt_pub.pub_internal.station_rank_strict select 'r1', 'TEPCO/t1', rank from pgdt_pub.pub.station_rank"
                " where run_id = 'r1' and station_key = 'TEPCO/t1'")                                 # a held-back station in the strict table
    assert problems(con, STOPS) == [("the run's strict ranks hold a station outside the stage's set", "strict", "TEPCO/t1")]
    assert problems(con, SERVED) == [("station_rank: served, not staged", "strict", "TEPCO/t1")]
    con.execute("delete from pgdt_pub.pub_internal.station_rank_strict where station_key = 'TEPCO/t1'")
    con.execute("update pgdt_pub.pub.station_rank set rank = from_hex('0100') where run_id = 'r1' and station_key = 'KANSAI/K2'")
    assert problems(con, SERVED) == [("station_rank: served, not staged", "member", "KANSAI/K2"), ("station_rank: staged, not served", "member", "KANSAI/K2")]
    assert problems(con, STOPS) == [("the run's member ranks hold a rank that is not the year's hours of two-byte values", "member", "KANSAI/K2")]
    build(con)
    assert problems(con, STOPS, SERVED) == []


def test_the_models_merge_on_the_station_after_the_series_and_never_create_their_tables():
    for rank_set, alias in (("member", "station_rank"), ("strict", "station_rank_strict")):
        config = model_config(rank_set)
        assert (config["materialized"], config["incremental_strategy"], config["alias"]) == ("incremental", "merge", alias)
        assert config["unique_key"] == ["run_id", "station_key"] and config["full_refresh"] is False
        assert config.get("schema") == (None if rank_set == "member" else "pub_internal") and config["tags"] == ["pub_after_series"]
        assert config["merge_clauses"]["when_matched"] == [{"action": "update", "mode": "explicit", "update": {"rank": "DBT_INTERNAL_SOURCE.rank"}}]
        with pytest.raises(CompilerError, match="never creates the table"):
            compiled(MODELS[rank_set], REFS, incremental=False)
        with pytest.raises(CompilerError, match="not a publication run id"):
            compiled(MODELS[rank_set], REFS, run="r1'; drop")
    assert model_config("member")["grants"] == {"select": ["pub_api_internal", "pub_api_ro"]}
    assert "grants" not in model_config("strict")                                                     # pub_internal.*: the migrations' grant stays
    for test in (STOPS, SERVED):
        assert "config(tags=['pub_after_series'])" in test.read_text(encoding="utf-8"), test.name


def test_the_runbook_builds_the_ranks_in_step_5_and_the_build_records_rollback_removes_them():
    text = (REPO / "RUNBOOK.md").read_text(encoding="utf-8")
    section = text[text.index("## Building pub.key_number"):text.index("## Warehouse of record on ESI")]
    assert "pub_station_rank_strict" in section and "stg_pub__station_rank_stops" in section and MIGRATION.name in section and "load_station_rank" not in text
    assert "stg_pub__station_rank" in section[section.index("# 5. each run"):]
    record = (REPO / "db" / "pub" / "seal_run.py").read_text(encoding="utf-8")                  # the series' loader is retired too (#1613): the run's
    assert "'station_rank', 'station_rank_strict'" in record                                    # discard removes the ranks, off its busy scan, first
    assert record.index("DELETE FROM pub.station_rank ") < record.index("DELETE FROM pub_internal.station_rank_strict ") < record.index("DELETE FROM pub.station_series ")


# ---- the migration, as text ---------------------------------------------------------------------------------------------------------------------

SQL = MIGRATION.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", x) for x in SQL.splitlines())
FLAT = " ".join(CODE.split())
FUNCTION = "metadata.key_number_build_refuses_sealed_run()"
RANKED = ("pub.station_rank", "pub_internal.station_rank_strict")


def test_the_migration_is_the_newest_of_both_databases_and_runs_only_in_pgdt_pub_without_transaction_control():
    # a later migration's pull request bounds this to the versions below its own: pub_202612230600 (#1605) came after it
    assert apply_pub.version_of(MIGRATION) == "pub_202612230500" == [v for v in map(apply_pub.version_of, apply_pub.files()) if v < "pub_202612230600"][-1]
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above.index(MIGRATION.name) == above.index("migrate_pub_202612230600_finding_build.sql") - 1 and migrate.TARGETS["pub"]["pattern"].match(MIGRATION.name)
    assert max(n for p in (REPO / "db").glob("migrate_*.sql") if (n := int(re.match(r"migrate_(\d+)_", p.name)[1])) < 202612231100) < 202612230500  # migrate_202612231100 (#1629) came after it
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == "" and "current_database() <> 'pgdt_pub'" in CODE[first:first + 300]
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE) and not re.search(r"(?i)WITH +PASSWORD|ENCRYPTED +PASSWORD|PASSWORD +'", CODE)


def test_it_grants_select_insert_and_rank_never_delete_and_adds_both_triggers_on_the_existing_function():
    assert re.findall(r"(?m)^GRANT .*$", CODE) == ["GRANT SELECT, INSERT ON pub.station_rank, pub_internal.station_rank_strict TO pub_build_w;",
                                                    "GRANT UPDATE (rank) ON pub.station_rank, pub_internal.station_rank_strict TO pub_build_w;"]
    assert "DELETE ON" not in FLAT and "FUNCTION metadata" not in FLAT.replace(f"EXECUTE FUNCTION {FUNCTION}", "") and "CREATE ROLE" not in FLAT
    for t in RANKED:
        name = t.split(".")[1]
        assert (f"CREATE OR REPLACE TRIGGER {name}_build_refuses_sealed_run BEFORE INSERT OR UPDATE ON {t} FOR EACH ROW "
                f"WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION {FUNCTION};") in FLAT
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("GRANT") < FLAT.index("CREATE OR REPLACE TRIGGER") < FLAT.index("RESET ROLE;")
    assert "COMMENT ON ROLE pub_build_w IS" in FLAT and "202612230500.'" in FLAT


def test_the_closing_assertions_read_the_roles_exact_holdings_in_grants_yml_and_eleven_triggers_and_the_reversal_is_written():
    tail = FLAT[FLAT.index("RESET ROLE;"):]
    role = before_series()                                                       # grants.yml without migrate_pub_202612230900 (#1613)
    found = ("pub.finding", "pub_internal.finding", "pub.lens_unit", "pub.lens_frame")                # migrate_pub_202612230600 (#1605), 202612230800 (#1609)
    held = {(t, p.upper()) for p in ("select", "insert", "delete", "update") for t in role[p]} - {(t, p) for t in found for p in ("SELECT", "INSERT", "UPDATE")}
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([A-Z]+)'\)", tail[tail.index("NOT IN"):])) == held
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([a-z_]+)'\)", tail)) == {(t, c) for t, cs in role["update"].items() if t not in found for c in cs}
    for t in RANKED:
        assert role["update"][t] == ["rank"] and t not in role["delete"] and t in role["select"] and t in role["insert"]
    assert ("unnest(ARRAY['pub.key_number', 'pub.product_copy', 'pub.station', 'pub_internal.station_internal', 'pub.area', 'metadata.build_definition', "
            "'pub.station_typical', 'pub.service_area', 'pub.frames', 'pub.station_rank', 'pub_internal.station_rank_strict'])" in tail and "tgenabled = 'O'" in tail)
    assert "unnest(ARRAY['run_id', 'station_key'])" in tail                                          # no key column may be updated
    reversal = " ".join(x.removeprefix("--").strip() for x in SQL[SQL.index("-- Reversal"):].split("\n\n", 1)[0].splitlines())
    for step in ("DROP TRIGGER station_rank_build_refuses_sealed_run ON pub.station_rank;",
                 "DROP TRIGGER station_rank_strict_build_refuses_sealed_run ON pub_internal.station_rank_strict;",
                 "REVOKE UPDATE (rank) ON pub.station_rank, pub_internal.station_rank_strict FROM pub_build_w;",
                 "REVOKE SELECT, INSERT ON pub.station_rank, pub_internal.station_rank_strict FROM pub_build_w;"):
        assert step in reversal, step
