"""The areas built by dbt (#1549, epic #1395): the stage dbt/models/pub_build/stg_pub__area.py (a Python model over dt/publish/area_lines.py area_rows),
the model pub_area (an incremental merge on run_id and utility), the tests of dbt/tests/pub_build/ and the migration that extends pub_build_w to pub.area.
dbt is not in the engine's lock, so the SQL files are compiled here the way dbt renders them and run in DuckDB, the merge as dbt-duckdb's merge strategy
writes it from the model's merge_clauses, and the Python model is called with a DuckDB session.

Parity: the stage's rows are the retired write's, build_record.areas() at BASE over area_lines.py and register_page.py at BASE: the same rows, count and
md5-of-md5s fingerprint (make_snapshot.fingerprint_sql's, over run_id and the four columns). The three files are read from git; a clone without BASE skips."""
import ast
import hashlib
import importlib.util
import pathlib
import re
import subprocess
import sys
import types

import duckdb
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
from test_pub_station_roster import REFS, CompilerError, compiled, merge_sql  # noqa: E402

import dt.publish  # noqa: E402
from dt.publish import area_lines, build_record, register_page  # noqa: E402

DBT = REPO / "dbt"
STAGE = DBT / "models" / "pub_build" / "stg_pub__area.py"
MODEL = DBT / "models" / "pub_build" / "pub_area.sql"
PROPS = DBT / "models" / "pub_build" / "pub_build.yml"
STOPS = DBT / "tests" / "pub_build" / "stg_pub__area_stops.sql"
SERVED = DBT / "tests" / "pub_build" / "pub_area_is_the_stage.sql"
MIGRATION = REPO / "db" / "pub" / "migrate_pub_202612222201_area_build.sql"
PUB = yaml.safe_load((DBT / "dbt_project.yml").read_text(encoding="utf-8"))["vars"]["pub_target"]
BASE = "b48b256c61119a43b8dfadd092f04ba4ffa4c9fe"                              # main before #1549 moved the areas to dbt
RULE = DBT / PUB["area_lines_file"]
COLUMNS = ("utility", "name_en", "name_ja", "north_south")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stage = _load("stg_pub__area", STAGE)


@pytest.fixture(scope="module")
def base_areas(tmp_path_factory):
    """build_record.areas() as it was at BASE, over area_lines.py and register_page.py as they were at BASE (imported from copies of the files)."""
    folder, files = tmp_path_factory.mktemp("base"), {}
    for name, path in (("area_lines", "dt/publish/area_lines.py"), ("register_page", "dt/publish/register_page.py"), ("build_record", "dt/publish/build_record.py")):
        got = subprocess.run(["git", "-C", str(REPO), "show", f"{BASE}:{path}"], capture_output=True, text=True, encoding="utf-8")
        if got.returncode != 0:
            pytest.skip(f"this clone does not hold {BASE}")
        files[name] = folder / f"{name}_at_base.py"
        files[name].write_text(got.stdout, encoding="utf-8")
    old = {n: _load(f"{n}_at_base", files[n]) for n in ("area_lines", "register_page")}
    with pytest.MonkeyPatch.context() as mp:                    # build_record imports `from dt.publish import area_lines, register_page`: BASE's two
        for name, module in old.items():
            mp.setattr(dt.publish, name, module)
            mp.setitem(sys.modules, f"dt.publish.{name}", module)
        rows = _load("build_record_at_base", files["build_record"]).areas()
    return [tuple(r[c] for c in COLUMNS) for r in rows]


def fingerprint(rows, run="r1"):
    """(count, md5 of the sorted md5s of each row's text) as make_snapshot.fingerprint_sql computes it in Postgres over (run_id, utility, name_en,
    name_ja, north_south), the row text as record_out writes it."""
    def field(v):
        v = str(v)
        if v == "" or any(c in v for c in '"\\(),') or any(c.isspace() for c in v):
            return '"' + v.replace("\\", "\\\\").replace('"', '""') + '"'
        return v
    md5s = sorted(hashlib.md5(("(" + ",".join(field(v) for v in (run, *r)) + ")").encode("utf-8")).hexdigest() for r in rows)
    return len(md5s), hashlib.md5("".join(md5s).encode("ascii")).hexdigest()


class Config:                                                                       # dbt's `dbt.config`: called with the model's config, and read with get
    def __init__(self):
        self.seen = {}

    def __call__(self, **kw):
        self.seen.update(kw)

    def get(self, name):
        return {"area_lines_file": str(RULE)}[name]


def run_stage(session=None):
    session = session or duckdb.connect()
    config = Config()
    return stage.model(types.SimpleNamespace(config=config), session), config


# ---- parity with the retired write --------------------------------------------------------------------------------------------------------------

def test_the_stage_is_the_retired_writes_rows_by_difference_count_and_fingerprint(base_areas):
    got = run_stage()[0].fetchall()
    assert set(got) ^ set(base_areas) == set() and len(got) == len(base_areas) == 10
    assert got == base_areas                                                         # the same order too: north to south
    assert fingerprint(got) == fingerprint(base_areas)
    assert [tuple(r[c] for c in COLUMNS) for r in area_lines.area_rows()] == base_areas


def test_the_register_page_names_the_areas_with_the_one_table():
    assert register_page.AREA_NAMES is area_lines.AREA_NAMES and tuple(area_lines.AREA_NAMES) == area_lines.AREAS
    assert not hasattr(build_record, "areas")                                       # the one rule is area_lines.area_rows


def test_the_stage_refuses_anything_but_ten_areas_each_once_north_to_south(tmp_path):
    text = RULE.read_text(encoding="utf-8")
    for old, new in (('    "OKINAWA",\n)', ")"), ("for i, a in enumerate(AREAS, 1)", "for i, a in enumerate(AREAS, 2)"),
                     ('    "OKINAWA",\n)', '    "OKINAWA",\n    "OKINAWA",\n)')):
        assert old in text
        bad = tmp_path / "area_lines.py"
        bad.write_text(text.replace(old, new, 1), encoding="utf-8")
        with pytest.raises(ValueError, match="not ten, each utility once"):
            stage.rows(str(bad))


def test_the_rule_loads_by_path_on_the_standard_library_alone():
    code = ("import importlib.util, sys\n"
            f"spec = importlib.util.spec_from_file_location('pgdt_area_lines', {str(RULE)!r})\n"
            "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
            "assert len(m.area_rows()) == 10 and not any(n == 'dt' or n.startswith('dt.') for n in sys.modules), sorted(sys.modules)\n")
    done = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, cwd=str(REPO / "dbt"))
    assert done.returncode == 0, done.stderr
    for path in (STAGE, RULE):                                                      # what a module imports when it loads: its top-level statements
        body = ast.parse(path.read_text(encoding="utf-8")).body
        imported = {a.name.split(".")[0] for n in body if isinstance(n, ast.Import) for a in n.names} | {
            n.module.split(".")[0] for n in body if isinstance(n, ast.ImportFrom) and n.module}
        assert imported <= set(sys.stdlib_module_names), (path.name, imported - set(sys.stdlib_module_names))
    assert "from dt.publish import product_text" in RULE.read_text(encoding="utf-8").split("def load_blocks", 1)[1]      # the copy's reader, where it is used


def test_the_python_model_returns_the_four_columns_from_the_file_its_config_names():
    relation, config = run_stage()
    assert config.seen == {"materialized": "table", "database": "memory"} and relation.columns == list(COLUMNS)
    assert [str(t) for t in relation.types] == ["VARCHAR", "VARCHAR", "VARCHAR", "SMALLINT"]
    cfg = next(m["config"] for m in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["models"] if m["name"] == "stg_pub__area")
    assert cfg["area_lines_file"] == "{{ var('pub_target').area_lines_file }}" and RULE.resolve() == REPO / "dt" / "publish" / "area_lines.py"


# ---- the model and its tests, compiled and run in DuckDB ----------------------------------------------------------------------------------------

AREA_REFS = REFS | {"stg_pub__area": "stg_pub__area"}


def model_config():
    captured = {}
    compiled(MODEL, AREA_REFS, captured=captured)
    return captured | next(m["config"] for m in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["models"] if m["name"] == "pub_area")


def database():
    """An in-memory DuckDB with pgdt_pub attached as the pub target attaches it, the stage built, and two runs: r0 (another run, whole, with an old
    name of one area) and r1 (the run being built), which holds no area yet."""
    con = duckdb.connect()
    con.execute("attach ':memory:' as pgdt_pub")
    con.execute("create schema pgdt_pub.pub")
    con.execute("create table pgdt_pub.pub.area (run_id varchar, utility varchar, name_en varchar, name_ja varchar, north_south smallint,"
                " primary key (run_id, utility))")
    run_stage(con)
    con.execute("create table stg_pub__area as select * from stg_pub__area_rows")
    con.execute("insert into pgdt_pub.pub.area select 'r0', * from stg_pub__area")
    con.execute("update pgdt_pub.pub.area set name_en = 'Tokyo' where run_id = 'r0' and utility = 'TEPCO'")
    return con


def build(con, run="r1"):
    con.execute("create or replace temp table pub_area__dbt_tmp as " + compiled(MODEL, AREA_REFS, run))
    return con.execute(merge_sql("pgdt_pub.pub.area", "pub_area__dbt_tmp", model_config())).fetchone()[0]


def table(con):
    return con.execute("select * from pgdt_pub.pub.area order by run_id, north_south").fetchall()


def test_the_merge_inserts_ten_areas_then_updates_a_renamed_one_and_changes_no_other_run():
    con = database()
    before = table(con)
    assert con.execute(compiled(STOPS, AREA_REFS)).fetchall() == []
    assert ("pub.area does not hold ten areas for the run", None) in con.execute(compiled(SERVED, AREA_REFS)).fetchall()
    assert build(con) == 10                                                                                # a run with no areas: ten inserts
    after = table(con)
    assert [r for r in after if r[0] == "r0"] == [r for r in before if r[0] == "r0"]                       # the other run, byte-equal
    assert [r[1:] for r in after if r[0] == "r1"] == run_stage()[0].fetchall()
    assert con.execute(compiled(SERVED, AREA_REFS)).fetchall() == []
    con.execute("update pgdt_pub.pub.area set name_en = 'Tokyo', north_south = 11 where run_id = 'r1' and utility = 'TEPCO'")
    assert sorted(con.execute(compiled(SERVED, AREA_REFS)).fetchall()) == [("pub.area: served, not staged", "TEPCO"), ("pub.area: staged, not served", "TEPCO")]
    assert build(con) == 10                                                                                # merge counts every matched row
    assert table(con) == after                                                                             # the renamed one is set back, alone
    assert build(con) == 10 and table(con) == after                                                        # a second build changes nothing
    assert [r for r in table(con) if r[0] == "r0"] == [r for r in before if r[0] == "r0"]


def test_the_stops_test_catches_an_area_the_stage_does_not_hold_and_the_roster_reads_the_model():
    con = database()
    con.execute("insert into pgdt_pub.pub.area values ('r1', 'MARS', 'Mars area', 'x', 11), ('r0', 'VENUS', 'Venus area', 'y', 12)")
    assert con.execute(compiled(STOPS, AREA_REFS)).fetchall() == [("the run's pub.area holds an area the stage does not", "MARS")]
    roster = (DBT / "tests" / "pub_build" / "stg_pub__station_roster_stops.sql").read_text(encoding="utf-8")
    assert "{{ ref('pub_area') }}" in roster and ".area where" not in roster


def test_the_model_merges_on_the_run_and_the_area_updates_the_three_names_and_never_creates_its_table():
    config = model_config()
    assert (config["materialized"], config["incremental_strategy"], config["unique_key"], config["alias"]) == ("incremental", "merge", ["run_id", "utility"], "area")
    assert config["full_refresh"] is False and "schema" not in config and "contract" not in config
    assert config["merge_clauses"]["when_matched"][0]["update"] == {c: f"DBT_INTERNAL_SOURCE.{c}" for c in COLUMNS[1:]}
    assert config["grants"] == {"select": ["pub_api_internal", "pub_api_ro"]}
    with pytest.raises(CompilerError, match="never creates the table"):
        compiled(MODEL, AREA_REFS, incremental=False)
    with pytest.raises(CompilerError, match="not a publication run id"):
        compiled(MODEL, AREA_REFS, run="r1'; drop")


# ---- the migration, as text ---------------------------------------------------------------------------------------------------------------------

SQL = MIGRATION.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", line) for line in SQL.splitlines())
FLAT = " ".join(CODE.split())
FUNCTION = "metadata.key_number_build_refuses_sealed_run()"


def test_the_migration_is_the_newest_and_runs_only_in_pgdt_pub_without_transaction_control():
    # a later migration's pull request bounds this to the versions below its own: pub_202612222300 (#1557) came after it
    assert apply_pub.version_of(MIGRATION) == "pub_202612222201" == [v for v in (apply_pub.version_of(p) for p in apply_pub.files()) if v < "pub_202612222300"][-1]
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above.index(MIGRATION.name) == above.index("migrate_pub_202612222300_legend_scale_build.sql") - 1 and migrate.TARGETS["pub"]["pattern"].match(MIGRATION.name)
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == "" and "current_database() <> 'pgdt_pub'" in CODE[first:first + 300]
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE) and not re.search(r"(?i)WITH +PASSWORD|ENCRYPTED +PASSWORD|PASSWORD +'", CODE)


def test_it_grants_insert_and_the_three_names_never_delete_and_adds_the_trigger_on_the_existing_function():
    assert re.findall(r"(?m)^GRANT .*$", CODE) == ["GRANT INSERT ON pub.area TO pub_build_w;",
                                                    "GRANT UPDATE (name_en, name_ja, north_south) ON pub.area TO pub_build_w;"]
    assert "DELETE ON" not in FLAT and "FUNCTION metadata" not in FLAT.replace(f"EXECUTE FUNCTION {FUNCTION}", "") and "CREATE ROLE" not in FLAT
    assert ("CREATE OR REPLACE TRIGGER area_build_refuses_sealed_run BEFORE INSERT OR UPDATE ON pub.area FOR EACH ROW "
            f"WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION {FUNCTION};") in FLAT
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("GRANT") < FLAT.index("CREATE OR REPLACE TRIGGER") < FLAT.index("RESET ROLE;")
    assert "COMMENT ON ROLE pub_build_w IS" in FLAT


def test_the_closing_assertions_read_the_roles_exact_holdings_in_grants_yml_and_five_triggers_and_the_reversal_is_written():
    tail = FLAT[FLAT.index("RESET ROLE;"):]
    role = before_series()                                                       # grants.yml without migrate_pub_202612230900 (#1613)
    later = {("pub.station_series", "SELECT"), ("metadata.build_definition", "INSERT")} | {("pub.station_typical", "SELECT"), ("pub.station_typical", "INSERT"), ("pub.station_typical", "UPDATE")} | {("pub.service_area", "SELECT"), ("pub.service_area", "INSERT"), ("pub.service_area", "UPDATE")} | {(t, p) for t in ("pub.frames", "pub.station_rank", "pub_internal.station_rank_strict", "pub.finding", "pub_internal.finding", "pub.lens_unit", "pub.lens_frame") for p in ("SELECT", "INSERT", "UPDATE")}   # 202612222300 (#1557), 202612230100 (#1569), 202612230300 (#1580), 202612230400 (#1591), 202612230500 (#1598)
    held = {(t, p.upper()) for p in ("select", "insert", "delete", "update") for t in role[p]} - later
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([A-Z]+)'\)", tail[tail.index("NOT IN"):])) == held
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([a-z_]+)'\)", tail)) == {(t, c) for t, cs in role["update"].items() if t not in ("pub.station_typical", "pub.service_area", "pub.frames", "pub.station_rank", "pub_internal.station_rank_strict", "pub.finding", "pub_internal.finding", "pub.lens_unit", "pub.lens_frame") for c in cs}
    assert role["update"]["pub.area"] == list(COLUMNS[1:]) and "pub.area" in role["insert"] and "pub.area" not in role["delete"]
    assert "a.attname IN ('run_id', 'utility')" in tail and "tgenabled = 'O'" in tail
    assert "unnest(ARRAY['pub.key_number', 'pub.product_copy', 'pub.station', 'pub_internal.station_internal', 'pub.area'])" in tail
    reversal = " ".join(line.removeprefix("--").strip() for line in SQL[SQL.index("-- Reversal"):].split("\n\n", 1)[0].splitlines())
    for step in ("DROP TRIGGER area_build_refuses_sealed_run ON pub.area;", "REVOKE INSERT ON pub.area FROM pub_build_w;",
                 "REVOKE UPDATE (name_en, name_ja, north_south) ON pub.area FROM pub_build_w;"):
        assert step in reversal, step
