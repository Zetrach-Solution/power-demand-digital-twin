"""migrate_083 (pgdt_transform may read the decision layer's tier through canonical.v_demand_tier, for the dbt tests of contracts C4 and C14): what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests keep the
committed file tied to what dbt/grants.yml says, keep the refusal, the lock timeout and the preconditions first, pin the view (every row of canonical.demand,
node_id and valid_tier and no other column, no filter, no join, the barrier on), grant it to the layer role alone, and keep canonical.demand itself out of reach.
"""

import pathlib
import re
import sys

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "db"))
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402
import migration_txn  # noqa: E402

FILE = REPO / "db" / "migrate_083_dbt_demand_tier.sql"
SQL = FILE.read_text(encoding="utf-8")
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI
WINDOWS_ID = "7652183840304943142"         # the retired Windows server: no new migration is pinned to it
VIEW = "canonical.v_demand_tier"
BEHIND = "canonical.demand"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _before_assertions():
    return _code(SQL.split("-- 3. the assertions")[0])


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []
    assert migration_txn.plan(SQL) == "single"


def test_no_other_file_claims_the_number_and_it_follows_082():
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(83) == 1 and 82 in numbers


def test_the_committed_file_is_lf_and_has_no_placeholder():
    assert b"\r" not in FILE.read_bytes()
    assert "{" not in SQL and "}" not in SQL


def test_the_header_names_its_reversal_and_why():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert "-- Reversal: REVOKE SELECT ON canonical.v_demand_tier FROM pgdt_transform; DROP VIEW canonical.v_demand_tier;" in header
    assert "#727" in header and "#926" in header


def test_the_first_statement_refuses_any_server_but_the_warehouse_of_record_and_the_preconditions_come_before_the_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and "RAISE EXCEPTION" in code[first : first + 700]
    assert RECORD_ID in code[first : first + 400] and WINDOWS_ID not in SQL
    first_change = code.index("CREATE VIEW")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < first_change
    for message in ("these roles do not exist", "is not an inheriting member of pgdt_transform", "pgdt_transform lacks USAGE on canonical",
                    "these relations do not exist yet", "does not have the columns the view canonical.v_demand_tier is written for",
                    "already exists; this migration never replaces a view"):
        assert code.index(message) < first_change, message
    assert code.index(f"PERFORM 1 FROM {BEHIND} LIMIT 1;") < first_change
    assert code.index("CREATE VIEW") < code.index("GRANT SELECT")


def test_grants_yml_declares_the_view_under_083_and_nothing_else():
    assert GRANTS["select_by_migration"]["083"] == [VIEW]
    assert GRANTS["views_by_migration"]["083"] == {VIEW: {"from": BEHIND, "columns": ["node_id", "valid_tier"]}}
    assert "083" not in (GRANTS.get("usage_by_migration") or {}) and "083" not in (GRANTS.get("policies_by_migration") or {})
    assert "083" not in (GRANTS.get("no_access_opened_by_migration") or {}).values()


def test_it_grants_select_on_the_view_to_the_layer_role_alone():
    code = _code(SQL)
    grants = re.findall(r"^\s*GRANT ([^;]*);", code, re.M)
    assert grants == [f"SELECT ON {VIEW} TO {GRANTS['layer_role']}"]                      # the layer role, never a login role (decision 0065)
    assert "PUBLIC" not in _before_assertions()
    statements = re.findall(r"^\s*([A-Z]+)\b", _before_assertions(), re.M)
    assert not set(statements) & {"REVOKE", "ALTER", "DROP", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFRESH", "COPY"}


def test_it_strips_the_grants_canonicals_default_privileges_hand_the_new_view():
    # On 2026-12-14 the rehearsal on the warehouse of record stopped at the single-grant assertion: pg_default_acl for canonical gives every new
    # relation to pgdt_estimation, pgdt_service_ro, pgdt_ingest and pgdt_read. The migration revokes every grantee but the owner and the layer role.
    code = _before_assertions()
    assert "aclexplode(c.relacl)" in code and "'canonical.v_demand_tier'::regclass" in code
    assert "NOT IN (0, c.relowner, 'pgdt_transform'::regrole)" in code
    assert "REVOKE ALL ON canonical.v_demand_tier FROM %s" in code
    assert code.index("GRANT SELECT ON canonical.v_demand_tier") < code.index("aclexplode")

def test_the_view_is_pinned_to_one_table_with_two_columns_no_filter_and_no_join():
    code = _code(SQL)
    created = re.findall(r"CREATE VIEW (\S+) WITH [(]security_barrier = true[)] AS\s+SELECT ([^;]*?)\s+FROM (\S+);", code)
    assert created == [(VIEW, "node_id, valid_tier", BEHIND)]
    assert len(re.findall(r"CREATE VIEW", code)) == 1
    stmt = re.search(r"CREATE VIEW[^;]*;", code).group(0)
    assert not re.search(r"WHERE|JOIN|UNION|LIMIT|GROUP", stmt, re.I)
    assert "confidence" not in stmt and "demand_mw" not in stmt


def test_the_table_behind_the_view_is_never_granted_and_the_migration_asserts_it():
    assert not re.search(rf"GRANT[^;]*{re.escape(BEHIND)}\b", _before_assertions())
    assert BEHIND not in GRANTS["select"] and not any(BEHIND in rels for rels in GRANTS["select_by_migration"].values())
    code = _code(SQL)
    assert "has_any_column_privilege(r, 'canonical.demand', 'SELECT')" in code and "the table behind the view" in code


def test_the_migration_asserts_the_views_columns_text_barrier_rows_and_single_grant_when_it_runs():
    code = _code(SQL)
    assert "IS DISTINCT FROM 'node_id,valid_tier'" in code
    assert f"{VIEW} does not hold every row of {BEHIND}" in code
    assert code.count("security_barrier=true") == 1
    assert "IS DISTINCT FROM 'SELECT' THEN" in code and "is granted to more than pgdt_transform" in code
    assert "SET LOCAL ROLE dbt_runner" in code and "RESET ROLE" in code and "reads no row of it" in code      # readable, not only granted (migrate_048's lesson)


def _view_regex():
    (one,) = re.findall(r"[$]re[$](.*?)[$]re[$]", SQL, re.S)
    return re.compile(one)


@pytest.mark.parametrize("deparsed", [
    "SELECT node_id, valid_tier FROM canonical.demand;",
    "SELECT demand.node_id, demand.valid_tier FROM canonical.demand;",
])
def test_the_text_assertion_accepts_the_view_as_it_is_deparsed(deparsed):
    assert _view_regex().search(deparsed)


@pytest.mark.parametrize("widened", [
    "SELECT node_id, valid_tier, confidence FROM canonical.demand;",
    "SELECT node_id, valid_tier FROM canonical.demand WHERE (valid_tier = 'T1_measured'::text);",
    "SELECT node_id, valid_tier FROM canonical.demand JOIN validation.station_key_map ON true;",
    "SELECT node_id FROM canonical.demand;",
])
def test_the_text_assertion_refuses_a_changed_definition(widened):
    assert not _view_regex().search(widened)


def test_the_assertions_check_the_declared_relations_of_canonical():
    code = _code(SQL)
    declared = sorted({t for t in GRANTS["select"] if t.startswith("canonical.")}
                      | {t for m, rels in GRANTS["select_by_migration"].items() if m <= "083" for t in rels if t.startswith("canonical.")})
    blocks = re.findall(r"n.nspname = 'canonical' AND c.relkind.*?SELECT'[)]\s+AND [(]n.nspname, c.relname[)] NOT IN [(]VALUES(.*?)[)];", code, re.S)
    assert len(blocks) == 1
    assert sorted(re.findall(r"[(]'canonical', '([a-z_0-9]+)'[)]", blocks[0])) == [t.split(".")[1] for t in declared]
    assert "can write in canonical" in code and "can create objects in canonical" in code
    assert "(VALUES ('validation'), ('proprietary'))" in code and "CASE WHEN to_regnamespace(w.s) IS NULL THEN false" in code   # proprietary may not exist (#552)


def test_the_source_rides_083_and_the_contract_tests_read_it():
    inputs = yaml.safe_load((REPO / "dbt" / "models" / "sources_inputs.yml").read_text(encoding="utf-8"))["sources"]
    (owning,) = [s for s in inputs if s["name"] == "canonical_tier"]
    assert owning["schema"] == "canonical" and owning["meta"] == {"grant_migration": "083"}
    assert {t["name"]: [c["name"] for c in t.get("columns") or []] for t in owning["tables"]} == {"v_demand_tier": ["node_id", "valid_tier"]}
    tests = REPO / "dbt" / "tests" / "contracts"
    for name in ("c04_t1_stations_are_no_more_than_the_station_features.sql", "c14_register_holds_the_estimate_holds_the_decision_layer.sql"):
        assert "source('canonical_tier', 'v_demand_tier')" in (tests / name).read_text(encoding="utf-8"), name
