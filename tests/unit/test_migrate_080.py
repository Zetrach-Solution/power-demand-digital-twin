"""migrate_080 (the login role pgdt_engine, which the published estimate runs as; decision 0065 point 1 as 0075 amends it, V9 slice 2): what needs no
database.

The database side is not run here: applying the file on the warehouse of record proves it, and its closing block holds what pgdt_engine can read, use
and write to the lists the file declares, and counts the two row-secured tables as the role. These tests keep the committed file in the form Flyway
and the rehearsal run, keep the refusal and the lock timeout first, hold the role's attributes and its lack of any membership, the four writes, the
four all-rows policies and the closing assertions, and hold the read list to the SQL of the estimate's own modules.
"""

import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

from dt.db.client import ESTIMATES_SCHEMA as S  # noqa: E402  (the estimates schema's physical name, written once)

FILE = REPO / "db" / "migrate_080_engine_role.sql"
SQL = FILE.read_text(encoding="utf-8")
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI (dbt/dbt_project.yml pinned_system_identifier)
WINDOWS_ID = "7652183840304943142"         # the retired Windows server: no new migration is pinned to it
WRITES = {
    f"{S}.estimated_demand": {"DELETE", "INSERT"},
    f"{S}.estimation_run": {"INSERT", "UPDATE"},
    f"{S}.run_registration": {"INSERT"},
    f"{S}.run_input": {"INSERT"},
}
POLICIES = [
    ("p_run_pgdt_engine_read", "estimation_run", "SELECT", "USING (true)"),
    ("p_run_pgdt_engine_insert", "estimation_run", "INSERT", "WITH CHECK (true)"),
    ("p_run_pgdt_engine_update", "estimation_run", "UPDATE", "USING (true) WITH CHECK (true)"),
    ("p_sub_pgdt_engine_read", "substation_master", "SELECT", "USING (true)"),
]
# The estimate's modules: persist, what it imports, and the engine the registry loads (conf/model/engines/national_estimate.yaml).
CLOSURE = [
    "pipelines/persist_stage2_fy2024.py",
    "dt/engine/estimate/v6_5/engine.py",
]
# Granted for the run registration, which retired with decision 0082 point 2 (#1241): the estimate's run is an MLflow run, and persist reads
# and writes none of them. The grants stay until the migration that revokes them (the follow-up the pull request of #1241 names).
RETIRED = {f"{S}.run_registration", f"{S}.run_input", f"{S}.latest_ingestion", f"{S}.champion"}
_REL = re.compile(rf"\b((?:{S}|public_data|canonical|metadata|validation|grid|proprietary)\.[a-z_][a-z0-9_]*)\b")


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _number(p):
    return int(re.match(r"migrate_(\d+)_", p.name).group(1))


def _values(view):
    """The first single-quoted value of each row of the temporary VALUES view `view`, in the file's order."""
    code = _code(SQL)
    start = code.index(f"CREATE TEMP VIEW {view} ")
    return re.findall(r"[(]'([a-z_0-9.]+)'", code[start : code.index(";", start)])


def _python_code(path):
    """A module's source without its docstrings and comments: the relations a docstring names are not read."""
    import ast
    import io
    import tokenize

    src = (REPO / path).read_text(encoding="utf-8")
    docs = set()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and ast.get_docstring(node, clean=False):
            docs.add(node.body[0].value.lineno)
    out = []
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        if tok.type == tokenize.COMMENT or (tok.type == tokenize.STRING and tok.start[0] in docs):
            continue
        out.append(tok.string)
    return " ".join(out)


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []


def test_no_other_file_claims_the_number_and_it_follows_079():
    numbers = [_number(p) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(80) == 1 and 79 in numbers


def test_the_committed_file_is_lf_and_has_no_placeholder():
    assert b"\r" not in FILE.read_bytes()
    assert "{" not in SQL and "}" not in SQL


def test_the_first_statement_refuses_any_server_but_the_warehouse_of_record():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and "RAISE EXCEPTION" in code[first : first + 700]
    assert RECORD_ID in code[first : first + 400] and WINDOWS_ID not in SQL
    lock = code.index("SET LOCAL lock_timeout = '10s';")
    preconditions = code.index("PostgreSQL 16 or later is needed")
    assert first < lock < preconditions < code.index("CREATE ROLE")
    for relation in WRITES:
        assert f"'{relation}'" in code[preconditions : code.index("CREATE ROLE")], relation
    assert "row security is on for" in code[: code.index("CREATE ROLE")]


def test_the_role_logs_in_holds_no_attribute_and_joins_no_role():
    code = _code(SQL)
    assert ("CREATE ROLE pgdt_engine LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 2;"
            in code)
    assert "COMMENT ON ROLE pgdt_engine IS" in code
    assert not re.search(r"\bPASSWORD\b", code)                                                # no password: the Lead sets one
    assert not re.search(r"\bGRANT\s+\w+\s+TO\s+pgdt_engine\b", code)                          # a member of no role
    assert "pgdt_engine is a member of a role" in code and "pgdt_engine has the wrong attributes" in code
    assert "ALTER ROLE" not in code


def test_it_grants_exactly_the_four_writes_and_the_one_sequence():
    code = _code(SQL)
    granted = {}
    for privs, rel in re.findall(r"^\s*GRANT ([A-Z, ]+) ON (\w+\.\w+) TO pgdt_engine;", code, re.M):
        for p in privs.split(","):
            if p.strip() != "SELECT":
                granted.setdefault(rel, set()).add(p.strip())
    assert granted == WRITES
    assert re.findall(r"^\s*GRANT USAGE ON SEQUENCE (\S+) TO pgdt_engine;", code, re.M) == [f"{S}.run_registration_reg_id_seq"]
    assert sorted(re.findall(rf"[(]'({S}\.\w+)', '(\w+)'[)]", code[code.index("m080_declared_write"):code.index("m080_readable")])) == sorted(
        (rel, p) for rel, ps in WRITES.items() for p in ps)


def test_no_create_no_comment_on_a_table_and_no_reassign():
    code = _code(SQL)
    assert not re.search(r"\bGRANT\s+[A-Z, ]*\bCREATE\b", code)
    assert not re.search(r"\bGRANT\s+ALL\b", code)
    assert "COMMENT ON TABLE" not in code and "COMMENT ON COLUMN" not in code and "REASSIGN" not in code
    assert "CREATE TABLE" not in code and "WITH GRANT OPTION" not in code and "CASCADE" not in code
    assert "pgdt_engine can create objects in" in code


def test_the_four_policies_are_all_rows_and_no_other_is_made():
    code = _code(SQL)
    made = re.findall(rf"^\s*CREATE POLICY (\w+) ON {S}\.(\w+) FOR (\w+) TO pgdt_engine (.+);$", code, re.M)
    assert made == POLICIES
    assert len(re.findall(r"^\s*CREATE POLICY", code, re.M)) == 4
    for name, table, _, _ in POLICIES:
        assert f"DROP POLICY IF EXISTS {name} ON {S}.{table};" in code
        assert f"'{name}'" in code[code.index("these policies are missing") - 1200:], name


def test_the_read_list_is_the_estimates_and_names_the_module_that_reads_each():
    declared = _values("m080_declared_select")
    assert len(declared) == len(set(declared))
    granted = re.findall(r"^GRANT SELECT ON (\w+\.\w+) TO pgdt_engine;\s+-- (.+)$", SQL, re.M)
    assert [rel for rel, _ in granted] == declared
    for rel, why in granted:
        assert re.search(r"\b(pipelines|dt)/[\w/]+\.py\b", why), rel
    read = set()
    for path in CLOSURE:
        read |= set(_REL.findall(_python_code(path)))
    read -= {"exp_estimation.estimated_demand"}                       # the trial table: a trial is the research role's, by hand
    assert not read & RETIRED and read | RETIRED == set(declared)
    assert not [r for r in declared if r.startswith(("validation.", "metadata.", "proprietary.", "grid."))]
    assert _values("m080_declared_usage") == ["canonical", S, "public_data"]
    assert sorted({r.split(".")[0] for r in declared}) == _values("m080_declared_usage")
    assert re.search(rf"^GRANT USAGE ON SCHEMA canonical, {S}, public_data TO pgdt_engine;$", SQL, re.M)


def test_the_closing_assertions_are_there():
    code = _code(SQL)
    for message in ("cannot write what the estimate writes", "can write more than the estimate writes",
                    f"cannot use {S}.run_registration_reg_id_seq", "can use or set sequences beyond",
                    "cannot read relations the estimate reads", "can read relations the estimate does not read",
                    "cannot use schemas the estimate reads", "can use schemas the estimate does not read",
                    "holds a privilege on the schema proprietary", "holds a privilege on relations in proprietary",
                    "policies are missing or not all-rows",
                    f"as pgdt_engine {S}.substation_master has", f"as pgdt_engine {S}.estimation_run has"):
        assert message in code, message
    writable = code[code.index("CREATE TEMP VIEW m080_writable"):]
    writable = writable[: writable.index(";")]
    for priv in ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "TRIGGER", "REFERENCES"):
        assert f"'{priv}'" in writable, priv
    assert code.index("SET LOCAL ROLE pgdt_engine;") < code.index("RESET ROLE;")
    grant = code.index("GRANT pgdt_engine TO %I WITH INHERIT FALSE, SET TRUE")
    assert grant < code.index("SET LOCAL ROLE pgdt_engine;") < code.index("REVOKE pgdt_engine FROM %I")   # SET on the role for the count alone


def test_the_header_carries_the_reversal_and_the_lock_note():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert "Reversal" in header and "DROP OWNED BY pgdt_engine;  DROP ROLE pgdt_engine;" in header
    for name, table, _, _ in POLICIES:
        assert f"DROP POLICY {name} ON {S}.{table};" in header, name
    assert "no lock longer than 10 s" in header and "Flyway runs it in one transaction" in header


def test_the_temporary_objects_are_dropped_at_the_end():
    code = _code(SQL)
    made = re.findall(r"CREATE TEMP (TABLE|VIEW) (\w+)", code)
    tail = code[code.index("DROP VIEW m080_"):]
    for kind, name in made:
        assert re.search(rf"DROP {kind} [\w,\s]*\b{name}\b", tail), name


def test_the_estimate_no_longer_runs_ddl():
    persist = (REPO / "pipelines" / "persist_stage2_fy2024.py").read_text(encoding="utf-8")
    assert "migrate_008" not in persist and "[DDL]" not in persist
