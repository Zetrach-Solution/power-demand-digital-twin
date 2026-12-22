"""migrate_202612211200 (elementary's schemas, dbt_dev_elementary and dbt_prod_elementary; #1315, #1115): what needs no database.

The database side is not run here: the superuser's run on the warehouse of record, in a psql -1 transaction, creates the two schemas, and the file's
own assertions hold its ending. These tests keep the file in the form Flyway and psql -1 both run, keep the refusal first, hold the schemas and their
owners to dbt/grants.yml and to the names dbt/macros/guards.sql gives elementary, keep the non-superuser's run free of any change, and keep the
header's superuser command line and the reversal it names.
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

VERSION = "202612211200"
FILE = REPO / "db" / f"migrate_{VERSION}_elementary_schemas.sql"
SQL = FILE.read_text(encoding="utf-8")
ROLLBACK_FILE = REPO / "db" / "rollback" / f"{VERSION}_elementary_schemas_before.sql"
ROLLBACK = ROLLBACK_FILE.read_text(encoding="utf-8")
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
PROFILE = yaml.safe_load((REPO / "dbt" / "profiles.yml").read_text(encoding="utf-8"))["pgdt"]["outputs"]
RECORD_ID = "7715257019992313899"          # the warehouse of record (dbt/dbt_project.yml pinned_system_identifier)
COMMAND = f"DT_DB_SUPERUSER=1, psql -1 -v ON_ERROR_STOP=1 -f db/migrate_{VERSION}_elementary_schemas.sql"
SCHEMAS = {"dbt_dev_elementary": "dbt_dev_runner", "dbt_prod_elementary": "dbt_runner"}


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _header():
    return SQL[: SQL.index("-- 0. the refusal")]


def _creation():
    """The body of step 2, the only block that changes anything."""
    code = _code(SQL)
    start = code.index("IF NOT (SELECT as_superuser FROM m202612211200_state) THEN")
    return code[start: code.index("END $$;", start)]


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []
    assert not re.search(r"^\s*(BEGIN|COMMIT|ROLLBACK)\s*;", _code(SQL), re.M | re.I)
    assert "IF now() = statement_timestamp() THEN" in _code(SQL)


def test_the_version_is_a_timestamp_and_the_newest_on_main():
    # Flyway runs with outOfOrder off: the version sorts after every file already on main
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    # a later migration's pull request changes max(numbers) here to the greatest version below its own.
    assert numbers.count(int(VERSION)) == 1 and int(VERSION) == max(n for n in numbers if n < 202612221200)


def test_the_committed_files_are_lf_and_have_no_placeholder():
    for path in (FILE, ROLLBACK_FILE):
        assert b"\r" not in path.read_bytes(), path.name
        assert "{" not in path.read_text(encoding="utf-8") and "}" not in path.read_text(encoding="utf-8"), path.name
    assert not ROLLBACK_FILE.name.startswith("migrate_")                     # Flyway reads db/migrate_*.sql only (db/flyway/migrate.py)


def test_the_refusal_comes_first_then_the_lock_timeout_then_the_preconditions():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first: first + 400] and RECORD_ID in code[first: first + 400]
    lock = code.index("SET LOCAL lock_timeout = '10s';")
    assert code[code.index("END $$;") + len("END $$;"): lock].strip() == ""
    assert lock < code.index("IF now() = statement_timestamp() THEN") < code.index("CREATE TEMP TABLE m202612211200_state") < code.index("CREATE SCHEMA")


def test_the_schemas_are_the_ones_guards_gives_elementary_and_grants_yml_records_with_their_owners():
    assert GRANTS["elementary_schemas_by_migration"] == {VERSION: SCHEMAS}
    assert SCHEMAS == {f"{PROFILE['dev']['schema']}_elementary": PROFILE["dev"]["user"], f"{PROFILE['prod']['schema']}_elementary": PROFILE["prod"]["user"]}
    assert GRANTS["dev_role"] == "dbt_dev_runner" and GRANTS["role"] == "dbt_runner"
    made = re.findall(r"CREATE SCHEMA IF NOT EXISTS (\w+) AUTHORIZATION (\w+);", _code(SQL))
    assert dict(made) == SCHEMAS and len(made) == 2
    for schema in SCHEMAS:
        assert re.search(rf"COMMENT ON SCHEMA {schema} IS", _code(SQL)), schema
    for key in ("owns_schema_by_migration", "dev_schema_by_migration", "reader_schemas_by_migration", "select_by_migration", "usage_by_migration"):
        assert VERSION not in (GRANTS.get(key) or {}), key


def test_it_grants_nothing_and_changes_no_role():
    code = _code(SQL)
    assert not re.search(r"\bGRANT\b", code) and "REVOKE" not in code
    for verb in ("CREATE ROLE", "ALTER ROLE", "DROP", "REASSIGN", "OWNER TO", "SET ROLE", "ALTER DEFAULT PRIVILEGES", "CASCADE", "EXECUTE"):
        assert verb not in code.replace("DROP TABLE m202612211200_state;", ""), verb


def test_a_run_by_a_role_that_is_no_superuser_changes_nothing_and_names_the_superuser_step():
    body = _creation()
    guard = body.index("IF NOT (SELECT as_superuser FROM m202612211200_state) THEN")
    assert body[guard: body.index("END IF;", guard)].split()[-1] == "RETURN;"
    assert body.index("END IF;") < body.index("CREATE SCHEMA")
    assert "(SELECT r.rolsuper FROM pg_roles r WHERE r.rolname = current_user) AS as_superuser" in _code(SQL)
    closing = SQL[SQL.index("-- 4. the closing message"):]
    closing = closing[: closing.index("END $$;")]
    assert "RAISE NOTICE" in closing and COMMAND in closing and "RAISE EXCEPTION" not in closing
    assert "no superuser, changed the schemas" in _code(SQL)


def test_the_assertions_hold_owner_privileges_and_the_database():
    code = _code(SQL)
    assertions = code[code.index("SELECT * INTO s FROM m202612211200_state;"):]
    assert "the superuser''s run did not leave both schemas in place" in assertions
    assert "aclexplode(n.nspacl) a" in assertions and "a.grantee <> n.nspowner" in assertions
    assert "has_schema_privilege(w.other, n.oid, 'CREATE')" in assertions
    assert "has_database_privilege(r, current_database(), 'CREATE')" in assertions
    # a schema that exists already with the wrong owner stops the file before anything changes
    pre = code[: code.index("CREATE TEMP TABLE m202612211200_state")]
    assert "a schema exists with the wrong owner, and nothing changed" in pre


def test_the_header_holds_the_superuser_command_line_and_the_reversal():
    header = _header()
    assert COMMAND in header
    assert f"db/rollback/{VERSION}_elementary_schemas_before.sql" in header
    for ref in ("#1315", "#1115", "decision 0064", "pgdt_migrator", "migrate_202612210000"):
        assert ref in header, ref


def test_the_rollback_refuses_other_servers_stops_on_a_dependent_and_drops_only_the_two():
    code = _code(ROLLBACK)
    assert RECORD_ID in code[: code.index("END $$;")]
    assert mer.refusals(ROLLBACK) == []
    assert re.findall(r"DROP SCHEMA IF EXISTS (\w+) CASCADE;", code) == sorted(SCHEMAS)
    assert code.index("read(s) an elementary schema; nothing dropped") < code.index("DROP SCHEMA")
    assert "models.elementary.+enabled false" in ROLLBACK


def test_the_temporary_objects_are_dropped_at_the_end():
    code = _code(SQL)
    made = re.findall(r"CREATE TEMP (TABLE|VIEW) (\w+)", code)
    tail = code[code.index("DROP TABLE m202612211200_"):]
    for kind, name in made:
        assert re.search(rf"DROP {kind} [\w, ]*\b{name}\b", tail), name
