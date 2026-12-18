"""migrate_202612181600 (the canonical projection's own login, pgdt_projection, holds the projection's writes, and the ingest layer loses them;
#479 slice 2, decision 0083): what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it, and the
file's closing block asserts what pgdt_projection can do. These tests keep the file in the form both run, keep the refusal and the lock timeout first,
hold the grants to the INSERT, UPDATE and DELETE targets of the two modules' own code, hold pgdt_ingest's revocations to the declared list, and keep
the closing assertions; and they tie the login to dt/db, the DAG, the decision record and the architecture model.
"""

import functools
import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
sys.path.insert(0, str(REPO / "tests" / "unit"))
import migration_engine_reads as mer  # noqa: E402
from test_migrate_080 import _python_code  # noqa: E402

from dt.db import client  # noqa: E402
from dt.db.client import ESTIMATES_SCHEMA as S  # noqa: E402  (the estimates schema's physical name, written once)

VERSION = "202612181600"
FILE = REPO / "db" / f"migrate_{VERSION}_projection_role.sql"
SQL = FILE.read_text(encoding="utf-8")
ROLE = "pgdt_projection"
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI
MODULES = ["pipelines/sync_canonical.py", "dt/validate/publish_capture.py"]
WRITES = {
    "canonical.demand": {"INSERT", "UPDATE", "DELETE"},
    "canonical.node": {"INSERT", "UPDATE"},
    "canonical.correction_log": {"INSERT"},
    "validation.station_key_map": {"INSERT"},
    f"{S}.estimation_run": {"UPDATE"},
}
REVOKED = [("canonical.demand", "INSERT", None), ("canonical.demand", "UPDATE", None), ("canonical.demand", "DELETE", None),
           ("canonical.node", "INSERT", None), ("canonical.node", "UPDATE", None),
           (f"{S}.estimation_run", "UPDATE", "t2_capture_pct"), ("validation.station_key_map", "INSERT", None)]
_WRITE = re.compile(r"\b(INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+([a-z_]+\.[a-z_]+)\b")
_GRANT = re.compile(rf"^GRANT ([A-Z, ]+?)(?: \((\w+)\))? ON (\w+\.\w+) TO {ROLE};", re.M)


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _values(view):
    """The rows of the temporary VALUES view `view`, as tuples of their single-quoted values (NULL as None)."""
    code = _code(SQL)
    start = code.index(f"CREATE TEMP VIEW {view} ")
    body = code[start: code.index(";", start)]
    return [tuple(None if v == "NULL" else v.strip("'") for v in re.findall(r"'[^']*'|NULL", row))
            for row in re.findall(r"^\s*[(](.+?)[)],?$", body, re.M)]


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []
    assert not re.search(r"^\s*(BEGIN|COMMIT|ROLLBACK)\s*;", _code(SQL), re.M | re.I)


def test_the_version_is_a_timestamp_after_slice_1_and_the_next_merging_migration():
    # Flyway runs with outOfOrder off: the version sorts after slice 1's (202612181410) and after 202612181500 (#1247, merging first)
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(int(VERSION)) == 1 and 202612181410 in numbers and int(VERSION) > 202612181500


def test_the_committed_file_is_lf_and_has_no_placeholder():
    assert b"\r" not in FILE.read_bytes()
    assert "{" not in SQL and "}" not in SQL


def test_the_refusal_comes_first_and_the_lock_timeout_second():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first: first + 400] and RECORD_ID in code[first: first + 400]
    lock = code.index("SET LOCAL lock_timeout = '10s';")
    assert first < lock < code.index("CREATE TEMP VIEW") < code.index("PostgreSQL 16 or later is needed") < code.index("CREATE ROLE")
    assert code[code.index("END $$;") + len("END $$;"): lock].strip() == ""


def test_one_login_role_with_no_password_joining_pgdt_read_alone():
    code = _code(SQL)
    assert len(re.findall(r"\bCREATE ROLE\b", code)) == 1
    assert f"CREATE ROLE {ROLE} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 2;" in code
    statements = re.sub(r"'[^']*'", "''", code)                                            # the messages say what is refused
    assert not re.search(r"\bPASSWORD\b", statements) and not re.search(r"(?<!NO)BYPASSRLS", statements)
    assert re.findall(rf"^GRANT (\w+) TO {ROLE}\b.*;$", code, re.M) == ["pgdt_read"]
    assert f"GRANT pgdt_read TO {ROLE} WITH INHERIT TRUE;" in code
    assert not re.search(r"\bGRANT\b[^;]*\bTO\s+pgdt_(ingest|transform)\b", code)          # nothing new on a layer role
    assert "ALTER ROLE" not in code and "WITH GRANT OPTION" not in _code(SQL[SQL.index("-- 3. the role"):]) and "CASCADE" not in code


def test_the_writes_are_the_codes():
    """The (relation, privilege) granted to pgdt_projection are the INSERT, UPDATE and DELETE targets of the two modules' code, docstrings and
    comments stripped: either side growing fails."""
    in_code = {}
    for path in MODULES:
        for verb, rel in _WRITE.findall(_python_code(path)):
            in_code.setdefault(rel, set()).add(verb.split()[0].upper())
    granted = {}
    for privs, _col, rel in _GRANT.findall(_code(SQL)):
        granted.setdefault(rel, set()).update(p.strip() for p in privs.split(","))
    assert in_code == WRITES
    assert granted == WRITES
    assert {(r, p) for r, p in _values("m202612181600_declared_write")} == {(r, p) for r, ps in WRITES.items() for p in ps}


def test_the_run_register_grant_is_the_capture_column_alone():
    code = _code(SQL)
    assert f"GRANT UPDATE (t2_capture_pct) ON {S}.estimation_run TO {ROLE};" in code
    assert [(p, c) for p, c, rel in _GRANT.findall(code) if rel == f"{S}.estimation_run"] == [("UPDATE", "t2_capture_pct")]
    assert re.search(rf"^CREATE POLICY p_run_pgdt_projection_update ON {S}\.estimation_run FOR UPDATE TO {ROLE} USING \(true\) WITH CHECK \(true\);$",
                     code, re.M)
    assert len(re.findall(r"^\s*CREATE POLICY", code, re.M)) == 1


def test_the_sequences_are_found_in_the_catalogue_and_granted_in_a_loop():
    code = _code(SQL)
    seqs = code[code.index("CREATE TEMP TABLE m202612181600_sequences"):]
    seqs = seqs[: seqs.index(";")]
    assert "pg_attrdef" in seqs and "pg_depend" in seqs and "deptype = 'i'" in seqs
    assert "GRANT USAGE ON SEQUENCE %s TO pgdt_projection" in code
    assert "USAGE on exactly the sequences its INSERTs use" in code


def test_the_ingest_layer_loses_the_declared_writes_and_keeps_the_audit_trail():
    assert _values("m202612181600_revoked") == REVOKED
    assert "canonical.correction_log" not in {r for r, _, _ in REVOKED}
    code = _code(SQL)
    assert "REVOKE %s%s ON TABLE %s FROM pgdt_ingest" in code
    assert len(re.findall(r"EXECUTE format\('REVOKE", code)) == 2              # the loop's, and SET on the role after the count
    assert f"DROP POLICY IF EXISTS p_run_pgdt_ingest_update ON {S}.estimation_run;" in code
    # the key map's INSERT is the superuser's grant: the superuser's step, in the header, revokes what pgdt_migrator cannot
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert "GRANT INSERT ON validation.station_key_map TO pgdt_migrator WITH GRANT OPTION;" in header
    assert "REVOKE INSERT ON validation.station_key_map FROM pgdt_ingest;" in header
    assert "left on pgdt_ingest, granted by a role" in code                     # the closing NOTICE, as migrate_082's


@functools.cache
def _module_code():
    """Every module under dt/ and pipelines/, by its repository path, docstrings and comments stripped."""
    paths = sorted([*REPO.glob("dt/**/*.py"), *REPO.glob("pipelines/**/*.py")])
    return {rel: _python_code(rel) for rel in (p.relative_to(REPO).as_posix() for p in paths)}


def _writers(pattern):
    """The modules under dt/ and pipelines/ whose code matches `pattern`."""
    return [rel for rel, code in _module_code().items() if pattern.search(code)]


def test_every_revoked_write_is_made_by_the_projection_alone():
    """What pgdt_ingest loses, no other module writes: INSERT INTO, UPDATE, DELETE FROM, TRUNCATE or COPY into canonical.demand and canonical.node
    is sync_canonical's alone, the naming bridge's INSERT likewise, and the SET of t2_capture_pct is publish_capture's alone. A loader that starts
    writing one of them fails here before it fails with permission denied on the warehouse."""
    verb = r"\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM|TRUNCATE(?:\s+TABLE)?(?:\s+ONLY)?|COPY)\s+"
    expected = {
        "canonical.demand": ["pipelines/sync_canonical.py"],
        "canonical.node": ["pipelines/sync_canonical.py"],
        "validation.station_key_map": ["pipelines/sync_canonical.py"],
    }
    revoked_rels = {rel for rel, _, col in REVOKED if col is None}
    assert revoked_rels == set(expected)
    for rel, writers in expected.items():
        schema, table = rel.split(".")
        assert _writers(re.compile(rf"{verb}{schema}\s*\.\s*{table}\b", re.I)) == writers, rel
    [(run_register, _, column)] = [r for r in REVOKED if r[2] is not None]
    assert (run_register, column) == (f"{S}.estimation_run", "t2_capture_pct")
    # SQL's SET, within one string literal (no quote or semicolon between it and the column): Python's set() and a keyword argument do not match
    assert _writers(re.compile(rf"\bSET\b[^;\"']*?\b{column}\s*=")) == ["dt/validate/publish_capture.py"]


def test_the_closing_assertions_are_there():
    code = _code(SQL)
    for message in ("pgdt_projection has the wrong attributes",                                       # (a)
                    "not pgdt_read with INHERIT alone", "inherit pgdt_projection or may SET to it",    # (b)
                    "cannot write what the projection writes", "can write more than the projection writes",
                    "is not t2_capture_pct alone",                                                     # (c)
                    "can create objects in", "holds a privilege on relations in proprietary",          # (d)
                    "pgdt_platform still writes the projection", f"can still update {S}.estimation_run.t2_capture_pct",
                    "can no longer append to canonical.correction_log",                                # (e)
                    "pgdt_platform lost reads it held",                                                # (f)
                    f"as pgdt_projection {S}.estimation_run has"):                                 # (g)
        assert message in code, message
    writable = code[code.index("CREATE TEMP VIEW m202612181600_writable"):]
    writable = writable[: writable.index(";")]
    for priv in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
        assert f"'{priv}'" in writable, priv
    assert code.index("CREATE TEMP TABLE m202612181600_platform_reads_before") < code.index("CREATE ROLE") < code.index("FROM pgdt_ingest")
    grant = code.index("GRANT pgdt_projection TO %I WITH INHERIT FALSE, SET TRUE")
    assert grant < code.index("SET LOCAL ROLE pgdt_projection;") < code.index("RESET ROLE;") < code.index("REVOKE pgdt_projection FROM %I")


def test_the_temporary_objects_are_dropped_at_the_end():
    code = _code(SQL)
    tail = code[code.rindex("DROP TABLE m202612181600_"):]
    for kind, name in re.findall(r"CREATE TEMP (TABLE|VIEW) (\w+)", code):
        assert re.search(rf"DROP {kind} [\w,\s]*\b{name}\b", tail), name


def test_the_header_carries_the_reversal_and_the_lock_note():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert "Reversal" in header and f"DROP OWNED BY {ROLE};  DROP ROLE {ROLE};" in header
    assert f"DROP POLICY p_run_pgdt_projection_update ON {S}.estimation_run;" in header
    assert "no lock longer than 10 s" in header and "Flyway runs it in one transaction" in header


def test_dt_db_takes_the_login_through_docker_exec():
    assert ROLE in client.ROLES and ROLE not in client.DSN_FILE_ROLES


def test_the_architecture_model_and_the_decision_record_name_it():
    model = yaml.safe_load((REPO / "docs" / "architecture" / "model.yaml").read_text(encoding="utf-8"))
    assert ROLE in {e["name"] for e in model["names"]["new"]}
    [record] = (REPO / "docs" / "decisions").glob("0083-*.md")
    text = record.read_text(encoding="utf-8")
    assert f"migrate_{VERSION}" in text and ROLE in text and "0065" in text
