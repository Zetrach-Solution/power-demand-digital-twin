"""db/pub/migrate_pub_012_schema_migrations_view.sql: pgdt_pub's metadata.schema_migrations becomes a view over Flyway's history (decision 0064). Read as text;
nothing runs against a database.

What is held here: the refusal (pgdt_pub only) first, the lock timeout and the preconditions before the change; the view's four columns, with Flyway's versions
written pub_NNN as db/pub/apply_pub.py's version_of writes them; the INSTEAD OF DELETE trigger; pub_owner as the owner of everything it makes; no grant to an API
or log role.
"""

import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
PUB = REPO / "db" / "pub"
sys.path.insert(0, str(PUB))
sys.path.insert(0, str(REPO / "governance"))
import apply_pub  # noqa: E402
import migration_engine_reads as mer  # noqa: E402

FILE = PUB / "migrate_pub_012_schema_migrations_view.sql"
SQL = FILE.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", line) for line in SQL.splitlines())          # the statements, without the comments
FLAT = " ".join(CODE.split())


def test_it_is_the_next_migration_and_runs_only_in_pgdt_pub_first():
    assert apply_pub.version_of(FILE) == "pub_012"
    versions = [apply_pub.version_of(p) for p in apply_pub.files()]
    assert versions[versions.index("pub_012") - 1] == "pub_011"                 # the next one after pub_011 (timestamp versions follow it)
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == ""
    assert "current_database() <> 'pgdt_pub'" in CODE[first : first + 300] and "refuses to run in database" in CODE[first : first + 300]
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE)            # no transaction control: Flyway runs it in one
    assert mer.refusals(SQL) == []
    assert b"\r" not in FILE.read_bytes().replace(b"\r\n", b"\n") and "{" not in SQL and "}" not in SQL


def test_the_preconditions_and_the_lock_timeout_come_before_the_change():
    first_change = CODE.index("GRANT SELECT ON metadata.flyway_schema_history TO pub_owner;")
    assert CODE.index("SET LOCAL lock_timeout = '10s';") < first_change
    for message in ("the role pub_owner does not exist", "metadata.schema_migrations does not exist", "is not a table; it has already been replaced",
                    "not migrate_pub_001''s four", "schema_migrations_before_flyway already exists", "metadata.flyway_schema_history does not exist"):
        assert CODE.index(message) < first_change, message
    assert first_change < CODE.index("ALTER TABLE metadata.schema_migrations RENAME TO schema_migrations_before_flyway;")


def test_everything_it_makes_belongs_to_pub_owner():
    set_role = CODE.index("SET ROLE pub_owner;")
    reset = CODE.index("RESET ROLE;")
    for stmt in ("ALTER TABLE metadata.schema_migrations RENAME", "CREATE VIEW metadata.schema_migrations", "CREATE FUNCTION metadata.schema_migrations_delete()",
                 "CREATE TRIGGER schema_migrations_delete"):
        assert set_role < CODE.index(stmt) < reset, stmt
    assert "the view, the history table or the trigger function is not owned by pub_owner" in CODE


def test_the_view_keeps_the_four_columns_and_writes_flyways_versions_as_apply_pub_does():
    view = " ".join(re.search(r"CREATE VIEW metadata\.schema_migrations AS(.*?);", CODE, re.S).group(1).split())
    assert "SELECT b.version, b.filename, b.sha256, b.applied_at FROM metadata.schema_migrations_before_flyway b UNION ALL" in view
    assert "'pub_' || CASE WHEN length(f.version) < 3 THEN lpad(f.version, 3, '0') ELSE f.version END" in view
    assert "f.script::text, NULL::text, f.installed_on::timestamptz" in view
    assert "FROM metadata.flyway_schema_history f WHERE f.type = 'SQL' AND f.success AND f.version IS NOT NULL" in view
    # Flyway reads the version of migrate_pub_012_x.sql as "012" (prefix migrate_pub_): the view's pub_ || that is apply_pub's version_of
    assert "pub_" + FILE.name.split("_")[2] == apply_pub.version_of(FILE)
    assert "ARRAY['version text', 'filename text', 'sha256 text', 'applied_at timestamp with time zone']" in CODE


def test_a_delete_through_the_view_reaches_the_history_table_and_a_flyway_row_is_refused():
    assert ("DELETE FROM metadata.schema_migrations_before_flyway WHERE version = OLD.version AND filename = OLD.filename "
            "AND applied_at = OLD.applied_at; IF NOT FOUND THEN RAISE EXCEPTION") in FLAT
    assert "was applied by Flyway, which has no undo; a reversal is a new migration" in FLAT
    assert ("CREATE TRIGGER schema_migrations_delete INSTEAD OF DELETE ON metadata.schema_migrations FOR EACH ROW "
            "EXECUTE FUNCTION metadata.schema_migrations_delete();") in FLAT
    assert not re.search(r"INSTEAD OF (INSERT|UPDATE)", CODE)


def test_no_role_but_pub_owner_is_granted_anything_and_the_assertions_are_present():
    grants = re.findall(r"GRANT [^;]*;", CODE)
    assert grants == ["GRANT SELECT ON metadata.flyway_schema_history TO pub_owner;"]
    for message in ("is not a view", "not the table''s four", "the history table holds % rows", "the view shows % rows", "both in the history table and in Flyway''s",
                    "the INSTEAD OF DELETE trigger is missing", "the view takes INSERT or UPDATE, or no DELETE", "did not remove it from the history table",
                    "was not refused", "a probe changed the history table", "can read the history table and not the view",
                    "an API or log role holds a privilege on metadata.schema_migrations"):
        assert message in CODE, message
    assert "Reversal" in SQL and "DROP VIEW metadata.schema_migrations;" in SQL
