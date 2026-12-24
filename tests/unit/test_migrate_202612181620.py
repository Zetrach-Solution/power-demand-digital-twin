"""migrate_202612181620 (the read layer's docker exec login, pgdt_ops_ro, for the production jobs that only read and the publication extracts;
#479 slice 3, decision 0065 point 3): what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it, and the
file's closing block asserts what pgdt_ops_ro can do. These tests keep the file in the form both run, keep the refusal and the lock timeout first,
hold the login to one membership and no grant of its own, hold what it may add to pgdt_read to the relations the extracts read, and keep the
closing assertions; and they tie the login to dt/db, the role probes and the architecture model.
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
sys.path.insert(0, str(REPO / "tests" / "unit"))
import role_probes  # noqa: E402
from test_migrate_080 import _REL  # noqa: E402

from dt.db import client  # noqa: E402
from dt.db.client import ESTIMATES_SCHEMA as S  # noqa: E402  (the estimates schema's physical name, written once)

VERSION = "202612181620"
FILE = REPO / "db" / f"migrate_{VERSION}_ops_read_role.sql"
SQL = FILE.read_text(encoding="utf-8")
ROLE = "pgdt_ops_ro"
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI
EXTRACTS = [REPO / "db" / "pub" / "build_values.sql", *sorted((REPO / "db" / "pub").glob("*_input.sql"))]
# migrate_202612242300 (#2082) declares the relation of the extract added after this file was applied, in a view of its own: never edit an applied migration
LATER = (REPO / "db" / "migrate_202612242300_jepx_spot_read.sql").read_text(encoding="utf-8")
# migrate_202612250000 (#2101) declares canonical.v_champion_run, which two extracts read since they select their runs by champion
CHAMPION = (REPO / "db" / "migrate_202612250000_champion_extract_read.sql").read_text(encoding="utf-8")
# the applied rows whose relation no extract reads any more, each with the change that retired the read
RETIRED = {f"{S}.estimation_run": "#2101: station_roster_input selects its runs from canonical.v_champion_run, not by a run-name rule"}


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _extract_reads():
    """{relation: [extract names]} over the extracts' SQL, comments stripped, by test_migrate_080's schema-qualified pattern."""
    reads = {}
    for path in EXTRACTS:
        for rel in sorted(set(_REL.findall(_code(path.read_text(encoding="utf-8"))))):
            reads.setdefault(rel, []).append(path.stem)
    return reads


def _declared():
    """The first value of each row of the declared views m202612181620_extract_read, m202612242300_extract_read and m202612250000_extract_read: their union."""
    rows = []
    for sql, view in ((SQL, "m202612181620_extract_read"), (LATER, "m202612242300_extract_read"), (CHAMPION, "m202612250000_extract_read")):
        code = _code(sql)
        start = code.index(f"CREATE TEMP VIEW {view} ")
        rows += re.findall(r"[(]'([a-z_0-9.]+)'", code[start: code.index(";", start)])
    return rows


def test_the_version_is_a_timestamp_after_slice_2_and_the_newest_on_main():
    # Flyway runs with outOfOrder off: the version sorts after slice 2's (202612181600), main's 202612181610 and 202612181500 (#1247)
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(int(VERSION)) == 1 and {202612181600, 202612181610} <= set(numbers) and int(VERSION) > 202612181610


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


def test_one_read_only_login_with_no_password_whose_one_grant_is_pgdt_read():
    code = _code(SQL)
    assert len(re.findall(r"\bCREATE ROLE\b", code)) == 1
    assert f"CREATE ROLE {ROLE} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 4;" in code
    assert f"ALTER ROLE {ROLE} SET default_transaction_read_only = on;" in code
    assert f"ALTER ROLE {ROLE} SET statement_timeout = '45min';" in code
    statements = re.sub(r"'[^']*'", "''", code)                                            # the messages say what is refused
    assert not re.search(r"\bPASSWORD\b", statements, re.I) and not re.search(r"(?<!NO)BYPASSRLS", statements)
    assert re.findall(rf"^GRANT (\w+) TO {ROLE}\b.*;$", code, re.M) == ["pgdt_read"]
    assert f"GRANT pgdt_read TO {ROLE} WITH INHERIT TRUE;" in code
    assert not re.search(rf"\bGRANT\s+[A-Z, ()a-z_]+\s+ON\b[^;]*\bTO\s+{ROLE}\b", statements)  # no privilege of its own
    assert "WITH GRANT OPTION" not in _code(SQL[SQL.index("-- 3. the role"):]) and "CASCADE" not in code


def test_the_declared_relations_are_what_the_five_extracts_read():
    """#1372 folded station_long_feeder_input.sql into station_roster_input.sql, and the applied rows that name the folded one stand for the roster's read;
    #2082 added area_price_input.sql, five extracts again, whose relation migrate_202612242300 declares."""
    reads = _extract_reads()
    assert len(EXTRACTS) == 5 and all(p.exists() for p in EXTRACTS)
    assert set(RETIRED) <= set(_declared()) and not set(RETIRED) & set(reads)
    assert sorted(r for r in _declared() if r not in RETIRED) == sorted(reads) == sorted(role_probes.EXTRACT_READS)
    assert not [r for r in reads if r.startswith("proprietary.")]
    # each row names its extracts: "all five" or the list, in the files' order
    code = _code(SQL) + _code(LATER) + _code(CHAMPION)
    five = ["build_values", "service_area_input", "station_long_feeder_input", "station_primary_kv_input", "station_roster_input"]
    for rel, names in reads.items():
        named = re.search(rf"[(]'{re.escape(rel)}', '([^']*)'[)]", code).group(1)
        declared = five if named == "all five" else named.split(", ")     # "all five" is the applied file's five, before area_price_input
        assert declared == [n for n in ["area_price_input", *five] if n in declared], rel
        assert {"station_roster_input" if n == "station_long_feeder_input" else n for n in declared} == set(names), rel


def test_pgdt_read_gains_select_on_a_missing_extract_relation_and_nothing_else():
    """Each extract relation is asserted readable at the end, or granted to pgdt_read in the loop over the missing ones, which the declared
    view alone feeds; no other grant goes to pgdt_read or any layer role."""
    code = _code(SQL)
    missing = code[code.index("CREATE TEMP TABLE m202612181620_missing"):]
    missing = missing[: missing.index(";")]
    assert "FROM m202612181620_extract_read" in missing and "NOT has_table_privilege('pgdt_read'" in missing
    assert "FOR m IN SELECT rel FROM m202612181620_missing ORDER BY rel LOOP" in code
    assert "EXECUTE format('GRANT SELECT ON TABLE %s TO pgdt_read', m.rel);" in code
    assert len(re.findall(r"\bGRANT\b[^;]*\bTO\s+pgdt_read\b", code)) == 2                 # the loop's, and the membership's
    assert not re.search(r"\bGRANT\b[^;]*\bTO\s+pgdt_(ingest|transform|ci_ro|platform|service_ro)\b", code)
    assert "has_table_privilege('pgdt_ops_ro', to_regclass(rel), 'SELECT')" in code      # (e): every declared relation, granted or held
    assert "REVOKE" not in code.replace("EXECUTE format('REVOKE pgdt_ops_ro FROM %I', current_user);", "")


def test_the_closing_assertions_are_there():
    code = _code(SQL)
    for message in ("pgdt_ops_ro has the wrong attributes", "sessions are not read-only",                       # (a)
                    "not pgdt_read with INHERIT alone", "inherit pgdt_ops_ro or may SET to it",                  # (b)
                    "holds direct privileges, not only pgdt_read", "pgdt_ops_ro owns objects",                   # (c)
                    "pgdt_ops_ro can write", "can create objects in",                                            # (d)
                    "cannot read what the extracts read", "no SELECT policy lets pgdt_ops_ro see a row",
                    "holds a privilege on relations in proprietary",                                             # (e)
                    f"as pgdt_ops_ro {S}.substation_master has", f"as pgdt_ops_ro {S}.estimation_run has",          # (f)
                    "pgdt_read gained more than SELECT on the extract relations it lacked",
                    "pgdt_ci_ro lost reads it held", "pgdt_ci_ro''s writes changed"):                           # (g)
        assert message in code, message
    assert "'default_transaction_read_only=on' = ANY(x.rolconfig)" in code
    assert code.index("CREATE TEMP TABLE m202612181620_ci_reads_before") < code.index("CREATE ROLE")
    assert code.index("CREATE TEMP TABLE m202612181620_read_acl_before") < code.index("GRANT SELECT ON TABLE")
    grant = code.index(f"GRANT {ROLE} TO %I WITH INHERIT FALSE, SET TRUE")
    assert grant < code.index(f"SET LOCAL ROLE {ROLE};") < code.index("RESET ROLE;") < code.index(f"REVOKE {ROLE} FROM %I")


def test_the_temporary_objects_are_dropped_at_the_end():
    code = _code(SQL)
    tail = code[code.rindex("DROP TABLE m202612181620_"):]
    for kind, name in re.findall(r"CREATE TEMP (TABLE|VIEW) (\w+)", code):
        assert re.search(rf"DROP {kind} [\w,\s]*\b{name}\b", tail), name


def test_the_header_carries_the_reversal_and_the_lock_note():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert "Reversal" in header and f"REVOKE pgdt_read FROM {ROLE};  DROP OWNED BY {ROLE};  DROP ROLE {ROLE};" in header
    assert "no lock longer than 10 s" in header and "Flyway runs it in one transaction" in header


def test_dt_db_takes_the_login_through_docker_exec():
    assert ROLE in client.ROLES and ROLE not in client.DSN_FILE_ROLES
    assert role_probes.LAYERS[ROLE] == "pgdt_read"


def test_the_architecture_model_names_it():
    model = yaml.safe_load((REPO / "docs" / "architecture" / "model.yaml").read_text(encoding="utf-8"))
    assert ROLE in {e["name"] for e in model["names"]["new"]}
