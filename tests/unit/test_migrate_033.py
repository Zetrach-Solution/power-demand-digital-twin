"""migrate_033 stores the owner's PV generation as area series x station share; a comparison store that feeds nothing.

Reads the migration's text (no database) and holds it to what the Lead ruled: only totalgen_lowhi factorised, the
uniform-shape caveat enforced in every row, the owner's output marked evaluation_only in the catalog, the public cell
shares left unmarked, and no write outside the new objects and the catalog.
"""
import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parents[2]

SQL = (REPO / "db" / "migrate_033_pv_weights.sql").read_text(encoding="utf-8")
CONTRACTS = (REPO / "governance" / "check_contracts.py").read_text(encoding="utf-8")
MARKED = ["grid.pv_station_weight", "grid.pv_weight_report", "grid.v_pv_generation_station",
          "lab_data.pv1_totalgen_regional", "lab_data.pv1_k_monthly", "lab_data.pv1_haihen_capacity", "lab_data.pv1_accuracy",
          "lab_data.pv_estimation_run"]


def _code(sql):
    sql = re.sub(r"--[^\n]*", "", sql)
    return re.sub(r"'(?:[^']|'')*'", "''", sql)


def test_it_creates_three_tables_and_one_view_and_writes_nothing_else():
    code = _code(SQL)
    assert sorted(re.findall(r"CREATE TABLE\s+([a-z_\.0-9]+)", code, re.I)) == \
        ["grid.pv_cell_weight", "grid.pv_station_weight", "grid.pv_weight_report"]
    assert re.findall(r"CREATE VIEW\s+([a-z_\.0-9]+)", code, re.I) == ["grid.v_pv_generation_station"]
    writes = set(re.findall(r"(?:INSERT INTO|DELETE FROM|TRUNCATE|ALTER TABLE|DROP TABLE|UPDATE(?!\s+SET\b))\s+([a-z_\.0-9]+)", code, re.I))
    assert writes <= {"grid.pv_cell_weight", "grid.pv_station_weight", "grid.pv_weight_report", "metadata.table_catalog"}, writes
    assert not re.search(r"\b(?:INSERT INTO|UPDATE|DELETE FROM)\s+lab_data\.", code, re.I)      # the owner's tables are only read


def test_only_totalgen_lowhi_is_factorised_and_the_reason_is_written():
    code = _code(SQL)
    assert "totalgen_lowhi_mw" in code
    assert "gen_tokko_mw" not in code and "jika_mw" not in code                  # out and deferred: not selected anywhere
    assert "gen_tokko_mw" in SQL and "jika_mw" in SQL and "Ask again when there is a use" in SQL


def test_the_caveat_is_not_null_and_checked_in_the_weight_table_and_carried_by_the_view():
    block = re.search(r"CREATE TABLE grid\.pv_station_weight \((.*?)\n\);", SQL, re.S).group(1)
    assert re.search(r"shape_assumption\s+text\s+NOT NULL CHECK \(shape_assumption = 'area_uniform'\)", block)
    assert re.search(r"basis_source\s+text\s+NOT NULL CHECK \(basis_source <> ''\)", block)
    assert re.search(r"provenance\s+text\s+NOT NULL CHECK \(provenance <> ''\)", block)
    view = re.search(r"CREATE VIEW grid\.v_pv_generation_station AS(.*?);\n", SQL, re.S).group(1)
    assert view.count("w.shape_assumption") == 2 and view.count("w.basis_source") == 2 and view.count("w.provenance") == 2


def test_a_station_on_one_side_only_has_null_not_zero_on_the_other():
    assert "side = 'grid_only' AND w_pv1 IS NULL" in SQL and "side = 'pv1_only' AND w_grid IS NULL" in SQL


def test_the_cell_table_carries_the_resolution_labels_like_the_feature_tables():
    block = re.search(r"CREATE TABLE grid\.pv_cell_weight \((.*?)\n\);", _code(SQL), re.S).group(1)
    assert re.search(r"native_resolution\s+text\s+NOT NULL", block) and re.search(r"derivation\s+text\s+NOT NULL", block)
    assert "CONSTRAINT pv_cell_weight_labels CHECK" in block


def test_it_stops_when_a_guard_fails_and_needs_026_027_028_031():
    for needle in ("needs migrate_026, 027 and 031", "needs migrate_028", "is not one row per (utility, ts)",
                   "is not one row per (utility, station_id)", "shares do not sum to 1", "does not reproduce the owner"):
        assert needle in SQL, needle


def test_grants_follow_decision_0003_both_agent_roles_read_the_grid_schema_and_only_select():
    """governance/check_role_grants.py pins that estimation reads everything in grid."""
    code = _code(SQL)
    grants = re.findall(r"GRANT\s+([A-Z, ]+?)\s+ON\s+([a-z_\., \n]+?)\s+TO\s+([a-z_, ]+);", code)
    assert len(grants) == 1 and grants[0][0] == "SELECT"
    objs = set(grants[0][1].replace("\n", " ").replace(" ", "").split(","))
    assert objs == {"grid.pv_cell_weight", "grid.pv_station_weight", "grid.pv_weight_report", "grid.v_pv_generation_station"}
    assert tuple(grants[0][2].replace(" ", "").split(",")) == ("pgdt_estimation", "pgdt_platform")
    assert "REVOKE ALL ON" in code


def test_catalog_marks_the_owners_output_evaluation_only_and_the_cell_shares_reference():
    rows = dict(re.findall(r"\('(?:grid|lab_data)', '([a-z_0-9]+)',.*?'migrate_033', '\w+', 'platform', '(\w+)'\)", SQL, re.S))
    assert rows == {"pv_cell_weight": "reference", "pv_station_weight": "evaluation_only", "pv_weight_report": "evaluation_only",
                    "v_pv_generation_station": "evaluation_only", "pv1_totalgen_regional": "evaluation_only",
                    "pv1_k_monthly": "evaluation_only", "pv1_haihen_capacity": "evaluation_only", "pv1_accuracy": "evaluation_only",
                    "pv_estimation_run": "evaluation_only"}
    assert "'estimation_input'" not in SQL


def test_the_catalog_rows_mark_exactly_the_owners_output():
    rows = re.findall(r"\('(grid|lab_data)', '([a-z_0-9]+)', '(?:[^']|'')*', 'migrate_033', '\w+', 'platform', '(\w+)'\)", SQL)
    marked_in_sql = {f"{s}.{t}" for s, t, u in rows if u == "evaluation_only"}
    assert marked_in_sql == set(MARKED)


def test_the_contract_is_the_dbt_test_and_the_comparison_stays_reported_not_bounded():
    # C37 left the runner for dbt/tests/contracts/c37_*.sql (#1475, tests/unit/test_c37.py); the comparison stays in grid.pv_weight_report, and no test bounds it
    assert "# C37 " not in CONTRACTS and "TV_BOUND" not in CONTRACTS
    assert "'tv_distance'" in SQL
    readme = (REPO / "dbt" / "tests" / "contracts" / "README.md").read_text(encoding="utf-8")
    assert "stays queryable in `grid.pv_weight_report`, and no test bounds it" in readme


def test_the_sensitivity_of_a_table_fitted_to_an_examiner_statistic_is_lab_and_overwrites_an_old_public():
    """An existing pv1 catalog row that said public is brought into line: usage AND sensitivity are updated."""
    assert "SET usage = EXCLUDED.usage, sensitivity = EXCLUDED.sensitivity" in SQL
    rows = re.findall(r"\('(?:grid|lab_data)', '([a-z_0-9]+)', '(?:[^']|'')*', 'migrate_033', '(\w+)', 'platform', '\w+'\)", SQL)
    sens = dict(rows)
    assert sens["pv_cell_weight"] == "public"
    assert all(v == "lab" for k, v in sens.items() if k != "pv_cell_weight"), sens
