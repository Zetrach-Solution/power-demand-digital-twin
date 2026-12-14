"""migrate_073 (what dbt_runner may read for the dbt tests of contract C36: the five grid feature tables and the 1 km climate normals): what needs no database.

The database side is not run here: applying the file on pgdt-db proves it. These tests keep the committed file tied to what dbt/grants.yml says, keep the refusal (the
warehouse of record, not the retired Windows server), the lock timeout and the preconditions first, and keep the grant to SELECT on six relations and nothing else.
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

FILE = REPO / "db" / "migrate_073_dbt_c36_inputs.sql"
SQL = FILE.read_text(encoding="utf-8")
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
SELECT = ["grid.feature_dwelling_500m", "grid.feature_landuse_500m", "grid.feature_census_500m", "grid.feature_climate_500m", "grid.feature_report",
          "public_data.climate_mesh_1km"]
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI (dbt/dbt_project.yml pinned_system_identifier)
WINDOWS_ID = "7652183840304943142"         # the retired Windows server: no new migration is pinned to it


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _before_assertions():
    """The statements before the closing assertions. The marker is a comment, so it is looked for in the file's text and the comments are dropped after."""
    return _code(SQL.split("-- 3. the assertions")[0])


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one_with_its_ledger_row():
    assert mer.refusals(SQL) == []


def test_no_other_file_claims_the_number():
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(73) == 1


def test_the_committed_file_is_lf_and_has_no_placeholder():
    assert b"\r" not in FILE.read_bytes().replace(b"\r\n", b"\n")
    assert "{" not in SQL and "}" not in SQL


def test_grants_yml_declares_the_same_six_relations_under_073():
    assert GRANTS["select_by_migration"]["073"] == SELECT
    assert not (GRANTS.get("usage_by_migration") or {}).get("073") and "073" not in (GRANTS.get("policies_by_migration") or {})
    assert "073" not in (GRANTS.get("no_access_opened_by_migration") or {}).values()
    assert "073" not in (GRANTS.get("views_by_migration") or {})


def test_the_first_statement_refuses_any_server_but_the_warehouse_of_record_and_the_preconditions_come_before_the_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert "pg_control_system()" in code[first : first + 400] and "RAISE EXCEPTION" in code[first : first + 700]
    assert code[:first].strip() == ""
    assert RECORD_ID in code[first : first + 400] and WINDOWS_ID not in SQL
    first_change = code.index("GRANT SELECT")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < first_change
    for message in ("the role dbt_runner does not exist", "lacks USAGE on public_data", "lacks USAGE on grid", "these relations do not exist yet"):
        assert code.index(message) < first_change, message
    for rel in SELECT:
        assert code.index(f"PERFORM 1 FROM {rel} LIMIT 1;") < first_change, rel


def test_it_grants_select_on_the_six_relations_and_nothing_else():
    code = _code(SQL)
    assert re.findall(r"GRANT USAGE", code) == []                                          # USAGE came from 030 and 034
    assert re.findall(r"GRANT (?!SELECT ON)[A-Za-z]+", code) == [] and len(re.findall(r"GRANT", code)) == 1
    start = code.index("GRANT SELECT ON")
    grant = code[start : code.index("TO dbt_runner;", start)]
    assert re.findall(r"[a-z_0-9]+[.][a-z_0-9]+", grant) == SELECT
    assert "PUBLIC" not in _before_assertions()
    statements = re.findall(r"^\s*([A-Z]+)\b", _before_assertions(), re.M)
    assert not set(statements) & {"REVOKE", "ALTER", "DROP", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFRESH", "COPY", "CREATE"}


def test_the_migration_asserts_the_grant_and_that_the_role_writes_nothing_and_reads_a_row_when_it_runs():
    code = _code(SQL)
    assert "dbt_runner cannot read" in code and "dbt_runner can write" in code
    assert "a privilege other than SELECT" in code
    assert "can read relations of grid that grants.yml does not declare" in code and "can create objects in grid or public_data" in code
    assert "SET LOCAL ROLE dbt_runner" in code and "RESET ROLE" in code and "reads no row of it" in code      # readable, not only granted (migrate_048's lesson)
    assert "ELSE has_schema_privilege('dbt_runner', s, 'USAGE') OR has_schema_privilege('dbt_runner', s, 'CREATE') END;" in code and "WHERE s NOT IN (" in code
    assert "AND CASE WHEN to_regnamespace(s) IS NULL THEN false" in code      # a schema that is gone (proprietary, #728) grants nothing (#552)


def test_the_assertions_check_the_declared_relations_of_grid():
    code = _code(SQL)
    declared = sorted(set(t for m, rels in GRANTS["select_by_migration"].items() if m <= "034" for t in rels if t.startswith("grid.")) | {t for t in SELECT if t.startswith("grid.")})
    blocks = re.findall(r"n.nspname = 'grid' AND c.relkind.*?SELECT'[)]\s+AND [(]n.nspname, c.relname[)] NOT IN [(]VALUES(.*?)[)];", code, re.S)
    assert len(blocks) == 1
    pairs = re.findall(r"[(]'grid', '([a-z_0-9]+)'[)]", blocks[0])
    assert sorted(pairs) == sorted(t.split(".")[1] for t in declared)


def test_the_sources_ride_073_as_internal_inputs_and_the_declared_tables_left_the_undeclared_list():
    inputs = yaml.safe_load((REPO / "dbt" / "models" / "sources_inputs.yml").read_text(encoding="utf-8"))["sources"]
    by_name = {s["name"]: s for s in inputs}
    for name, schema in (("grid_features", "grid"), ("public_data_climate", "public_data")):
        assert by_name[name]["schema"] == schema and by_name[name]["meta"] == {"grant_migration": "073"}
    declared = {f"{s['schema']}.{t['name']}" for s in inputs if s["name"] in ("grid_features", "public_data_climate") for t in s["tables"]}
    assert declared == set(SELECT)
    for s in (by_name["grid_features"], by_name["public_data_climate"]):
        for t in s["tables"]:
            assert t.get("columns") and all(c.get("description") for c in t["columns"]), t["name"]       # every column described
    baseline = (REPO / "governance" / "undeclared_tables_baseline.txt").read_text(encoding="utf-8")
    listed = [line.split()[0] for line in baseline.splitlines() if line.strip() and not line.startswith("#")]
    for rel in SELECT:
        assert not [name for name in listed if name.endswith("." + rel)], rel               # C43: a declared relation leaves the list in the same change
