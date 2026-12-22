"""migrate_202612222100 (the catalogue's provenance word for the platform's own bookkeeping is platform; the expand step, #1542) and its rollback:
what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests
keep the file in the form both run, keep the refusal and the preconditions before the change, rewrite every row of both catalogue tables that holds a
retired value, end on the assertion that none is left, and keep the rollback the exact inverse. The retired values are read from the naming registry,
never spelled here.
"""

import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402
from test_dbt_project import retired_sources  # noqa: E402

VERSION = "202612222100"
FILE = REPO / "db" / f"migrate_{VERSION}_catalogue_source_platform.sql"
ROLLBACK = REPO / "db" / "rollback" / f"{VERSION}_catalogue_source_platform_before.sql"
SQL = FILE.read_text(encoding="utf-8")
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI
RETIRED, TARGET = retired_sources()
SHORT, LONG = sorted(RETIRED, key=len)       # the value of every other row, and the one of method_catalog's
TABLES = ("metadata.table_catalog", "metadata.column_catalog")


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _flat(sql):
    return " ".join(_code(sql).split())


def _in_list():
    return ", ".join(f"'{v}'" for v in RETIRED)


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == [] and mer.refusals(ROLLBACK.read_text(encoding="utf-8")) == []


def test_the_version_is_a_timestamp_after_every_migration_of_both_databases():
    # Flyway runs with outOfOrder off: a version below one already applied is skipped and fails validation.
    numbers = [int(re.match(r"migrate_(?:pub_)?(\d+)_", p.name)[1]) for p in [*(REPO / "db").glob("migrate_*.sql"), *(REPO / "db" / "pub").glob("migrate_pub_*.sql")]]
    warehouse = [int(re.match(r"migrate_(\d+)_", p.name)[1]) for p in (REPO / "db").glob("migrate_*.sql")]
    assert warehouse.count(int(VERSION)) == 1 and max(n for n in numbers if n < int(VERSION)) == 202612222000


def test_the_committed_files_are_lf():
    assert b"\r" not in FILE.read_bytes() and b"\r" not in ROLLBACK.read_bytes()


def test_both_tables_carry_the_columns_it_reads_and_writes():
    # The catalogue tables are created by db/init/04 and changed since only by migrations; none drops or renames source or updated_at.
    init = _flat((REPO / "db" / "init" / "04_metadata_catalog.sql").read_text(encoding="utf-8"))
    for table in TABLES:
        body = init[init.index(f"CREATE TABLE IF NOT EXISTS {table} (") :]
        body = body[: body.index(");")]
        assert "source TEXT," in body and "updated_at TIMESTAMPTZ NOT NULL DEFAULT now()," in body, table
    for path in (REPO / "db").glob("migrate_*.sql"):
        for statement in _flat(path.read_text(encoding="utf-8")).split(";"):
            if re.search(r"ALTER TABLE (IF EXISTS )?(ONLY )?metadata\.(table|column)_catalog\b", statement):
                assert not re.search(r"\b(DROP|RENAME) (COLUMN )?(IF EXISTS )?(source|updated_at)\b", statement), path.name
    # The FY2024 measured-flow loader writes column_catalog's source and updated_at on the warehouse.
    loader = (REPO / "dt" / "ingest" / "ingest_flow_measured_fy2024.py").read_text(encoding="utf-8")
    assert "INSERT INTO metadata.column_catalog(schema_name,table_name,column_name,description,unit,source,updated_at)" in loader


def test_the_refusal_and_the_preconditions_come_before_the_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and RECORD_ID in code[first : first + 400]
    change = code.index("\nUPDATE ")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < change
    flat = _flat(SQL)
    for table in TABLES:
        assert f"EXISTS (SELECT 1 FROM {table} WHERE source = '{TARGET}')" in flat[: flat.index("UPDATE ")], table
        assert f"EXISTS (SELECT 1 FROM {table} WHERE source = '{LONG}' AND table_name <> 'method_catalog')" in flat, table
        assert f"EXISTS (SELECT 1 FROM {table} WHERE source = '{SHORT}' AND table_name = 'method_catalog')" in flat, table
    for message in ("already holds source platform", "other than method_catalog", "a row of method_catalog holds source"):
        assert code.index(message) < change, message


def test_it_rewrites_every_row_of_a_retired_value_in_both_tables_and_nothing_else():
    code = _code(SQL)
    statements = set(re.findall(r"^\s*([A-Z]+)\b", code, re.M))
    assert not statements & {"CREATE", "ALTER", "DROP", "GRANT", "REVOKE", "INSERT", "DELETE", "TRUNCATE", "COPY", "COMMENT"}
    updates = re.findall(r"UPDATE ([\w.]+) SET ([^;]*?) WHERE ([^;]*);", _flat(SQL))
    assert [u[0] for u in updates] == list(TABLES)
    for u in updates:
        assert u[1:] == (f"source = '{TARGET}', updated_at = now()", f"source IN ({_in_list()})")


def test_it_ends_on_the_assertion_that_no_row_holds_a_retired_value():
    flat = _flat(SQL)
    tail = flat[flat.rindex("DO $$") :]
    assert flat.rindex("UPDATE ") < flat.rindex("DO $$")
    for table in TABLES:
        assert f"IF EXISTS (SELECT 1 FROM {table} WHERE source IN ({_in_list()})) THEN RAISE EXCEPTION" in tail, table


def test_the_rollback_is_the_exact_inverse_and_is_named_in_the_header():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert f"db/rollback/{ROLLBACK.name}" in header
    back = _code(ROLLBACK.read_text(encoding="utf-8"))
    assert "pg_control_system()" in back and RECORD_ID in back
    flat = " ".join(back.split())
    for table in TABLES:
        reverse = (f"UPDATE {table} SET source = CASE WHEN table_name = 'method_catalog' THEN '{LONG}' ELSE '{SHORT}' END, updated_at = now() "
                   f"WHERE source = '{TARGET}';")
        assert reverse in flat, table
    assert f"DELETE FROM metadata.flyway_schema_history WHERE version = '{VERSION}';" in flat
