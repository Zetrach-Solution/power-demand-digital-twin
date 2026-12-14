"""migrate_084 (pgdt_transform may read the table catalogue's classification through canonical.v_table_classification, for the dbt tests of contracts C28 and
C32, and the CI target's login pgdt_ci_ro joins pgdt_transform): what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests keep the
committed file tied to what dbt/grants.yml says, keep the refusal, the lock timeout and the preconditions first, pin the view (every row of
metadata.table_catalog, schema_name, table_name, sensitivity and usage and no other column, no filter, no join, the barrier on), grant it to the layer role
alone, keep metadata.table_catalog itself out of reach, and hold the CI login's one membership to INHERIT without ADMIN.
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

FILE = REPO / "db" / "migrate_084_dbt_table_classification.sql"
SQL = FILE.read_text(encoding="utf-8")
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI
WINDOWS_ID = "7652183840304943142"         # the retired Windows server: no new migration is pinned to it
VIEW = "canonical.v_table_classification"
BEHIND = "metadata.table_catalog"
COLUMNS = ["schema_name", "table_name", "sensitivity", "usage"]
CONTRACT_TESTS = ("c28_publication_tables_are_classified.sql", "c32_evaluation_only_is_built_from_evaluation_only_or_source.sql",
                  "c32_every_validation_relation_has_a_usage.sql")


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _before_assertions():
    return _code(SQL.split("-- 3. the assertions")[0])


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []
    assert migration_txn.plan(SQL) == "single"


def test_no_other_file_claims_the_number_and_it_follows_083():
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(84) == 1 and 83 in numbers


def test_the_committed_file_is_lf_and_has_no_placeholder():
    assert b"\r" not in FILE.read_bytes()
    assert "{" not in SQL and "}" not in SQL


def test_the_header_names_its_reversal_and_why():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert ("-- Reversal: REVOKE SELECT ON canonical.v_table_classification FROM pgdt_transform; DROP VIEW canonical.v_table_classification; "
            "REVOKE pgdt_transform FROM pgdt_ci_ro;") in header
    assert "#492" in header and "C28" in header and "C32" in header and "pgdt_ci_ro" in header


def test_the_first_statement_refuses_any_server_but_the_warehouse_of_record_and_the_preconditions_come_before_the_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and "RAISE EXCEPTION" in code[first : first + 700]
    assert RECORD_ID in code[first : first + 400] and WINDOWS_ID not in SQL
    first_change = code.index("CREATE VIEW")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < first_change
    for message in ("these roles do not exist", "is not an inheriting member of pgdt_transform", "pgdt_transform lacks USAGE on canonical",
                    "cannot grant pgdt_transform", "these relations do not exist yet",
                    "does not have the columns the view canonical.v_table_classification is written for",
                    "already exists; this migration never replaces a view"):
        assert code.index(message) < first_change, message
    assert "ARRAY['dbt_runner', 'pgdt_transform', 'pgdt_ci_ro']" in code[:first_change]           # the CI login must exist before it joins
    assert code.index(f"PERFORM 1 FROM {BEHIND} LIMIT 1;") < first_change
    assert code.index("CREATE VIEW") < code.index("GRANT SELECT")


def test_grants_yml_declares_the_view_under_084_and_nothing_else():
    assert GRANTS["select_by_migration"]["084"] == [VIEW]
    assert GRANTS["views_by_migration"]["084"] == {VIEW: {"from": BEHIND, "columns": COLUMNS}}
    assert "084" not in (GRANTS.get("usage_by_migration") or {}) and "084" not in (GRANTS.get("policies_by_migration") or {})
    assert "084" not in (GRANTS.get("no_access_opened_by_migration") or {}).values()
    assert not any(s == "metadata" for s in GRANTS["usage"]) and not any("metadata" in v for v in (GRANTS.get("usage_by_migration") or {}).values())


def test_it_grants_select_on_the_view_to_the_layer_role_alone_and_the_layer_role_to_the_ci_login():
    code = _code(SQL)
    grants = re.findall(r"^\s*GRANT ([^;]*);", code, re.M)
    assert grants == [f"SELECT ON {VIEW} TO {GRANTS['layer_role']}", f"{GRANTS['layer_role']} TO pgdt_ci_ro WITH INHERIT TRUE"]   # never a privilege to a login role
    assert "ADMIN" not in " ".join(grants)
    assert "PUBLIC" not in _before_assertions()
    statements = re.findall(r"^\s*([A-Z]+)\b", _before_assertions(), re.M)
    assert not set(statements) & {"REVOKE", "ALTER", "DROP", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFRESH", "COPY"}


def test_it_strips_the_grants_canonicals_default_privileges_hand_the_new_view():
    code = _before_assertions()
    assert "aclexplode(c.relacl)" in code and f"'{VIEW}'::regclass" in code
    assert "NOT IN (0, c.relowner, 'pgdt_transform'::regrole)" in code
    assert f"REVOKE ALL ON {VIEW} FROM %s" in code
    assert code.index(f"GRANT SELECT ON {VIEW}") < code.index("aclexplode")


def test_the_view_is_pinned_to_one_table_with_four_columns_no_filter_and_no_join():
    code = _code(SQL)
    created = re.findall(r"CREATE VIEW (\S+) WITH [(]security_barrier = true[)] AS\s+SELECT ([^;]*?)\s+FROM (\S+);", code)
    assert created == [(VIEW, ", ".join(COLUMNS), BEHIND)]
    assert len(re.findall(r"CREATE VIEW", code)) == 1
    stmt = re.search(r"CREATE VIEW[^;]*;", code).group(0)
    assert not re.search(r"WHERE|JOIN|UNION|LIMIT|GROUP", stmt, re.I)
    assert "description" not in stmt and "owner" not in stmt


def test_the_table_behind_the_view_is_never_granted_and_the_migration_asserts_it():
    assert not re.search(rf"GRANT[^;]*{re.escape(BEHIND)}\b", _before_assertions())
    assert BEHIND not in GRANTS["select"] and not any(BEHIND in rels for rels in GRANTS["select_by_migration"].values())
    code = _code(SQL)
    assert f"has_any_column_privilege(r, '{BEHIND}', 'SELECT')" in code and "the table behind the view" in code


def test_the_migration_asserts_the_views_columns_text_barrier_rows_and_single_grant_when_it_runs():
    code = _code(SQL)
    assert f"IS DISTINCT FROM '{','.join(COLUMNS)}'" in code
    assert f"{VIEW} does not hold every row of {BEHIND}" in code
    assert code.count("security_barrier=true") == 1
    assert "IS DISTINCT FROM 'SELECT' THEN" in code and "is granted to more than pgdt_transform" in code
    assert "SET LOCAL ROLE dbt_runner" in code and "RESET ROLE" in code and "reads no row of it" in code      # readable, not only granted (migrate_048's lesson)


def test_the_migration_asserts_the_ci_login_is_an_inheriting_member_without_admin():
    code = _code(SQL.split("-- 3. the assertions")[1])
    assert "m.member = to_regrole('pgdt_ci_ro')" in code and "AND m.inherit_option AND NOT m.admin_option" in code
    assert "has_table_privilege('pgdt_ci_ro', 'canonical.v_demand_tier', 'SELECT')" in code
    assert f"has_table_privilege('pgdt_ci_ro', '{VIEW}', 'SELECT')" in code


def _view_regex():
    (one,) = re.findall(r"[$]re[$](.*?)[$]re[$]", SQL, re.S)
    return re.compile(one)


@pytest.mark.parametrize("deparsed", [
    "SELECT schema_name, table_name, sensitivity, usage FROM metadata.table_catalog;",
    "SELECT table_catalog.schema_name, table_catalog.table_name, table_catalog.sensitivity, table_catalog.usage FROM metadata.table_catalog;",
])
def test_the_text_assertion_accepts_the_view_as_it_is_deparsed(deparsed):
    assert _view_regex().search(deparsed)


@pytest.mark.parametrize("widened", [
    "SELECT schema_name, table_name, sensitivity, usage, description FROM metadata.table_catalog;",
    "SELECT schema_name, table_name, sensitivity, usage FROM metadata.table_catalog WHERE (sensitivity = 'public'::text);",
    "SELECT schema_name, table_name, sensitivity, usage FROM metadata.table_catalog JOIN validation.station_key_map ON true;",
    "SELECT schema_name, table_name, sensitivity FROM metadata.table_catalog;",
])
def test_the_text_assertion_refuses_a_changed_definition(widened):
    assert not _view_regex().search(widened)


def test_the_assertions_check_the_declared_relations_of_canonical():
    code = _code(SQL)
    declared = sorted({t for t in GRANTS["select"] if t.startswith("canonical.")}
                      | {t for m, rels in GRANTS["select_by_migration"].items() if m <= "084" for t in rels if t.startswith("canonical.")})
    blocks = re.findall(r"n.nspname = 'canonical' AND c.relkind.*?SELECT'[)]\s+AND [(]n.nspname, c.relname[)] NOT IN [(]VALUES(.*?)[)];", code, re.S)
    assert len(blocks) == 1
    assert sorted(re.findall(r"[(]'canonical', '([a-z_0-9]+)'[)]", blocks[0])) == [t.split(".")[1] for t in declared]
    assert "can write in canonical" in code and "can create objects in canonical" in code
    assert "(VALUES ('validation'), ('proprietary'))" in code and "CASE WHEN to_regnamespace(w.s) IS NULL THEN false" in code   # proprietary may not exist (#552)


def test_the_source_rides_084_and_the_contract_tests_read_it():
    inputs = yaml.safe_load((REPO / "dbt" / "models" / "sources_inputs.yml").read_text(encoding="utf-8"))["sources"]
    (owning,) = [s for s in inputs if s["name"] == "canonical_catalog"]
    assert owning["schema"] == "canonical" and owning["meta"] == {"grant_migration": "084"}
    assert {t["name"]: [c["name"] for c in t.get("columns") or []] for t in owning["tables"]} == {"v_table_classification": COLUMNS}
    tests = REPO / "dbt" / "tests" / "contracts"
    for name in CONTRACT_TESTS:
        text = (tests / name).read_text(encoding="utf-8")
        assert "source('canonical_catalog', 'v_table_classification')" in text, name
        assert "table_catalog" not in re.sub(r"--[^\n]*", "", text), name                   # the table only through the view
        assert "pending" not in text.lower(), name                                            # the view implies migrate_028: no PENDING branch
