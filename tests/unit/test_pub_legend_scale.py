"""The legend scale built by dbt (#1557, epic #1395): the stage dbt/models/pub_build/stg_pub__legend_scale.py (a Python model over
dt/publish/legend_scale.py), the model pub_build_definition (an incremental merge on run_id and name that never overwrites), its test in
dbt/tests/pub_build/ and the migration that extends pub_build_w to the series and to metadata.build_definition. dbt is not in the engine's lock, so the
SQL files are compiled here the way dbt renders them and run in DuckDB, the merge as dbt-duckdb's merge strategy writes it from the model's
merge_clauses, and the Python model is called with a DuckDB session.

Parity: the stage's value is the retired loader's, db/pub/record_legend_scale.py over dt/publish/legend_scale.py, both read at BASE through git show.
The loader reads the fixture's hex through a fake reader that answers its statement as Postgres would; the stage reads the same fixture from DuckDB
tables. The two value strings are equal case by case. A clone without BASE skips."""
import ast
import importlib.util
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
from test_dbt_project import _schema_for  # noqa: E402
from test_pub_station_roster import REFS, CompilerError, compiled  # noqa: E402

import dt.publish  # noqa: E402

DBT = REPO / "dbt"
STAGE = DBT / "models" / "pub_build" / "stg_pub__legend_scale.py"
MODEL = DBT / "models" / "pub_build" / "pub_build_definition.sql"
PROPS = DBT / "models" / "pub_build" / "pub_build.yml"
SERVED = DBT / "tests" / "pub_build" / "pub_build_definition_is_the_stage.sql"
MIGRATION = REPO / "db" / "pub" / "migrate_pub_202612222300_legend_scale_build.sql"
PUB = yaml.safe_load((DBT / "dbt_project.yml").read_text(encoding="utf-8"))["vars"]["pub_target"]
BASE = "39480418daa72d885099edf5c4aa093a06d66dc8"                              # main before #1557 retired the loader
RULE = DBT / PUB["legend_scale_file"]
HOURS = 8760


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stage = _load("stg_pub__legend_scale", STAGE)


# ---- the fixture: about twelve stations of float16 series per case ---------------------------------------------------------------------------------

def _series(rng, scale, extreme=None):
    a = rng.normal(0, scale, HOURS)
    if extreme is not None:
        a[rng.integers(HOURS)] = extreme
    return a.astype("<f2")


def _case(seed, eligible_scales, ineligible, extra=()):
    """[(station_key, rank_eligible_member, net)]: eligible stations of the given scales, then the ineligible ones (False or None) and extras."""
    rng = np.random.default_rng(seed)
    out = [(f"A/{i:02d}", True, _series(rng, s)) for i, s in enumerate(eligible_scales)]
    out += [(f"B/{i}", flag, _series(rng, 3.0, extreme)) for i, (flag, extreme) in enumerate(ineligible)]
    return out + list(extra)


def _tie():
    """Twelve eligible stations whose pooled order statistic at floor(0.95 n) sits inside a run of equal values: every station holds 0.5 for 90 %
    of its hours and 7.25 for the rest, so the 95th order statistic and its neighbours are all 7.25 (a tie in the sort)."""
    a = np.full(HOURS, 0.5, dtype="<f2")
    a[: HOURS // 10] = -7.25
    return [(f"T/{i:02d}", True, a.copy()) for i in range(12)]


CASES = {
    # mixed scales; four ineligible stations (false and null), one with an extreme of 9000 MW that must not count
    "mixed": _case(1, (2.0, 5.0, 11.0, 0.7, 30.0, 4.0, 8.0, 1.5), ((False, 9000.0), (None, None), (False, None), (None, -8000.0))),
    # every eligible station is quiet: the 95th percentile is below the 1.0 MW floor
    "floor": _case(2, (0.05, 0.1, 0.2, 0.02, 0.3, 0.1, 0.05, 0.15, 0.2, 0.1), ((False, 500.0), (None, None))),
    # the order statistic ties
    "tie": _tie() + [("U/1", False, np.full(HOURS, 900.0, dtype="<f2"))],
    # an eligible station listed in pub.station without a series (the join drops it) and the run's keys out of order with lower-case and digits
    "keys": _case(4, (6.0, 2.0, 9.0, 3.0, 12.0, 1.0, 4.0, 7.0, 5.0, 8.0), ((False, None),),
                  (("a/1", True, _series(np.random.default_rng(5), 40.0)), ("Z/9", True, None))),
}


def hex_of(case, run="r1"):
    """The rows the loader's statement selects, as Postgres answers it: eligible stations with a series, in key order (COLLATE "C"), hex of net."""
    return [(k, net.tobytes().hex()) for k, eligible, net in sorted(case, key=lambda r: r[0].encode("utf-8")) if eligible and net is not None]


def fake_reader(case, run="r1", seen=None):
    """apply_pub.psql as the retired loader called it, over the fixture: the bound statement's run, LIMIT and OFFSET are read back from its text."""
    def read(sql):
        (seen if seen is not None else []).append(sql)
        got = re.search(r"WHERE s\.run_id = '([^']*)' AND s\.rank_eligible_member ORDER BY s\.station_key COLLATE \"C\" LIMIT (\d+) OFFSET (\d+)$", sql)
        assert got and "encode(q.net, 'hex')" in sql, sql
        rows = hex_of(case) if got[1] == run else []
        return "\n".join(h for _, h in rows[int(got[3]):int(got[3]) + int(got[2])]) + "\n"
    return read


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    """The loader and the rule as they were at BASE, imported from copies of the files; the loader imports the rule at BASE."""
    folder, files = tmp_path_factory.mktemp("base"), {}
    for name, path in (("legend_scale", "dt/publish/legend_scale.py"), ("record_legend_scale", "db/pub/record_legend_scale.py")):
        got = subprocess.run(["git", "-C", str(REPO), "show", f"{BASE}:{path}"], capture_output=True, text=True, encoding="utf-8")
        if got.returncode != 0:
            pytest.skip(f"this clone does not hold {BASE}")
        files[name] = folder / f"{name}_at_base.py"
        files[name].write_text(got.stdout, encoding="utf-8")
    rule = _load("legend_scale_at_base", files["legend_scale"])
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(dt.publish, "legend_scale", rule, raising=False)
        mp.setitem(sys.modules, "dt.publish.legend_scale", rule)
        loader = _load("record_legend_scale_at_base", files["record_legend_scale"])
    assert loader.legend_scale is rule
    return types.SimpleNamespace(rule=rule, loader=loader)


def old_value(base, case, chunk=None):
    kw = {} if chunk is None else {"chunk": chunk}
    return base.rule.legend_scale(base.loader.eligible_series("pgdt_pub", "r1", reader=fake_reader(case), **kw))


class Config:                                                                       # dbt's `dbt.config`: called with the model's config, and read with get
    def __init__(self, run="r1", rule=RULE):
        self.seen, self.values = {}, {"run_id": run, "legend_scale_file": str(rule)}

    def __call__(self, **kw):
        self.seen.update(kw)

    def get(self, name):
        return self.values[name]


def database(cases=None):
    """An in-memory DuckDB with pgdt_pub attached as the pub target attaches it: pub.station and pub.station_series of run r1 (the case) and of run r0
    (another run, with an extreme that must not count), and metadata.build_definition with two runs' other definitions, r0's seal among them."""
    con = duckdb.connect()
    con.execute("attach ':memory:' as pgdt_pub")
    for schema in ("pub", "metadata"):
        con.execute(f"create schema pgdt_pub.{schema}")
    con.execute("create table pgdt_pub.pub.station (run_id varchar, station_key varchar, rank_eligible_member boolean, primary key (run_id, station_key))")
    con.execute("create table pgdt_pub.pub.station_series (run_id varchar, station_key varchar, net blob, gross blob, pv blob, primary key (run_id, station_key))")
    con.execute("create table pgdt_pub.metadata.build_definition (run_id varchar not null, name varchar not null, value varchar not null, unit varchar,"
                " primary key (run_id, name))")
    for run, case in (("r1", cases if cases is not None else CASES["mixed"]), ("r0", [("A/00", True, np.full(HOURS, 30000.0, dtype="<f2"))])):
        for key, eligible, net in case:
            con.execute("insert into pgdt_pub.pub.station values (?, ?, ?)", [run, key, eligible])
            if net is not None:
                con.execute("insert into pgdt_pub.pub.station_series values (?, ?, ?, '', '')", [run, key, net.tobytes()])
    con.execute("insert into pgdt_pub.metadata.build_definition values ('r0', 'legend_scale_mw', '20.0000', 'MW'), ('r0', 'run_sealed', 'r0', null),"
                " ('r0', 'frames_sha256', 'ab', null), ('r1', 'frames_sha256', 'cd', null), ('r1', 'service_area_tolerance_deg', '0.0001', 'deg')")
    for name in ("stg_pub__service_area_definition", "stg_pub__frames_definition", "stg_pub__lens_definition",     # held by their own tests
                 "stg_pub__headroom_definition", "stg_pub__build_values"):                                     # (#1580, #1591, #1609, #1671, #1791)
        con.execute(f"create table {name} (name varchar, value varchar, unit varchar)")
    return con


def run_stage(con, run="r1"):
    """The Python model with dbt's object: ref and source resolve to the attached tables, as the pub target resolves them."""
    tables = {("ref", "pub_station"): "pgdt_pub.pub.station", ("source", "pgdt_pub", "estimated_net_flow"): "pgdt_pub.pub.station_series"}
    dbt = types.SimpleNamespace(config=Config(run), ref=lambda name: con.table(tables["ref", name]), source=lambda s, t: con.table(tables["source", s, t]))
    return stage.model(dbt, con), dbt.config


def new_value(case, chunk=None):
    """The stage's value over the case; with a chunk, the rule over the stage's reader at that chunk, on the views the model named."""
    con = database(case)
    value = run_stage(con)[0].fetchall()[0][1]
    return value if chunk is None else _load("legend_scale_now", RULE).legend_scale(stage.eligible_series(con, "r1", chunk=chunk))


# ---- parity with the retired loader -----------------------------------------------------------------------------------------------------------

EXPECTED = {"mixed": "26.3906", "floor": "1.0000", "tie": "7.2500", "keys": "26.2188"}             # the pull request states these


@pytest.mark.parametrize("name", sorted(CASES))
def test_the_stage_is_the_retired_loaders_value_case_by_case(name, base):
    case = CASES[name]
    old, new = old_value(base, case), new_value(case)
    assert old == new, (name, old, new)
    assert new == EXPECTED[name], (name, new)
    assert old_value(base, case, chunk=3) == new_value(case, chunk=3) == new                       # the chunk boundary changes nothing
    if name == "mixed":
        assert float(new) < 100                                                                  # neither the ineligible extremes nor run r0 count


def test_the_chunks_are_read_in_key_order_and_the_last_short_chunk_ends_it():
    con = database(CASES["keys"])
    run_stage(con)
    got = list(stage.eligible_series(con, "r1", chunk=4))
    want = [bytes.fromhex(h) for _, h in hex_of(CASES["keys"])]
    assert [a.tobytes() for a in got] == want and len(want) == 11                                # Z/9 has no series; "a/1" sorts after the capitals


def test_both_stop_alike_on_no_eligible_series_and_on_a_gap(base):
    gap = np.full(HOURS, 1.0, dtype="<f2")
    gap[5] = np.nan
    for case in ([("B/1", False, np.full(HOURS, 2.0, dtype="<f2"))], [("A/1", True, gap)]):
        with pytest.raises(ValueError) as old:
            old_value(base, case)
        with pytest.raises(ValueError) as new:
            new_value(case)
        assert str(old.value) == str(new.value)


def test_the_rule_is_unchanged_since_base_and_loads_on_the_standard_library_and_numpy():
    got = subprocess.run(["git", "-C", str(REPO), "show", f"{BASE}:dt/publish/legend_scale.py"], capture_output=True, text=True, encoding="utf-8")
    if got.returncode == 0:
        assert got.stdout == RULE.read_text(encoding="utf-8")
    for path in (STAGE, RULE):                                                      # what a module imports when it loads: its top-level statements
        body = ast.parse(path.read_text(encoding="utf-8")).body
        imported = {a.name.split(".")[0] for n in body if isinstance(n, ast.Import) for a in n.names} | {
            n.module.split(".")[0] for n in body if isinstance(n, ast.ImportFrom) and n.module}
        assert imported <= set(sys.stdlib_module_names) | {"numpy"}, (path.name, imported)


def test_the_python_model_returns_one_row_from_the_file_and_run_its_config_names():
    con = database()
    relation, config = run_stage(con)
    assert config.seen == {"materialized": "table", "database": "memory"} and relation.columns == ["name", "value", "unit"]
    (row,) = relation.fetchall()
    assert row[0] == "legend_scale_mw" and row[2] == "MW"
    cfg = next(m["config"] for m in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["models"] if m["name"] == "stg_pub__legend_scale")
    assert cfg["legend_scale_file"] == "{{ var('pub_target').legend_scale_file }}" and RULE.resolve() == REPO / "dt" / "publish" / "legend_scale.py"
    assert cfg["run_id"] == "{{ env_var(var('pub_target').run_id_var, '') }}" and cfg["tags"] == ["pub_after_series"]
    assert stage.CHUNK == 250 and stage.RUN_ID.pattern == PUB["run_id_pattern"].strip("^$")
    with pytest.raises(ValueError, match="not a publication run id"):
        run_stage(database(), run="r1'; drop")


# ---- the model and its test, compiled and run in DuckDB ---------------------------------------------------------------------------------------

DEF_REFS = REFS | {"stg_pub__legend_scale": "stg_pub__legend_scale", "pub_build_definition": "pgdt_pub.metadata.build_definition",
                   "stg_pub__service_area_definition": "stg_pub__service_area_definition",   # the service areas', the frames' and the lenses'
                   "stg_pub__frames_definition": "stg_pub__frames_definition",               # definitions: empty here (#1580, #1591, #1609)
                   "stg_pub__lens_definition": "stg_pub__lens_definition",                   # and the headroom's (#1671)
                   "stg_pub__headroom_definition": "stg_pub__headroom_definition",
                   "stg_pub__build_values": "stg_pub__build_values"}                         # and the build values' (#1791)


def model_config():
    captured = {}
    compiled(MODEL, DEF_REFS, captured=captured)
    return captured | next(m["config"] for m in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["models"] if m["name"] == "pub_build_definition")


def merge_sql(target, source, config):
    """The statement dbt-duckdb's merge strategy runs for this model's config: the unique key as the join, nothing when matched, an insert by name when
    not. Any other clause fails here, so a change to the clauses is a change to this test."""
    assert config["merge_clauses"] == {"when_matched": [{"action": "do_nothing"}], "when_not_matched": [{"action": "insert", "mode": "by_name"}]}
    on = " and ".join(f"DBT_INTERNAL_SOURCE.{k} = DBT_INTERNAL_DEST.{k}" for k in config["unique_key"])
    return (f"merge into {target} as DBT_INTERNAL_DEST using {source} as DBT_INTERNAL_SOURCE on ({on})\n"
            "when matched then do nothing\nwhen not matched then insert by name")


def build(con, run="r1"):
    run_stage(con, run)
    con.execute("create or replace table stg_pub__legend_scale as select * from stg_pub__legend_scale_rows")
    con.execute("create or replace temp table pub_build_definition__dbt_tmp as " + compiled(MODEL, DEF_REFS, run))
    return con.execute(merge_sql("pgdt_pub.metadata.build_definition", "pub_build_definition__dbt_tmp", model_config())).fetchone()[0]


def table(con):
    return con.execute("select * from pgdt_pub.metadata.build_definition order by run_id, name").fetchall()


def test_the_merge_inserts_the_row_once_leaves_every_other_row_and_a_second_build_changes_nothing():
    con = database()
    before = table(con)
    run_stage(con)
    con.execute("create table stg_pub__legend_scale as select * from stg_pub__legend_scale_rows")
    assert con.execute(compiled(SERVED, DEF_REFS)).fetchall() == [("build_definition: the run does not record the definition", "legend_scale_mw")]
    assert build(con) == 1
    after = table(con)
    value = con.execute("select value from stg_pub__legend_scale").fetchone()[0]
    assert sorted(set(after) - set(before)) == [("r1", "legend_scale_mw", value, "MW")] and set(before) <= set(after)       # every other row, byte-equal
    assert con.execute(compiled(SERVED, DEF_REFS)).fetchall() == []
    assert build(con) == 0 and table(con) == after                                                                           # a second build changes nothing


def test_a_recorded_other_value_is_left_in_place_and_caught_by_the_test():
    con = database()
    con.execute("insert into pgdt_pub.metadata.build_definition values ('r1', 'legend_scale_mw', '99.0000', 'MW')")
    before = table(con)
    assert build(con) == 0 and table(con) == before                                                                          # never overwritten
    assert con.execute(compiled(SERVED, DEF_REFS)).fetchall() == [("build_definition: the run records another value than the stage", "legend_scale_mw")]
    con.execute("update pgdt_pub.metadata.build_definition set value = (select value from stg_pub__legend_scale), unit = 'kW'"
                " where run_id = 'r1' and name = 'legend_scale_mw'")
    assert con.execute(compiled(SERVED, DEF_REFS)).fetchall() == [("build_definition: the run records another value than the stage", "legend_scale_mw")]


def test_the_model_merges_on_the_run_and_the_name_in_metadata_after_the_series_and_never_creates_its_table():
    config = model_config()
    assert (config["materialized"], config["incremental_strategy"], config["unique_key"], config["alias"]) == ("incremental", "merge", ["run_id", "name"], "build_definition")
    # step 6, after the run's headroom is in the lake (#1671): the merge only inserts, so the move leaves a definition the run holds as it is
    assert config["full_refresh"] is False and config["schema"] == PUB["metadata_schema"] == "metadata" and config["tags"] == ["pub_after_headroom"]
    assert config["grants"] == {"select": ["pub_api_internal", "pub_api_ro", "pub_scenario_runner"]}
    with pytest.raises(CompilerError, match="never creates the table"):
        compiled(MODEL, DEF_REFS, incremental=False)
    with pytest.raises(CompilerError, match="not a publication run id"):
        compiled(MODEL, DEF_REFS, run="r1'; drop")
    assert "config(tags=['pub_after_headroom'])" in SERVED.read_text(encoding="utf-8")
    for target in ("pub", "dev", "prod", "ci", "lake", "estimate"):                 # the folder's schema on every target's parse, and nowhere else
        assert _schema_for(target, custom="metadata", fqn=("pgdt", "pub_build", "pub_build_definition")) == "metadata", target


def test_the_runbook_builds_the_legend_scale_after_the_series_and_before_the_seal():
    text = (REPO / "RUNBOOK.md").read_text(encoding="utf-8")
    section = text[text.index("## Building pub.key_number"):text.index("## Warehouse of record on ESI")]
    assert "--select tag:pub_build --exclude tag:pub_after_series" in section and "--select tag:pub_after_series" in section
    assert "# 5. each run, after step 4 (which builds the series) and before the seal" in section and MIGRATION.name in section


# ---- the migration, as text ---------------------------------------------------------------------------------------------------------------------

SQL = MIGRATION.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", line) for line in SQL.splitlines())
FLAT = " ".join(CODE.split())
FUNCTION = "metadata.key_number_build_refuses_sealed_run()"


def test_the_migration_is_the_newest_of_both_databases_and_runs_only_in_pgdt_pub_without_transaction_control():
    # a later migration's pull request bounds this to the versions below its own: pub_202612230100 (#1569) came after it
    assert apply_pub.version_of(MIGRATION) == "pub_202612222300" == [v for v in (apply_pub.version_of(p) for p in apply_pub.files()) if v < "pub_202612230100"][-1]
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above.index(MIGRATION.name) == above.index("migrate_pub_202612230100_station_typical_build.sql") - 1 and migrate.TARGETS["pub"]["pattern"].match(MIGRATION.name)
    assert max(n for p in (REPO / "db").glob("migrate_*.sql") if (n := int(re.match(r"migrate_(\d+)_", p.name)[1])) < 202612231100) < 202612222300  # migrate_202612231100 (#1629) came after it
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == "" and "current_database() <> 'pgdt_pub'" in CODE[first:first + 300]
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE) and not re.search(r"(?i)WITH +PASSWORD|ENCRYPTED +PASSWORD|PASSWORD +'", CODE)


def test_it_grants_the_series_read_and_the_insert_never_update_or_delete_and_adds_the_trigger_on_the_existing_function():
    assert re.findall(r"(?m)^GRANT .*$", CODE) == ["GRANT SELECT ON pub.station_series TO pub_build_w;",
                                                    "GRANT INSERT ON metadata.build_definition TO pub_build_w;"]
    assert "DELETE ON" not in FLAT and "UPDATE ON" not in FLAT and "UPDATE (" not in FLAT
    assert "FUNCTION metadata" not in FLAT.replace(f"EXECUTE FUNCTION {FUNCTION}", "") and "CREATE ROLE" not in FLAT
    assert ("CREATE OR REPLACE TRIGGER build_definition_build_refuses_sealed_run BEFORE INSERT ON metadata.build_definition FOR EACH ROW "
            f"WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION {FUNCTION};") in FLAT
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("GRANT") < FLAT.index("CREATE OR REPLACE TRIGGER") < FLAT.index("RESET ROLE;")
    assert "COMMENT ON ROLE pub_build_w IS" in FLAT


def test_the_closing_assertions_read_the_roles_exact_holdings_in_grants_yml_and_six_triggers_and_the_reversal_is_written():
    tail = FLAT[FLAT.index("RESET ROLE;"):]
    role = before_series()                                                       # grants.yml without migrate_pub_202612230900 (#1613)
    later = {("pub.station_typical", "SELECT"), ("pub.station_typical", "INSERT"), ("pub.station_typical", "UPDATE")} | {("pub.service_area", "SELECT"), ("pub.service_area", "INSERT"), ("pub.service_area", "UPDATE")} | {(t, p) for t in ("pub.frames", "pub.station_rank", "pub_internal.station_rank_strict", "pub.finding", "pub_internal.finding", "pub.lens_unit", "pub.lens_frame") for p in ("SELECT", "INSERT", "UPDATE")}   # migrate_pub_202612230100 (#1569), 202612230300 (#1580), 202612230400 (#1591), 202612230500 (#1598)
    held = {(t, p.upper()) for p in ("select", "insert", "delete", "update") for t in role[p]} - later
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([A-Z]+)'\)", tail[tail.index("NOT IN"):])) == held
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([a-z_]+)'\)", tail)) == {(t, c) for t, cs in role["update"].items() if t not in ("pub.station_typical", "pub.service_area", "pub.frames", "pub.station_rank", "pub_internal.station_rank_strict", "pub.finding", "pub_internal.finding", "pub.lens_unit", "pub.lens_frame") for c in cs}
    assert "metadata.build_definition" in role["insert"] and "pub.station_series" in role["select"]
    assert not {"metadata.build_definition", "pub.station_series"} & (set(role["delete"]) | set(role["update"]))
    assert ("unnest(ARRAY['pub.key_number', 'pub.product_copy', 'pub.station', 'pub_internal.station_internal', 'pub.area', 'metadata.build_definition'])"
            in tail and "tgenabled = 'O'" in tail)
    reversal = " ".join(line.removeprefix("--").strip() for line in SQL[SQL.index("-- Reversal"):].split("\n\n", 1)[0].splitlines())
    for step in ("DROP TRIGGER build_definition_build_refuses_sealed_run ON metadata.build_definition;",
                 "REVOKE INSERT ON metadata.build_definition FROM pub_build_w;", "REVOKE SELECT ON pub.station_series FROM pub_build_w;"):
        assert step in reversal, step
