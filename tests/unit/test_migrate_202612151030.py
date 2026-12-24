"""migrate_202612151030 (pgdt_transform may read the four inputs of the substation load engine that dbt could not read: the capacity lists and the economic census
as they are, the area PV potential and the area PV curtailment through two views, the second without the actual output): what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests keep the
committed file tied to what dbt/grants.yml says, keep the refusal, the lock timeout and the preconditions first, pin the two views (every row, the declared columns
and no other, no join, the barrier on), grant them and the two tables to the layer role alone, keep the tables behind the views out of reach for dbt, and keep the
closing RESET ROLE in the last block. The potential PV's schema is dt/db's ESTIMATES_SCHEMA, named once (a retired spelling: docs/architecture/model.yaml, `names`).
"""

import pathlib
import re
import sys

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "unit"))
sys.path.insert(0, str(REPO / "dbt"))
import c43_repository as c43  # noqa: E402
import catalogue_facts as cf  # noqa: E402
import renamed_relations as rr  # noqa: E402

from dt.db.client import ESTIMATES_SCHEMA  # noqa: E402

VERSION = "202612151030"
FILE = REPO / "db" / f"migrate_{VERSION}_dbt_engine_inputs.sql"
SQL = FILE.read_text(encoding="utf-8")
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI
TABLES = ["canonical.haihen_roster", "public_data.econ_census_mesh_1km"]
VIEWS = {
    "canonical.v_pv_regional_gen": {"from": f"{ESTIMATES_SCHEMA}.pv_regional_gen", "columns": ["utility", "ts", "pv_potential_mw", "fy"]},
    "canonical.v_pv_curtailment": {"from": "public_data.pv_curtailment", "columns": ["utility", "ts", "pv_curtail_mw"]},
}
# migrate_202612231800 renamed the curtailment table after this file was applied: the file names the table as it was, dbt/grants.yml as it is.
_AS_IT_WAS = {new: old for old, new in rr.RENAMED.items()}
OLD_CURTAILMENT = _AS_IT_WAS["public_data.pv_curtailment"].split(".")[1]
AT_APPLY = {view: {**spec, "from": _AS_IT_WAS.get(spec["from"], spec["from"])} for view, spec in VIEWS.items()}


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _before_assertions():
    return _code(SQL.split("-- 4. the assertions")[0])


def test_the_version_is_a_timestamp_after_every_numbered_migration():
    assert re.fullmatch(r"\d{12}", VERSION) and VERSION.startswith("2026")
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(int(VERSION)) == 1 and int(VERSION) > max(n for n in numbers if n < 1000)


def test_the_committed_file_is_lf_and_has_no_placeholder():
    assert b"\r" not in FILE.read_bytes()
    assert "{" not in SQL and "}" not in SQL


def test_the_header_names_its_reversal_and_why():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert "-- Reversal: REVOKE SELECT ON canonical.haihen_roster, public_data.econ_census_mesh_1km FROM pgdt_transform;" in header
    assert all(f"DROP VIEW {v};" in header for v in VIEWS)
    assert "#1101" in header and "decision 0006" in header and "pv_actual_mw" in header


def test_the_first_statement_refuses_any_server_but_the_warehouse_of_record_and_the_preconditions_come_before_the_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and RECORD_ID in code[first : first + 400]
    first_change = code.index("CREATE VIEW")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < first_change
    for message in ("these roles do not exist", "is not an inheriting member of pgdt_transform", "pgdt_transform lacks USAGE on canonical or public_data",
                    "these relations do not exist yet", "already exists; this migration never replaces a view"):
        assert code.index(message) < first_change, message
    for view, spec in AT_APPLY.items():
        assert f"ARRAY[{', '.join(repr(c) for c in spec['columns'])}]" in code[:first_change], view
        assert code.index(f"PERFORM 1 FROM {spec['from']} LIMIT 1;") < first_change
    for table in TABLES:
        assert code.index(f"PERFORM 1 FROM {table} LIMIT 1;") < first_change


def test_grants_yml_declares_the_four_relations_and_the_two_views_under_this_version_and_nothing_else():
    assert GRANTS["select_by_migration"][VERSION] == [*TABLES, *VIEWS]
    assert GRANTS["views_by_migration"][VERSION] == VIEWS
    for key in ("usage_by_migration", "policies_by_migration", "owns_schema_by_migration", "dev_schema_by_migration"):
        assert VERSION not in (GRANTS.get(key) or {}), key
    assert VERSION not in (GRANTS.get("no_access_opened_by_migration") or {}).values()


def test_it_grants_select_alone_to_the_layer_role_and_no_membership():
    grants = re.findall(r"^\s*GRANT ([^;]*);", _code(SQL), re.M)
    assert grants == [f"SELECT ON {', '.join(VIEWS)} TO {GRANTS['layer_role']}", f"SELECT ON {', '.join(TABLES)} TO {GRANTS['layer_role']}"]
    assert "PUBLIC" not in _before_assertions() and "pgdt_read" not in _before_assertions()
    statements = re.findall(r"^\s*([A-Z]+)\b", _before_assertions(), re.M)
    assert not set(statements) & {"REVOKE", "ALTER", "DROP", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFRESH", "COPY"}


def test_it_strips_the_grants_canonicals_default_privileges_hand_the_new_views():
    code = _before_assertions()
    assert "aclexplode(c.relacl)" in code and "NOT IN (0, c.relowner, 'pgdt_transform'::regrole)" in code
    assert "EXECUTE format('REVOKE ALL ON %s FROM %s', v, g);" in code
    assert all(f"'{v}'::regclass" in code for v in VIEWS)


def test_each_view_is_every_row_of_its_table_with_the_declared_columns_alone():
    code = _code(SQL)
    created = re.findall(r"CREATE VIEW (\S+) WITH [(]security_barrier = true[)] AS\s+SELECT ([^;]*?)\s+FROM ([^\s;]+);", code)
    assert created == [(v, ", ".join(spec["columns"]), spec["from"]) for v, spec in AT_APPLY.items()]
    assert len(re.findall(r"CREATE VIEW", code)) == 2
    for stmt in re.findall(r"CREATE VIEW[^;]*;", code):
        assert not re.search(r"JOIN|UNION|LIMIT|GROUP|WHERE|SELECT \*", stmt, re.I)


def test_the_curtailment_view_never_carries_the_actual_output():
    code = _code(SQL)
    stmt = re.search(r"CREATE VIEW canonical.v_pv_curtailment[^;]*;", code).group(0)
    assert "pv_actual_mw" not in stmt and "pv_actual_mw" not in VIEWS["canonical.v_pv_curtailment"]["columns"]
    assert "'utility,ts,pv_curtail_mw'" in code                                                  # the assertion of its column list


def test_the_tables_behind_the_views_are_never_granted_and_the_migration_asserts_it():
    granted = set(GRANTS["select"]).union(*GRANTS["select_by_migration"].values())
    for spec in [*VIEWS.values(), *AT_APPLY.values()]:
        assert not re.search(rf"GRANT[^;]*{re.escape(spec['from'])}\b", _before_assertions())
        assert spec["from"] not in granted
    code = _code(SQL)
    assert "has_any_column_privilege(v.r, t, 'SELECT')" in code and "a privilege on a table behind a view" in code


def test_the_migration_asserts_the_views_columns_text_barrier_rows_and_grants():
    code = _code(SQL)
    for view, spec in AT_APPLY.items():
        assert f"IS DISTINCT FROM '{','.join(spec['columns'])}'" in code
        assert f"(SELECT count(*) FROM {view}) <> (SELECT count(*) FROM {spec['from']})" in code
    assert "security_barrier=true" in code and "the views are granted more than SELECT to pgdt_transform" in code
    assert code.count("$re$") == 4


def test_the_assertions_check_the_declared_relations_of_canonical():
    code = _code(SQL)
    declared = sorted({t for t in GRANTS["select"] if t.startswith("canonical.")}
                      | {t for m, rels in GRANTS["select_by_migration"].items() if (len(m) == 3 or m <= VERSION) for t in rels if t.startswith("canonical.")}
                      | {"canonical.substation_mesh"})                         # 049's grant, gone from grants.yml since migrate_202612242110 dropped it (#1998)
    blocks = re.findall(r"n.nspname = 'canonical' AND c.relkind.*?SELECT'[)]\s+AND [(]n.nspname, c.relname[)] NOT IN [(]VALUES(.*?)[)];", code, re.S)
    assert len(blocks) == 1
    assert sorted(re.findall(r"[(]'canonical', '([a-z_0-9]+)'[)]", blocks[0])) == [t.split(".")[1] for t in declared]
    assert "can write in canonical or public_data" in code and "can create objects in canonical or public_data" in code
    assert "(VALUES ('validation'), ('proprietary'))" in code and "CASE WHEN to_regnamespace(w.s) IS NULL THEN false" in code


def test_the_reset_role_is_in_the_last_block_and_only_the_check_follows_it():
    code = _code(SQL)
    assert code.count("RESET ROLE") == 1 and code.count("SET LOCAL ROLE dbt_runner") == 1
    tail = code[code.index("RESET ROLE;"):]
    assert re.fullmatch(r"RESET ROLE;\s+FOR i IN 1 \.\. array_length\(rels, 1\) LOOP\s+IF owner_seen\[i\] AND NOT seen\[i\] THEN\s+RAISE EXCEPTION '[^']*', rels\[i\];"
                        r"\s+END IF;\s+END LOOP;\s+END \$\$;\s*", tail)
    assert all(f"'{r}'" in code[code.rindex("DO $$"):] for r in [*TABLES, *VIEWS])


def test_the_view_text_is_deparsed_with_every_schema_named():
    code = _code(SQL)
    assert code.index("set_config('search_path', 'pg_catalog', true)") < code.index("pg_get_viewdef(") < code.rindex("set_config('search_path', path_before, true)")


def _view_regexes():
    return [re.compile(one) for one in re.findall(r"[$]re[$](.*?)[$]re[$]", SQL, re.S)]


@pytest.mark.parametrize("which, deparsed", [
    (0, f"SELECT utility, ts, pv_potential_mw, fy FROM {ESTIMATES_SCHEMA}.pv_regional_gen;"),
    (0, f"SELECT pv_regional_gen.utility, pv_regional_gen.ts, pv_regional_gen.pv_potential_mw, pv_regional_gen.fy FROM {ESTIMATES_SCHEMA}.pv_regional_gen;"),
    (1, f"SELECT utility, ts, pv_curtail_mw FROM public_data.{OLD_CURTAILMENT};"),
    (1, f"SELECT {OLD_CURTAILMENT}.utility, {OLD_CURTAILMENT}.ts, {OLD_CURTAILMENT}.pv_curtail_mw FROM public_data.{OLD_CURTAILMENT};"),
])
def test_the_text_assertion_accepts_the_view_as_it_is_deparsed(which, deparsed):
    assert _view_regexes()[which].search(deparsed)


@pytest.mark.parametrize("which, widened", [
    (1, f"SELECT utility, ts, pv_curtail_mw, pv_actual_mw FROM public_data.{OLD_CURTAILMENT};"),
    (1, f"SELECT utility, ts, pv_actual_mw FROM public_data.{OLD_CURTAILMENT};"),
    (1, f"SELECT utility, ts, pv_curtail_mw FROM public_data.{OLD_CURTAILMENT} WHERE (true);"),
    (1, f"SELECT utility, ts, pv_curtail_mw FROM public.{OLD_CURTAILMENT};"),
    (0, f"SELECT utility, ts, pv_potential_mw, fy FROM {ESTIMATES_SCHEMA}.pv_regional_gen JOIN validation.station_key_map ON true;"),
    (0, f"SELECT utility, ts, pv_potential_mw FROM {ESTIMATES_SCHEMA}.pv_regional_gen;"),
])
def test_the_text_assertion_refuses_a_changed_definition(which, widened):
    assert not _view_regexes()[which].search(widened)


def test_the_sources_ride_this_version_and_the_engine_input_models_read_them():
    inputs = yaml.safe_load((REPO / "dbt" / "models" / "sources_inputs.yml").read_text(encoding="utf-8"))["sources"]
    owning = {s["name"]: s for s in inputs if (s.get("meta") or {}).get("grant_migration") == VERSION}
    assert set(owning) == {"canonical_engine_inputs", "public_data_engine_inputs"}
    declared = {f"{s['schema']}.{t['name']}": [c["name"] for c in t["columns"]] for s in owning.values() for t in s["tables"]}
    assert set(declared) == {*TABLES, *VIEWS}
    assert all(declared[v] == spec["columns"] for v, spec in VIEWS.items())
    models = REPO / "dbt" / "models" / "engine_inputs" / "substation_load"
    reads = {p.stem: p.read_text(encoding="utf-8") for p in models.glob("*.sql")}
    for model, (source, table) in {"substation_load_capacity_tables": ("canonical_engine_inputs", "haihen_roster"),
                                   "substation_load_economic_census_cells": ("public_data_engine_inputs", "econ_census_mesh_1km"),
                                   "substation_load_area_pv_potential": ("canonical_engine_inputs", "v_pv_regional_gen"),
                                   "substation_load_area_pv_curtailment": ("canonical_engine_inputs", "v_pv_curtailment")}.items():
        assert f"source('{source}', '{table}')" in reads[model], model


def test_the_declared_tables_leave_the_undeclared_list_and_the_tables_behind_the_views_stay_on_it():
    """A table behind a view stays on the list or is declared for the catalogue alone (a catalogue_only source, #1172): never by a source dbt reads."""
    listed = {rel.split(".", 1)[1] for rel in c43.baseline()}
    inputs = [s for name in ("sources.yml", "sources_inputs.yml") for s in yaml.safe_load((REPO / "dbt" / "models" / name).read_text(encoding="utf-8"))["sources"]]
    catalogued = {f"{s['schema']}.{t['name']}" for s in inputs for t in s["tables"] if cf.catalogue_only(s, t)}      # either file (#1500)
    assert not set(TABLES) & listed
    assert {spec["from"] for spec in VIEWS.values()} <= listed | catalogued
