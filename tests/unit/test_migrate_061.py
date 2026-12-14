"""migrate_061 (the schema dbt_prod of the dbt project's prod target) and its rollback file: what needs no database.

The database side is not run here. These tests keep the file equal to dbt/grants.yml and dbt/profiles.yml (one schema, owned by the dbt role, nothing for PUBLIC),
keep the refusal and every precondition before the CREATE, keep the closing assertions, keep reads and grants to other roles out of it, and keep the rollback
refusing while anything outside the schema depends on it.
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

FILE = REPO / "db" / "migrate_061_dbt_prod_schema.sql"
SQL = FILE.read_text(encoding="utf-8")
ROLLBACK = (REPO / "db" / "rollback" / "061_dbt_prod_schema_before.sql").read_text(encoding="utf-8")
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
PROFILE = yaml.safe_load((REPO / "dbt" / "profiles.yml").read_text(encoding="utf-8"))["pgdt"]
PIN = "7652183840304943142"            # the Windows warehouse it was applied on, before E13's cut-over; an applied migration is not edited


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _norm(text):
    return re.sub(r"\s+", " ", _code(text)).strip().lower()


def test_the_schema_is_the_prod_targets_and_the_one_grants_yml_gives_this_migration():
    assert GRANTS["owns_schema_by_migration"] == {"061": "dbt_prod"}
    assert PROFILE["outputs"]["prod"]["schema"] == "dbt_prod" and GRANTS["owns_schema"] == PROFILE["outputs"]["dev"]["schema"] == "dbt_dev"


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one_with_its_ledger_row():
    assert mer.refusals(SQL) == [] and mer.refusals(ROLLBACK) == []


def test_the_hash_the_ledger_records_is_the_hash_of_the_committed_lf_blob_on_an_lf_or_a_crlf_checkout():
    # the ledger (metadata.schema_migrations, up to Flyway's baseline) recorded the file's hash with CRLF read as LF, and .gitattributes keeps *.sql as text, so the committed blob is LF: the hash a GO names
    # (sha256 of the blob) is the ledger's on any checkout. The Windows runner checks *.sql out with CRLF, so the working file is normalised first, as the ledger does.
    for path in (FILE, REPO / "db" / "rollback" / "061_dbt_prod_schema_before.sql"):
        norm = path.read_bytes().replace(b"\r\n", b"\n")
        assert b"\r" not in norm, path.name                                                       # a lone CR would survive the ledger's normalisation
    assert re.search(r"^\*\.sql\s+text\s*$", (REPO / ".gitattributes").read_text(encoding="utf-8"), re.M)


def test_the_first_statement_refuses_any_server_but_the_development_one_and_every_precondition_comes_before_the_create():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first:first + 400] and f"'{PIN}'" in code[first:first + 700]
    create = code.index("CREATE SCHEMA IF NOT EXISTS dbt_prod AUTHORIZATION dbt_runner;")
    for precondition in ("the role dbt_runner does not exist", "dbt_runner is a superuser", "dbt_dev is owned by", "dbt_prod already exists and is owned by"):
        assert code.index(precondition) < create, precondition


def test_it_creates_one_schema_owned_by_the_role_and_grants_nothing_to_anyone():
    code = re.sub(r"'(?:[^']|'')*'", "''", _norm(SQL))                            # statements only: the messages and the comment text say "create" and "write"
    assert re.findall(r"\bcreate (\w+)", code) == ["schema"]
    assert "revoke all on schema dbt_prod from public;" in code
    assert not re.search(r"\bgrant\b", code)                                       # no read, no USAGE for any other role: production reads through a superuser's view
    assert not re.search(r"\b(drop|alter role|alter default privileges|insert|update|delete)\b", code)
    assert "proprietary" not in code


def test_the_closing_assertions_check_the_owner_the_acl_the_default_privileges_and_where_the_role_writes():
    code = _code(SQL)
    tail = code[code.rindex("DO $$"):]
    for asserted in ("dbt_prod is not owned by dbt_runner", "holds a privilege on dbt_prod", "pg_default_acl",
                     "NOT IN ('dbt_dev', 'dbt_prod', 'pg_toast')", "can create objects in schemas it does not own",
                     "can write outside dbt_dev and dbt_prod", "has_database_privilege('dbt_runner', current_database(), 'CREATE')"):
        assert asserted in tail, asserted


def test_the_rollback_refuses_while_anything_outside_the_schema_depends_on_it_and_removes_the_ledger_row():
    code = _code(ROLLBACK)
    assert "pg_control_system()" in code and code.index("pg_control_system()") < code.index("DROP SCHEMA dbt_prod CASCADE;")
    assert code.index("objects outside dbt_prod depend on it") < code.index("DROP SCHEMA dbt_prod CASCADE;")
    assert "relnamespace <> 'dbt_prod'::regnamespace" in code and "d.deptype = 'n'" in code
    assert code.count("DROP ") == 1 and "DELETE FROM metadata.schema_migrations WHERE version = '061';" in code
    assert "roll back migrate_062 first" in code
    assert ROLLBACK.count("7715257019992313899") == 2 and PIN not in ROLLBACK                    # the guard names the record; the migration's keeps the Windows one
    assert "db/rollback/061_dbt_prod_schema_before.sql" in SQL                                   # the migration names its reversal
