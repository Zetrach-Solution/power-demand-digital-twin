"""migrate_202612231100 (the catalogue's cadence of public_data.area_demand_by_voltage is monthly, #1629): what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests
keep the file in the form both run, keep the refusal and the preconditions before the change, set the cadence on the one row and no other, end on the
assertion that the row holds it, name the reversal, and hold the cadence equal to the dbt declaration's and to a word dt/ingest/cadence.py reads.
"""

import datetime
import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

VERSION = "202612231100"
FILE = REPO / "db" / f"migrate_{VERSION}_egc_sales_cadence.sql"
SQL = FILE.read_text(encoding="utf-8")
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI
ROW = "schema_name = 'public_data' AND table_name = 'area_demand_by_voltage'"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _flat(sql):
    return " ".join(_code(sql).split())


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []


def test_the_version_is_a_timestamp_after_every_migration_of_both_databases():
    # Flyway runs with outOfOrder off: a version below one already applied is skipped and fails validation.
    numbers = [int(re.match(r"migrate_(?:pub_)?(\d+)_", p.name)[1]) for p in [*(REPO / "db").glob("migrate_*.sql"), *(REPO / "db" / "pub").glob("migrate_pub_*.sql")]]
    warehouse = [int(re.match(r"migrate_(\d+)_", p.name)[1]) for p in (REPO / "db").glob("migrate_*.sql")]
    assert warehouse.count(int(VERSION)) == 1 and int(VERSION) > 202612231000
    assert max(n for n in numbers if n < int(VERSION)) == 202612230900


def test_the_committed_file_is_lf():
    assert b"\r" not in FILE.read_bytes()


def test_the_refusal_and_the_preconditions_come_before_the_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and RECORD_ID in code[first : first + 400]
    change = code.index("\nUPDATE ")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < change
    before = _flat(SQL)[: _flat(SQL).index("UPDATE ")]
    assert f"IF (SELECT count(*) FROM metadata.table_catalog WHERE {ROW}) <> 1 THEN RAISE EXCEPTION" in before
    assert f"IF EXISTS (SELECT 1 FROM metadata.table_catalog WHERE {ROW} AND update_freq IS NOT NULL) THEN RAISE EXCEPTION" in before


def test_it_sets_the_cadence_on_the_one_row_and_nothing_else():
    statements = set(re.findall(r"^\s*([A-Z]+)\b", _code(SQL), re.M))
    assert not statements & {"CREATE", "ALTER", "DROP", "GRANT", "REVOKE", "INSERT", "DELETE", "TRUNCATE", "COPY", "COMMENT"}
    updates = re.findall(r"UPDATE ([\w.]+) SET ([^;]*?) WHERE ([^;]*);", _flat(SQL))
    assert updates == [("metadata.table_catalog", "update_freq = 'monthly', updated_at = now()", ROW)]


def test_it_ends_on_the_assertion_that_the_row_is_monthly():
    flat = _flat(SQL)
    assert flat.rindex("UPDATE ") < flat.rindex("DO $$")
    tail = flat[flat.rindex("DO $$") :]
    assert f"IF NOT EXISTS (SELECT 1 FROM metadata.table_catalog WHERE {ROW} AND update_freq = 'monthly') THEN RAISE EXCEPTION" in tail


def test_the_reversal_is_named_in_the_header():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert f"-- Reversal: UPDATE metadata.table_catalog SET update_freq = NULL, updated_at = now() WHERE {ROW}; and Flyway's history row for {VERSION}." in header


def test_the_cadence_is_the_dbt_declarations_and_one_the_due_task_reads():
    from dt.ingest import cadence

    sources = yaml.safe_load((REPO / "dbt" / "models" / "sources.yml").read_text(encoding="utf-8"))["sources"]
    [table] = [t for s in sources if s["name"] == "public_data" for t in s.get("tables") or [] if t["name"] == "area_demand_by_voltage"]
    assert table["config"]["meta"]["update_freq"] == "monthly" and "monthly" in cadence.CADENCES
    assert cadence.is_due("monthly", datetime.date(2026, 4, 1)) and not cadence.is_due("monthly", datetime.date(2026, 4, 2))
