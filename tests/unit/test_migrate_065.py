"""migrate_065 (what dbt_runner may read for the dbt tests of the decision layer: canonical.hosting_capacity and two views): what needs no database.

The database side is not run here: applying the file on pgdt-db and a manual run of the DAG pgdt_dbt prove it. These tests keep the committed file tied to what
dbt/grants.yml says, keep the refusal, the lock timeout and the preconditions first, pin the three relations and the two views (every row of one table, the columns
the tests read and no others, no filter, no join, the barrier on), and keep canonical.demand and lab_data.estimation_run themselves out of the role's reach.
"""

import pathlib
import re
import sys

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
sys.path.insert(0, str(REPO / "tests" / "unit"))
sys.path.insert(0, str(REPO / "dbt"))
import c43_repository as c43  # noqa: E402
import catalogue_facts as cf  # noqa: E402
import migration_engine_reads as mer  # noqa: E402

FILE = REPO / "db" / "migrate_065_dbt_check_inputs.sql"
SQL = FILE.read_text(encoding="utf-8")
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
SELECT = GRANTS["select_by_migration"]["065"]
HC = "canonical.hosting_capacity"
V_DEMAND = "canonical.v_demand_values"
V_RUN = "canonical.v_estimation_run_published"
BEHIND = ["canonical.demand", "lab_data.estimation_run"]


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _before_assertions():
    """The statements before the closing assertions. The marker is a comment, so it is looked for in the file's text and the comments are dropped after."""
    return _code(SQL.split("-- 3. the assertions")[0])


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one_with_its_ledger_row():
    assert mer.refusals(SQL) == []


def test_no_other_file_claims_the_number():
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(65) == 1


def test_the_committed_file_is_lf_and_has_no_placeholder():
    assert b"\r" not in FILE.read_bytes().replace(b"\r\n", b"\n")
    assert re.search(r"^\*\.sql\s+text\s*$", (REPO / ".gitattributes").read_text(encoding="utf-8"), re.M)
    assert "{" not in SQL and "}" not in SQL


def test_the_first_statement_refuses_any_server_but_the_development_one_and_the_preconditions_come_before_the_changes():
    code = _code(SQL)
    first = code.index("DO $$")
    assert "pg_control_system()" in code[first : first + 400] and "RAISE EXCEPTION" in code[first : first + 700]
    assert code[:first].strip() == ""
    first_change = code.index("CREATE VIEW")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < first_change
    for message in ("the role dbt_runner does not exist", "lacks USAGE on canonical", "these relations do not exist yet",
                    "does not have the columns the view canonical.v_demand_values is written for",
                    "does not have the columns the view canonical.v_estimation_run_published is written for",
                    "already exists; this migration never replaces a view"):
        assert code.index(message) < first_change, message
    for rel in [HC] + BEHIND:
        assert code.index(f"PERFORM 1 FROM {rel} LIMIT 1;") < first_change, rel
    assert code.index("CREATE VIEW") < code.index("GRANT SELECT")


def test_it_grants_select_on_the_three_relations_and_nothing_else():
    code = _code(SQL)
    assert SELECT == [HC, V_DEMAND, V_RUN]
    assert re.findall(r"GRANT USAGE", code) == []                                          # USAGE on canonical came from 030
    assert re.findall(r"GRANT (?!SELECT ON)[A-Za-z]+", code) == [] and len(re.findall(r"GRANT", code)) == 1
    start = code.index("GRANT SELECT ON")
    grant = code[start : code.index("TO dbt_runner;", start)]
    assert re.findall(r"[a-z_0-9]+[.][a-z_0-9]+", grant) == SELECT
    assert "PUBLIC" not in _before_assertions()
    statements = re.findall(r"^\s*([A-Z]+)\b", _before_assertions(), re.M)
    assert not set(statements) & {"REVOKE", "ALTER", "DROP", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFRESH", "COPY"}
    assert not (GRANTS.get("usage_by_migration") or {}).get("065") and "065" not in (GRANTS.get("policies_by_migration") or {})
    assert "065" not in (GRANTS.get("no_access_opened_by_migration") or {}).values()


def test_the_views_are_pinned_to_one_table_each_with_the_columns_the_tests_read_no_filter_and_no_join():
    spec = GRANTS["views_by_migration"]["065"]
    assert spec == {
        V_DEMAND: {"from": "canonical.demand", "columns": ["node_id", "run_id", "ts", "demand_mw"]},
        V_RUN: {"from": "lab_data.estimation_run", "columns": ["run_id", "is_published"]},
    }
    code = _code(SQL)
    created = re.findall(r"CREATE VIEW (\S+) WITH [(]security_barrier = true[)] AS\s+SELECT ([^;]*?)\s+FROM (\S+);", code)
    assert created == [(V_DEMAND, "node_id, run_id, ts, demand_mw", "canonical.demand"), (V_RUN, "run_id, is_published", "lab_data.estimation_run")]
    assert len(re.findall(r"CREATE VIEW", code)) == 2
    for stmt in re.findall(r"CREATE VIEW[^;]*;", code):
        assert not re.search(r"WHERE|JOIN|UNION|LIMIT|GROUP", stmt, re.I), stmt
    view_text = " ".join(re.findall(r"CREATE VIEW[^;]*;", code))
    for hidden in ("valid_tier", "confidence", "params", "metrics", "t2_capture_pct", "notes"):
        assert hidden not in view_text, hidden                                             # the answer-key tier and the validation side's figures stay behind the views


def test_the_tables_behind_the_views_are_never_granted_and_the_migration_asserts_it():
    before = _before_assertions()
    for rel in BEHIND:
        assert not re.search(rf"GRANT[^;]*{re.escape(rel)}\b", before), rel
        assert rel not in GRANTS["select"] and not any(rel in rels for rels in GRANTS["select_by_migration"].values()), rel
    assert "ARRAY['canonical.demand', 'lab_data.estimation_run']" in _code(SQL) and "has_any_column_privilege('dbt_runner', r, 'SELECT')" in _code(SQL)
    assert "holds a privilege on a table behind a view of this migration" in SQL


def test_the_migration_asserts_each_views_columns_text_barrier_rows_and_single_grant_when_it_runs():
    code = _code(SQL)
    for view, cols, source in ((V_DEMAND, "node_id,run_id,ts,demand_mw", "canonical.demand"), (V_RUN, "run_id,is_published", "lab_data.estimation_run")):
        assert f"IS DISTINCT FROM '{cols}'" in code, view
        assert f"{view} does not hold every row of {source}" in code, view
    assert code.count("security_barrier=true") == 2
    assert code.count("IS DISTINCT FROM 'SELECT' THEN") == 2                                # dbt_runner holds SELECT and nothing else on each view
    assert code.count("a.grantee = 0") == 2                                                 # and no PUBLIC grant
    assert "SET LOCAL ROLE dbt_runner" in code and "RESET ROLE" in code and "reads no row of it" in code      # readable, not only granted (migrate_048's lesson)


def _view_regexes():
    return re.findall(r"[$]re[$](.*?)[$]re[$]", SQL, re.S)


@pytest.mark.parametrize("which, deparsed", [
    (0, "SELECT node_id, run_id, ts, demand_mw FROM canonical.demand;"),
    (0, "SELECT demand.node_id, demand.run_id, demand.ts, demand.demand_mw FROM canonical.demand;"),
    (1, "SELECT run_id, is_published FROM lab_data.estimation_run;"),
    (1, "SELECT estimation_run.run_id, estimation_run.is_published FROM lab_data.estimation_run;"),
])
def test_the_text_assertion_accepts_the_views_as_they_are_deparsed(which, deparsed):
    assert re.compile(_view_regexes()[which]).search(deparsed)


@pytest.mark.parametrize("which, widened", [
    (0, "SELECT node_id, run_id, ts, demand_mw, valid_tier FROM canonical.demand;"),
    (0, "SELECT node_id, run_id, ts, demand_mw FROM canonical.demand WHERE (valid_tier = 'T1_measured'::text);"),
    (0, "SELECT node_id, run_id, ts, demand_mw FROM canonical.demand JOIN lab_data.pv1_accuracy ON true;"),
    (0, "SELECT node_id, run_id, ts FROM canonical.demand;"),
    (1, "SELECT run_id, is_published, params FROM lab_data.estimation_run;"),
    (1, "SELECT run_id, is_published FROM lab_data.estimation_run LIMIT 5;"),
    (1, "SELECT run_id, is_published FROM lab_data.pv_estimation_run;"),
])
def test_the_text_assertion_refuses_a_changed_definition(which, widened):
    assert not re.compile(_view_regexes()[which]).search(widened)


# A relation of canonical that grants.yml declared when 065 was applied and a later migration dropped, with that migration: the file of 065 is history
# and still names it (the pattern of DROPPED in test_migrate_052.py).
DROPPED_LATER = {"canonical.v_fit_pv_city_solar": "066"}


def test_the_assertions_check_the_declared_relations_of_canonical():
    code = _code(SQL)
    declared = sorted(set([t for t in GRANTS["select"] if t.startswith("canonical.")]
                          + [t for m, rels in GRANTS["select_by_migration"].items() if m <= "065" for t in rels if t.startswith("canonical.")]
                          + list(DROPPED_LATER)))
    for rel, mig in DROPPED_LATER.items():
        assert any((REPO / "db").glob(f"migrate_{mig}_*.sql")), mig
        assert rel not in [t for rels in GRANTS["select_by_migration"].values() for t in rels], rel   # gone from grants.yml
    blocks = re.findall(r"n.nspname = 'canonical' AND c.relkind.*?SELECT'[)]\s+AND [(]n.nspname, c.relname[)] NOT IN [(]VALUES(.*?)[)];", code, re.S)
    assert len(blocks) == 1
    pairs = re.findall(r"[(]'canonical', '([a-z_0-9]+)'[)]", blocks[0])
    assert sorted(pairs) == sorted(t.split(".")[1] for t in declared)                      # the 'not declared' list is every canonical relation grants.yml grants, these included
    assert "can write in canonical" in code and "can create objects in canonical" in code
    assert "s NOT IN ('lab_data')" in code                                                 # the schema 047 opened by name is left out of the no-USAGE check, and only that one


def test_the_sources_ride_065_as_internal_inputs_and_the_declared_table_left_the_undeclared_list():
    inputs = yaml.safe_load((REPO / "dbt" / "models" / "sources_inputs.yml").read_text(encoding="utf-8"))["sources"]
    owning = [s for s in inputs if s["name"] == "canonical_checks"]
    assert len(owning) == 1 and owning[0]["schema"] == "canonical" and owning[0]["meta"] == {"grant_migration": "065"}
    tables = {t["name"]: [c["name"] for c in t.get("columns") or []] for t in owning[0]["tables"]}
    assert tables == {"hosting_capacity": ["node_id"], "v_demand_values": ["node_id", "run_id", "ts", "demand_mw"], "v_estimation_run_published": ["run_id", "is_published"]}
    declared = {f"{s['schema']}.{t['name']}" for s in inputs for t in s["tables"] if not cf.catalogue_only(s, t)}
    assert not set(BEHIND) & declared                                                       # the tables behind the views are not declared for dbt to read (a catalogue_only declaration, #1172, is not read): dbt names only the views
    baseline = c43.baseline()
    assert "warehouse.canonical.hosting_capacity" not in baseline                       # C43: a declared relation leaves the list in the same change
