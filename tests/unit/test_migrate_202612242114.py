"""migrate_202612242114: pgdt_ingest keeps USAGE only on the sequences its own inserts draw from (#2058, #479, decision 0065): what needs no database.

Without a database: the house shape (the refusal first, lock_timeout second, the preconditions before the revocation and the assertions after it),
that its version is the newest on main, that it derives the keep set and the revoke set from the catalogue and types no sequence list, that it revokes
only USAGE or UPDATE on a sequence from pgdt_ingest and grants nothing, that it writes the marker governance/role_probes.py's gate reads, and that its
rollback restores what the census read.
"""

import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import role_probes  # noqa: E402

from dt.db.client import ESTIMATES_SCHEMA as S  # noqa: E402  (the estimates schema's physical name, written once)

VERSION = "202612242114"
FILE = REPO / "db" / f"migrate_{VERSION}_ingest_sequence_usage.sql"
ROLLBACK_FILE = REPO / "db" / "rollback" / f"{VERSION}_ingest_sequence_usage_before.sql"
SQL = FILE.read_text(encoding="utf-8")
ROLLBACK = ROLLBACK_FILE.read_text(encoding="utf-8")
SEQ = f"{S}.run_registration_reg_id_seq"
SCHEMAS = f"('canonical', '{S}', 'public_data', 'metadata', 'raw_data', 'validation')"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def test_the_version_is_a_timestamp_and_the_newest_on_main():
    numbers = [int(re.match(r"migrate_(?:pub_)?(\d+)_", p.name).group(1)) for p in [*(REPO / "db").glob("migrate_*.sql"), *(REPO / "db" / "pub").glob("migrate_pub_*.sql")]]
    # a later migration's pull request bounds this to the versions below its own
    assert numbers.count(int(VERSION)) == 1 and max(n for n in numbers if n < int(VERSION)) == 202612242113
    assert "{" not in SQL and "}" not in SQL and b"\r" not in FILE.read_bytes() and b"\r" not in ROLLBACK_FILE.read_bytes()


def test_the_migration_has_the_house_shape():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == "" and "pg_control_system()" in code[first : first + 400] and "7715257019992313899" in code[first : first + 400]
    revoke = code.index("REVOKE %s ON SEQUENCE")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < code.index("is a superuser") < code.index("to_regrole('pgdt_ingest') IS NULL") < revoke
    assert code.index("pg_has_role(current_user, (SELECT c.relowner") < code.index("CREATE TEMP TABLE m202612242114_keep") < revoke
    assert code.index("CREATE TEMP TABLE m202612242114_before") < revoke < code.index("COMMENT ON SEQUENCE") < code.index("can still use or set")
    assert code.index("lost a privilege outside the revoke set") < code.index("gained a privilege") < code.index("left on pgdt_ingest")
    assert not re.search(r"\b(BEGIN|COMMIT|ROLLBACK)\s*;", code)                          # no transaction control (plpgsql's BEGIN has no ;)
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert "#2058" in header and "decision 0065" in header and f"db/rollback/{ROLLBACK_FILE.name}" in header


def test_the_two_sets_come_from_the_catalogue_and_no_sequence_is_typed():
    code = _code(SQL)
    keep = code[code.index("CREATE TEMP TABLE m202612242114_keep") : code.index("CREATE TEMP TABLE m202612242114_revoke")]
    assert "has_any_column_privilege('pgdt_ingest', c.oid, 'INSERT')" in keep and "c.relkind IN ('r', 'p')" in keep
    assert "d.classid = 'pg_attrdef'::regclass" in keep and "d.deptype = 'i'" in keep                     # a column default, or an identity
    revoke = code[code.index("CREATE TEMP TABLE m202612242114_revoke") : code.index("CREATE TEMP VIEW")]
    assert f"n.nspname IN {SCHEMAS}" in revoke and "aclexplode(c.relacl)" in revoke and "x.grantee = to_regrole('pgdt_ingest')" in revoke
    assert "x.privilege_type IN ('USAGE', 'UPDATE')" in revoke and "NOT IN (SELECT oid FROM m202612242114_keep)" in revoke
    assert "pg_has_role(current_user, x.grantor, 'USAGE')" in revoke
    assert re.findall(r"\b[a-z_]+\.[a-z_]+_seq\b", code) == [SEQ, SEQ, SEQ, SEQ]   # the retired one, by its precondition and marker alone


def test_it_revokes_only_sequence_usage_from_pgdt_ingest_as_the_grantor_and_grants_nothing():
    code = _code(SQL)
    assert re.findall(r"\bREVOKE\b[^;]*;", code) == ["REVOKE %s ON SEQUENCE %s FROM pgdt_ingest', g.priv, g.seq);"]
    assert "WHERE movable" in code and "EXECUTE format('SET LOCAL ROLE %I', g.grantor);" in code and "EXECUTE format('SET LOCAL ROLE %I', me);" in code
    assert not re.search(r"\bGRANT\b", code) and "CASCADE" not in code
    for word in ("CREATE ROLE", "ALTER", "TRIGGER ", "DELETE FROM", "INSERT INTO", f"UPDATE {S}", "pgdt_platform", "pgdt_projection", "pgdt_engine",
                 "nextval", "setval", "currval"):
        assert word not in code, word


def test_the_assertions_compare_the_snapshots_and_leave_only_the_noticed_leftovers():
    code = _code(SQL)
    held = code[code.index("CREATE TEMP VIEW m202612242114_held") : code.index("CREATE TEMP TABLE m202612242114_before")]
    assert "has_sequence_privilege('pgdt_ingest', c.oid, 'SELECT')" in held and "'KEEP USAGE'" in held
    for priv in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"):
        assert f"'{priv}'" in held, priv
    assert "SELECT * FROM m202612242114_before EXCEPT SELECT * FROM m202612242114_held" in code
    assert "SELECT * FROM m202612242114_held EXCEPT SELECT * FROM m202612242114_before" in code
    assert "c.oid NOT IN (SELECT oid FROM m202612242114_revoke WHERE NOT movable)" in code
    assert "has_sequence_privilege('pgdt_ingest', c.oid, 'USAGE') OR has_sequence_privilege('pgdt_ingest', c.oid, 'UPDATE')" in code
    assert "RAISE NOTICE 'migrate_202612242114: revoked from pgdt_ingest" in code and "RAISE NOTICE 'migrate_202612242114: left on pgdt_ingest" in code


def test_the_marker_is_one_sentence_naming_the_migration_and_the_gate_reads_it():
    [marked] = re.findall(rf"COMMENT ON SEQUENCE {SEQ} IS\s+'((?:[^']|'')*)';", SQL)
    assert f"migrate_{VERSION}" in marked and marked.count(". ") == 0 and marked.endswith(".")   # the census read no comment: the marker alone
    assert f"'migrate_{VERSION}'" in role_probes.GATES["ingest_sequences"][1] and "'run_registration_reg_id_seq'" in role_probes.GATES["ingest_sequences"][1]
    assert f"COMMENT ON SEQUENCE {SEQ} IS NULL;" in ROLLBACK


def test_the_rollback_grants_back_the_census_list_and_deletes_the_history_row():
    code = _code(ROLLBACK)
    assert "pg_control_system()" in code[: code.index("SET LOCAL lock_timeout")]
    assert re.findall(r"\bGRANT\b[^;]*;", code) == ["GRANT USAGE ON SEQUENCE %s TO pgdt_ingest', s);"]
    listed = re.findall(r"'([a-z_]+\.[a-z_]+_seq)'", code)
    assert len(listed) == len(set(listed)) == 10 and SEQ not in listed and "ALL SEQUENCES" not in code
    assert "WITH GRANT OPTION" not in code and "REVOKE" not in code and "IF to_regclass(s) IS NOT NULL THEN" in code
    assert code.rstrip().endswith(f"DELETE FROM metadata.flyway_schema_history WHERE version = '{VERSION}';")
