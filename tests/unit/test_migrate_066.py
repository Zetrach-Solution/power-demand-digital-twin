"""migrate_066 (canonical.mesh_city_map, staging.fit_pv_city_solar and public_data.pv_mesh_1km become views over the prod target's builds of their dbt models,
and canonical.v_fit_pv_city_solar is dropped) and its rollback file: what needs no database.

The database side is not run here. These tests keep the refusal, the lock timeout and every precondition before the first DROP, the bound on the difference
from the hand-built tables (none: the keys both ways, the rows both ways on every column, the same row count), pin the three views the swap creates to the
builder's columns over dbt_prod in dependency order, keep the readers' grants and the closing assertions, keep the rollback
equal to the builder's tables and migrate_052's view, and keep the builder and the three strangler proofs retired.
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

FILE = REPO / "db" / "migrate_066_pv_mesh_from_dbt_prod.sql"
ROLLBACK_FILE = REPO / "db" / "rollback" / "066_pv_mesh_from_dbt_prod_before.sql"
SQL = FILE.read_text(encoding="utf-8")
ROLLBACK = ROLLBACK_FILE.read_text(encoding="utf-8")
# the readers' names, their models and the builder's columns with their types (format_type()), in dependency order
RELATIONS = [
    ("canonical.mesh_city_map", "dbt_prod.mesh_city_map", "mesh_city_map", ["mesh_1km", "city_code", "city_key", "method"],
     "mesh_1km text, city_code text, city_key text, method text", "mesh_1km"),
    ("staging.fit_pv_city_solar", "dbt_prod.fit_pv_city_solar", "fit_pv_city_solar", ["city_key", "res_kw", "com_kw", "res_cnt", "com_cnt"],
     "city_key text, res_kw numeric, com_kw numeric, res_cnt numeric, com_cnt numeric", "city_key"),
    ("public_data.pv_mesh_1km", "dbt_prod.pv_mesh_1km", "pv_mesh_1km", ["mesh_1km", "pv_res_kw", "city_key", "method"],
     "mesh_1km text, pv_res_kw numeric, city_key text, method text", "mesh_1km"),
]
DROPPED = "canonical.v_fit_pv_city_solar"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _norm(text):
    return re.sub(r"\s+", " ", _code(text)).strip().lower()


def _strings_out(text):
    return re.sub(r"'(?:[^']|'')*'", "''", text)


def _array(block, name):
    m = re.search(rf"{name} constant text\[\] := ARRAY\[(.*?)\];", block, re.S)
    return re.findall(r"'([^']*)'", m.group(1))


def _models():
    return {m["name"]: m for m in yaml.safe_load((REPO / "dbt" / "models" / "schema.yml").read_text(encoding="utf-8"))["models"]}


def test_it_reads_the_schema_of_the_prod_target():
    project = yaml.safe_load((REPO / "dbt" / "dbt_project.yml").read_text(encoding="utf-8"))
    assert project["vars"]["target_schemas"]["prod"] == "dbt_prod"
    for _, model, *_ in RELATIONS:
        assert f"FROM {model};" in SQL


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one_with_its_ledger_row():
    assert mer.refusals(SQL) == [] and mer.refusals(ROLLBACK) == []


def test_no_other_file_claims_the_number():
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(66) == 1


def test_the_hash_the_ledger_records_is_the_hash_of_the_committed_lf_blob_on_an_lf_or_a_crlf_checkout():
    for path in (FILE, ROLLBACK_FILE):
        assert b"\r" not in path.read_bytes().replace(b"\r\n", b"\n"), path.name
    assert re.search(r"^\*\.sql\s+text\s*$", (REPO / ".gitattributes").read_text(encoding="utf-8"), re.M)


def test_no_engine_query_names_a_relation_of_the_file():
    """The three relations are upstream of canonical.substation_pv, which the engine reads, but no engine query names them, so the rehearsal does not apply."""
    named = {rel for (stored, model, *_ ) in RELATIONS for rel in (stored, model)} | {DROPPED}
    engine_reads = {o for _, _, s in mer.engine_queries() for o in mer.objects(s)}
    assert "canonical.substation_pv" in engine_reads                                           # the recording works: the engine's PV input is there
    assert not named & engine_reads


def test_the_pinned_columns_are_the_models_in_both_blocks_and_each_model_is_a_materialized_view_dbt_never_replaces():
    blocks = _code(SQL).split("DO $$")
    for block in (blocks[2], blocks[3]):                                                         # the preconditions and the closing assertions
        assert _array(block, "stored") == [r[0] for r in RELATIONS]
        assert _array(block, "model") == [r[1] for r in RELATIONS]
        assert _array(block, "typed") == [r[4] for r in RELATIONS]
    assert _array(blocks[2], "cols") == [", ".join(r[3]) for r in RELATIONS]
    assert _array(blocks[2], "keys") == [r[5] for r in RELATIONS]
    models = _models()
    for _, _, name, columns, typed, _ in RELATIONS:
        assert [c["name"] for c in models[name]["columns"]] == columns, name
        assert ", ".join(t.split(" ")[0] for t in typed.split(", ")) == ", ".join(columns)
        assert {k: v for k, v in models[name]["config"].items() if k != "meta"} == {"materialized": "materialized_view"}, name


def test_the_first_statement_refuses_any_server_but_the_development_one_and_every_precondition_comes_before_the_first_drop():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first:first + 400] and "'7652183840304943142'" in code[first:first + 700]
    drop = code.index("DROP VIEW canonical.v_fit_pv_city_solar;")
    assert drop < min(code.index(f"DROP TABLE {r[0]};") for r in RELATIONS)
    assert code.index("SET LOCAL lock_timeout = '10s'") < drop
    for precondition in ("apply migrate_061 first", "migrate_052 is not in the ledger", "does not exist: trigger the DAG pgdt_dbt",
                         "is not a materialized view (relkind", "not by dbt_runner", "is not populated", "EXECUTE format('SELECT 1 FROM %s LIMIT 1', model[i])",
                         "expected the builder''s", "which is not a superuser", "the columns differ", "has row-level security", "the trigger(s)",
                         "depend(s) on %: a DROP would stop on it", "the foreign key(s)", "has no catalogue row", "is not migrate_052''s view",
                         "does not read staging.fit_pv_city_solar alone", "depend(s) on canonical.v_fit_pv_city_solar", "grants more than SELECT, or anything to PUBLIC",
                         "IN SHARE ROW EXCLUSIVE MODE", "one row per key", "only: the difference must be zero", "differ between % and % in a column",
                         "a duplicate in the table"):
        assert code.index(precondition) < drop, precondition
    assert code.index("already the views over dbt_prod") < drop and "RETURN;" in code[:drop]       # a second run skips the swap
    assert code.index("a state no run of this file leaves") < drop                                   # and a mixture refuses
    assert code.index("EXECUTE format('SELECT 1 FROM %s LIMIT 1', model[i])") < code.index("LOCK TABLE")
    lock = re.search(r"LOCK TABLE ([^;]*?) IN SHARE ROW EXCLUSIVE MODE;", code).group(1)
    assert [t.strip() for t in lock.split(",")] == [r[0] for r in RELATIONS]
    # the one dependent view allowed is the dropped one, and only on the city totals (the second relation)
    assert "AND NOT (i = 2 AND w.ev_class = to_regclass('canonical.v_fit_pv_city_solar'))" in code


def test_the_bound_on_the_difference_is_zero_rows_with_no_count_pinned_and_no_tolerance():
    code = _code(SQL)
    assert "The difference must be zero rows:" in SQL and "the Lead counts it read only on pgdt-db before applying" in SQL
    diffs = re.findall(r"EXECUTE format\('SELECT count\(\*\) FROM \(\(SELECT %1\$s FROM %2\$s EXCEPT SELECT %1\$s FROM %3\$s\) UNION ALL "
                       r"\(SELECT %1\$s FROM %3\$s EXCEPT SELECT %1\$s FROM %2\$s\)\) \w',\s+(\w+)\[i\], model\[i\], stored\[i\]\) INTO diff;", code)
    assert diffs == ["keys", "cols"]                                                              # both ways, on the key and on every column
    assert code.count("IF diff <> 0 THEN") == 2 and "IF n_stored <> n_rows THEN" in code and "IF n_rows = 0 OR n_rows <> n_keys THEN" in code
    assert "1e-12" not in code and "expected_" not in code and "max_" not in code and "tolerance" not in code.lower()


def test_the_swap_drops_one_view_and_three_tables_in_dependency_order_and_creates_three_views_with_the_readers_grants():
    code = _norm(SQL)
    drops = re.findall(r"\bdrop (\w+) ([\w.()]+)", _strings_out(code))
    assert drops == [("view", DROPPED)] + [("table", r[0]) for r in RELATIONS]
    created = re.findall(r"create view ([\w.]+) as select ([^;]*?) from ([\w.]+);", code)
    assert created == [(r[0], ", ".join(r[3]), r[1]) for r in RELATIONS]
    assert "cascade" not in _strings_out(code)
    assert "execute format('alter view %s owner to %i', stored[i], owners[i]);" in code        # each table's owner, a superuser
    assert "on schema dbt_prod" not in code and not re.search(r"grant [^;]* on [^;]*dbt_prod", code)
    assert "execute format('revoke all on %s from public', stored[i]);" in code
    assert "execute format('revoke insert, update, delete, truncate, references, trigger on %s from %i', stored[i], r);" in code
    assert "execute format('grant select on %s to %i', stored[i], r);" in code
    assert "insert into metadata.table_catalog" not in code and len(re.findall(r"source = 'migrate_066' where", code)) == 3   # three rows updated, none added
    assert "delete from metadata.table_catalog where schema_name = 'canonical' and table_name = 'v_fit_pv_city_solar';" in code
    assert re.findall(r"insert into ([\w.]+)", code) == ["canonical.correction_log", "canonical.correction_log"]   # per relation in a loop, and the dropped view


def test_the_closing_assertions_check_each_view_its_readers_the_dropped_view_and_the_count():
    code = _code(SQL)
    tail = code[code.rindex("DO $$"):]
    for asserted in ("is not a view (relkind", "is not owned by a superuser", "security_invoker", "does not read % alone", "is not a materialized view",
                     "is not owned by dbt_runner", "expected the builder''s", "differ in their columns or types",
                     "grants more than SELECT, or anything to PUBLIC", "PUBLIC holds a privilege on %", "holds a privilege on the schema dbt_prod",
                     "SET LOCAL ROLE %I", "reads no row of it", "dbt_runner owns % or is a member of its owner", "before the swap it held",
                     "has no line for % from migrate_066", "does not name migrate_066", "contract C28 holds one", "v_fit_pv_city_solar still exists",
                     "the grant of migrate_051", "the grant of migrate_030", "can create objects in canonical, public_data or staging",
                     "can enter the schema staging"):
        assert asserted in tail, asserted
    assert "RESET ROLE" in tail and tail.index("SET LOCAL ROLE") < tail.index("RESET ROLE")


def test_no_nda_data_is_named():
    for text in (SQL, ROLLBACK):
        code = _code(text)
        assert "proprietary" not in code
    reads = set(re.findall(r"\b(?:from|join)\s+([a-z_]{3,}\.[a-z_0-9]+)", _code(SQL), re.I))       # a schema, not a one-letter alias
    assert reads <= {r[0] for r in RELATIONS} | {r[1] for r in RELATIONS} | {"metadata.schema_migrations", "metadata.table_catalog",
                                                                              "canonical.correction_log"}, reads


def test_the_rollback_restores_the_builders_tables_and_migrate_052s_view_and_runs_before_the_code_is_reverted():
    code = _norm(ROLLBACK)
    start = ROLLBACK.index("CREATE TABLE canonical.mesh_city_map (")
    body = ROLLBACK[start:ROLLBACK.index(");", start)]
    assert re.findall(r"^\s+(\w+)\s+text", body, re.M) == RELATIONS[0][3] and "mesh_1km  text PRIMARY KEY" in body
    assert code.count("create table staging.fit_pv_city_solar as select city_key, res_kw, com_kw, res_cnt, com_cnt from dbt_prod.fit_pv_city_solar;") == 1
    assert code.count("create table public_data.pv_mesh_1km as select mesh_1km, pv_res_kw, city_key, method from dbt_prod.pv_mesh_1km;") == 1
    assert "alter table public_data.pv_mesh_1km add primary key (mesh_1km);" in code
    assert ("create view canonical.v_fit_pv_city_solar with (security_barrier = true) as select city_key, res_kw, com_kw, res_cnt, com_cnt "
            "from staging.fit_pv_city_solar;") in code
    assert "grant select on canonical.v_fit_pv_city_solar to dbt_runner;" in code
    comment = re.search(r"COMMENT ON VIEW canonical\.v_fit_pv_city_solar IS\s+('(?:[^']|'')*');", (REPO / "db" / "migrate_052_dbt_fit_city_and_census.sql").read_text(encoding="utf-8"))
    assert comment and f"COMMENT ON VIEW canonical.v_fit_pv_city_solar IS\n    {comment.group(1)};" in ROLLBACK   # migrate_052's comment, word for word
    assert "execute format('grant select on %s to %i', stored[i], r);" in code
    assert "cascade" not in _strings_out(code)
    assert ROLLBACK.count("7715257019992313899") == 2 and "7652183840304943142" not in ROLLBACK   # the guard names the record
    assert "DELETE FROM metadata.schema_migrations WHERE version = '066'" in ROLLBACK
    assert "pg_control_system()" in ROLLBACK and ROLLBACK.index("pg_control_system()") < ROLLBACK.index("DROP VIEW")
    assert ROLLBACK.index("expected migrate_066''s view") < ROLLBACK.index("DROP VIEW")
    assert "BEFORE the code of migrate_066's pull request is reverted" in ROLLBACK
    assert "db/rollback/066_pv_mesh_from_dbt_prod_before.sql" in SQL


def test_the_builder_and_the_three_strangler_proofs_are_retired_and_the_dropped_view_is_declared_nowhere():
    assert not (REPO / "dt" / "foundation" / "build_pv_mesh_dasymetric.py").exists()
    tests = REPO / "dbt" / "tests"
    for _, _, name, *_ in RELATIONS:
        assert not (tests / f"strangler_{name}_identical.sql").exists(), name
    dbt_text = "".join(p.read_text(encoding="utf-8") for p in list((REPO / "dbt").rglob("*.yml")) + list((REPO / "dbt").rglob("*.sql"))
                       if not {".venv", "target", "dbt_packages"} & set(p.parts))
    assert "v_fit_pv_city_solar" not in dbt_text


def test_the_models_that_read_the_residential_pv_ref_the_model():
    models = REPO / "dbt" / "models"
    for name in ("substation_pv", "pv_capacity_cell", "pv_rollup_movement", "pv_rollup_report"):
        text = (models / f"{name}.sql").read_text(encoding="utf-8")
        assert "ref('pv_mesh_1km')" in text and "source('public_data', 'pv_mesh_1km')" not in text, name
