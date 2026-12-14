"""migrate_077 (metadata.schema_migrations becomes a view over Flyway's history, decision 0064): what needs no database.

The database side is not run here: Flyway applying the file on pgdt-db proves it. These tests keep the refusal (the warehouse of record), the lock timeout
and the preconditions first; the view's six columns and its mapping of Flyway's rows; the INSTEAD OF DELETE trigger that keeps db/rollback/ working and
refuses a Flyway row; and the grants, tied to the migrations that grant SELECT on the table today.
"""

import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

FILE = REPO / "db" / "migrate_077_schema_migrations_view.sql"
SQL = FILE.read_text(encoding="utf-8")
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI (dbt/dbt_project.yml pinned_system_identifier)
WINDOWS_ID = "7652183840304943142"         # the retired Windows server: no new migration is pinned to it
READERS = ["student_ro", "researcher_rw", "pi_admin", "pgdt_platform", "pgdt_ci_ro"]


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


CODE = _code(SQL)
FLAT = " ".join(CODE.split())


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_runs_in_one():
    assert mer.refusals(SQL) == []


def test_no_other_file_claims_the_number():
    # Unique, not newest: a test that pins the newest number breaks on the next migration (#760, 078).
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(77) == 1


def test_the_committed_file_is_lf_and_has_no_placeholder():
    assert b"\r" not in FILE.read_bytes().replace(b"\r\n", b"\n")
    assert "{" not in SQL and "}" not in SQL


def test_the_first_statement_refuses_any_server_but_the_warehouse_of_record_and_the_preconditions_come_before_the_change():
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == ""
    assert "pg_control_system()" in CODE[first : first + 400] and RECORD_ID in CODE[first : first + 400] and WINDOWS_ID not in SQL
    first_change = CODE.index("ALTER TABLE metadata.schema_migrations RENAME TO schema_migrations_before_flyway;")
    assert first < CODE.index("SET LOCAL lock_timeout = '10s';") < first_change
    for message in ("metadata.schema_migrations does not exist", "is not a table; it has already been replaced", "not migrate_000''s six",
                    "schema_migrations_before_flyway already exists", "metadata.flyway_schema_history does not exist"):
        assert CODE.index(message) < first_change, message
    assert "ARRAY['version', 'filename', 'sha256', 'applied_at', 'applied_by', 'note']" in CODE[:first_change]


def test_the_view_keeps_the_six_columns_and_maps_flyways_successful_versioned_sql_rows():
    view = re.search(r"CREATE VIEW metadata\.schema_migrations AS(.*?);", CODE, re.S).group(1)
    flat = " ".join(view.split())
    assert "SELECT b.version, b.filename, b.sha256, b.applied_at, b.applied_by, b.note FROM metadata.schema_migrations_before_flyway b UNION ALL" in flat
    assert "CASE WHEN length(f.version) < 3 THEN lpad(f.version, 3, '0') ELSE f.version END::text" in flat      # zero-padded, never truncated
    assert "f.script::text, NULL::text, f.installed_on::timestamptz, f.installed_by::text, f.description::text" in flat
    assert "FROM metadata.flyway_schema_history f WHERE f.type = 'SQL' AND f.success AND f.version IS NOT NULL" in flat
    assert "ARRAY['version text', 'filename text', 'sha256 text', 'applied_at timestamp with time zone', 'applied_by text', 'note text']" in CODE


def test_a_delete_through_the_view_reaches_the_history_table_and_a_flyway_row_is_refused():
    fn = re.search(r"CREATE FUNCTION metadata\.schema_migrations_delete\(\) RETURNS trigger(.*?)\$f\$;", CODE, re.S).group(1)
    flat = " ".join(fn.split())
    assert "SET search_path = pg_catalog, pg_temp" in flat
    assert ("DELETE FROM metadata.schema_migrations_before_flyway WHERE version = OLD.version AND filename = OLD.filename "
            "AND applied_at = OLD.applied_at; IF NOT FOUND THEN RAISE EXCEPTION") in flat
    assert "was applied by Flyway, which has no undo; a reversal is a new migration" in flat and "RETURN OLD;" in flat
    assert ("CREATE TRIGGER schema_migrations_delete INSTEAD OF DELETE ON metadata.schema_migrations FOR EACH ROW "
            "EXECUTE FUNCTION metadata.schema_migrations_delete();") in FLAT
    assert not re.search(r"INSTEAD OF (INSERT|UPDATE)", CODE)                     # INSERT and UPDATE stay refused


def test_every_rollback_file_deletes_its_row_by_version_alone_which_the_trigger_serves():
    for p in sorted((REPO / "db" / "rollback").glob("*.sql")):
        for m in re.finditer(r"DELETE FROM metadata\.schema_migrations\b([^;]*);", _code(p.read_text(encoding="utf-8"))):
            assert re.fullmatch(r"\s*WHERE version = '\d{3}'\s*", m.group(1)), (p.name, m.group(0))


def test_the_readers_of_the_table_are_read_from_the_migrations_and_each_gets_select_on_the_view():
    # Who holds SELECT on metadata.schema_migrations today: every grant of SELECT on all tables of metadata, in db/init and the migrations
    sources = sorted((REPO / "db" / "init").glob("*.sql")) + sorted((REPO / "db").glob("migrate_*.sql"))
    found = set()
    for p in sources:
        for m in re.finditer(r"GRANT\s+([A-Z, ]+?)\s+ON ALL TABLES\s+IN SCHEMA\s+([a-z_, ]+?)\s+TO\s+([a-z_, ]+?);", _code(p.read_text(encoding="utf-8")), re.S):
            if "SELECT" in m.group(1) and "metadata" in [s.strip() for s in m.group(2).split(",")]:
                found |= {r.strip() for r in m.group(3).split(",")}
    assert found == set(READERS)
    assert f"ARRAY{READERS!r}" in FLAT
    assert "EXECUTE format('GRANT SELECT ON metadata.schema_migrations TO %I', r);" in FLAT
    assert not re.search(r"GRANT\s+(INSERT|UPDATE|DELETE|ALL)", CODE)


def test_the_closing_assertions_are_present():
    tail = CODE[CODE.index("before_rows bigint := current_setting('migrate_077.rows')::bigint;"):]
    for message in ("is not a view", "not the table''s six", "the history table holds % rows, the ledger held %", "the view shows % rows",
                    "both in the history table and in Flyway''s", "the INSTEAD OF DELETE trigger is missing", "the view takes INSERT or UPDATE, or no DELETE",
                    "did not remove it from the history table", "was not refused", "a probe changed the history table",
                    "these roles cannot read the view", "can read the history table and not the view", "pgdt_ci_ro can write"):
        assert message in tail, message


def test_it_names_no_statement_flyway_cannot_run_as_the_migration_role():
    assert not re.search(r"\bFOR\s+ROLE\s+postgres\b|\bALTER\s+SYSTEM\b|\bSUPERUSER\b|\bBYPASSRLS\b", CODE, re.I)
    assert not re.search(r"(?im)^\s*(BEGIN|COMMIT|ROLLBACK)\s*;", CODE)
    assert "Reversal" in SQL and "DROP VIEW metadata.schema_migrations;" in SQL
