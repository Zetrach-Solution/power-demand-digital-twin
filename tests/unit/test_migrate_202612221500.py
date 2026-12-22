"""migrate_202612221500 (pgdt_transform may read the checks of the factorised PV store through canonical.v_pv_weight_check, for the dbt test of contract
C37, and the read layer pgdt_read, the CI login's one role, may read that view): what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests keep the
committed file tied to what dbt/grants.yml says, keep the refusal, the lock timeout and the preconditions first, pin the view's columns and its SQL to the
runner's C37 queries that moved into it, grant it to the layer role and to the read layer alone, keep the four relations behind it out of reach for dbt,
write its catalogue row evaluation_only, and keep the closing RESET ROLE last.
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402
from test_dbt_project import retired_sensitivity  # noqa: E402

from dt.db.client import ESTIMATES_SCHEMA  # noqa: E402

ID = "202612221500"
SERIES = f"{ESTIMATES_SCHEMA}.pv1_totalgen_regional"     # the owner's area-hour series; the schema is dt/db's, named once
FILE = REPO / "db" / f"migrate_{ID}_dbt_pv_weight_check.sql"
SQL = FILE.read_text(encoding="utf-8")
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI
VIEW = "canonical.v_pv_weight_check"
BEHIND = ("grid.pv_station_weight", "grid.pv_weight_report", "grid.v_pv_generation_station", SERIES)
COLUMNS = ["item", "utility", "observed", "n"]
ITEMS = ["share_sum_pv1", "share_sum_grid", "weight_rows_without_caveat", "view_first_hour_rows_without_caveat", "sampled_gap_mw", "stored_gap_mw"]
CONTRACT_TEST = "c37_the_factorised_pv_store_holds.sql"
# The runner's C37 queries (governance/check_contracts.py before #1475), whitespace folded: the view holds each of them, unchanged
CAVEAT = "shape_assumption IS DISTINCT FROM 'area_uniform' OR coalesce(basis_source, '') = '' OR coalesce(provenance, '') = ''"
MOVED = [
    "round(sum(w_pv1)::numeric, 9)",
    "round(sum(w_grid)::numeric, 9)",
    f"FROM grid.pv_station_weight WHERE {CAVEAT}",
    f"FROM grid.v_pv_generation_station WHERE ts = (SELECT min(ts) FROM {SERIES}) AND ({CAVEAT})",
    "WITH pick AS ( SELECT utility, unnest(ARRAY[min(ts), max(ts), (array_agg(ts ORDER BY totalgen_lowhi_mw DESC, ts))[1]]) AS ts "
    f"FROM {SERIES} GROUP BY utility)",
    "coalesce(max(abs(s.totalgen_lowhi_mw - v.m)), 1e9)",
    f"FROM pick p JOIN {SERIES} s USING (utility, ts) JOIN LATERAL (SELECT sum(mw) AS m FROM grid.v_pv_generation_station w "
    "WHERE w.utility = p.utility AND w.ts = p.ts AND w.weight_basis = 'pv1') v ON true",
    "(SELECT value FROM grid.pv_weight_report WHERE utility = 'ALL' AND item = 'max_gap_mw_pv1')",
]


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _before_assertions():
    return _code(SQL.split("-- 3. the assertions")[0])


def _view():
    return " ".join(re.search(r"CREATE VIEW[^;]*;", _code(SQL)).group(0).split())


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []


def test_its_version_is_unique_and_the_latest():
    versions = [re.match(r"migrate_(\d+)_", p.name).group(1) for p in (REPO / "db").glob("migrate_*.sql")]
    # a later migration's pull request changes max(versions) here to the greatest version below its own.
    assert versions.count(ID) == 1 and max((v for v in versions if int(v) < 202612221700), key=int) == ID


def test_the_committed_file_is_lf_and_has_no_placeholder():
    assert b"\r" not in FILE.read_bytes()
    assert "{" not in SQL and "}" not in SQL


def test_the_header_names_its_reversal_and_why():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert f"-- Reversal: REVOKE SELECT ON {VIEW} FROM pgdt_read, pgdt_transform; DROP VIEW {VIEW};" in header
    assert "#492" in header and "C37" in header and "pgdt_ci_ro" in header and "evaluation_only" in header


def test_the_first_statement_refuses_any_server_but_the_warehouse_of_record_and_the_preconditions_come_before_the_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and RECORD_ID in code[first : first + 400]
    first_change = code.index("CREATE VIEW")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < first_change
    for message in ("these roles do not exist", "is not an inheriting member of pgdt_transform", "pgdt_transform lacks USAGE on canonical",
                    "is not an inheriting member of pgdt_read", "pgdt_read lacks USAGE on canonical", "these relations do not exist yet",
                    f"do not have the columns the view {VIEW} is written for", "already exists; this migration never replaces a view"):
        assert code.index(message) < first_change, message
    for rel in BEHIND:
        assert f"'{rel}'" in code[:first_change], rel


def test_grants_yml_declares_the_view_under_the_migration_and_nothing_else():
    assert GRANTS["select_by_migration"][ID] == [VIEW]
    for key in ("views_by_migration", "usage_by_migration", "policies_by_migration"):
        assert ID not in (GRANTS.get(key) or {}), key


def test_it_grants_select_on_the_view_to_the_two_layer_roles_and_no_membership():
    code = _code(SQL)
    grants = re.findall(r"^\s*GRANT ([^;]*);", code, re.M)
    assert grants == [f"SELECT ON {VIEW} TO {GRANTS['layer_role']}", f"SELECT ON {VIEW} TO pgdt_read"]
    assert "PUBLIC" not in _before_assertions()
    statements = re.findall(r"^\s*([A-Z]+)\b", _before_assertions(), re.M)
    assert not set(statements) & {"ALTER", "DROP", "UPDATE", "DELETE", "TRUNCATE", "REFRESH", "COPY"}
    assert "aclexplode(c.relacl)" in code and "NOT IN (0, c.relowner, 'pgdt_transform'::regrole)" in code and f"REVOKE ALL ON {VIEW} FROM %s" in code


def test_nothing_is_granted_on_the_relations_behind_the_view_and_the_migration_asserts_it():
    before = _before_assertions()
    for rel in BEHIND:
        assert not re.search(rf"GRANT[^;]*{re.escape(rel)}\b", before), rel
        assert rel not in GRANTS["select"] and not any(rel in rels for rels in GRANTS["select_by_migration"].values()), rel
    code = _code(SQL)
    assert "(VALUES ('dbt_runner'), ('dbt_dev_runner'), ('pgdt_transform')) v(r)" in code
    assert "has_any_column_privilege(v.r, t.rel, 'SELECT')" in code and "a relation behind the view" in code


def test_the_view_holds_the_runners_queries_as_they_were():
    view = _view()
    assert view.startswith(f"CREATE VIEW {VIEW} WITH (security_barrier = true) AS WITH pick AS (")
    for fragment in MOVED:
        assert fragment in view, fragment
    assert re.findall(r"SELECT '([a-z_0-9]+)'", view) == ITEMS
    assert "SELECT 'share_sum_pv1'::text AS item, utility::text AS utility, round(sum(w_pv1)::numeric, 9)::double precision AS observed, count(w_pv1) AS n" in view
    assert view.count("UNION ALL") == len(ITEMS) - 1
    assert not re.search(r"\b(CASE|totalgen_lowhi_mw \*|w_pv1 \*|SELECT \*)\b", view)          # no fitted value leaves the store, and no rewrite


def test_the_migration_asserts_the_views_columns_barrier_grants_ci_login_and_catalogue_row():
    code = _code(SQL.split("-- 3. the assertions")[1])
    assert f"IS DISTINCT FROM '{','.join(COLUMNS)}'" in code
    assert code.count("security_barrier=true") == 1
    assert "WHERE p.privs IS DISTINCT FROM 'SELECT';" in code and "the view is granted to more than pgdt_transform and pgdt_read" in code
    assert "m.member = to_regrole('pgdt_ci_ro') AND m.roleid <> to_regrole('pgdt_read')" in code
    assert f"has_table_privilege('pgdt_ci_ro', '{VIEW}', 'SELECT')" in code
    assert "table_name = 'v_pv_weight_check' AND usage = 'evaluation_only'" in code
    assert "SET LOCAL ROLE dbt_runner" in code and "reads no row of it" in code and code.count(f"SELECT EXISTS (SELECT 1 FROM {VIEW})") == 2


def _source_table():
    inputs = yaml.safe_load((REPO / "dbt" / "models" / "sources_inputs.yml").read_text(encoding="utf-8"))["sources"]
    (owning,) = [s for s in inputs if s["name"] == "canonical_pv_check"]
    return owning, owning["tables"]


def test_the_catalogue_row_is_evaluation_only_and_agrees_with_the_source():
    row = re.search(r"INSERT INTO metadata\.table_catalog[^;]*;", _before_assertions()).group(0)
    assert "('canonical', 'v_pv_weight_check'," in row and "ON CONFLICT (schema_name, table_name) DO NOTHING" in row
    (sensitivity,) = re.findall(rf"'migrate_{ID}', '(\w+)', 'platform', 'evaluation_only'\)", row)
    _, (table,) = _source_table()
    # fitted inputs: never public. The row is written with the retired value, which migrate_202612221800 rewrites to internal, the declared one (#1502)
    assert sensitivity == retired_sensitivity() and table["config"]["meta"]["sensitivity"] == "internal"


def test_the_reset_role_closes_the_file_and_nothing_after_it_depends_on_the_running_role():
    code = _code(SQL)
    tail = code[code.index("RESET ROLE;"):]
    assert code.count("RESET ROLE") == 1
    assert re.fullmatch(r"RESET ROLE;\s+IF owner_seen AND NOT seen THEN\s+RAISE EXCEPTION '[^']*';\s+END IF;\s+END \$\$;\s*", tail)


def test_the_source_rides_the_migration_and_the_contract_test_reads_it():
    owning, (table,) = _source_table()
    assert owning["schema"] == "canonical" and owning["meta"] == {"grant_migration": ID}
    assert table["name"] == "v_pv_weight_check" and [c["name"] for c in table["columns"]] == COLUMNS
    meta = table["config"]["meta"]
    assert {k: meta[k] for k in ("usage", "owner", "update_freq", "source")} == {"usage": "evaluation_only", "owner": "platform", "update_freq": None, "source": f"migrate_{ID}"}
    text = (REPO / "dbt" / "tests" / "contracts" / CONTRACT_TEST).read_text(encoding="utf-8")
    assert "source('canonical_pv_check', 'v_pv_weight_check')" in text
    models = "\n".join(p.read_text(encoding="utf-8") for p in (REPO / "dbt" / "models").rglob("*.sql"))
    assert "canonical_pv_check" not in models                                                  # no model reads it
