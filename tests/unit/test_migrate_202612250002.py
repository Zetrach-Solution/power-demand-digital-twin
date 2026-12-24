"""migrate_202612250002 (the old relation of the dbt seed source_catalog is dropped in dbt_prod and dbt_dev; the seed is register_source_document,
so source_catalog names only the ingest provenance ledger metadata.source_catalog, #2138) and its rollback: what needs no database.

The database side is not run here: Flyway's apply on the warehouse of record proves it. These tests keep the file in the form Flyway runs, keep the
refusal and the preconditions before the drop, keep the drop RESTRICT and done as the schema's owner, keep the absent branch a NOTICE and no drop,
keep the ledger untouched, and keep the dbt side renamed so no run builds the old relation again.
"""

import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parents[2]

VERSION = "202612250002"
FILE = REPO / "db" / f"migrate_{VERSION}_drop_source_catalog_seed.sql"
ROLLBACK_FILE = REPO / "db" / "rollback" / f"{VERSION}_drop_source_catalog_seed_before.sql"
SQL = FILE.read_text(encoding="utf-8")
ROLLBACK = ROLLBACK_FILE.read_text(encoding="utf-8")
RECORD_ID = "7715257019992313899"
DROP = "EXECUTE format('DROP TABLE %I.source_catalog', s);"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _bare(sql):
    return re.sub(r"'(?:[^']|'')*'", "''", _code(sql))


def test_the_version_is_unique_and_comes_after_202612250001():
    # Flyway runs with outOfOrder off; one sequence spans db/ and db/pub/. 202612250001 is the version before this one on main.
    numbers = [int(re.match(r"migrate_(?:pub_)?(\d+)_", p.name)[1]) for p in [*(REPO / "db").glob("migrate_*.sql"), *(REPO / "db" / "pub").glob("migrate_pub_*.sql")]]
    assert numbers.count(int(VERSION)) == 1 and max(n for n in numbers if n < int(VERSION)) == 202612250001


def test_the_committed_files_are_lf_and_have_no_placeholder():
    for f in (FILE, ROLLBACK_FILE):
        assert b"\r" not in f.read_bytes(), f.name
    assert "{" not in SQL and "}" not in SQL


def test_the_refusal_and_the_lock_timeout_come_first_and_there_is_no_transaction_control():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and RECORD_ID in code[first : first + 400]
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < code.index(DROP)
    assert not re.search(r"\b(BEGIN|COMMIT|ROLLBACK)\s*;", code)                          # plpgsql's BEGIN has no ;


def test_both_relations_are_handled_and_an_absent_one_is_a_notice_and_no_drop():
    code = _code(SQL)
    assert "FOREACH s IN ARRAY ARRAY['dbt_prod', 'dbt_dev'] LOOP" in code
    absent = code.index("IF v IS NULL THEN")
    branch = code[absent : code.index("END IF;", absent)]
    assert "RAISE NOTICE" in branch and "CONTINUE;" in branch
    assert "RAISE EXCEPTION" not in branch and "DROP" not in branch and "DELETE" not in branch


def test_the_preconditions_come_before_the_drop():
    code = _code(SQL)
    drop = code.index(DROP)
    for precondition in ("is not a table (relkind", "depend(s) on %.source_catalog", "these routines name %.source_catalog",
                         "these policies are on %.source_catalog", "which the census of #2138 did not find", "nor may act as its owner"):
        assert code.index(precondition) < drop, precondition
    assert "p.prosrc ~* (s || '\\.source_catalog')" in code                               # a routine naming metadata.source_catalog is no reason
    assert "pg_has_role(current_user, schema_owner, 'SET')" in code
    last = code.rindex("DO $$")
    assert last > drop and "still exists" in code[last:] and "still has a row" in code[last:] and "is gone" in code[last:]   # the assertion last


def test_the_drop_is_restrict_as_the_schema_owner_and_back_and_nothing_else_changes():
    code, bare = _code(SQL), _bare(SQL)
    assert re.findall(r"\bDROP\b[^;]*;", code) == ["DROP TABLE %I.source_catalog', s);"]
    assert "CASCADE" not in code.upper()
    owner, back = code.index("EXECUTE format('SET LOCAL ROLE %I', pg_get_userbyid(schema_owner));"), code.index("EXECUTE format('SET LOCAL ROLE %I', me);")
    assert owner < code.index(DROP) < back
    assert not re.search(r"\b(DELETE|GRANT|REVOKE|ALTER|CREATE|INSERT|UPDATE|TRUNCATE|COPY|SET\s+SESSION)\b", bare)
    assert not re.search(r"\b(superuser|session_replication_role|pg_read_server_files|lo_import)\b", bare, re.I)
    assert code.count("metadata.source_catalog") == 2 and "IF to_regclass('metadata.source_catalog') IS NULL THEN" in code   # the ledger: only checked


def test_the_rollback_refuses_other_servers_and_deletes_only_flyways_history_row():
    assert f"db/rollback/{ROLLBACK_FILE.name}" in SQL[: SQL.index("-- 0. the refusal")]
    code = _code(ROLLBACK)
    assert code.index("pg_control_system()") < code.index("DELETE") and RECORD_ID in code
    assert re.findall(r"\b(?:DELETE|INSERT|CREATE|DROP|GRANT|ALTER)\b[^;]*;", _bare(ROLLBACK)) == ["DELETE FROM metadata.flyway_schema_history WHERE version = '';"]
    assert f"DELETE FROM metadata.flyway_schema_history WHERE version = '{VERSION}';" in code
    assert "Revert the pull request of #2138 first" in ROLLBACK and "from the CSV through dbt" in ROLLBACK


def test_the_dbt_side_is_renamed_so_no_run_builds_the_old_relation():
    dbt = REPO / "dbt"
    assert not [*(dbt / "seeds").glob("source_catalog.*")]
    assert (dbt / "seeds" / "register_source_document.csv").exists() and (dbt / "seeds" / "register_source_document.yml").exists()
    for f in [*dbt.glob("models/**/*.yml"), *dbt.glob("models/**/*.sql"), *dbt.glob("tests/**/*.sql"), *dbt.glob("macros/**/*.sql")]:
        assert not re.search(r"ref\(\s*['\"]source_catalog['\"]\s*\)", f.read_text(encoding="utf-8")), f.name
