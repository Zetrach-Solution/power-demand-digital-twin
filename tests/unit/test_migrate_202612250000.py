"""migrate_202612250000 (the read layer pgdt_read may read canonical.v_champion_run, so the publication extracts build_values and station_roster_input
select their runs by champion as pgdt_ops_ro; #2101, #1101): what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests
keep the file in the form both run, keep the refusal and the preconditions first, grant SELECT on the one view to pgdt_read and to no other role,
declare the extracts' read in a view of its own that agrees with the extracts and governance/role_probes.EXTRACT_READS, and keep the closing
assertions: the view's grants, pgdt_ops_ro's read, one row per utility, and the champion runs equal to the rule the extracts carried.
"""

import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import role_probes  # noqa: E402

from dt.db.client import ESTIMATES_SCHEMA as E  # noqa: E402  (the estimates schema, named once: the naming registry retires its spelling)

ID = "202612250000"
FILE = REPO / "db" / f"migrate_{ID}_champion_extract_read.sql"
SQL = FILE.read_text(encoding="utf-8")
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI
VIEW = "canonical.v_champion_run"
PUB = REPO / "db" / "pub"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _declared(sql):
    """{relation: [extracts]} of the rows of m202612250000_extract_read."""
    code = _code(sql)
    start = code.index(f"CREATE TEMP VIEW m{ID}_extract_read (rel, extracts) AS VALUES")
    return {rel: names.split(", ") for rel, names in re.findall(r"[(]'([a-z_0-9.]+)', '([a-z_, ]+)'[)]", code[start : code.index(";", start)])}


def _readers(rel):
    """The extracts whose SQL, comments stripped, reads the relation."""
    paths = [PUB / "build_values.sql", *sorted(PUB.glob("*_input.sql"))]
    return [p.stem for p in paths if re.search(rf"\b{re.escape(rel)}\b", _code(p.read_text(encoding="utf-8")))]


def test_its_version_is_unique_and_after_every_migration_of_both_databases():
    numbers = [int(re.match(r"migrate_(?:pub_)?(\d+)_", p.name)[1]) for p in [*(REPO / "db").glob("migrate_*.sql"), *(PUB).glob("migrate_pub_*.sql")]]
    assert numbers.count(int(ID)) == 1 and max(n for n in numbers if n < int(ID)) == 202612242301


def test_the_committed_file_is_lf_names_its_reversal_and_has_its_rollback():
    assert b"\r" not in FILE.read_bytes() and "{" not in SQL
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert f"-- Reversal: REVOKE SELECT ON {VIEW} FROM pgdt_read;" in header and "#2101" in header
    rollback = _code((REPO / "db" / "rollback" / f"{ID}_champion_extract_read_before.sql").read_text(encoding="utf-8"))
    assert f"REVOKE SELECT ON {VIEW} FROM pgdt_read;" in rollback and f"WHERE version = '{ID}';" in rollback and RECORD_ID in rollback
    assert not re.search(r"\b(BEGIN|COMMIT|ROLLBACK)\s*;", _code(SQL))


def test_the_refusal_comes_first_then_the_lock_timeout_then_the_preconditions():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and RECORD_ID in code[first : first + 400]
    grant = code.index("\nGRANT ")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < code.index("CREATE TEMP VIEW") < grant
    for message in (f"{VIEW} does not exist (migrate_202612231600)", "pgdt_read has no USAGE on canonical", f"cannot grant SELECT on {VIEW}",
                    f"pgdt_read reads {VIEW} already"):
        assert code.index(message) < grant, message


def test_it_grants_select_on_the_view_to_pgdt_read_alone_and_writes_nothing():
    code = _code(SQL)
    assert re.findall(r"^\s*GRANT ([^;]*);", code, re.M) == [f"SELECT ON {VIEW} TO pgdt_read"]
    assert "champion TO" not in code
    statements = set(re.findall(r"^\s*([A-Z]+)\b", code, re.M))
    assert not statements & {"ALTER", "REVOKE", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "COPY", "COMMENT", "EXECUTE"}
    assert re.findall(r"^\s*CREATE (TEMP (?:TABLE|VIEW) \w+)", code, re.M) == [f"TEMP VIEW m{ID}_extract_read"]
    assert code.rstrip().endswith(f"DROP VIEW m{ID}_extract_read;")


def test_the_declared_read_is_what_the_extracts_read_and_what_the_probes_check():
    declared = _declared(SQL)
    assert declared == {VIEW: ["build_values", "station_roster_input"]}
    assert all(_readers(rel) == names for rel, names in declared.items())
    assert set(declared) <= set(role_probes.EXTRACT_READS)


def test_the_closing_assertions_are_there_and_follow_the_grant():
    code = _code(SQL)
    tail = code[code.index(f"GRANT SELECT ON {VIEW} TO pgdt_read;") :]
    for message in ("the view must grant SELECT alone, to pgdt_transform and pgdt_read alone", "pgdt_read cannot read what the extracts read",
                    "cannot read what the extracts read through pgdt_read", "does not hold one row per utility",
                    "the champion runs are not the published stage 2 runs"):
        assert message in tail, message
    assert "a.grantee IN ('pgdt_transform'::regrole, 'pgdt_read'::regrole) AND a.privilege_type = 'SELECT'" in tail
    assert "has_table_privilege('pgdt_ops_ro', to_regclass(rel), 'SELECT')" in tail
    assert "GROUP BY utility HAVING count(*) <> 1" in tail
    # the literal rule the extracts carried, compared both ways: its last home in db/
    rule = f"FROM {E}.estimation_run WHERE run_id LIKE 'stage2_pvaware_fy2024_%' AND is_published"
    assert tail.count(rule) == 2 and tail.count(f"EXCEPT SELECT 'champion, not published stage 2:', run_id {rule}") == 1
    assert f"EXCEPT SELECT 'published stage 2, not champion:', run_id FROM {VIEW}" in tail
