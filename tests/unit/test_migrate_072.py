"""migrate_072 (the read-only role pgdt_ci_ro): what needs no database.

The database side is not run here. These tests keep the refusal of any server but the development one, the role's attributes (no superuser,
no password, nothing that widens it), its reads (USAGE and SELECT on six schemas, now and later, four columns of metadata.raw_ingestion, a
SELECT policy on each table with row-level security), nothing on proprietary and no write, and the closing assertions that check all of it
on the server before the ledger row is written.
"""

import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

FILE = REPO / "db" / "migrate_072_ci_ro_role.sql"
SQL = FILE.read_text(encoding="utf-8")
SCHEMAS = ["canonical", "grid", "lab_data", "metadata", "public_data", "validation"]
SIX = ", ".join(SCHEMAS)
ATTRIBUTES = "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT CONNECTION LIMIT 8"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _norm(text):
    return re.sub(r"\s+", " ", _code(text)).strip()


def _statements():
    """The top-level statements outside the DO blocks, whitespace collapsed."""
    outside = re.sub(r"DO \$\$.*?END \$\$;", "", _code(SQL), flags=re.S)
    return [re.sub(r"\s+", " ", s).strip() for s in outside.split(";") if s.strip()]


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one_with_its_ledger_row():
    assert mer.refusals(SQL) == []


def test_no_other_file_claims_the_number():
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(72) == 1 and max(numbers) >= 72


def test_the_first_statement_refuses_any_server_but_the_development_one():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first:first + 400] and "'7652183840304943142'" in code[first:first + 700]
    assert code.index("SET LOCAL lock_timeout = '10s'") < code.index("CREATE POLICY")


def test_the_role_logs_in_with_no_password_and_nothing_that_widens_it():
    code = _norm(SQL)
    assert f"CREATE ROLE pgdt_ci_ro {ATTRIBUTES};" in code and f"ALTER ROLE pgdt_ci_ro {ATTRIBUTES};" in code
    assert "IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pgdt_ci_ro')" in code          # created once, its attributes set either way
    assert "ALTER ROLE pgdt_ci_ro SET default_transaction_read_only = on;" in code
    assert not re.search(r"\bPASSWORD\b", re.sub(r"'(?:[^']|'')*'", "''", code), re.I)          # the project lead sets it, outside git
    statements = " ; ".join(_statements()) + " ; " + " ; ".join(re.findall(r"CREATE ROLE[^;]*;", code))
    for widening in (r"\bSUPERUSER\b", r"\bCREATEDB\b", r"\bCREATEROLE\b", r"\bREPLICATION\b", r"\bBYPASSRLS\b", r"\bINHERIT\b",
                     r"pg_read_all_data", r"pg_write_all_data", r"\bWITH\s+(?:GRANT|ADMIN)\s+OPTION\b", r"SECURITY\s+DEFINER"):
        assert not re.search(widening, statements), widening                                   # only the NO... forms of the attributes
    for grant in re.findall(r"\bGRANT\b[^;]*;", code):
        assert " ON " in grant, grant                                                           # a privilege on an object, never membership of a role


def test_it_reads_the_six_schemas_now_and_later_and_nothing_more():
    st = _statements()
    assert f"GRANT USAGE ON SCHEMA {SIX} TO pgdt_ci_ro" in st
    assert f"GRANT SELECT ON ALL TABLES IN SCHEMA {SIX} TO pgdt_ci_ro" in st
    assert f"ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA {SIX} GRANT SELECT ON TABLES TO pgdt_ci_ro" in st
    assert "ALTER DEFAULT PRIVILEGES FOR ROLE pgdt_platform IN SCHEMA public_data GRANT SELECT ON TABLES TO pgdt_ci_ro" in st
    assert "REVOKE ALL ON metadata.raw_ingestion FROM pgdt_ci_ro" in st
    assert "GRANT SELECT (target_schema, target_table, status, loaded_at) ON metadata.raw_ingestion TO pgdt_ci_ro" in st
    assert st.index("REVOKE ALL ON metadata.raw_ingestion FROM pgdt_ci_ro") > st.index(f"GRANT SELECT ON ALL TABLES IN SCHEMA {SIX} TO pgdt_ci_ro")
    grants = [s for s in st if s.startswith("GRANT ")]
    assert len(grants) == 3                                                                     # USAGE, SELECT, the four columns
    for g in grants:
        assert re.match(r"GRANT (USAGE|SELECT)\b", g) and g.endswith("TO pgdt_ci_ro"), g
    code = _norm(SQL)
    privileges = [re.match(r"GRANT (.*?) ON ", g).group(1) for g in re.findall(r"\bGRANT\b[^;]*;", code)]
    assert privileges and all(p in ("USAGE", "SELECT") or p.startswith("SELECT (") for p in privileges), privileges   # default privileges included
    assert "dbt_prod" not in " ".join(grants) and "ON SCHEMA dbt" not in code


def test_proprietary_is_never_granted_and_is_revoked_out_loud():
    code = _norm(SQL)
    for g in re.findall(r"\bGRANT\b[^;]*;", code, re.I):
        assert "proprietary" not in g, g
    for d in re.findall(r"ALTER DEFAULT PRIVILEGES[^;]*;", code, re.I):
        assert "proprietary" not in d and "GRANT SELECT ON TABLES TO pgdt_ci_ro" in d, d
    assert "REVOKE ALL ON SCHEMA proprietary FROM pgdt_ci_ro;" in code
    assert "REVOKE ALL ON ALL TABLES IN SCHEMA proprietary FROM pgdt_ci_ro;" in code
    tail = _code(SQL)[_code(SQL).rindex("DO $$"):]
    assert "has_schema_privilege('pgdt_ci_ro', 'proprietary', 'USAGE')" in tail
    assert "pgdt_ci_ro holds a privilege on proprietary" in tail


def test_each_table_with_row_level_security_gets_a_select_policy_for_the_role_alone():
    st = _statements()
    for table, name in (("lab_data.estimation_run", "p_run_pgdt_ci_ro_read"), ("lab_data.substation_master", "p_sub_pgdt_ci_ro_read")):
        drop, create = f"DROP POLICY IF EXISTS {name} ON {table}", f"CREATE POLICY {name} ON {table} FOR SELECT TO pgdt_ci_ro USING (true)"
        assert drop in st and create in st and st.index(drop) < st.index(create)
    assert len([s for s in st if s.startswith("CREATE POLICY")]) == 2


def test_the_closing_assertions_check_the_role_on_the_server():
    tail = _code(SQL)[_code(SQL).rindex("DO $$"):]
    for asserted in ("pgdt_ci_ro has the wrong attributes", "pg_auth_members", "pgdt_ci_ro cannot read:",
                     "column privileges on metadata.raw_ingestion differ", "can read all of metadata.raw_ingestion",
                     "no default SELECT for pgdt_ci_ro on the superuser''s new tables", "on the tables pgdt_platform creates in public_data",
                     "has USAGE on schemas it does not read", "pgdt_ci_ro can write:", "can create objects in:", "pg_control_system()",
                     "SET LOCAL ROLE pgdt_ci_ro", "RESET ROLE", "reads no row of it"):
        assert asserted in tail, asserted
    for schema in SCHEMAS:
        assert f"'{schema}'" in tail
    for schema in ("archive", "dbt_dev", "dbt_prod", "digital_twin", "exp_estimation", "raw_data", "release", "staging"):
        assert f"'{schema}'" in tail, schema


def test_the_header_says_how_the_role_is_reached_and_reversed_and_names_no_secret():
    head = re.sub(r"\s*\n--\s*", " ", SQL[:SQL.index("DO $$")])                                # the header as one line of prose
    assert "PGDT_CI_RO_DSN_FILE" in head                                                         # 072 is Flyway's baseline: no runner applies it again
    assert "DROP OWNED BY pgdt_ci_ro;  DROP ROLE pgdt_ci_ro;" in head and "WHERE version = '072'" in head
    assert not re.search(r"password\s*=|PASSWORD\s+'", SQL, re.I)
