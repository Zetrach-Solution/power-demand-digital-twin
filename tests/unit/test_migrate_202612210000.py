"""migrate_202612210000 (the NDA tier's group role proprietary_ro retires; #728, #1122 B1): what needs no database.

The database side is not run here: the superuser's rehearsal on the warehouse of record, in a rolled-back psql -1 transaction, proves it, and the
file's own assertions hold its ending. These tests keep the file in the form Flyway and the superuser's psql -1 both run, keep the refusal and the
transaction check first, hold it to the one role it retires, with no CASCADE and no other role dropped, keep the non-superuser's run free of any
change, and keep the header's superuser command line and its one-line reversal.
"""

import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

VERSION = "202612210000"
FILE = REPO / "db" / f"migrate_{VERSION}_retire_proprietary_ro.sql"
SQL = FILE.read_text(encoding="utf-8")
ROLE = "proprietary_ro"
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI (dbt/dbt_project.yml pinned_system_identifier)
COMMAND = f"DT_DB_SUPERUSER=1, psql -1 -v ON_ERROR_STOP=1 -f db/migrate_{VERSION}_retire_proprietary_ro.sql"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _header():
    return SQL[: SQL.index("-- 0. the refusal")]


def _retirement():
    """The body of step 3, the only block that changes anything."""
    code = _code(SQL)
    start = code.index("SELECT * INTO s FROM m202612210000_state;")
    return code[start: code.index("END $$;", start)]


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []
    assert not re.search(r"^\s*(BEGIN|COMMIT|ROLLBACK)\s*;", _code(SQL), re.M | re.I)


def test_the_version_is_a_timestamp_and_the_newest_on_main():
    # Flyway runs with outOfOrder off: the version sorts after every file already on main
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    # a later migration's pull request changes max(numbers) here to the greatest version below its own.
    assert numbers.count(int(VERSION)) == 1 and int(VERSION) == max(n for n in numbers if n < 202612211200)


def test_the_committed_file_is_lf_and_has_no_placeholder():
    assert b"\r" not in FILE.read_bytes()
    assert "{" not in SQL and "}" not in SQL


def test_the_refusal_comes_first_then_the_lock_timeout_and_the_transaction_check_before_any_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first: first + 400] and RECORD_ID in code[first: first + 400]
    lock = code.index("SET LOCAL lock_timeout = '10s';")
    one_txn = code.index("IF now() = statement_timestamp() THEN")
    snapshot = code.index("CREATE TEMP TABLE m202612210000_state AS")
    first_change = code.index("EXECUTE format('REVOKE")
    assert first < lock < one_txn < snapshot < first_change
    assert code[code.index("END $$;") + len("END $$;"): lock].strip() == ""
    assert "run it with psql -1" in code[one_txn: one_txn + 300]


def test_the_only_role_it_names_is_proprietary_ro():
    code = _code(SQL)
    assert set(re.findall(r"to_regrole\('(\w+)'\)", code)) == {ROLE}
    named = re.findall(r"\b(?:DROP\s+OWNED\s+BY|DROP\s+ROLE|CREATE\s+ROLE|ALTER\s+ROLE)\s+(\w+)", code)
    assert named == [ROLE, ROLE]
    for other in ("pgdt_", "dbt_runner", "dbt_dev_runner", "student_ro", "researcher_rw", "pi_admin", "demo_student", "mcp_agent", "mcp_claude",
                  "postgres"):
        assert other not in code, other


def test_no_cascade_and_no_other_role_dropped_created_or_altered():
    code = _code(SQL)
    assert "CASCADE" not in code.upper()
    assert re.findall(r"\bDROP\s+ROLE\b[^;]*;", code) == [f"DROP ROLE {ROLE};"]
    assert re.findall(r"\bDROP\s+OWNED\b[^;]*;", code) == [f"DROP OWNED BY {ROLE};"]
    for verb in ("CREATE ROLE", "ALTER ROLE", "REASSIGN", "OWNER TO", "SET ROLE", "POLICY", "GRANT ALL", "ALTER DEFAULT PRIVILEGES"):
        assert verb not in code, verb
    assert not re.search(r"\bGRANT\s+\w+\s+TO\b", code)                         # no membership is granted
    # the revocations are the role's own memberships: in it, of it, or granted by it
    revoke = code[code.index("FOR m IN SELECT a.roleid::regrole::text"):]
    assert ("WHERE a.roleid = to_regrole('proprietary_ro') OR a.member = to_regrole('proprietary_ro') OR a.grantor = to_regrole('proprietary_ro')"
            in revoke[: revoke.index("LOOP")])
    assert re.findall(r"EXECUTE format\('(\w+)", code) == ["REVOKE"]


def test_the_retirement_lists_first_and_runs_in_the_order_revoke_drop_owned_drop_role():
    code = _code(SQL)
    for source in ("FROM pg_auth_members m JOIN pg_roles a ON a.oid = m.member WHERE m.roleid = r",
                   "FROM pg_auth_members m WHERE m.member = r", "FROM pg_shdepend d"):
        assert source in code, source
    assert "pg_describe_object(d.classid, d.objid, d.objsubid)" in code
    body = _retirement()
    listing = body.index("RAISE NOTICE 'migrate_202612210000: proprietary_ro exists; found: %'")
    revoke = body.index("EXECUTE format('REVOKE %I FROM %I GRANTED BY %I'")
    assert listing < revoke < body.index(f"DROP OWNED BY {ROLE};") < body.index(f"DROP ROLE {ROLE};")


def test_a_run_by_a_role_that_is_no_superuser_changes_nothing_and_names_the_superuser_step():
    body = _retirement()
    guard = body.index("IF NOT s.as_superuser THEN")
    before = body[:guard]
    assert "EXECUTE" not in before and "DROP" not in before                    # nothing changes before the guard
    assert body[guard: body.index("END IF;", guard)].split() == ["IF", "NOT", "s.as_superuser", "THEN", "RETURN;"]
    code = _code(SQL)
    closing = SQL[SQL.index("-- 5. the closing message"):]
    closing = closing[: closing.index("END $$;")]
    assert "RAISE NOTICE" in closing and COMMAND in closing and "RAISE EXCEPTION" not in closing
    assert "(SELECT r.rolsuper FROM pg_roles r WHERE r.rolname = current_user) AS as_superuser" in code


def test_the_superuser_stops_on_a_login_member_an_owned_object_or_another_database():
    code = _code(SQL)
    assert "a.rolcanlogin\n" in code                                              # a login member blocks
    assert "d.deptype NOT IN ('a', 'i')" in code                                  # an owned object or policy here blocks; a privilege goes
    assert "'elsewhere'" in code and "d.dbid <> (SELECT oid FROM pg_database WHERE datname = current_database())" in code
    body = _retirement()
    stop = body.index("RAISE EXCEPTION 'migrate_202612210000: proprietary_ro is not retired, and nothing changed")
    assert body.index("IF NOT s.as_superuser THEN") < stop < body.index("EXECUTE format('REVOKE")


def test_the_assertions_end_it_and_a_second_run_is_a_no_op():
    code = _code(SQL)
    assertions = code[code.index("IF s.as_superuser AND to_regrole('proprietary_ro') IS NOT NULL THEN"):]
    assert "the superuser''s run left proprietary_ro in place" in assertions
    assert "no superuser, changed proprietary_ro" in assertions
    assert code.index("DROP ROLE proprietary_ro;") < code.index("IF s.as_superuser AND to_regrole('proprietary_ro') IS NOT NULL THEN")
    # no role: the listing returns at once and the retirement says so and returns
    assert "IF r IS NULL THEN\n    RETURN;" in code
    assert "IF NOT s.existed THEN\n    RAISE NOTICE 'migrate_202612210000: proprietary_ro does not exist on this cluster; nothing to do';\n    RETURN;" in code


def test_the_header_holds_the_superuser_command_line_and_a_one_line_reversal():
    header = _header()
    assert COMMAND in header
    reversal = [line for line in header.splitlines() if line.startswith("-- Reversal")]
    assert len(reversal) == 1 and "CREATE ROLE proprietary_ro NOLOGIN;" in reversal[0]
    for ref in ("#728", "#1122", "decision 0064", "decision 0020", "pgdt_migrator"):
        assert ref in header, ref


def test_the_temporary_objects_are_dropped_at_the_end():
    code = _code(SQL)
    made = re.findall(r"CREATE TEMP (TABLE|VIEW) (\w+)", code)
    tail = code[code.index("DROP TABLE m202612210000_"):]
    for kind, name in made:
        assert re.search(rf"DROP {kind} [\w, ]*\b{name}\b", tail), name


def test_main_names_the_role_only_in_this_migration_its_test_history_and_migrate_016():
    # history: docs/changelog/ and the fragments of changelog.d/ that become it at the next release
    allowed = {FILE, pathlib.Path(__file__).resolve(), REPO / "db" / "migrate_016_service_read_role.sql",
               *(REPO / "changelog.d").rglob("*.md")}
    found = set()
    for folder in ("db", "dt", "governance", "orchestration", "conf", "dbt", "tests", "docs", "changelog.d", "pipelines"):
        root = REPO / folder
        if not root.exists():
            continue
        for path in root.rglob("*"):
            if not path.is_file() or path.suffix not in {".sql", ".py", ".md", ".yml", ".yaml", ".toml", ".sh", ".json"}:
                continue
            if any(part in {"dbt_packages", ".venv", "node_modules", "target", "archive"} for part in path.parts):
                continue
            if REPO / "docs" / "changelog" in path.parents:
                continue
            if ROLE in path.read_text(encoding="utf-8", errors="ignore"):
                found.add(path)
    for top in REPO.glob("*.md"):
        if ROLE in top.read_text(encoding="utf-8", errors="ignore"):
            found.add(top)
    assert found <= allowed, sorted(str(p.relative_to(REPO)) for p in found - allowed)
