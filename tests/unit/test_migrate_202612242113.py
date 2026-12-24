"""migrate_202612242113: the retired run registration loses its last writers (#2031, decision 0082 point 2): what needs no database.

Without a database: the house shape (the refusal first, lock_timeout second, the preconditions before the revocation and the assertions after it),
that its version is the newest on main, that it revokes exactly INSERT on the two tables and USAGE on the sequence from pgdt_engine and pgdt_estimation
and grants nothing, that it writes the marker governance/role_probes.py's gate reads, and that its rollback restores what the census read.
"""

import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import role_probes  # noqa: E402

from dt.db.client import ESTIMATES_SCHEMA as S  # noqa: E402  (the estimates schema's physical name, written once)

VERSION = "202612242113"
FILE = REPO / "db" / f"migrate_{VERSION}_revoke_run_registry_appends.sql"
ROLLBACK_FILE = REPO / "db" / "rollback" / f"{VERSION}_revoke_run_registry_appends_before.sql"
SQL = FILE.read_text(encoding="utf-8")
ROLLBACK = ROLLBACK_FILE.read_text(encoding="utf-8")
TABLES = f"{S}.run_registration, {S}.run_input"
SEQ = f"{S}.run_registration_reg_id_seq"
COMMENT_019 = ("One append-only row per registration of a run: code, model and data versions (IWA-75, migrate_019). estimation_run.run_id is the "
               "published slot; this is its history.")


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _table_comment(sql):
    return re.search(rf"COMMENT ON TABLE {S}\.run_registration IS\s+'((?:[^']|'')*)';", sql).group(1)


def test_the_version_is_a_timestamp_and_the_newest_on_main():
    numbers = [int(re.match(r"migrate_(?:pub_)?(\d+)_", p.name).group(1)) for p in [*(REPO / "db").glob("migrate_*.sql"), *(REPO / "db" / "pub").glob("migrate_pub_*.sql")]]
    # a later migration's pull request bounds this to the versions below its own
    assert numbers.count(int(VERSION)) == 1 and max(n for n in numbers if n < int(VERSION)) == 202612242112
    assert "{" not in SQL and "}" not in SQL and b"\r" not in FILE.read_bytes() and b"\r" not in ROLLBACK_FILE.read_bytes()


def test_the_migration_has_the_house_shape():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == "" and "pg_control_system()" in code[first : first + 400] and "7715257019992313899" in code[first : first + 400]
    revoke = code.index("REVOKE INSERT")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < code.index("is a superuser") < code.index("pg_has_role(current_user,") < revoke
    assert revoke < code.index("COMMENT ON TABLE") < code.index("can still insert") < code.index("can still use or set")
    assert code.index("lost a read they held") < code.index("append-only triggers are missing")
    assert not re.search(r"\b(BEGIN|COMMIT|ROLLBACK)\s*;", code)                          # no transaction control (plpgsql's BEGIN has no ;)
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert "#2031" in header and "decision 0082 point 2" in header and f"db/rollback/{ROLLBACK_FILE.name}" in header


def test_it_revokes_the_two_inserts_and_the_sequence_from_the_two_roles_and_grants_nothing():
    code = _code(SQL)
    assert re.findall(r"\bREVOKE\b[^;]*;", code) == [f"REVOKE INSERT ON {TABLES} FROM %I', r);", f"REVOKE USAGE ON SEQUENCE {SEQ} FROM %I', r);"]
    assert "FOREACH r IN ARRAY ARRAY['pgdt_engine', 'pgdt_estimation'] LOOP" in code and "IF to_regrole(r) IS NOT NULL THEN" in code
    assert not re.search(r"\bGRANT\b", code) and "CASCADE" not in code
    for word in ("CREATE ROLE", "DROP", "ALTER", "TRIGGER", "DELETE", f"UPDATE {S}", "INSERT INTO", "champion"):
        assert word not in code, word
    # the assertions: no INSERT, no USAGE or UPDATE on the sequence, SELECT kept, migrate_019's four triggers in place
    assert "has_any_column_privilege(r, t, 'INSERT')" in code and "NOT has_table_privilege(r, t, 'SELECT')" in code
    assert f"has_sequence_privilege(r, '{SEQ}', 'USAGE')" in code and f"has_sequence_privilege(r, '{SEQ}', 'UPDATE')" in code
    for trigger in ("run_registration_append_only", "run_registration_no_truncate", "run_input_append_only", "run_input_no_truncate"):
        assert f"'{trigger}'" in code, trigger


def test_the_marker_is_the_comment_the_census_read_plus_one_sentence_and_the_gate_reads_it():
    marked = _table_comment(SQL)
    assert marked.startswith(COMMENT_019 + " ") and marked.count(". ") == COMMENT_019.count(". ") + 1
    assert f"migrate_{VERSION}" in marked and "migrate_" + VERSION in role_probes.GATES["registry"][1]
    assert _table_comment(ROLLBACK) == COMMENT_019


def test_the_engines_role_comment_no_longer_names_the_two_tables():
    [comment] = re.findall(r"COMMENT ON ROLE pgdt_engine IS '((?:[^']|'')*)'", SQL)
    assert "run_registration" not in comment and "run_input" not in comment and f"{S}.estimated_demand and {S}.estimation_run" in comment
    [before] = re.findall(r"COMMENT ON ROLE pgdt_engine IS '((?:[^']|'')*)'", ROLLBACK)
    migrate_080 = (REPO / "db" / "migrate_080_engine_role.sql").read_text(encoding="utf-8")
    assert f"'{before}';" in migrate_080                                                    # restored as migrate_080 wrote it


def test_the_rollback_grants_back_what_the_census_read_and_deletes_the_history_row():
    code = _code(ROLLBACK)
    assert "pg_control_system()" in code[: code.index("SET LOCAL lock_timeout")]
    assert re.findall(r"\bGRANT\b[^;]*;", code) == [f"GRANT INSERT ON {TABLES} TO %I', r);", f"GRANT USAGE ON SEQUENCE {SEQ} TO %I', r);"]
    assert "WITH GRANT OPTION" not in code and "REVOKE" not in code
    assert code.rstrip().endswith(f"DELETE FROM metadata.flyway_schema_history WHERE version = '{VERSION}';")
