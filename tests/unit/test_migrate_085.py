"""migrate_085 (pgdt_transform may read the measured devices that carry a secondary voltage through canonical.v_flow_secondary_voltage, for the dbt test of
contract C30, and the read layer pgdt_read, the CI login's one role, may read that view): what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests keep the
committed file tied to what dbt/grants.yml says, keep the refusal, the lock timeout and the preconditions first, pin the view (the rows of
public_data.flow_measured with a secondary voltage, utility, fiscal_year, equipment_id and equipment_type and no other column, no join, the barrier on), grant
it to the layer role and to the read layer, keep public_data.flow_measured itself out of reach for dbt, keep the CI login out of pgdt_transform, and keep the
closing RESET ROLE last.
"""

import pathlib
import re
import sys

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

FILE = REPO / "db" / "migrate_085_dbt_flow_secondary_voltage.sql"
SQL = FILE.read_text(encoding="utf-8")
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI
WINDOWS_ID = "7652183840304943142"         # the retired Windows server: no new migration is pinned to it
VIEW = "canonical.v_flow_secondary_voltage"
BEHIND = "public_data.flow_measured"
COLUMNS = ["utility", "fiscal_year", "equipment_id", "equipment_type"]
WHERE = "voltage_kv_sec IS NOT NULL"
CONTRACT_TEST = "c30_a_device_with_a_secondary_voltage_is_a_transformer.sql"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _before_assertions():
    return _code(SQL.split("-- 3. the assertions")[0])


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []


def test_no_other_file_claims_the_number_and_it_follows_084():
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(85) == 1 and 84 in numbers


def test_the_committed_file_is_lf_and_has_no_placeholder():
    assert b"\r" not in FILE.read_bytes()
    assert "{" not in SQL and "}" not in SQL


def test_the_header_names_its_reversal_and_why():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert f"-- Reversal: REVOKE SELECT ON {VIEW} FROM pgdt_read, pgdt_transform; DROP VIEW {VIEW};" in header
    assert "pgdt_transform FROM pgdt_ci_ro" not in SQL and "pgdt_transform TO pgdt_ci_ro" not in SQL
    assert "#492" in header and "C30" in header and "pgdt_ci_ro" in header


def test_the_first_statement_refuses_any_server_but_the_warehouse_of_record_and_the_preconditions_come_before_the_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and "RAISE EXCEPTION" in code[first : first + 700]
    assert RECORD_ID in code[first : first + 400] and WINDOWS_ID not in SQL
    first_change = code.index("CREATE VIEW")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < first_change
    for message in ("these roles do not exist", "is not an inheriting member of pgdt_transform", "pgdt_transform lacks USAGE on canonical",
                    "is not an inheriting member of pgdt_read", "pgdt_read lacks USAGE on canonical", "these relations do not exist yet",
                    f"does not have the columns the view {VIEW} is written for",
                    "already exists; this migration never replaces a view"):
        assert code.index(message) < first_change, message
    assert "ARRAY['dbt_runner', 'pgdt_transform', 'pgdt_ci_ro', 'pgdt_read']" in code[:first_change]
    assert "ARRAY['utility', 'fiscal_year', 'equipment_id', 'equipment_type', 'voltage_kv_sec']" in code[:first_change]
    assert code.index(f"PERFORM 1 FROM {BEHIND} LIMIT 1;") < first_change
    assert code.index("CREATE VIEW") < code.index("GRANT SELECT")


def test_grants_yml_declares_the_view_under_085_and_nothing_else():
    assert GRANTS["select_by_migration"]["085"] == [VIEW]
    assert GRANTS["views_by_migration"]["085"] == {VIEW: {"from": BEHIND, "columns": COLUMNS, "where": WHERE}}
    assert "085" not in (GRANTS.get("usage_by_migration") or {}) and "085" not in (GRANTS.get("policies_by_migration") or {})
    assert "085" not in (GRANTS.get("no_access_opened_by_migration") or {}).values()


def test_it_grants_select_on_the_view_to_the_two_layer_roles_and_no_membership():
    code = _code(SQL)
    grants = re.findall(r"^\s*GRANT ([^;]*);", code, re.M)
    assert grants == [f"SELECT ON {VIEW} TO {GRANTS['layer_role']}", f"SELECT ON {VIEW} TO pgdt_read"]   # never a privilege to a login role, never a role to the CI login
    assert "ADMIN" not in " ".join(grants)
    assert "PUBLIC" not in _before_assertions()
    statements = re.findall(r"^\s*([A-Z]+)\b", _before_assertions(), re.M)
    assert not set(statements) & {"REVOKE", "ALTER", "DROP", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFRESH", "COPY"}


def test_it_strips_the_grants_canonicals_default_privileges_hand_the_new_view():
    code = _before_assertions()
    assert "aclexplode(c.relacl)" in code and f"'{VIEW}'::regclass" in code
    assert "NOT IN (0, c.relowner, 'pgdt_transform'::regrole)" in code
    assert f"REVOKE ALL ON {VIEW} FROM %s" in code
    assert code.index(f"GRANT SELECT ON {VIEW} TO pgdt_transform") < code.index("aclexplode") < code.index(f"GRANT SELECT ON {VIEW} TO pgdt_read")


def test_the_view_is_pinned_to_one_table_with_four_columns_its_filter_and_no_join():
    code = _code(SQL)
    created = re.findall(r"CREATE VIEW (\S+) WITH [(]security_barrier = true[)] AS\s+SELECT ([^;]*?)\s+FROM (\S+)\s+WHERE ([^;]*);", code)
    assert created == [(VIEW, ", ".join(COLUMNS), BEHIND, WHERE)]
    assert len(re.findall(r"CREATE VIEW", code)) == 1
    stmt = re.search(r"CREATE VIEW[^;]*;", code).group(0)
    assert not re.search(r"JOIN|UNION|LIMIT|GROUP|flow_mw|SELECT \*", stmt, re.I)
    assert stmt.split("WHERE")[0].count("voltage_kv_sec") == 0                               # the voltage filters the rows and is not one of them


def test_the_table_behind_the_view_is_never_granted_and_the_migration_asserts_it():
    assert not re.search(rf"GRANT[^;]*{re.escape(BEHIND)}\b", _before_assertions())
    assert BEHIND not in GRANTS["select"] and not any(BEHIND in rels for rels in GRANTS["select_by_migration"].values())
    code = _code(SQL)
    assert f"has_any_column_privilege(r, '{BEHIND}', 'SELECT')" in code and "the table behind the view" in code


def test_the_migration_asserts_the_views_columns_text_barrier_and_grants_and_reads_rows_only_by_exists():
    code = _code(SQL)
    assert f"IS DISTINCT FROM '{','.join(COLUMNS)}'" in code
    assert code.count("security_barrier=true") == 1
    assert "WHERE p.privs IS DISTINCT FROM 'SELECT';" in code and "the view is granted to more than pgdt_transform and pgdt_read" in code
    assert "SET LOCAL ROLE dbt_runner" in code and "reads no row of it" in code               # readable, not only granted (migrate_048's lesson)
    assert "count(*)" not in code                                                             # never a full count of the measured rows: EXISTS only
    assert code.count(f"SELECT EXISTS (SELECT 1 FROM {VIEW})") == 2


def test_the_reset_role_closes_the_file_and_nothing_after_it_depends_on_the_running_role():
    code = _code(SQL)
    tail = code[code.index("RESET ROLE;"):]
    assert code.count("RESET ROLE") == 1
    assert re.fullmatch(r"RESET ROLE;\s+IF owner_seen AND NOT seen THEN\s+RAISE EXCEPTION '[^']*';\s+END IF;\s+END \$\$;\s*", tail)


def test_every_if_on_a_case_holds_it_in_parentheses():
    # PL/pgSQL ends an IF condition at its first THEN: IF CASE WHEN ... THEN ... END THEN would end at the CASE's own THEN
    code = _code(SQL)
    assert not re.search(r"\bIF\s+CASE\b", code)
    assert len(re.findall(r"\bIF \(CASE WHEN to_regnamespace\('(?:proprietary|validation)'\) IS NULL THEN false ELSE ", code)) == 2


def test_the_migration_asserts_the_ci_login_stays_in_the_read_layer_and_out_of_what_it_must_not_reach():
    code = _code(SQL.split("-- 3. the assertions")[1])
    assert "m.member = to_regrole('pgdt_ci_ro') AND m.roleid <> to_regrole('pgdt_read')" in code      # a member of pgdt_read alone
    assert "pg_has_role('pgdt_ci_ro', 'pgdt_transform', 'USAGE')" in code
    assert f"has_table_privilege('pgdt_ci_ro', '{VIEW}', 'SELECT')" in code
    for message in ("pgdt_ci_ro holds a privilege on proprietary", "pgdt_ci_ro can create objects in validation", "pgdt_ci_ro can write these relations",
                    "pgdt_ci_ro can read relations of proprietary"):
        assert message in code, message
    assert "n.nspname IN ('validation', 'proprietary', 'canonical')" in code


def _view_regex():
    (one,) = re.findall(r"[$]re[$](.*?)[$]re[$]", SQL, re.S)
    return re.compile(one)


@pytest.mark.parametrize("deparsed", [
    "SELECT utility, fiscal_year, equipment_id, equipment_type FROM public_data.flow_measured WHERE (voltage_kv_sec IS NOT NULL);",
    "SELECT flow_measured.utility, flow_measured.fiscal_year, flow_measured.equipment_id, flow_measured.equipment_type FROM public_data.flow_measured "
    "WHERE (flow_measured.voltage_kv_sec IS NOT NULL);",
])
def test_the_text_assertion_accepts_the_view_as_it_is_deparsed(deparsed):
    assert _view_regex().search(deparsed)


@pytest.mark.parametrize("widened", [
    "SELECT utility, fiscal_year, equipment_id, equipment_type, voltage_kv_sec FROM public_data.flow_measured WHERE (voltage_kv_sec IS NOT NULL);",
    "SELECT utility, fiscal_year, equipment_id, equipment_type FROM public_data.flow_measured;",
    "SELECT utility, fiscal_year, equipment_id, equipment_type FROM public_data.flow_measured WHERE ((voltage_kv_sec IS NOT NULL) OR true);",
    "SELECT utility, fiscal_year, equipment_id, equipment_type FROM public_data.flow_measured JOIN validation.flow_truth_membership USING (utility) "
    "WHERE (voltage_kv_sec IS NOT NULL);",
    "SELECT utility, fiscal_year, equipment_id FROM public_data.flow_measured WHERE (voltage_kv_sec IS NOT NULL);",
])
def test_the_text_assertion_refuses_a_changed_definition(widened):
    assert not _view_regex().search(widened)


def test_the_assertions_check_the_declared_relations_of_canonical():
    code = _code(SQL)
    declared = sorted({t for t in GRANTS["select"] if t.startswith("canonical.")}
                      | {t for m, rels in GRANTS["select_by_migration"].items() if m <= "085" for t in rels if t.startswith("canonical.")})
    blocks = re.findall(r"n.nspname = 'canonical' AND c.relkind.*?SELECT'[)]\s+AND [(]n.nspname, c.relname[)] NOT IN [(]VALUES(.*?)[)];", code, re.S)
    assert len(blocks) == 1
    assert sorted(re.findall(r"[(]'canonical', '([a-z_0-9]+)'[)]", blocks[0])) == [t.split(".")[1] for t in declared]
    assert "can write in canonical" in code and "can create objects in canonical" in code
    assert "(VALUES ('validation'), ('proprietary'))" in code and "CASE WHEN to_regnamespace(w.s) IS NULL THEN false" in code   # proprietary may not exist (#552)


def test_the_source_rides_085_and_the_contract_test_reads_it():
    inputs = yaml.safe_load((REPO / "dbt" / "models" / "sources_inputs.yml").read_text(encoding="utf-8"))["sources"]
    (owning,) = [s for s in inputs if s["name"] == "canonical_flow"]
    assert owning["schema"] == "canonical" and owning["meta"] == {"grant_migration": "085"}
    def catalogue_only(t):
        return ((t.get("config") or {}).get("meta") or {}).get("catalogue_only") is True
    granted = {t["name"]: [c["name"] for c in t.get("columns") or []] for t in owning["tables"] if not catalogue_only(t)}
    assert granted == {"v_flow_secondary_voltage": COLUMNS}
    # the measured devices ride the source for the catalogue alone (#1320): catalogue_only, no column, no grant of 085
    assert [t["name"] for t in owning["tables"] if catalogue_only(t)] == ["v_flow_measured_device"]
    text = (REPO / "dbt" / "tests" / "contracts" / CONTRACT_TEST).read_text(encoding="utf-8")
    assert "source('canonical_flow', 'v_flow_secondary_voltage')" in text
    assert "flow_measured" not in re.sub(r"--[^\n]*", "", text)                                # the table only through the view

def test_the_view_text_is_deparsed_with_every_schema_named():
    # Flyway's search_path (its defaultSchema) would otherwise drop the schema from the text the regular expression pins.
    code = _code(SQL)
    pin, deparse, back = (code.index("set_config('search_path', 'pg_catalog', true)"), code.index("pg_get_viewdef("),
                          code.index("set_config('search_path', path_before, true)"))
    assert pin < deparse < back
