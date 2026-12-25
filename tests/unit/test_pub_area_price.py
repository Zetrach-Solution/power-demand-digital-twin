"""JEPX's area prices in pgdt_pub (#2082): the export db/pub/area_price_input.sql, the rule dt/publish/price_areas.py, the stage
dbt/models/pub_build/stg_pub__area_price.py, the model pub_area_price (delete+insert on run_id), the tests of dbt/tests/pub_build/ and the migration
db/pub/migrate_pub_202612242301_area_price_build.sql. dbt is not in the engine's lock and no database is used: the SQL files are compiled here the way
dbt renders them and run in an in-memory DuckDB, the delete+insert as dbt's strategy writes it, and the Python model is called with a DuckDB session.

The offline rehearsal: a public_data.jepx_spot of two fiscal years (FY2023, which holds 29 February, and FY2024) and ten areas, system among them, is
exported by the export's own SELECT, and a run of FY2024 is built from it."""
import ast
import decimal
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
from test_pub_station_roster import CompilerError, compiled  # noqa: E402

from dt.core import fiscal_calendar  # noqa: E402
from dt.ingest import jepx_spot  # noqa: E402
from dt.publish import area_lines, price_areas  # noqa: E402

DBT = REPO / "dbt"
EXPORT = REPO / "db" / "pub" / "area_price_input.sql"
STAGE = DBT / "models" / "pub_build" / "stg_pub__area_price.py"
MODEL = DBT / "models" / "pub_build" / "pub_area_price.sql"
PROPS = DBT / "models" / "pub_build" / "pub_build.yml"
STOPS = DBT / "tests" / "pub_build" / "stg_pub__area_price_stops.sql"
SERVED = DBT / "tests" / "pub_build" / "pub_area_price_is_the_stage.sql"
MIGRATION = REPO / "db" / "pub" / "migrate_pub_202612242301_area_price_build.sql"
SEAL = REPO / "db" / "pub" / "migrate_pub_202612212000_build_role.sql"
PUB = yaml.safe_load((DBT / "dbt_project.yml").read_text(encoding="utf-8"))["vars"]["pub_target"]
REFS = {"stg_pub__area_price": "stg_pub__area_price", "stg_pub__area": "stg_pub__area", "pub_area_price": "pgdt_pub.pub.area_price"}
COLUMNS = ("utility", "price_area", "delivery_date", "slot", "price_yen_per_kwh")
YEARS, RUN_YEAR = (2023, 2024), 2024
FUNCTION = "metadata.key_number_build_refuses_sealed_run()"
SPOT = "public_data.jepx_spot"                                                      # the export's table, created here only in an in-memory DuckDB


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stage = _load("stg_pub__area_price", STAGE)


def hours(fy):
    return fiscal_calendar.fiscal_year_hours(fy)


def export_select():
    """The export's SELECT as DuckDB runs it: json_object for Postgres's json_build_object, and the byte order without its collation name."""
    text = "\n".join(l for l in EXPORT.read_text(encoding="utf-8").splitlines() if not l.lstrip().startswith("--"))
    select = text[text.index("SELECT json_build_object"): text.index(";", text.index("SELECT json_build_object"))]
    return select.replace("json_build_object(", "json_object(").replace(' COLLATE "C"', "")


@pytest.fixture(scope="module")
def lines():
    """The export's lines over a jepx_spot of two fiscal years, every area of jepx_spot.AREAS (system first) and every slot, prices above zero."""
    con = duckdb.connect()
    con.execute("create schema public_data")
    areas = ", ".join(f"({i}, '{a}')" for i, a in enumerate(jepx_spot.AREAS))
    first, last = fiscal_calendar.fiscal_year_start(YEARS[0]).date(), fiscal_calendar.fiscal_year_start(YEARS[-1] + 1).date()
    con.execute(f"""create table {SPOT} as
        select cast(g.d as date) as delivery_date, cast(r.s as smallint) as slot, a.area,
               cast(1 + ((a.i * 7 + r.s * 13 + dayofyear(g.d)) % 3000) / 100.0 as decimal(10, 2)) as price_yen_per_kwh
          from generate_series(date '{first}', date '{last}' - 1, interval 1 day) g(d), range(1, {jepx_spot.SLOTS + 1}) r(s), (values {areas}) a(i, area)""")
    assert con.execute(f"select count(*) from {SPOT}").fetchone()[0] == 2 * len(jepx_spot.AREAS) * sum(hours(y) for y in YEARS)
    return [r[0] for r in con.execute(export_select()).fetchall()]


class Config:                                                                       # dbt's `dbt.config`: called with the model's config, and read with get
    def __init__(self, run):
        self.seen, self.run = {}, run

    def __call__(self, **kw):
        self.seen.update(kw)

    def get(self, name):
        return {"run_id": self.run, "price_areas_file": str(DBT / PUB["price_areas_file"]), "fiscal_calendar_file": str(DBT / PUB["fiscal_calendar_file"])}[name]


def database(lines, sealed=False):
    """An in-memory DuckDB with pgdt_pub attached as the pub target attaches it: the build records of r0 (FY2023) and r1 (FY2024), pub.area_price as
    the migration creates it, the export's lines and the ten areas of stg_pub__area."""
    con = duckdb.connect()
    con.execute("attach ':memory:' as pgdt_pub")
    con.execute("create schema pgdt_pub.pub")
    con.execute("create schema pgdt_pub.metadata")
    con.execute("create table pgdt_pub.metadata.build_info (run_id varchar, fiscal_year integer)")
    con.execute(f"insert into pgdt_pub.metadata.build_info values ('r0', {YEARS[0]}), ('r1', {RUN_YEAR})")
    con.execute("create table pgdt_pub.pub.area_price (run_id varchar not null, utility varchar not null, price_area varchar not null, delivery_date date not null,"
                " slot smallint not null, price_yen_per_kwh decimal(12, 4) not null, primary key (run_id, utility, delivery_date, slot))")
    con.execute("create table area_price_input as select unnest(?::varchar[]) as json", [lines])
    con.execute("create table stg_pub__area as select unnest(?::varchar[]) as utility", [list(area_lines.AREAS)])
    return con


def run_stage(con, run="r1"):
    """The Python model called as dbt calls it, its result kept as the table stg_pub__area_price."""
    sources = {("pgdt_pub", "build_info"): "pgdt_pub.metadata.build_info", ("pub_inputs", "area_price"): "area_price_input"}
    config = Config(run)
    relation = stage.model(types.SimpleNamespace(config=config, source=lambda s, t: con.table(sources[(s, t)])), con)
    con.execute("create or replace table stg_pub__area_price as select * from stg_pub__area_price_rows")
    return relation, config


def stops(con, run="r1"):
    return sorted(con.execute(compiled(STOPS, REFS, run)).fetchall(), key=str)


def build(con, run="r1"):
    """dbt's delete+insert for unique_key run_id: the run's rows deleted, the model's rows inserted, in one go."""
    con.execute("create or replace temp table pub_area_price__dbt_tmp as " + compiled(MODEL, REFS, run))
    con.execute("delete from pgdt_pub.pub.area_price where (run_id) in (select (run_id) from pub_area_price__dbt_tmp)")
    con.execute("insert into pgdt_pub.pub.area_price select * from pub_area_price__dbt_tmp")


def count(con, where="true"):
    return con.execute(f"select count(*) from pgdt_pub.pub.area_price where {where}").fetchone()[0]  # noqa: S608 (the test's own text)


# ---- the rule ---------------------------------------------------------------------------------------------------------------------------------------

def test_the_rules_areas_are_jepxs_but_system_and_its_utilities_the_registers_but_okinawa():
    assert price_areas.PRICE_AREAS == tuple(a for a in jepx_spot.AREAS if a != "system")
    assert tuple(price_areas.utilities().values()) == tuple(u for u in area_lines.AREAS if u != "OKINAWA")
    assert {a: u for a, u in price_areas.utilities().items() if u != a.upper()} == {"tokyo": "TEPCO"} == price_areas.EXCEPTIONS   # the one spelled exception
    for bad in ("system", "okinawa", "OKINAWA", "Tokyo", ""):
        with pytest.raises(ValueError, match="not a JEPX price area"):
            price_areas.utility(bad)


def test_the_rule_and_the_stage_load_by_path_on_the_standard_library_alone():
    rule = DBT / PUB["price_areas_file"]
    code = ("import importlib.util, sys\n"
            f"spec = importlib.util.spec_from_file_location('pgdt_price_areas', {str(rule)!r})\n"
            "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
            "assert len(m.utilities()) == 9 and not any(n == 'dt' or n.startswith('dt.') for n in sys.modules), sorted(sys.modules)\n")
    done = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, cwd=str(DBT))
    assert done.returncode == 0, done.stderr
    for path in (STAGE, rule):
        body = ast.parse(path.read_text(encoding="utf-8")).body
        imported = {a.name.split(".")[0] for n in body if isinstance(n, ast.Import) for a in n.names} | {
            n.module.split(".")[0] for n in body if isinstance(n, ast.ImportFrom) and n.module}
        assert imported <= set(sys.stdlib_module_names), (path.name, imported - set(sys.stdlib_module_names))
    cfg = next(m["config"] for m in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["models"] if m["name"] == "stg_pub__area_price")
    assert cfg["price_areas_file"] == "{{ var('pub_target').price_areas_file }}" and rule.resolve() == REPO / "dt" / "publish" / "price_areas.py"


# ---- the rehearsal ----------------------------------------------------------------------------------------------------------------------------------

def test_the_export_writes_the_nine_areas_of_both_years_and_never_the_system_row(lines):
    assert len(lines) == 2 * 9 * sum(hours(y) for y in YEARS) == 315_792
    assert not [line for line in lines if '"system"' in line]
    assert re.fullmatch(r'\{"area":"chubu","date":"2023-04-01","slot":1,"price":[0-9.]+\}', lines[0]), lines[0]


def test_the_stage_keeps_the_runs_fiscal_year_and_nine_utilities_and_the_stops_pass(lines):
    con = database(lines)
    relation, config = run_stage(con)
    assert config.seen == {"materialized": "table", "database": "memory"} and relation.columns == list(COLUMNS)
    assert [str(t) for t in relation.types] == ["VARCHAR", "VARCHAR", "DATE", "SMALLINT", "DECIMAL(12,4)"]
    per = dict(con.execute("select utility, count(*) from stg_pub__area_price group by utility").fetchall())
    assert per == dict.fromkeys(price_areas.utilities().values(), 2 * hours(RUN_YEAR)) and sum(per.values()) == 157_680
    first, end = fiscal_calendar.fiscal_year_start(RUN_YEAR).date(), fiscal_calendar.fiscal_year_start(RUN_YEAR + 1).date()
    assert con.execute("select min(delivery_date), max(delivery_date) + 1 from stg_pub__area_price").fetchone() == (first, end)
    assert stops(con) == []
    run_stage(con, "r0")                                                            # the other record's year: FY2023, which holds 29 February
    assert con.execute("select count(*) from stg_pub__area_price").fetchone()[0] == 9 * 2 * hours(YEARS[0]) == 158_112


def test_the_price_is_the_exports_value_exactly():
    line = '{"area":"tokyo","date":"2024-04-01","slot":38,"price":15.99}'
    rule = _load("pgdt_price_areas_test", DBT / PUB["price_areas_file"])
    got = stage.rows([line, line.replace("15.99", "123.4567").replace("38", "39")], rule, fiscal_calendar.fiscal_year_start, RUN_YEAR)
    assert [r[4] for r in got] == ["15.99", "123.4567"] and got[0][:2] == ("TEPCO", "tokyo")
    con = database([line])
    run_stage(con)
    assert con.execute("select price_yen_per_kwh from stg_pub__area_price").fetchone()[0] == decimal.Decimal("15.99")


def test_a_missing_slot_or_utility_fails_the_completeness_test(lines):
    con = database([line for line in lines if not line.startswith('{"area":"kansai","date":"2024-08-15","slot":20,')])
    run_stage(con)
    assert stops(con) == [("a utility has not two rows per hour of the fiscal year", "KANSAI", None, None)]
    con = database([line for line in lines if '"area":"shikoku"' not in line])
    run_stage(con)
    assert stops(con) == [("a utility has not two rows per hour of the fiscal year", "SHIKOKU", None, None)]


def test_okinawa_and_system_never_appear(lines):
    con = database(lines)
    run_stage(con)
    assert con.execute("select count(*) from stg_pub__area_price where utility = 'OKINAWA' or price_area = 'system'").fetchone()[0] == 0
    for area in ("system", "okinawa"):                                                      # the stage refuses the row before any test runs
        with pytest.raises(ValueError, match="not a JEPX price area"):
            run_stage(database([lines[0].replace('"chubu"', f'"{area}"')]))
    con.execute("insert into stg_pub__area_price select 'OKINAWA', 'okinawa', delivery_date, slot, price_yen_per_kwh from stg_pub__area_price"
                " where utility = 'CHUBU' and delivery_date = date '2024-04-01' and slot = 1")
    con.execute("insert into stg_pub__area_price select 'CHUBU', 'system', delivery_date, 2, price_yen_per_kwh from stg_pub__area_price"
                " where utility = 'CHUBU' and delivery_date = date '2024-04-01' and slot = 1")
    got, day = stops(con), fiscal_calendar.fiscal_year_start(RUN_YEAR).date()
    assert ("an Okinawa row or a system row", "OKINAWA", day, 1) in got and ("an Okinawa row or a system row", "CHUBU", day, 2) in got
    assert ("a key is repeated", "CHUBU", day, 2) in got


@pytest.mark.parametrize(("old", "new", "message"), [
    ('"slot":1,', '"slot":49,', "not an integer from 1 to 48"), ('"slot":1,', '"slot":"1",', "not an integer from 1 to 48"),
    ('"date":"2023-04-01"', '"date":"2023-02-30"', "is not a date"), ('"date":"2023-04-01"', '"date":"20230401"', "is not YYYY-MM-DD"),
    ('"area":"chubu",', '"area":"chubu","extra":1,', "not a"), ('"price":', '"price":0,"x":', "not a"),
])
def test_the_stage_refuses_a_line_of_the_wrong_shape(lines, old, new, message):
    assert old in lines[0]
    with pytest.raises(ValueError, match=message):
        run_stage(database([lines[0].replace(old, new, 1)]))


@pytest.mark.parametrize("price", ["0", "-1.5", '"15.99"', "1.23456", "100000000", "true", "null"])
def test_the_stage_refuses_a_price_that_is_not_above_zero_or_not_of_numeric_12_4(price):
    with pytest.raises(ValueError, match="price"):
        run_stage(database([f'{{"area":"tokyo","date":"2024-04-01","slot":1,"price":{price}}}']))


def test_the_stage_refuses_an_empty_export_and_an_unrecorded_run(lines):
    with pytest.raises(ValueError, match="holds no line"):
        run_stage(database([]))
    with pytest.raises(ValueError, match="not in metadata.build_info"):
        run_stage(database(lines[:1]), "r9")


def test_a_second_build_of_an_unsealed_run_replaces_its_rows_and_no_other_runs(lines):
    con = database(lines)
    run_stage(con, "r0")
    build(con, "r0")
    run_stage(con)
    build(con)
    before = con.execute("select * from pgdt_pub.pub.area_price where run_id = 'r0' order by all").fetchall()
    assert count(con, "run_id = 'r1'") == 157_680 and len(before) == 158_112
    assert con.execute(compiled(SERVED, REFS, "r1")).fetchall() == []
    con.execute("update pgdt_pub.pub.area_price set price_yen_per_kwh = 0.5 where run_id = 'r1' and utility = 'TEPCO' and slot = 1")   # no fixture price
    con.execute("insert into pgdt_pub.pub.area_price values ('r1', 'TEPCO', 'tokyo', date '2023-01-01', 1, 1)")   # a stray row of an earlier build
    assert len(con.execute(compiled(SERVED, REFS, "r1")).fetchall()) == 365 + 365 + 1
    build(con)
    assert count(con, "run_id = 'r1'") == 157_680 and con.execute(compiled(SERVED, REFS, "r1")).fetchall() == []
    assert con.execute("select * from pgdt_pub.pub.area_price where run_id = 'r0' order by all").fetchall() == before


def test_the_seal_refuses_a_sealed_run_by_the_existing_functions_text():
    """The database's own refusal, read as text: the trigger fires on the build role's INSERT and DELETE, so delete+insert's both halves, and the
    function raises for a sealed run and for an insert into an unrecorded one."""
    flat = " ".join(re.sub(r"--[^\n]*", "", MIGRATION.read_text(encoding="utf-8")).split())
    assert ("CREATE OR REPLACE TRIGGER area_price_build_refuses_sealed_run BEFORE INSERT OR DELETE ON pub.area_price FOR EACH ROW "
            f"WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION {FUNCTION};") in flat
    assert "CREATE FUNCTION" not in flat and "CREATE OR REPLACE FUNCTION" not in flat
    seal = " ".join(re.sub(r"--[^\n]*", "", SEAL.read_text(encoding="utf-8")).split())
    body = seal[seal.index(f"CREATE FUNCTION {FUNCTION}"): seal.index("$f$;")]
    assert "run text := CASE WHEN TG_OP = 'DELETE' THEN OLD.run_id ELSE NEW.run_id END;" in body
    assert "d.run_id = run AND d.name = 'run_sealed' AND d.value = run" in body and "a sealed run does not change" in body
    assert "TG_OP = 'INSERT' AND NOT EXISTS (SELECT 1 FROM metadata.build_info i WHERE i.run_id = run)" in body
    assert PUB["seal_name"] == "run_sealed"


# ---- the model, its contract and the table -----------------------------------------------------------------------------------------------------

def test_the_model_replaces_one_run_with_an_enforced_contract_the_tables_columns_and_never_creates_it():
    captured = {}
    compiled(MODEL, REFS, captured=captured)
    assert captured == {"materialized": "incremental", "incremental_strategy": "delete+insert", "unique_key": "run_id", "alias": "area_price",
                        "full_refresh": False, "on_schema_change": "fail"}
    m = next(m for m in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["models"] if m["name"] == "pub_area_price")
    assert m["config"]["contract"] == {"enforced": True} and m["config"]["on_schema_change"] == "fail" and m["config"]["materialized"] == "incremental"
    assert m["config"]["grants"] == {"select": ["pub_api_internal", "pub_api_ro", "pub_scenario_runner"]}
    declared = [(c["name"], c["data_type"]) for c in m["columns"]]
    assert declared == [("run_id", "varchar"), ("utility", "varchar"), ("price_area", "varchar"), ("delivery_date", "date"), ("slot", "smallint"),
                        ("price_yen_per_kwh", "decimal(12,4)")]
    ddl = MIGRATION.read_text(encoding="utf-8")
    body = ddl[ddl.index("CREATE TABLE pub.area_price ("): ddl.index("PRIMARY KEY")]
    pg = re.findall(r"^\s{2}(\w+)\s+(text|date|smallint|numeric\(12,4\))\s", body, re.M)
    duck = {"text": "varchar", "date": "date", "smallint": "smallint", "numeric(12,4)": "decimal(12,4)"}
    assert [(c, duck[t]) for c, t in pg] == declared
    assert "PRIMARY KEY (run_id, utility, delivery_date, slot)" in ddl
    with pytest.raises(CompilerError, match="never creates the table"):
        compiled(MODEL, REFS, incremental=False)
    with pytest.raises(CompilerError, match="not a publication run id"):
        compiled(MODEL, REFS, run="r1'; drop")


def test_the_stops_are_error_severity_and_run_on_the_stage_before_the_model():
    text = STOPS.read_text(encoding="utf-8")
    assert "{{ ref('stg_pub__area_price') }}" in text and "ref('pub_area_price')" not in text
    assert "2 * {{ fiscal_year_hours(pub_run_fiscal_year(pub, run_id)) }}" in text and not re.search(r"\b(8760|8784|17520|17568)\b", text)
    project = yaml.safe_load((DBT / "dbt_project.yml").read_text(encoding="utf-8"))
    tests = project["data_tests"]["pgdt"]["pub_build"]
    assert tests.get("+severity", "error") == "error" and "config(severity" not in text                     # dbt's default: an error stops the build


# ---- the migration, as text ---------------------------------------------------------------------------------------------------------------------

CODE = "\n".join(re.sub(r"--.*$", "", line) for line in MIGRATION.read_text(encoding="utf-8").splitlines())
FLAT = " ".join(CODE.split())


def test_the_migration_is_the_newest_and_runs_only_in_pgdt_pub_without_transaction_control():
    # a later migration's pull request bounds this to the versions below its own: pub_202612251200 (#2189) came after it
    versions = [v for v in (apply_pub.version_of(p) for p in apply_pub.files()) if v < "pub_202612251200"]
    assert apply_pub.version_of(MIGRATION) == "pub_202612242301" == versions[-1]
    numbers = [int(re.match(r"migrate_(?:pub_)?(\d+)_", p.name)[1]) for p in [*(REPO / "db").glob("migrate_*.sql"), *(REPO / "db" / "pub").glob("migrate_pub_*.sql")]]
    assert numbers.count(202612242301) == 1 and max(n for n in numbers if n < 202612242301) == 202612242300      # the warehouse's read of jepx_spot
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above[above.index(MIGRATION.name) + 1] == "migrate_pub_202612251200_scenario_run_cancel.sql" and migrate.TARGETS["pub"]["pattern"].match(MIGRATION.name)
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == "" and "current_database() <> 'pgdt_pub'" in CODE[first:first + 300]
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE) and not re.search(r"(?i)WITH +PASSWORD|ENCRYPTED +PASSWORD|PASSWORD +'", CODE)


def test_it_grants_the_build_role_its_three_and_the_readers_select_alone_and_catalogues_the_table_crediting_jepx():
    assert re.findall(r"(?m)^GRANT .*$", CODE) == ["GRANT SELECT, INSERT, DELETE ON pub.area_price TO pub_build_w;",
                                                    "GRANT SELECT ON pub.area_price TO pub_scenario_runner, pub_api_ro, pub_api_internal;"]
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("CREATE TABLE") < FLAT.index("GRANT") < FLAT.index("CREATE OR REPLACE TRIGGER") < FLAT.index("RESET ROLE;")
    assert "INSERT INTO metadata.table_catalog" in FLAT and "Source: Japan Electric Power Exchange (JEPX)" in FLAT.split("INSERT INTO metadata.table_catalog")[1]
    assert "CHECK (utility <> 'OKINAWA')" in FLAT and "CHECK (price_area <> 'system')" in FLAT and "CHECK (price_yen_per_kwh > 0)" in FLAT
    assert "COMMENT ON ROLE pub_build_w IS" in FLAT and "202612242301.'" in FLAT
    grants = yaml.safe_load((REPO / "db" / "pub" / "grants.yml").read_text(encoding="utf-8"))
    assert grants["added_area_price"] == {"version": "pub_202612242301", "tables": ["area_price"]} and "area_price" in grants["pub_tables"]
    role = grants["roles"]["pub_build_w"]
    assert all("pub.area_price" in role[p] for p in ("select", "insert", "delete")) and "pub.area_price" not in role["update"]
    runner = grants["roles"]["pub_scenario_runner"]
    assert "pub.area_price" in runner["select"] and "pub.area_price" not in runner["insert"] + list(runner["update"])


def test_the_closing_assertions_hold_each_roles_exact_privileges_the_trigger_and_the_catalogue_row_and_the_reversal_is_written():
    tail = FLAT[FLAT.index("RESET ROLE;"):]
    assert "(r = 'pub_build_w' AND p IN ('SELECT', 'INSERT', 'DELETE'))" in tail
    assert "(r IN ('pub_scenario_runner', 'pub_api_ro', 'pub_api_internal') AND p = 'SELECT')" in tail
    grants = yaml.safe_load((REPO / "db" / "pub" / "grants.yml").read_text(encoding="utf-8"))
    roles = re.search(r"unnest\(ARRAY\[([^\]]*)\]\) r,", tail)[1]
    assert sorted(re.findall(r"'([a-z_]+)'", roles)) == sorted(set(grants["roles"]) - {"pub_owner"})
    assert "tgname = 'area_price_build_refuses_sealed_run' AND tgenabled = 'O'" in tail and "LIKE '%Source: Japan Electric Power Exchange (JEPX)%'" in tail
    sql = MIGRATION.read_text(encoding="utf-8")
    reversal = " ".join(line.removeprefix("--").strip() for line in sql[sql.index("-- Reversal"):].split("\n\n", 1)[0].splitlines())
    for step in ("DROP TABLE pub.area_price;", "DELETE FROM metadata.table_catalog WHERE schema_name = 'pub' AND table_name = 'area_price';"):
        assert step in reversal, step
