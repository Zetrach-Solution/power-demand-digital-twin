"""migrate_202612242111 (the undeclared legacy view metadata.table_doc, which nothing reads, is dropped; a relation's documentation is read under one
name, the data catalogue, #2010) and its rollback: what needs no database.

The database side is not run here: Flyway's apply on the warehouse of record proves it. These tests keep the file in the form Flyway runs, keep the
refusal and the preconditions before the drop, keep the drop RESTRICT, keep the absent branch a NOTICE and no drop, and keep the definition the
migration asserts equal to the one the rollback creates again. The C43 baseline line that named the view is gone with it.
"""

import hashlib
import pathlib
import re

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]

VERSION = "202612242111"
FILE = REPO / "db" / f"migrate_{VERSION}_drop_table_doc_view.sql"
ROLLBACK_FILE = REPO / "db" / "rollback" / f"{VERSION}_drop_table_doc_view_before.sql"
SQL = FILE.read_text(encoding="utf-8")
ROLLBACK = ROLLBACK_FILE.read_text(encoding="utf-8")
RECORD_ID = "7715257019992313899"
VIEW = "metadata.table_doc"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def test_the_version_is_unique_and_comes_after_202612242110():
    # Flyway runs with outOfOrder off; one sequence spans db/ and db/pub/. #1998's 202612242110 is the version before this one on main.
    numbers = [int(re.match(r"migrate_(?:pub_)?(\d+)_", p.name)[1]) for p in [*(REPO / "db").glob("migrate_*.sql"), *(REPO / "db" / "pub").glob("migrate_pub_*.sql")]]
    assert numbers.count(int(VERSION)) == 1 and max(n for n in numbers if n < int(VERSION)) == 202612242110


def test_the_committed_files_are_lf_and_have_no_placeholder():
    for f in (FILE, ROLLBACK_FILE):
        assert b"\r" not in f.read_bytes(), f.name
    assert "{" not in SQL and "}" not in SQL


def test_the_refusal_and_the_lock_timeout_come_first_and_there_is_no_transaction_control():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and RECORD_ID in code[first : first + 400]
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < code.index("DROP VIEW")
    assert not re.search(r"\b(BEGIN|COMMIT|ROLLBACK)\s*;", code)                          # plpgsql's BEGIN has no ;


def test_an_absent_view_is_a_notice_and_no_drop():
    code = _code(SQL)
    absent = code.index("IF v IS NULL THEN")
    branch = code[absent : code.index("END IF;", absent)]
    assert "RAISE NOTICE" in branch and "RETURN;" in branch
    assert "RAISE EXCEPTION" not in branch and "DROP" not in branch and "DELETE" not in branch
    assert code.index(f"v oid := to_regclass('{VIEW}');") < absent


def test_the_preconditions_come_before_the_drop():
    code = _code(SQL)
    drop = code.index(f"DROP VIEW {VIEW};")
    for precondition in ("is not a view (relkind", "is not the one #2010 recorded", "expected information_schema.columns alone",
                         f"depend(s) on {VIEW}", f"these routines name {VIEW}", "neither owns metadata nor acts for"):
        assert code.index(precondition) < drop, precondition
    assert "pg_get_viewdef(v, true)" in code and "p.prosrc ~* 'metadata\\.table_doc'" in code
    last = code.rindex("DO $$")
    assert last > drop and "still exists" in code[last:] and "still has a row" in code[last:]   # the assertion last
    assert "metadata.table_catalog" in code[last:] and "metadata.column_catalog" in code[last:]


def test_the_drop_is_restrict_one_view_and_nothing_a_superuser_alone_may_do():
    code = _code(SQL)
    bare = re.sub(r"'(?:[^']|'')*'", "''", code)
    assert re.findall(r"\bDROP\b[^;]*;", bare) == [f"DROP VIEW {VIEW};"]
    assert "CASCADE" not in bare.upper()
    assert not re.search(r"\bDELETE\b", bare)                                              # the census found no catalogue row
    assert not re.search(r"\b(GRANT|REVOKE|ALTER|CREATE|INSERT|UPDATE|TRUNCATE|COPY|SET\s+ROLE|SET\s+SESSION)\b", bare.replace("SET LOCAL lock_timeout", ""))
    assert not re.search(r"\b(superuser|session_replication_role|pg_read_server_files|lo_import)\b", bare, re.I)


def test_the_definition_asserted_is_the_one_the_rollback_creates():
    md5 = re.search(r"md5\(pg_get_viewdef\(v, true\)\) <> '([0-9a-f]{32})'", SQL)[1]
    created = re.search(rf"CREATE VIEW {re.escape(VIEW)} AS\n(.*?;)\n", ROLLBACK, re.S)[1]
    assert hashlib.md5(created.encode("utf-8")).hexdigest() == md5
    assert md5 in ROLLBACK.split("DO $$")[0]                                              # the header names it
    assert "FROM information_schema.columns c" in created


def test_the_rollback_restores_the_view_its_owner_grants_and_comment():
    assert f"db/rollback/{ROLLBACK_FILE.name}" in SQL[: SQL.index("-- 0. the refusal")]
    code = _code(ROLLBACK)
    assert code.index("pg_control_system()") < code.index("CREATE VIEW") and RECORD_ID in code
    assert f"ALTER VIEW {VIEW} OWNER TO pgdt_migrator;" in code
    assert f"REVOKE ALL ON {VIEW} FROM PUBLIC;" in code
    assert re.findall(r"\bGRANT\b[^;']*;", code) == [f"GRANT SELECT ON {VIEW} TO pgdt_ingest, pgdt_read, student_ro;",
                                                      f"GRANT SELECT, INSERT, UPDATE, DELETE ON {VIEW} TO researcher_rw, pi_admin;"]
    assert f"EXECUTE 'GRANT SELECT ON {VIEW} TO mcp_claude'" in code and "to_regrole('mcp_claude') IS NOT NULL" in code
    for login in ("pgdt_platform", "pgdt_ci_ro", "postgres"):                            # migrate_078 maps the logins; the owner is pgdt_migrator
        assert not re.search(rf"\b{login}\b", code), login
    assert f"COMMENT ON VIEW {VIEW} IS" in code and "COMMENT ON COLUMN" not in code
    assert ROLLBACK.isascii()                                                              # the recorded comment is spelled in Unicode escapes
    escaped = re.search(rf"COMMENT ON VIEW {re.escape(VIEW)} IS\n  E'((?:[^']|'')*)';\n", ROLLBACK)[1]
    value = re.sub(r"\\u([0-9A-F]{4})", lambda m: chr(int(m[1], 16)), escaped.replace("''", "'")).replace("\\n", "\n")
    assert hashlib.md5(value.encode("utf-8")).hexdigest() == "cea018af37df17b3ec8a025051b88286"
    assert "INSERT INTO metadata" not in code                                              # the census found no catalogue row
    assert f"DELETE FROM metadata.flyway_schema_history WHERE version = '{VERSION}';" in code
    assert "Revert the pull request of #2010 first" in ROLLBACK


def test_the_c43_baseline_no_longer_names_the_view():
    project = yaml.safe_load((REPO / "dbt" / "dbt_project.yml").read_text(encoding="utf-8"))
    assert "table_doc" not in project["vars"]["c43_undeclared_baseline"]["warehouse"]["metadata"]
