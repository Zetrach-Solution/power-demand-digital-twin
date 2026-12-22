"""migrate_202612221800 (the catalogue's sensitivity class for the platform's own tables is called internal; the expand step, #1502) and its rollback:
what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests
keep the file in the form both run, keep the refusal and the preconditions before the change, keep the retired value in the CHECK beside internal for
one release, rewrite every row that holds it, end on the assertion that none is left, and keep the rollback the exact inverse. The retired value is
read from the naming registry, never spelled here.
"""

import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402
from test_dbt_project import retired_sensitivity  # noqa: E402

VERSION = "202612221800"
FILE = REPO / "db" / f"migrate_{VERSION}_sensitivity_internal.sql"
ROLLBACK = REPO / "db" / "rollback" / f"{VERSION}_sensitivity_internal_before.sql"
SQL = FILE.read_text(encoding="utf-8")
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI
RETIRED = retired_sensitivity()


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _flat(sql):
    return " ".join(_code(sql).split())


def _check_values(sql):
    """The values of the CHECK table_catalog_sensitivity_check the file adds."""
    m = re.search(r"ADD CONSTRAINT table_catalog_sensitivity_check CHECK \(sensitivity IN \(([^)]*)\)\)", _flat(sql))
    return re.findall(r"'([^']*)'", m[1])


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []


def test_the_version_is_a_timestamp_after_every_migration_of_both_databases():
    # Flyway runs with outOfOrder off: a version below one already applied is skipped and fails validation.
    numbers = [int(re.match(r"migrate_(?:pub_)?(\d+)_", p.name)[1]) for p in [*(REPO / "db").glob("migrate_*.sql"), *(REPO / "db" / "pub").glob("migrate_pub_*.sql")]]
    warehouse = [int(re.match(r"migrate_(\d+)_", p.name)[1]) for p in (REPO / "db").glob("migrate_*.sql")]
    assert warehouse.count(int(VERSION)) == 1 and max(n for n in numbers if n < int(VERSION)) == 202612221700


def test_the_committed_files_are_lf():
    assert b"\r" not in FILE.read_bytes() and b"\r" not in ROLLBACK.read_bytes()


def test_the_refusal_and_the_preconditions_come_before_the_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and RECORD_ID in code[first : first + 400]
    change = code.index("\nALTER TABLE ")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < change
    for message in ("has no CHECK named table_catalog_sensitivity_check", "already accepts internal"):
        assert code.index(message) < change, message


def test_the_check_accepts_internal_beside_the_retired_value_for_one_release():
    assert _check_values(SQL) == ["public", "internal", RETIRED, "proprietary"]
    assert "DROP CONSTRAINT table_catalog_sensitivity_check, ADD CONSTRAINT table_catalog_sensitivity_check" in _flat(SQL)


def test_it_rewrites_every_row_of_the_retired_value_and_the_one_column_row_and_nothing_else():
    code = _code(SQL)
    statements = set(re.findall(r"^\s*([A-Z]+)\b", code, re.M))
    assert not statements & {"CREATE", "GRANT", "REVOKE", "INSERT", "DELETE", "TRUNCATE", "COPY", "COMMENT"}
    updates = re.findall(r"UPDATE ([\w.]+)\s+SET ([^;]*?)\s+WHERE ([^;]*);", code)
    assert [u[0] for u in updates] == ["metadata.table_catalog", "metadata.column_catalog"]
    assert updates[0][1:] == ("sensitivity = 'internal', updated_at = now()", f"sensitivity = '{RETIRED}'")
    sets, where = updates[1][1:]
    assert where == "schema_name = 'metadata' AND table_name = 'column_catalog' AND column_name = 'sensitivity'"
    notes = re.search(r"notes = '((?:[^']|'')*)'", sets)[1]
    assert notes.isascii() and all(v in notes for v in ("public", "internal", "proprietary"))
    assert not re.search(rf"\b{RETIRED}\b", notes, re.I)


def test_it_ends_on_the_assertion_that_no_row_holds_the_retired_value():
    code = _code(SQL)
    tail = code[code.rindex("DO $$") :]
    assert code.rindex("UPDATE ") < code.rindex("DO $$")
    assert f"IF EXISTS (SELECT 1 FROM metadata.table_catalog WHERE sensitivity = '{RETIRED}') THEN" in tail and "RAISE EXCEPTION" in tail
    assert "LIKE '%''internal''%'" in tail


def test_the_rollback_is_the_exact_inverse_and_is_named_in_the_header():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert f"db/rollback/{ROLLBACK.name}" in header
    back = _code(ROLLBACK.read_text(encoding="utf-8"))
    assert "pg_control_system()" in back and RECORD_ID in back
    flat = " ".join(back.split())
    reverse = f"UPDATE metadata.table_catalog SET sensitivity = '{RETIRED}', updated_at = now() WHERE sensitivity = 'internal';"
    assert reverse in flat and flat.index(reverse) < flat.index("ALTER TABLE")          # the rows first: the old CHECK refuses internal
    assert _check_values(back) == ["public", RETIRED, "proprietary"]
    assert f"DELETE FROM metadata.flyway_schema_history WHERE version = '{VERSION}';" in flat
