"""migrate_202612241200 (metadata.premake_fiscal_year_partitions) and the DAG pgdt_partition_maintenance that calls it daily (#1904).

Without a database: the migration's house shape (the refusal first, lock_timeout before the first DDL, assertions last), its grants (moved to
pgdt_ingest by migrate_202612241600, test_migrate_202612241600.py), that neither
it nor the DAG types a fiscal year, and that the DAG runs the maintenance module in the writers' pool. With a throwaway database (PGDT_TEST_DB,
tests/unit/conftest.py): the function, as the migration declares it, in a schema of its own, makes the newest held year + 1 .. + p_premake and
nothing else, makes nothing on its second call, raises naming the count when the DEFAULT leaf holds rows of a year it would make, and then an
FY2026 reload through flow_reload passes _check and loads.
"""

import pathlib
import re
import uuid

import pytest

from dt import db
from dt.ingest import flow_reload as fr
from dt.ingest import partition_maintenance as pm

REPO = pathlib.Path(__file__).resolve().parents[2]
FILE = REPO / "db" / "migrate_202612241200_premake_fiscal_year_partitions.sql"
SQL = FILE.read_text(encoding="utf-8")
DAG = (REPO / "orchestration" / "dags" / "pgdt_partition_maintenance.py").read_text(encoding="utf-8")
FN = "metadata.premake_fiscal_year_partitions"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _function(schema):
    """The CREATE FUNCTION statement of the migration, declared in `schema` instead of metadata."""
    code = _code(SQL)
    start = code.index("CREATE OR REPLACE FUNCTION")
    return code[start : code.index("$fn$;", start) + len("$fn$;")].replace(FN, f"{schema}.premake_fiscal_year_partitions")


# ---- without a database -----------------------------------------------------------------------------------------------------------
def test_the_migration_has_the_house_shape_and_its_number_occurs_once():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == "" and "pg_control_system()" in code[first : first + 400]
    assert "7715257019992313899" in code[first : first + 400]
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < code.index("CREATE OR REPLACE FUNCTION")
    assert code.index("is a superuser") < code.index("does not own these tables") < code.index("CREATE OR REPLACE FUNCTION")
    assert not re.search(r"\b(BEGIN|COMMIT|ROLLBACK)\s*;", code)                        # no transaction control (plpgsql's BEGIN has no ;)
    assert code.rindex("DO $$") > code.index(f"SELECT parent_table, leaf_table, leaf_year FROM {FN}();")
    assert not re.search(r"\b(DROP|DETACH|TRUNCATE|DELETE|UPDATE|INSERT)\b", code)
    numbers = sorted(int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql"))
    assert numbers.count(202612241200) == 1                                              # migrate_202612241600 is above it
    assert "{" not in SQL and "}" not in SQL and b"\r" not in FILE.read_bytes()


def test_the_function_is_security_definer_with_a_pinned_search_path_and_only_pgdt_platform_executes_it():
    code = _code(SQL)
    head = code[code.index("CREATE OR REPLACE FUNCTION") : code.index("AS $fn$")]
    assert "SECURITY DEFINER" in head and "SET search_path = pg_catalog, pg_temp" in head and "SET lock_timeout" in head
    assert f"{FN}(p_premake int DEFAULT 2, p_schema text DEFAULT NULL)" in head
    assert f"REVOKE ALL ON FUNCTION {FN}(int, text) FROM PUBLIC;" in code
    assert re.findall(r"\bGRANT (\w+) ON FUNCTION ([^;]*) TO (\w+);", code) == [("EXECUTE", f"{FN}(int, text)", "pgdt_platform")]
    assert "pg_partitioned_table" in code and "pg_attribute" in code and "a.attname = 'fiscal_year'" in code
    assert "EXISTS (SELECT 1 FROM %s)" in code and "max(" not in code.lower()             # an EXISTS per leaf, never a max() scan


def test_neither_the_migration_nor_the_dag_types_a_fiscal_year():
    # a year literal in code, a year range, or an FY name; the migration's own version number and the DAG's calendar start date excepted
    for name, text in (("migration", _code(SQL).replace("202612241200", "")),
                       ("dag", re.sub(r"pendulum\.datetime\([^)]*\)", "", "\n".join(re.sub(r"#.*$", "", line) for line in DAG.splitlines())))):
        body = text.split('"""', 2)[-1] if name == "dag" else text
        assert not re.search(r"\b(19|20)\d\d\b|\bFY\d|\.\.\s*\d", body), (name, re.findall(r"\b(?:19|20)\d\d\b|\bFY\d", body)[:3])


def test_the_dag_calls_the_maintenance_module_daily_in_the_writers_pool_and_names_its_replacement():
    assert 'dag_id="pgdt_partition_maintenance"' in DAG and re.search(r'schedule="\d+ \d+ \* \* \*"', DAG)
    assert 'task("premake", "dt.ingest.partition_maintenance:main", ' in DAG and "pool=POOL" in DAG
    assert "partman.run_maintenance_proc()" in DAG.split('"""')[1]                          # the retire condition, in its docstring
    assert pm.CALL == f"SELECT parent_table, leaf_table, leaf_year FROM {FN}()"


def test_the_module_prints_each_leaf_it_made_and_the_count(capsys):
    class Db:
        def rows(self, sql):
            assert sql == pm.CALL
            return [["public_data.flow_measured_chubu", "public_data.flow_measured_chubu_fy2026", "2026"]]
    assert pm.run(Db()) == [("public_data.flow_measured_chubu", "public_data.flow_measured_chubu_fy2026", 2026)]
    out = capsys.readouterr().out
    assert "created public_data.flow_measured_chubu_fy2026 (fiscal year 2026)" in out and "1 leaves created" in out


# ---- with a throwaway database -------------------------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def live_db(throwaway_db):
    try:
        db.rows("SELECT 1")
    except (SystemExit, OSError, FileNotFoundError) as e:
        pytest.skip(f"no reachable database: {e}")


@pytest.fixture(autouse=True)
def _superuser_for_the_throwaway_schema(monkeypatch):
    monkeypatch.setenv("DT_DB_SUPERUSER", "1")       # CREATE SCHEMA, as test_flow_reload.py's database tests do


def _schema(s):
    """flow_measured as migrate_002 and migrate_074 shape it, for CHUGOKU (leaves FY2024 and FY2025, a DEFAULT, one FY2025 row) and KANSAI
    (a leaf FY2024, no row); the batches table the reload's own-year check reads."""
    return f"""
CREATE SCHEMA {s};
CREATE TABLE {s}.flow_measured (
  utility text NOT NULL, fiscal_year int NOT NULL, equipment_type text NOT NULL, equipment_id text NOT NULL,
  ts timestamptz NOT NULL, flow_mw numeric, equipment_no text, equipment_name text, voltage_kv int,
  voltage_kv_sec int, flow_positive_dir text, scope text, source_file text NOT NULL, publication_tag text,
  source_sha256 text, load_batch_id bigint, ingested_at timestamptz NOT NULL DEFAULT now(),
  is_lt_truth boolean NOT NULL DEFAULT false,
  PRIMARY KEY (utility, fiscal_year, equipment_id, ts)) PARTITION BY LIST (utility);
CREATE TABLE {s}.flow_measured_chugoku PARTITION OF {s}.flow_measured FOR VALUES IN ('CHUGOKU') PARTITION BY RANGE (fiscal_year);
CREATE TABLE {s}.flow_measured_chugoku_fy2024 PARTITION OF {s}.flow_measured_chugoku FOR VALUES FROM (2024) TO (2025);
CREATE TABLE {s}.flow_measured_chugoku_fy2025 PARTITION OF {s}.flow_measured_chugoku FOR VALUES FROM (2025) TO (2026);
CREATE TABLE {s}.flow_measured_chugoku_rest PARTITION OF {s}.flow_measured_chugoku DEFAULT;
CREATE TABLE {s}.flow_measured_kansai PARTITION OF {s}.flow_measured FOR VALUES IN ('KANSAI') PARTITION BY RANGE (fiscal_year);
CREATE TABLE {s}.flow_measured_kansai_fy2024 PARTITION OF {s}.flow_measured_kansai FOR VALUES FROM (2024) TO (2025);
INSERT INTO {s}.flow_measured (utility, fiscal_year, equipment_type, equipment_id, ts, flow_mw, source_file)
  VALUES ('CHUGOKU', 2025, 'line', 'c#1', '2025-05-01 01:00:00+00', 1, 'old.csv');
CREATE TABLE {s}.raw_ingestion (ingestion_id bigint PRIMARY KEY, source_id text NOT NULL, status text, rows_loaded bigint);
INSERT INTO {s}.raw_ingestion (ingestion_id, source_id) VALUES (1, 'tso_flow_chugoku_fy2026');
{_function(s)}
"""


def _premake(s, premake=2):
    return db.rows(f"SELECT parent_table, leaf_table, leaf_year FROM {s}.premake_fiscal_year_partitions({premake}, '{s}')")


def test_the_function_makes_the_next_years_from_the_data_held_once_and_an_fy2026_reload_then_loads(live_db):
    s = "pm_test_" + uuid.uuid4().hex[:8]
    try:
        p = db.psql(["-q", "-v", "ON_ERROR_STOP=1"], input=_schema(s).encode(), capture_output=True)
        assert p.returncode == 0, p.stderr.decode("utf-8", "replace")
        assert fr.catalogue_years(db, "CHUGOKU", s) == (2024, 2025)
        made = _premake(s)
        assert made == [[f"{s}.flow_measured_chugoku", f"{s}.flow_measured_chugoku_fy2026", "2026"],
                        [f"{s}.flow_measured_chugoku", f"{s}.flow_measured_chugoku_fy2027", "2027"]]   # newest held + 1 .. + 2; KANSAI holds none
        assert _premake(s) == []                                                                         # the second call makes none
        years = fr.catalogue_years(db, "CHUGOKU", s)
        assert years == (2024, 2025, 2026, 2027) and fr.catalogue_years(db, "KANSAI", s) == (2024,)
        assert fr._check("CHUGOKU", [2026], s, years) == [2026]
        rows = [("CHUGOKU", 2026, "line", "c#1", f"2026-05-01 0{i}:00:00", "2.0", "n", "m", "", "", "", "s", "fy2026.csv", "t", "1" * 64, "1")
                for i in (1, 2)]
        assert fr.run_reload(db, "CHUGOKU", rows, 2026, schema=s, meta_schema=s) == ([2026], 0)
        assert db.text(f"SELECT count(*) FROM {s}.flow_measured_chugoku_fy2026") == "2"
        # rows of a year it would make, in the DEFAULT leaf: it raises, naming the count, and makes nothing
        db.psql(["-q", "-v", "ON_ERROR_STOP=1"], capture_output=True, input=(
            f"INSERT INTO {s}.flow_measured (utility, fiscal_year, equipment_type, equipment_id, ts, flow_mw, source_file) "
            "SELECT 'CHUGOKU', 2028, 'line', 'c#' || g, '2028-05-01 01:00:00+00', 1, 'x.csv' FROM generate_series(1, 2) g;").encode())
        p = db.psql(["-q", "-tA", "-v", "ON_ERROR_STOP=1", "-c", f"SELECT count(*) FROM {s}.premake_fiscal_year_partitions(3, '{s}')"],
                    capture_output=True)
        assert p.returncode != 0 and "holds 2 rows of fiscal year 2028" in p.stderr.decode("utf-8", "replace")
        assert db.text(f"SELECT to_regclass('{s}.flow_measured_chugoku_fy2028') IS NULL") == "t"
    finally:
        db.psql(["-q"], input=f"DROP SCHEMA IF EXISTS {s} CASCADE;".encode(), capture_output=True)
