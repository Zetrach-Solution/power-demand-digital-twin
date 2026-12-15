"""migrate_202612152200 (the grid feature load writes through the ingest layer: pgdt_ingest may empty and fill the five tables of migrate_032, so
dt/grid/features.py --apply runs as pgdt_platform and never as the superuser; #1020, #479): what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests keep
the file in the form both run, keep the refusal, the lock timeout and the preconditions first, keep the grant to exactly what the loader's script runs and
to the layer role alone, keep the closing assertions, and tie the migration to the loader and to the checker's list of layers.
"""

import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402
from role_probes import LAYERS  # noqa: E402

from dt.grid import features as gf  # noqa: E402

FILE = REPO / "db" / "migrate_202612152200_ingest_grid_feature_load.sql"
SQL = FILE.read_text(encoding="utf-8")
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI
WINDOWS_ID = "7652183840304943142"         # the retired Windows server: no new migration is pinned to it
TABLES = ["grid.feature_dwelling_500m", "grid.feature_landuse_500m", "grid.feature_census_500m", "grid.feature_climate_500m", "grid.feature_report"]


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _header():
    return SQL[: SQL.index("-- 0. the refusal")]


def _before_assertions():
    return _code(SQL.split("-- 3. the assertions")[0])


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []


def test_no_other_file_claims_the_version_and_it_sorts_after_every_numbered_one():
    # a later timestamp version may follow it (migrate_202612152330); Flyway orders them (tests/unit/test_flyway_config.py)
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(202612152200) == 1 and max(n for n in numbers if n < 1000) < 202612152200


def test_the_committed_file_is_lf_and_has_no_placeholder():
    assert b"\r" not in FILE.read_bytes()
    assert "{" not in SQL and "}" not in SQL


def test_the_header_names_its_reversal_and_why():
    header = _header()
    assert ("-- Reversal: REVOKE INSERT, TRUNCATE ON " + ", ".join(TABLES) + " FROM pgdt_ingest;") in header
    # the history row the reversal removes is this migration's own, never an earlier one's
    assert re.findall(r"history row for (\d+)", header) == ["202612152200"]
    assert "#479" in header and "Decision 0065" in header
    assert "dt/grid/features.py" in header and "DT_DB_SUPERUSER" in header


def test_the_first_statement_refuses_any_server_but_the_warehouse_of_record_and_the_preconditions_come_before_the_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and "RAISE EXCEPTION" in code[first : first + 700]
    assert RECORD_ID in code[first : first + 400] and WINDOWS_ID not in SQL
    change = code.index("\nGRANT ")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < change
    for message in ("these roles do not exist", "is not an inheriting member of pgdt_ingest", "these relations do not exist yet",
                    "cannot grant INSERT and TRUNCATE on", "pgdt_ingest cannot read what the loader reads"):
        assert code.index(message) < change, message
    assert "ARRAY['pgdt_platform', 'pgdt_ingest']" in code[:change]


def test_it_grants_insert_and_truncate_on_the_five_tables_to_the_layer_role_and_nothing_else():
    code = _before_assertions()
    grants = [" ".join(g.split()) for g in re.findall(r"^\s*GRANT ([^;]*);", code, re.M)]
    assert grants == ["INSERT, TRUNCATE ON " + ", ".join(TABLES) + " TO pgdt_ingest"]
    assert LAYERS[gf.WRITE_ROLE] == "pgdt_ingest"                                   # the loader's login joins that layer
    statements = set(re.findall(r"^\s*([A-Z]+)\b", code, re.M))
    assert not statements & {"REVOKE", "ALTER", "CREATE", "DROP", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "COPY"}
    assert "PUBLIC" not in code and "WITH GRANT OPTION TO" not in code and "ADMIN" not in code


def test_the_grant_is_what_the_loader_runs():
    # the load's statements on the five tables: TRUNCATE, rows from standard input, then report rows. Nothing it runs needs UPDATE or DELETE.
    import pandas as pd

    tables = {t: pd.DataFrame({c: [] for c in cols}) for t, cols in gf.APPLY_TABLES.items()}
    script = gf.apply_script(tables, {}).decode("utf-8")
    written = set(re.findall(r"^(TRUNCATE|COPY|INSERT INTO|UPDATE|DELETE FROM) ", script, re.M))
    assert written == {"TRUNCATE", "COPY", "INSERT INTO"}
    assert {f"grid.{t}" for t in gf.APPLY_TABLES} | {"grid.feature_report"} == set(TABLES)


def test_the_migration_asserts_the_writes_the_login_the_members_and_the_rest_of_grid_when_it_runs():
    code = _code(SQL.split("-- 3. the assertions")[1])
    for message in ("a write on a grid feature table is granted to someone other than pgdt_ingest",
                    "pgdt_platform does not hold exactly SELECT, INSERT and TRUNCATE",
                    "a login role holds a write on a grid feature table directly",
                    "a role other than pgdt_platform inherits or may SET to pgdt_ingest",
                    "pgdt_ingest can write these other relations of grid", "pgdt_ingest can create objects in grid",
                    "these roles can write a grid feature table"):
        assert message in code, message
    assert "coalesce(nullif(a.grantee, 0)::regrole::text, 'PUBLIC')" in code                          # PUBLIC counts as someone else
    assert "has_table_privilege('pgdt_platform', t, 'UPDATE') OR has_table_privilege('pgdt_platform', t, 'DELETE')" in code
    for role in ("pgdt_read", "pgdt_ci_ro", "pgdt_transform", "dbt_runner", "pgdt_service_ro", "pgdt_estimation", "pgdt_engine"):
        assert f"'{role}'" in code, role
    assert "to_regrole(r) IS NOT NULL" in code                                                     # a role not yet created is skipped, not an error
    assert code.count(", ".join(f"'{t}'" for t in TABLES[:4])) >= 4


def test_the_loader_no_longer_asks_for_the_superuser():
    assert gf.check_write_role({"DT_DB_SUPERUSER": "1"}) and gf.check_write_role({"DT_DB_ROLE": "pgdt_estimation"})
    assert gf.check_write_role({}) is None and gf.check_write_role({"DT_DB_ROLE": "pgdt_platform"}) is None
    text = (REPO / "dt" / "grid" / "features.py").read_text(encoding="utf-8")
    assert "DT_DB_SUPERUSER=1 python" not in text and "migrate_202612152200" in text
