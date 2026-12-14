"""migrate_074 (the partitions of public_data.flow_measured, declared in a migration and not by the flow loader): what needs no database.

The database side is not run here: applying the file on pgdt-db proves it. These tests keep the refusal, the lock timeout before the first DDL, the absence of transaction control,
the utility codes and years tied to migrate_008 and to flow_reload.LEAF_YEARS, and every CREATE guarded by to_regclass, with no DROP and no DETACH.
"""

import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

FILE = REPO / "db" / "migrate_074_flow_measured_partitions.sql"
SQL = FILE.read_text(encoding="utf-8")
M008 = (REPO / "db" / "migrate_008_year_agnostic_demand.sql").read_text(encoding="utf-8")
LOADER = (REPO / "dt" / "ingest" / "flow_reload.py").read_text(encoding="utf-8")
RECORD_ID ="7715257019992313899"
WINDOWS_ID = "7652183840304943142"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _utilities(sql):
    return re.findall(r"FOREACH u IN ARRAY ARRAY\[([^\]]*)\]", _code(sql))


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one_with_its_ledger_row():
    assert mer.refusals(SQL) == []


def test_no_other_file_claims_the_number_and_the_file_is_lf_without_placeholder():
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(74) == 1
    assert b"\r" not in FILE.read_bytes().replace(b"\r\n", b"\n")
    assert "{" not in SQL and "}" not in SQL


def test_the_first_statement_refuses_any_server_but_the_warehouse_of_record_and_the_lock_timeout_precedes_the_first_ddl():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and "RAISE EXCEPTION" in code[first : first + 700]
    assert RECORD_ID in code[first : first + 400] and WINDOWS_ID not in SQL
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < code.index("CREATE TABLE")


def test_there_is_no_transaction_control():
    # the DO blocks' own BEGIN (no semicolon) is not transaction control
    assert not re.search(r"\b(BEGIN\s*;|COMMIT|ROLLBACK|SAVEPOINT|START\s+TRANSACTION)\b", _code(SQL), re.I)


def test_the_precondition_comes_before_the_first_create():
    code = _code(SQL)
    assert code.index("public_data.flow_measured does not exist") < code.index("CREATE TABLE")
    assert "partstrat = 'l'" in code


def test_the_utility_codes_are_migrate_008s_and_the_years_are_the_loaders():
    mine, theirs = _utilities(SQL), _utilities(M008)
    assert len(theirs) == 1 and len(mine) == 2                         # the creating loop and the asserting loop
    assert mine[0] == mine[1] == theirs[0]
    assert len(re.findall(r"'[A-Z]+'", theirs[0])) == 10
    ranges = re.findall(r"FOR y IN (\d+)\.\.(\d+) LOOP", _code(SQL))
    # LEAF_YEARS is read from the loader's source, so this file imports no ingest code
    declared = re.search(r"^LEAF_YEARS = tuple\(range\((\d+), (\d+)\)\)$", LOADER, re.M)
    first, stop = int(declared.group(1)), int(declared.group(2))
    assert ranges == [(str(first), str(stop - 1))] * 2


def test_every_create_is_guarded_by_to_regclass_and_nothing_is_dropped_or_detached():
    code = _code(SQL)
    creates = [m.start() for m in re.finditer(r"CREATE TABLE", code)]
    assert len(creates) == 3
    for pos in creates:
        guard = code.rfind("IS NULL THEN", 0, pos)       # the nearest to_regclass(...) IS NULL guard; the IFs after it are closed before the CREATE
        assert guard != -1 and "to_regclass(" in code[code.rfind("IF", 0, guard) : guard]
        between = code[guard + len("IS NULL THEN") : pos]
        assert len(re.findall(r"\bEND IF\b", between)) == len(re.findall(r"\bIF\b", between)) - len(re.findall(r"\bEND IF\b", between))
    assert not re.search(r"\b(DROP|DETACH|TRUNCATE|DELETE|UPDATE|INSERT|ALTER|GRANT|REVOKE)\b", code)


def test_a_year_leaf_is_refused_under_a_rest_that_holds_rows_of_the_year_and_the_count_is_given():
    code = _code(SQL)
    check = code.index("holds % rows of fiscal year")
    assert code.index("_rest WHERE fiscal_year") < check < code.index("CREATE TABLE public_data.flow_measured_%s_fy%s")


def test_the_closing_assertions_check_parent_and_bound_of_every_relation():
    code = _code(SQL)
    tail = code[code.rindex("DO $$") :]
    assert tail.count("pg_get_expr(c.relpartbound, c.oid)") == 3
    for bound in ("FOR VALUES IN (%L)", "FOR VALUES FROM (%s) TO (%s)", "'DEFAULT'"):
        assert bound in tail
    assert tail.count("i.inhparent") == 3 and "RANGE (fiscal_year)" in tail
