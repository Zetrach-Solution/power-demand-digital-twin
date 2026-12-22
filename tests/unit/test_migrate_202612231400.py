"""migrate_202612231400 (public_data.fit_setsubi_pv gets its fiscal year and edition, #1684): what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests
keep the file in the form both run, keep the refusal and the preconditions before the change, alter the one table and no other, end on the
assertions that the row count is unchanged and the constraint exists, name the reversal, and hold the key equal to the loader's grain.
"""

import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

VERSION = "202612231400"
FILE = REPO / "db" / f"migrate_{VERSION}_fit_setsubi_fiscal_year.sql"
SQL = FILE.read_text(encoding="utf-8")
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI
KEY = "UNIQUE NULLS NOT DISTINCT (fiscal_year, setsubi_id)"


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
    assert warehouse.count(int(VERSION)) == 1 and int(VERSION) > 202612231300
    assert max(n for n in numbers if n < int(VERSION)) == 202612231301


def test_the_committed_file_is_lf():
    assert b"\r" not in FILE.read_bytes()


def test_the_refusal_and_the_preconditions_come_before_the_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and RECORD_ID in code[first : first + 400]
    change = code.index("\nALTER TABLE ")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < change
    before = _flat(SQL)[: _flat(SQL).index("ALTER TABLE ")]
    assert "IF NOT pg_has_role(current_user, (SELECT c.relowner FROM pg_class c WHERE c.oid = 'public_data.fit_setsubi_pv'::regclass), 'USAGE') THEN RAISE EXCEPTION" in before
    assert "conname = 'fit_setsubi_pv_pkey' AND contype = 'p'" in before
    assert "attname IN ('fiscal_year', 'edition') AND NOT attisdropped) THEN RAISE EXCEPTION" in before


def test_it_alters_the_one_table_and_nothing_else():
    statements = set(re.findall(r"^([A-Z]+)\b", _code(SQL), re.M))          # a statement starts a line; its clauses are indented
    assert not statements & {"CREATE", "DROP", "GRANT", "REVOKE", "INSERT", "UPDATE", "DELETE", "TRUNCATE"}
    assert re.findall(r"ALTER TABLE ([\w.]+)", _flat(SQL)) == ["public_data.fit_setsubi_pv"]
    assert re.findall(r"COMMENT ON TABLE ([\w.]+)", _flat(SQL)) == ["public_data.fit_setsubi_pv"]
    alter = _flat(SQL)[_flat(SQL).index("ALTER TABLE ") :]
    alter = alter[: alter.index(";")]
    assert "ADD COLUMN fiscal_year int, ADD COLUMN edition date," in alter and "NOT NULL" not in alter.replace("setsubi_id SET NOT NULL", "")
    assert "DROP CONSTRAINT fit_setsubi_pv_pkey" in alter and f"ADD CONSTRAINT fit_setsubi_pv_fiscal_year_setsubi_id_key {KEY}" in alter


def test_it_ends_on_the_assertions_that_the_rows_stay_and_the_key_exists():
    flat = _flat(SQL)
    assert flat.rindex("COMMENT ON TABLE ") < flat.rindex("DO $$")
    tail = flat[flat.rindex("DO $$") :]
    assert "IS DISTINCT FROM current_setting('pgdt.fit_setsubi_rows') THEN RAISE EXCEPTION" in tail
    assert f"pg_get_constraintdef(oid) = '{KEY}') THEN RAISE EXCEPTION" in tail


def test_the_reversal_is_named_in_the_header():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert "-- Reversal: " in header and "ADD PRIMARY KEY (setsubi_id), DROP COLUMN fiscal_year, DROP COLUMN edition" in header
    assert f"Flyway's history row for {VERSION}." in header


def test_the_key_is_the_loaders_grain():
    # the loader replaces one fiscal year (and the NULL rows stored before this file) and writes both columns
    from dt.ingest import ingest_fit_setsubi_national as fit

    assert fit.delete_sql(2025) == "DELETE FROM public_data.fit_setsubi_pv WHERE fiscal_year = 2025 OR fiscal_year IS NULL;"
    assert fit.COPY_SQL.startswith("COPY public_data.fit_setsubi_pv(") and ",fiscal_year,edition)" in fit.COPY_SQL
