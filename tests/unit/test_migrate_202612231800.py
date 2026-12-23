"""migrate_202612231800 (public_data.pv_curtailment loses its year, #1529): what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests
keep the file in the form both run, keep the refusal and the preconditions before the change, rename the one table and its indexes and nothing else,
end on the assertions that the rows stay and the view follows, name the reversal, and hold every reader of the repository to the new name.
"""

import pathlib
import re
import subprocess

REPO = pathlib.Path(__file__).resolve().parents[2]

VERSION = "202612231800"
FILE = REPO / "db" / f"migrate_{VERSION}_pv_curtailment_year.sql"
SQL = FILE.read_text(encoding="utf-8")
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI
NEW = "public_data.pv_curtailment"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _flat(sql):
    return " ".join(_code(sql).split())


def old_name():
    """The table's name before this file, as its one ALTER TABLE ... RENAME TO states it."""
    (old,) = re.findall(r"ALTER TABLE public_data\.(\w+) RENAME TO pv_curtailment;", _code(SQL))
    return f"public_data.{old}"


def test_the_version_is_a_timestamp_after_every_migration_of_both_databases():
    numbers = [int(re.match(r"migrate_(?:pub_)?(\d+)_", p.name)[1]) for p in [*(REPO / "db").glob("migrate_*.sql"), *(REPO / "db" / "pub").glob("migrate_pub_*.sql")]]
    assert numbers.count(int(VERSION)) == 1
    assert max(n for n in numbers if n < int(VERSION)) == 202612231700   # migrate_pub_202612231700, the newest on main when this was written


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
    assert f"IF to_regclass('{NEW}') IS NOT NULL THEN RAISE EXCEPTION" in before
    assert "ARRAY['utility', 'ts', 'pv_actual_mw', 'pv_curtail_mw']" in before
    assert f"IF NOT pg_has_role(current_user, (SELECT c.relowner FROM pg_class c WHERE c.oid = '{old_name()}'::regclass), 'USAGE') THEN RAISE EXCEPTION" in before


def test_it_renames_the_one_table_and_its_indexes_and_nothing_else():
    statements = set(re.findall(r"^([A-Z]+)\b", _code(SQL), re.M))          # a statement starts a line; its clauses are indented
    assert not statements & {"CREATE", "DROP", "GRANT", "REVOKE", "INSERT", "UPDATE", "DELETE", "TRUNCATE"}
    assert re.findall(r"ALTER TABLE ([\w.]+)", _flat(SQL)) == [old_name()]
    assert re.findall(r"COMMENT ON TABLE ([\w.]+)", _flat(SQL)) == [NEW]
    assert "EXECUTE format('ALTER INDEX public_data.%I RENAME TO %I'" in _flat(SQL)
    assert f"WHERE i.indrelid = '{NEW}'::regclass AND starts_with(c.relname, '{old_name().split('.')[1]}')" in _flat(SQL)


def test_it_ends_on_the_assertions_that_the_rows_stay_and_the_view_follows():
    flat = _flat(SQL)
    assert flat.rindex("COMMENT ON TABLE ") < flat.rindex("DO $$")
    tail = flat[flat.rindex("DO $$") :]
    assert "IS DISTINCT FROM current_setting('pgdt.pv_curtailment_rows') THEN RAISE EXCEPTION" in tail
    assert f"IF to_regclass('{old_name()}') IS NOT NULL THEN RAISE EXCEPTION" in tail
    assert f"r.ev_class = 'canonical.v_pv_curtailment'::regclass AND d.refobjid = '{NEW}'::regclass" in tail


def test_the_reversal_is_named_in_the_header():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert f"-- Reversal: ALTER TABLE {NEW} RENAME TO {old_name().split('.')[1]};" in header
    assert f"Flyway's history row for {VERSION}." in header


def test_the_loader_writes_the_renamed_table():
    from dt.ingest import ingest_area_jukyu as jukyu

    assert jukyu.CURTAILMENT_COPY_SQL.startswith(f"COPY {NEW}(utility,ts,pv_actual_mw,pv_curtail_mw) ")
    assert jukyu.DELETE_CURTAILMENT_SQL.startswith(f"DELETE FROM {NEW} WHERE utility=%s AND ts >= %s AND ts < %s")


def test_the_old_name_is_left_only_where_history_lives():
    """Done when of #1529: the old name stays in applied migrations, rehearsal files, decisions, changelogs, the hook file and artifacts/runs."""
    old = old_name().split(".")[1]
    found = subprocess.run(["git", "grep", "-l", old], cwd=REPO, capture_output=True, text=True, check=False).stdout.split()
    allowed = re.compile(r"(db/(pub/)?migrate_[^/]+\.sql|db/rehearsal/.*|docs/decisions/.*|changelog\.d/.*|docs/changelog/.*|CHANGELOG\.md|\.pre-commit-config\.yaml|artifacts/runs/.*)$")
    assert [p for p in found if not allowed.match(p)] == []
