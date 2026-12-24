"""migrate_202612241900 (the nightly test identity, pgdt_verify_ro; #1973): what needs no database.

The database side is not run here: Flyway's apply on the warehouse of record proves it, and the file's closing block asserts what the login is.
These tests keep the file in the form Flyway runs, keep the refusal and the lock timeout first, hold the role's attributes, its one membership and
its lack of a password, keep the closing assertions, and tie the role's name to dt/db/logins.py and record_hba.sh.
"""

import pathlib
import re

from dt.db import logins

REPO = pathlib.Path(__file__).resolve().parents[2]
VERSION = "202612241900"
FILE = REPO / "db" / f"migrate_{VERSION}_verify_ro_role.sql"
SQL = FILE.read_text(encoding="utf-8")
ROLE = "pgdt_verify_ro"
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI (dbt/dbt_project.yml pinned_system_identifier)
ASSERTIONS = "-- 3. the assertions"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _number(p):
    return int(re.match(r"migrate_(?:pub_)?(\d+)_", p.name).group(1))


def test_the_version_is_unique_across_both_folders_and_followed_by_202612242000():
    # the two folders share one version sequence; Flyway runs with outOfOrder off, so nothing may come between this version and #1965's
    others = [p for p in [*(REPO / "db").glob("migrate_*.sql"), *(REPO / "db" / "pub").glob("migrate_pub_*.sql")] if p != FILE]
    later = [_number(p) for p in others if _number(p) > int(VERSION)]
    assert all(_number(p) != int(VERSION) for p in others) and (not later or min(later) == 202612242000)
    assert [_number(p) for p in (REPO / "db").glob("migrate_*.sql")].count(int(VERSION)) == 1


def test_the_committed_file_is_lf_and_has_no_placeholder():
    assert b"\r" not in FILE.read_bytes()
    assert "{" not in SQL and "}" not in SQL


def test_the_first_statement_refuses_any_server_but_the_record_and_the_lock_timeout_follows():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and RECORD_ID in code[first : first + 400]
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < code.index("PostgreSQL 16 or later is needed") < code.index("CREATE ROLE")
    assert code.index("CREATE TEMP TABLE m202612241900_read_acl_before") < code.index("CREATE ROLE")    # the snapshot before the change


def test_the_role_has_the_attributes_and_settings_the_issue_names_and_no_password():
    code = _code(SQL)
    assert ROLE in logins.MACHINE_LOGINS and logins.MACHINE_LOGINS[ROLE]["target"] == "warehouse"
    assert f"CREATE ROLE {ROLE} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 2;" in code
    assert f"ALTER ROLE {ROLE} SET default_transaction_read_only = on;" in code
    assert f"ALTER ROLE {ROLE} SET statement_timeout = '15min';" in code
    assert not re.search(r"\bPASSWORD\b", code)                         # the release step sets it; git holds none
    assert not re.search(rf"{ROLE}.*PASSWORD '", SQL)


def test_its_one_membership_is_pgdt_read_and_no_other_role_gets_a_grant():
    code = _code(SQL)
    assert re.findall(r"^\s*GRANT (\w+) TO (\w+)\b(.*);", code, re.M) == [("pgdt_read", ROLE, " WITH INHERIT TRUE, SET TRUE")]
    grants = re.findall(r"(?:^\s*|format\(')GRANT [^;']*", code, re.M)     # the statements, not the messages
    assert all(ROLE in g for g in grants), grants                       # every GRANT names the login: none to pgdt_transform or another role
    assert "GRANT CONNECT ON DATABASE %I TO pgdt_verify_ro" in code
    assert not re.search(r"\bREVOKE\b", code) and "DROP ROLE" not in code and "CASCADE" not in code


def test_the_closing_block_asserts_attributes_membership_no_privilege_admin_and_pgdt_reads_grants():
    tail = SQL[SQL.index(ASSERTIONS):]
    for message in (f"{ROLE} has the wrong attributes", f"{ROLE}''s sessions are not read-only", f"{ROLE}''s memberships are",
                    f"{ROLE} holds direct privileges", f"{ROLE} owns objects", f"holds no ADMIN on {ROLE}",
                    f"these roles inherit {ROLE} or may SET to it", f"{ROLE} cannot connect to the database", "pgdt_read''s grants changed"):
        assert message in tail, message
    assert "m.member = to_regrole(current_user) AND m.admin_option" in tail
    assert logins.ADMIN_STEP.format(login=ROLE).replace("pgdt_migrator", "%") in tail      # the stop rule's one-time step, named


def test_the_header_carries_the_reversal_and_the_lock_note():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert "Reversal" in header and f"DROP ROLE {ROLE}" in header
    assert "10 s" in header and "Flyway runs it in one transaction" in header and "pgdt_migrator" in header


def test_record_hba_admits_the_login_and_the_temporary_objects_are_dropped():
    assert f'echo "host all {ROLE} all scram-sha-256"' in (REPO / "db" / "dev_database_init" / "record_hba.sh").read_text(encoding="utf-8")
    code = _code(SQL)
    tail = code[code.index("DROP TABLE m202612241900_"):]
    for kind, name in re.findall(r"CREATE TEMP (TABLE|VIEW) (\w+)", code):
        assert re.search(rf"DROP {kind} [\w,\s]*\b{name}\b", tail), name
