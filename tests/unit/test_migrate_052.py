"""migrate_052 (what dbt_runner may read to rebuild the feed-in-tariff city totals and the residential PV allocation): what needs no database.

The database side is rehearsed on a throwaway server and recorded in the pull request: the grants and the two views appear, the role reads all five and cannot reach the schema
staging, and each of eleven faults stops the migration with its own message. These tests keep the committed file tied to what dbt/grants.yml says, keep the refusal and the preconditions
first, and pin the five relations and the two views (every row and column of one staging table, no filter, no join, the barrier on).

One of the two views, canonical.v_fit_pv_city_solar, was dropped by migrate_066 with dbt_runner's SELECT on it (its one reader was a retired strangler proof), so grants.yml
holds four of the five relations and one of the two views; the file of 052 is history and still creates both. DROPPED names the difference.
"""

import pathlib
import re

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]

FILE = REPO / "db" / "migrate_052_dbt_fit_city_and_census.sql"
SQL = FILE.read_text(encoding="utf-8")
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
SELECT = GRANTS["select_by_migration"]["052"]
TABLES = ["public_data.fit_b_city", "public_data.census_mesh_1km", "public_data.census_dwelling_mesh_1km"]
V_XWALK = "canonical.v_fit_city_xwalk"
V_SOLAR = "canonical.v_fit_pv_city_solar"
STAGING = ["staging.fit_city_xwalk", "staging.fit_pv_city_solar"]
DROPPED = {V_SOLAR: "066"}                       # a relation this file created and grants.yml no longer lists, and the migration that dropped it


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _before_assertions(code):
    """The statements before the closing assertions. The marker is a comment, so it is looked for in the file's text and the comments are dropped after."""
    return _code(SQL.split("-- 3. the assertions")[0])


def test_the_first_statement_refuses_any_server_but_the_development_one_and_the_preconditions_come_before_the_changes():
    code = _code(SQL)
    first = code.index("DO $$")
    assert "pg_control_system()" in code[first : first + 400] and "RAISE EXCEPTION" in code[first : first + 700]
    assert code[:first].strip() == ""
    first_change = code.index("CREATE VIEW")
    assert code.index("the role dbt_runner does not exist") < first_change
    assert code.index("lacks USAGE on public_data or canonical") < first_change
    assert code.index("these relations do not exist yet") < first_change
    assert code.index("does not have the columns the view") < first_change
    assert code.index("already exists; this migration never replaces a view") < first_change
    assert code.index("CREATE VIEW") < code.index("GRANT SELECT")


def test_it_grants_select_on_five_relations_and_no_schema_privilege():
    code = _code(SQL)
    assert SELECT == TABLES + [V_XWALK]                                                    # V_SOLAR left grants.yml when migrate_066 dropped it
    assert re.findall(r"GRANT USAGE", code) == []                                          # USAGE on public_data and canonical came from 030
    assert re.findall(r"GRANT (?!SELECT ON)[A-Za-z]+", code) == [] and len(re.findall(r"GRANT", code)) == 1
    start = code.index("GRANT SELECT ON")
    grant = code[start : code.index("TO dbt_runner;", start)]
    assert re.findall(r"[a-z_0-9]+[.][a-z_0-9]+", grant) == SELECT + list(DROPPED)
    assert "PUBLIC" not in _before_assertions(code)                                         # and nothing to PUBLIC
    assert not (GRANTS.get("usage_by_migration") or {}).get("052") and "052" not in (GRANTS.get("policies_by_migration") or {})
    assert "pv_mesh_1km" not in grant                                                       # the served table, which the role already reads, is not touched


def test_the_staging_schema_and_its_tables_are_never_granted_and_the_views_are_the_only_way_in():
    code = _code(SQL)
    assert not re.search(r"GRANT[^;]*staging", _before_assertions(code), re.I)
    assert "staging" not in GRANTS["usage"] and "staging" not in (GRANTS.get("no_access_opened_by_migration") or {})
    assert not any(r.startswith("staging.") for r in list(GRANTS["select"]) + SELECT)
    assert "has_schema_privilege('dbt_runner', 'staging', 'USAGE')" in code                  # asserted closed when the migration runs
    assert "holds a privilege on a relation of staging" in code
    assert "write in public_data or canonical" in code and "can create objects in public_data or canonical" in code


def test_the_views_are_pinned_to_one_staging_table_each_with_every_column_no_filter_and_no_join():
    spec = GRANTS["views_by_migration"]["052"]
    assert spec == {
        V_XWALK: {"from": "staging.fit_city_xwalk", "columns": ["fit_name", "pref_name", "city_name", "rule"]},
    }
    code = _code(SQL)
    created = re.findall(r"CREATE VIEW (\S+) WITH [(]security_barrier = true[)] AS\s+SELECT ([^;]*?)\s+FROM (\S+);", code)
    assert created == [
        (V_XWALK, "fit_name, pref_name, city_name, rule", "staging.fit_city_xwalk"),
        (V_SOLAR, "city_key, res_kw, com_kw, res_cnt, com_cnt", "staging.fit_pv_city_solar"),
    ]
    assert len(re.findall(r"CREATE VIEW", code)) == 2
    for stmt in re.findall(r"CREATE VIEW[^;]*;", code):
        assert not re.search(r"WHERE|JOIN|UNION|LIMIT|GROUP", stmt, re.I), stmt


def test_the_migration_asserts_each_views_columns_text_barrier_rows_and_single_grant_when_it_runs():
    code = _code(SQL)
    for _view, cols in ((V_XWALK, "fit_name,pref_name,city_name,rule"), (V_SOLAR, "city_key,res_kw,com_kw,res_cnt,com_cnt")):
        assert f"IS DISTINCT FROM '{cols}'" in code
        assert f"does not hold every row of staging" in code
    assert code.count("security_barrier=true") == 2
    assert code.count("IS DISTINCT FROM 'SELECT' THEN") == 2                                # dbt_runner holds SELECT and nothing else on each view
    assert code.count("a.grantee = 0") == 2                                                 # and no PUBLIC grant
    assert "SET LOCAL ROLE dbt_runner" in code and "RESET ROLE" in code and "reads no row of it" in code      # readable, not only granted (migrate_048's lesson)


def _view_regexes():
    return re.findall(r"[$]re[$](.*?)[$]re[$]", SQL, re.S)


@pytest.mark.parametrize("which, deparsed", [
    (0, "SELECT fit_name, pref_name, city_name, rule FROM staging.fit_city_xwalk;"),
    (0, 'SELECT fit_city_xwalk.fit_name, fit_city_xwalk.pref_name, fit_city_xwalk.city_name, fit_city_xwalk."rule" FROM staging.fit_city_xwalk;'),
    (1, "SELECT fit_pv_city_solar.city_key, fit_pv_city_solar.res_kw, fit_pv_city_solar.com_kw, fit_pv_city_solar.res_cnt, fit_pv_city_solar.com_cnt FROM staging.fit_pv_city_solar;"),
])
def test_the_text_assertion_accepts_the_views_as_they_are_deparsed(which, deparsed):
    assert re.compile(_view_regexes()[which]).search(deparsed)


@pytest.mark.parametrize("which, widened", [
    (0, "SELECT fit_name, pref_name, city_name, rule FROM staging.fit_city_xwalk WHERE (rule = 1);"),
    (0, "SELECT fit_name, pref_name, city_name FROM staging.fit_city_xwalk;"),
    (0, "SELECT fit_name, pref_name, city_name, rule FROM staging.fit_city_xwalk UNION SELECT fit_name, pref_name, city_name, rule FROM staging.fit_city_xwalk;"),
    (0, "SELECT fit_name, pref_name, city_name, rule FROM staging.fit_city_xwalk JOIN lab_data.pv1_accuracy ON true;"),
    (0, "SELECT fit_name, pref_name, city_name, rule FROM staging.fit_pv_city_solar;"),
    (1, "SELECT city_key, res_kw, com_kw, res_cnt, com_cnt FROM staging.fit_pv_city_solar LIMIT 5;"),
    (1, "SELECT city_key, res_kw, com_kw, res_cnt, com_cnt FROM staging.fit_pv_city_solar_v2;"),
])
def test_the_text_assertion_refuses_a_changed_definition(which, widened):
    assert not re.compile(_view_regexes()[which]).search(widened)


def test_the_assertions_check_the_declared_relations_of_both_schemas():
    code = _code(SQL)
    for schema in ("public_data", "canonical"):
        declared = sorted(set([t for t in GRANTS["select"] if t.startswith(schema + ".")] + [t for m, rels in GRANTS["select_by_migration"].items() if m <= "052" for t in rels if t.startswith(schema + ".")]
                              + [t for t in DROPPED if t.startswith(schema + ".")]
                              + ["canonical.substation_mesh"] * (schema == "canonical")))   # 049's grant, gone from grants.yml since migrate_202612242110 (#1998)
        blocks = re.findall(rf"n.nspname = '{schema}'.*?[)];", code, re.S)
        assert len(blocks) == 1, schema
        pairs = re.findall(rf"[(]'{schema}', '([a-z_0-9]+)'[)]", blocks[0])
        assert sorted(pairs) == sorted(t.split(".")[1] for t in declared), schema
    assert "s NOT IN ('lab_data')" in code                                                 # the schema 047 opened by name is left out of the no-USAGE check, and only that one


def test_the_declared_crosswalk_table_has_the_views_pinned_columns_in_order():
    """staging.fit_city_xwalk, the pinned crosswalk with no generator (IWA-94), is declared under the catalogue-only source staging with the
    columns grants.yml pins on the view over it and the view's own declaration lists, in that order (#2088)."""
    sources = yaml.safe_load((REPO / "dbt" / "models" / "sources_inputs.yml").read_text(encoding="utf-8"))["sources"]
    tables = {(s["name"], t["name"]): t for s in sources for t in s["tables"]}
    table, view = tables.get(("staging", "fit_city_xwalk"), {}), tables[("canonical_fit_views", "v_fit_city_xwalk")]
    columns = [c["name"] for c in table.get("columns") or []]
    assert columns == GRANTS["views_by_migration"]["052"][V_XWALK]["columns"] == [c["name"] for c in view["columns"]]
    assert [c["description"] for c in table["columns"]] == [c["description"] for c in view["columns"]]


def test_the_view_migrate_066_dropped_is_gone_from_grants_yml_and_the_dbt_project_and_066_drops_it():
    for rel, mig in DROPPED.items():
        assert rel not in [t for rels in GRANTS["select_by_migration"].values() for t in rels]
        assert rel not in {v for views in GRANTS["views_by_migration"].values() for v in views}
        later = next((REPO / "db").glob(f"migrate_{mig}_*.sql")).read_text(encoding="utf-8")
        assert f"DROP VIEW {rel};" in later
        for p in (REPO / "dbt" / "models").rglob("*.yml"):
            assert rel.split(".")[1] not in p.read_text(encoding="utf-8"), p.name
