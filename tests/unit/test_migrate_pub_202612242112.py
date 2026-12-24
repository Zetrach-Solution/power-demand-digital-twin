"""migrate_pub_202612242112 (pgdt_pub's view metadata.schema_migrations, its trigger and its function are dropped; Flyway's history is the one
record of the migrations applied, #2011) and its rollback: what needs no database.

The database side is not run here: Flyway's apply on pgdt_pub at the release proves it. These tests keep the file in the form Flyway runs, keep the
refusal and the preconditions before the drop, keep both drops RESTRICT, keep the absent branch a NOTICE and nothing else, keep the rollback's
objects migrate_pub_012's text, and keep the readers off the view.
"""

import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parents[2]
PUB = REPO / "db" / "pub"

VERSION = "202612242112"
FILE = PUB / f"migrate_pub_{VERSION}_drop_schema_migrations_view.sql"
ROLLBACK_FILE = REPO / "db" / "rollback" / f"{VERSION}_drop_pub_schema_migrations_view_before.sql"
SQL = FILE.read_text(encoding="utf-8")
ROLLBACK = ROLLBACK_FILE.read_text(encoding="utf-8")
PUB_012 = (PUB / "migrate_pub_012_schema_migrations_view.sql").read_text(encoding="utf-8")
VIEW, FUNCTION = "metadata.schema_migrations", "metadata.schema_migrations_delete()"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def test_the_version_is_unique_and_the_newest_of_both_databases():
    # Flyway runs with outOfOrder off; one sequence spans db/ and db/pub/. #2010's 202612242111 is the version before this one on main.
    numbers = [int(re.match(r"migrate_(?:pub_)?(\d+)_", p.name)[1]) for p in [*(REPO / "db").glob("migrate_*.sql"), *PUB.glob("migrate_pub_*.sql")]]
    assert numbers.count(int(VERSION)) == 1 and max(n for n in numbers if n < int(VERSION)) == 202612242111


def test_the_committed_files_are_lf_and_have_no_placeholder():
    for f in (FILE, ROLLBACK_FILE):
        assert b"\r" not in f.read_bytes(), f.name
    assert "{" not in SQL and "}" not in SQL


def test_the_refusal_and_the_lock_timeout_come_first_and_there_is_no_transaction_control():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "current_database() <> 'pgdt_pub'" in code[first : first + 300]
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < code.index("DROP VIEW")
    assert not re.search(r"\b(BEGIN|COMMIT|ROLLBACK)\s*;", code)                          # plpgsql's BEGIN has no ;


def test_an_absent_view_is_a_notice_and_nothing_else():
    code = _code(SQL)
    absent = code.index("IF v IS NULL THEN")
    branch = code[absent : code.index("END IF;", absent)]
    assert "RAISE NOTICE" in branch and "RETURN;" in branch
    assert "RAISE EXCEPTION" not in branch and "DROP" not in branch and "DELETE" not in branch
    assert code.index(f"v oid := to_regclass('{VIEW}');") < absent


def test_the_preconditions_come_before_the_drops():
    code = _code(SQL)
    drop = code.index(f"DROP VIEW {VIEW};")
    for precondition in ("not a view owned by pub_owner", "expected the history table and Flyway''s history alone",
                         f"depend(s) on {VIEW}", "not its one INSTEAD OF DELETE trigger", f"these routines name {VIEW}",
                         f"depend on {FUNCTION}", "is not owned by pub_owner", "does not act for pub_owner"):
        assert code.index(precondition) < drop, precondition
    assert "'metadata.flyway_schema_history, metadata.schema_migrations_before_flyway'" in code
    assert drop < code.index(f"DROP FUNCTION {FUNCTION};") < code.rindex("DO $$")
    assert "still exists" in code[code.rindex("DO $$"):]                                     # the assertion last


def test_the_drops_are_restrict_and_nothing_else_changes():
    code = _code(SQL)
    bare = re.sub(r"'(?:[^']|'')*'", "''", code)
    assert re.findall(r"\bDROP\b[^;]*;", bare) == [f"DROP VIEW {VIEW};", f"DROP FUNCTION {FUNCTION};"]
    assert "CASCADE" not in bare.upper()
    assert not re.search(r"\b(GRANT|REVOKE|ALTER|CREATE|INSERT|UPDATE|DELETE|TRUNCATE|COPY|SET\s+ROLE|SET\s+SESSION)\b", bare.replace("SET LOCAL lock_timeout", ""))


def _statement(sql, start, end):
    i = sql.index(start)
    return sql[i : sql.index(end, i) + len(end)]


def test_the_rollback_recreates_migrate_pub_012s_objects_as_pub_owner_and_deletes_flyways_row():
    assert f"db/rollback/{ROLLBACK_FILE.name}" in SQL[: SQL.index("-- 0. the refusal")]
    for start, end in ((f"CREATE VIEW {VIEW} AS", "f.version IS NOT NULL;"), (f"COMMENT ON VIEW {VIEW} IS", "migrate_pub_012.';"),
                       (f"CREATE FUNCTION {FUNCTION}", "$f$;"), ("CREATE TRIGGER schema_migrations_delete", "metadata.schema_migrations_delete();")):
        assert _statement(ROLLBACK, start, end) == _statement(PUB_012, start, end), start
    code = _code(ROLLBACK)
    assert code.index("current_database() <> 'pgdt_pub'") < code.index("SET ROLE pub_owner;") < code.index("CREATE VIEW") < code.index("RESET ROLE;")
    assert code.rstrip().endswith(f"DELETE FROM metadata.flyway_schema_history WHERE version = '{VERSION}';")
    assert "Revert the pull request of #2011 first" in ROLLBACK


def test_no_reader_names_the_view_and_the_ledger_helpers_are_gone():
    for path in [*PUB.glob("*.py"), *PUB.glob("*.sh")]:
        assert not re.search(r"metadata\.schema_migrations\b(?!_before_flyway)", path.read_text(encoding="utf-8")), path.name
    import sys
    sys.path.insert(0, str(PUB))
    import apply_pub

    assert not any(hasattr(apply_pub, n) for n in ("applied", "recorded_form", "line_end_hashes")) and callable(apply_pub.history)
    assert "FROM metadata.flyway_schema_history WHERE success ORDER BY installed_rank" in apply_pub.HISTORY_SQL
