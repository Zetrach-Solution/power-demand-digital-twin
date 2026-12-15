"""migrate_069 (grid.crosswalk_utility_area and grid.pv_cell_weight become views over the prod target's builds of their dbt models) and its rollback file:
what needs no database.

The database side is not run here. These tests keep the refusal, the lock timeout and every precondition before the first DROP, the bound on the difference
from the tables migrate_027 and migrate_033 built (the keys both ways, the same row count, the utility areas exactly on both columns, the cell weights exactly
but for their two floating-point values, which take the strangler macro's relative 1e-12), pin the two views the swap creates to those migrations' columns
and types over dbt_prod, keep the readers' grants and the closing assertions, keep the rollback equal to the two
migrations' tables, keep the two strangler proofs retired and the near-tie test of the model in place, and hold what the file says of its readers: no engine
query names the two, and no code queries or writes them.
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

FILE = REPO / "db" / "migrate_069_grid_crosswalk_weight_from_dbt_prod.sql"
ROLLBACK_FILE = REPO / "db" / "rollback" / "069_grid_crosswalk_weight_from_dbt_prod_before.sql"
SQL = FILE.read_text(encoding="utf-8")
# the migrations that drop the view and its model for a rebuild by the DAG pgdt_dbt (dbt/README.md), and create the view again
REBUILD = ("migrate_086_fit_month_drop_pv_models.sql", "migrate_087_fit_month_pv_views.sql")
ROLLBACK = ROLLBACK_FILE.read_text(encoding="utf-8")
M027 = (REPO / "db" / "migrate_027_grid_crosswalks.sql").read_text(encoding="utf-8")
M033 = (REPO / "db" / "migrate_033_pv_weights.sql").read_text(encoding="utf-8")
# the readers' names, their models, the dbt model, the columns with their types (format_type()), the key, the floating-point values over sums, and the
# migration that created the table; in the swap's order
RELATIONS = [
    ("grid.crosswalk_utility_area", "dbt_prod.crosswalk_utility_area", "crosswalk_utility_area", ["mesh_code", "utility_area"],
     "mesh_code text, utility_area text", "mesh_code", [], M027),
    ("grid.pv_cell_weight", "dbt_prod.pv_cell_weight", "pv_cell_weight",
     ["utility_area", "mesh_code", "cap_kw", "w_cell", "native_resolution", "derivation", "basis_source"],
     "utility_area text, mesh_code text, cap_kw double precision, w_cell double precision, native_resolution text, derivation text, basis_source text",
     "utility_area, mesh_code", ["cap_kw", "w_cell"], M033),
]
NAMES = [r[0] for r in RELATIONS]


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


def _create_block(text, stored):
    """The body of `CREATE TABLE stored (` up to its closing `);`, as written."""
    start = text.index(f"CREATE TABLE {stored} (")
    return text[start:text.index(");", start) + 2]


def _created_by(text, stored):
    """The columns and types the migration's CREATE TABLE gives `stored`, as format_type() names them."""
    return ", ".join(f"{c} {t}" for c, t in re.findall(r"^\s+(\w+)\s+(text|double precision|bigint)\b", _create_block(text, stored), re.M))


def test_it_reads_the_schema_of_the_prod_target():
    project = yaml.safe_load((REPO / "dbt" / "dbt_project.yml").read_text(encoding="utf-8"))
    assert project["vars"]["target_schemas"]["prod"] == "dbt_prod"
    for _, model, *_ in RELATIONS:
        assert f"FROM {model};" in SQL


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one_with_its_ledger_row():
    assert mer.refusals(SQL) == [] and mer.refusals(ROLLBACK) == []


def test_no_other_file_claims_the_number():
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(69) == 1


def test_the_hash_the_ledger_records_is_the_hash_of_the_committed_lf_blob_on_an_lf_or_a_crlf_checkout():
    for path in (FILE, ROLLBACK_FILE):
        assert b"\r" not in path.read_bytes().replace(b"\r\n", b"\n"), path.name
    assert re.search(r"^\*\.sql\s+text\s*$", (REPO / ".gitattributes").read_text(encoding="utf-8"), re.M)


def test_no_engine_query_names_a_relation_of_the_file():
    """The engine reads no relation of the grid schema, and no engine query names the two models, so the rehearsal does not apply."""
    named = {rel for (stored, model, *_) in RELATIONS for rel in (stored, model)}
    queries = mer.engine_queries()
    engine_reads = {o for _, _, s in queries for o in mer.objects(s)}
    assert "canonical.substation_pv" in engine_reads                                           # the recording works: the engine's PV input is there
    assert not named & engine_reads
    assert not any(re.search(r"\b(?:grid|dbt_prod)\.", s.lower()) for _, _, s in queries)      # mer.objects() does not look in grid; this does


def test_no_code_queries_the_two_and_none_writes_them():
    """The header says no code queries either name: no Python file in the code trees reads (FROM or JOIN) or writes one. Of the migrations only 027 and 033
    create them and 034 grants them; none writes them, references them by a foreign key or builds a view over them."""
    names = r"(?:" + "|".join(re.escape(n) for n in NAMES) + r")\b"
    write = re.compile(r"\b(?:insert\s+into|update|delete\s+from|truncate(?:\s+table)?|drop\s+(?:table|view)|alter\s+(?:table|view)|create\s+(?:table|view))\s+"
                       + names, re.I)
    query = re.compile(r"\b(?:from|join)\s+" + names, re.I)
    readers = []
    for top in ("dt", "governance", "orchestration", "pipelines", "db", "dbt", "web", "api"):
        root = REPO / top
        if not root.exists():
            continue
        for f in root.rglob("*.py"):
            if {".venv", "archive", "target", "dbt_packages", "node_modules"} & set(f.parts):
                continue
            text = f.read_text(encoding="utf-8", errors="replace")
            if any(n in text for n in NAMES):
                assert not write.search(text), f
                if query.search(text):
                    readers.append(f.relative_to(REPO).as_posix())
    assert readers == []
    naming = []
    for f in (REPO / "db").glob("migrate_*.sql"):
        text = _strings_out(_code(f.read_text(encoding="utf-8")))
        if f.name not in (FILE.name,) + REBUILD and any(n in text for n in NAMES):
            naming.append(f.name[:len("migrate_000")])
        if f.name in (FILE.name, "migrate_027_grid_crosswalks.sql", "migrate_033_pv_weights.sql") + REBUILD:
            continue
        assert not write.search(text), f.name                                                   # 034 grants them; nothing else writes them
        assert not re.search(r"references\s+" + names, text, re.I), f.name                     # no foreign key to them
        assert not re.search(r"create\s+(?:or\s+replace\s+)?(?:materialized\s+)?view\s+[^;]*?\b(?:from|join)\s+" + names, text, re.I), f.name   # no view over them
    assert sorted(naming) == ["migrate_027", "migrate_033", "migrate_034"]
    head = SQL.split("\n\n", 1)[0]
    for stored, *_ in RELATIONS:
        assert f"--   * {stored}: SELECT for pgdt_estimation and pgdt_platform" in head, stored                 # the header lists each one's readers


def test_the_pinned_columns_are_the_migrations_and_the_models_in_both_blocks_and_each_model_is_a_materialized_view_dbt_never_replaces():
    blocks = _code(SQL).split("DO $$")
    for block in (blocks[2], blocks[3]):                                                         # the preconditions and the closing assertions
        assert _array(block, "stored") == NAMES
        assert _array(block, "model") == [r[1] for r in RELATIONS]
        assert _array(block, "typed") == [r[4] for r in RELATIONS]
        assert _array(block, "origin") == ["migrate_027", "migrate_033"]
    assert _array(blocks[2], "cols") == [", ".join(r[3]) for r in RELATIONS]
    assert _array(blocks[2], "keys") == [r[5] for r in RELATIONS]
    models = _models()
    for stored, _, name, columns, typed, _, _, mig in RELATIONS:
        assert _created_by(mig, stored) == typed, stored
        assert [c["name"] for c in models[name]["columns"]] == columns, name
        assert ", ".join(t.split(" ")[0] for t in typed.split(", ")) == ", ".join(columns)
        assert models[name]["config"] == {"materialized": "materialized_view", "full_refresh": False}, name


def test_the_first_statement_refuses_any_server_but_the_development_one_and_every_precondition_comes_before_the_first_drop():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first:first + 400] and "'7652183840304943142'" in code[first:first + 700]
    drop = min(code.index(f"DROP TABLE {n};") for n in NAMES)
    assert drop == code.index(f"DROP TABLE {NAMES[0]};")
    assert code.index("SET LOCAL lock_timeout = '10s'") < drop
    for precondition in ("apply migrate_061 first", "migrate_027 is not in the ledger", "migrate_033 is not in the ledger", "migrate_034 is not in the ledger",
                         "does not exist: trigger the DAG pgdt_dbt", "is not a materialized view (relkind", "not by dbt_runner", "is not populated",
                         "EXECUTE format('SELECT 1 FROM %s LIMIT 1', model[i])", "expected %''s (%)", "which is not a superuser", "the columns differ",
                         "has row-level security", "the trigger(s)", "depend(s) on %: a DROP would stop on it", "the foreign key(s)",
                         "IN SHARE ROW EXCLUSIVE MODE", "one row per key", "only: the difference must be zero", "a duplicate in the table",
                         "differ between % and % in a column", "beyond the last digits of a sum"):
        assert code.index(precondition) < drop, precondition
    assert code.index("already the views over dbt_prod") < drop and "RETURN;" in code[:drop]       # a second run skips the swap
    assert code.index("a state no run of this file leaves") < drop                                   # and a mixture refuses
    assert code.index("EXECUTE format('SELECT 1 FROM %s LIMIT 1', model[i])") < code.index("LOCK TABLE")
    lock = re.search(r"LOCK TABLE ([^;]*?) IN SHARE ROW EXCLUSIVE MODE;", code).group(1)
    assert [t.strip() for t in lock.split(",")] == NAMES
    assert "AND NOT (i =" not in code                                                                # no dependent view is allowed on either


def test_the_bound_is_zero_rows_the_utility_areas_exactly_and_only_the_two_floating_point_values_to_one_literal_1e_12():
    code = _code(SQL)
    block = code.split("DO $$")[2]
    header = re.sub(r"\n--\s*", " ", SQL)
    assert "The Lead counts the differences read only on pgdt-db before applying; any difference outside the bound, of any size, refuses" in header
    diffs = re.findall(r"EXECUTE format\('SELECT count\(\*\) FROM \(\(SELECT %1\$s FROM %2\$s EXCEPT SELECT %1\$s FROM %3\$s\) UNION ALL "
                       r"\(SELECT %1\$s FROM %3\$s EXCEPT SELECT %1\$s FROM %2\$s\)\) \w',\s+(\w+)\[i\], model\[i\], stored\[i\]\) INTO (\w+);", code)
    assert diffs == [("keys", "diff"), ("cols", "last_digits")]                                     # both ways, on the key and on every column
    assert "IF n_stored <> n_rows THEN" in code and "IF n_rows = 0 OR n_rows <> n_keys THEN" in code
    assert "IF approx[i] = '' THEN\n      IF last_digits <> 0 THEN" in code                              # the utility areas: every column exactly
    approx = _array(block, "approx")
    exact = _array(block, "exact")
    for (stored, _, _, columns, typed, keys, floats, _), a, e in zip(RELATIONS, approx, exact, strict=True):
        assert a == ", ".join(floats), stored
        doubles = [c.split(" ")[0] for c in typed.split(", ") if c.endswith("double precision")]
        assert floats == doubles, stored                                                             # the tolerance is for the doubles and nothing else
        rest = [c for c in columns if c not in keys.split(", ") and c not in floats]
        assert e == ("" if not floats else ", ".join(rest)), stored                                 # every other column is compared exactly
    assert exact == ["", "native_resolution, derivation, basis_source"] and approx == ["", "cap_kw, w_cell"]
    assert code.count("1e-12") == 3 and "> 1e-12 * greatest(abs(s.%1$I), abs(d.%1$I))" in code     # one literal in the comparison, two in messages
    assert "(s.%1$I IS NULL) <> (d.%1$I IS NULL)" in code and "s.%1$I IS DISTINCT FROM d.%1$I" in code   # w_cell may be null: a null equals only a null
    assert "expected_" not in code and "max_" not in code


def test_the_tolerance_is_the_strangler_macros():
    macro = (REPO / "dbt" / "macros" / "strangler.sql").read_text(encoding="utf-8")
    assert "{%- set tol = '1e-12' -%}" in macro
    assert "dbt/macros/strangler.sql" in SQL and "migrate_063" in SQL and "migrate_067" in SQL


def test_the_swap_drops_two_tables_and_creates_two_views_with_the_readers_grants():
    code = _norm(SQL)
    drops = re.findall(r"\bdrop (\w+) ([\w.()]+)", _strings_out(code))
    assert drops == [("table", n) for n in NAMES]
    created = re.findall(r"create view ([\w.]+) as select ([^;]*?) from ([\w.]+);", code)
    assert created == [(r[0], ", ".join(r[3]), r[1]) for r in RELATIONS]
    assert "cascade" not in _strings_out(code)
    assert "execute format('alter view %s owner to %i', stored[i], owners[i]);" in code        # each table's owner, a superuser
    assert "on schema dbt_prod" not in code and not re.search(r"grant [^;]* on [^;]*dbt_prod", code)
    assert "execute format('revoke all on %s from public', stored[i]);" in code
    assert "execute format('revoke insert, update, delete, truncate, references, trigger on %s from %i', stored[i], r);" in code
    assert "execute format('grant select on %s to %i', stored[i], r);" in code
    for stored, *_ in RELATIONS:
        assert f"comment on view {stored} is" in code, stored                                        # each view says what it is and where its rows come from
    assert "insert into metadata.table_catalog" not in code and len(re.findall(r"source = 'migrate_069' where", code)) == 2   # rows updated where they exist, none added
    assert re.findall(r"insert into ([\w.]+)", code) == ["canonical.correction_log"]                # one per relation, in a loop
    assert "for i in 1 .. 2 loop" in code and "for i in 1 .. 4 loop" not in code


def test_the_closing_assertions_check_each_view_its_readers_and_the_count():
    code = _code(SQL)
    tail = code[code.rindex("DO $$"):]
    for asserted in ("is not a view (relkind", "is not owned by a superuser", "security_invoker", "does not read % alone", "is not a materialized view",
                     "is not owned by dbt_runner", "expected %''s (%)", "differ in their columns or types",
                     "grants more than SELECT, or anything to PUBLIC", "PUBLIC holds a privilege on %", "holds a privilege on the schema dbt_prod",
                     "SET LOCAL ROLE %I", "reads no row of it", "dbt_runner owns % or is a member of its owner", "before the swap it held",
                     "has no line for % from migrate_069", "does not name migrate_069", "the grant of migrate_034", "can create objects in grid"):
        assert asserted in tail, asserted
    assert "RESET ROLE" in tail and tail.index("SET LOCAL ROLE") < tail.index("RESET ROLE")


def test_no_nda_data_is_named():
    for text in (SQL, ROLLBACK):
        code = _code(text)
        assert "proprietary" not in code
    reads = set(re.findall(r"\b(?:from|join)\s+([a-z_]{3,}\.[a-z_0-9]+)", _strings_out(_code(SQL)), re.I))   # a schema, not an alias; comments and texts out
    assert reads <= set(NAMES) | {r[1] for r in RELATIONS} | {"metadata.schema_migrations", "metadata.table_catalog", "canonical.correction_log"}, reads
    assert "grid.crosswalk_substation" not in _strings_out(_code(SQL))                              # the models read it; this file does not


def test_the_rollback_restores_the_tables_of_migrate_027_and_migrate_033_and_runs_before_the_code_is_reverted():
    code = _norm(ROLLBACK)
    for stored, model, _, columns, _, _, _, mig in RELATIONS:
        assert re.sub(r"\s+", " ", _create_block(ROLLBACK, stored)) == re.sub(r"\s+", " ", _create_block(mig, stored)), stored   # the migration's own words
        cols = ", ".join(columns)
        assert code.count(f"insert into {stored} ({cols}) select {cols} from {model};") == 1, stored
        assert code.index(f"drop view {stored};") < code.index(f"create table {stored} (") < code.index(f"insert into {stored} ("), stored
    assert [n for _, n in re.findall(r"\bdrop (view) ([\w.]+);", _strings_out(code))] == NAMES[::-1]     # the reverse of the swap's order
    index = "CREATE INDEX crosswalk_utility_area_mesh_idx ON grid.crosswalk_utility_area (mesh_code);"
    assert index in M027 and index in ROLLBACK
    assert "execute format('grant select on %s to %i', stored[i], r);" in code
    assert "execute format('alter table %s owner to %i', stored[i], owners[i]);" in code
    assert "cascade" not in _strings_out(code)
    assert ROLLBACK.count("7715257019992313899") == 2 and "7652183840304943142" not in ROLLBACK   # the guard names the record
    assert "DELETE FROM metadata.schema_migrations WHERE version = '069'" in ROLLBACK
    assert "pg_control_system()" in ROLLBACK and ROLLBACK.index("pg_control_system()") < ROLLBACK.index("DROP VIEW")
    assert ROLLBACK.index("expected migrate_069''s view") < ROLLBACK.index("DROP VIEW")
    assert "BEFORE the code of migrate_069's pull request is reverted" in ROLLBACK
    assert "db/rollback/069_grid_crosswalk_weight_from_dbt_prod_before.sql" in SQL


def test_the_two_strangler_proofs_are_retired_the_near_tie_test_stays_and_the_engines_input_is_untouched():
    tests = REPO / "dbt" / "tests"
    for _, _, name, *_ in RELATIONS:
        assert not (tests / f"strangler_{name}_identical.sql").exists(), name
        assert f"strangler_{name}_identical.sql" not in (REPO / "tests" / "unit" / "test_dbt_project.py").read_text(encoding="utf-8"), name
    near_tie = (tests / "crosswalk_utility_area_has_no_near_tie.sql").read_text(encoding="utf-8")
    assert "{{ ref('crosswalk_utility_area') }}" in near_tie and "source('grid', 'crosswalk_utility_area')" not in near_tie   # it tests the model itself
    assert not (tests / "strangler_substation_pv_identical.sql").exists()                            # canonical.substation_pv followed, in migrate_070
    for text in (SQL, ROLLBACK):
        assert "canonical.substation_pv" not in _code(text)
