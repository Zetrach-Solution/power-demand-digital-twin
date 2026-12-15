"""migrate_067 (grid.pv_capacity_cell, grid.substation_pv_area_weighted, grid.pv_rollup_report and grid.pv_rollup_movement become views over the prod
target's builds of their dbt models) and its rollback file: what needs no database.

The database side is not run here. These tests keep the refusal, the lock timeout and every precondition before the first DROP, the bound on the difference
from the tables migrate_031 built (the keys both ways, the same row count, the cells exactly on every column, the three others exactly but for their
floating-point sums, which take the strangler macro's relative 1e-12), pin the four views the swap creates to migrate_031's columns and types over dbt_prod
in dependency order, keep the readers' grants and the closing assertions, keep the rollback equal to migrate_031's tables,
keep the four strangler proofs retired, and hold what the file says of its readers: no engine query names the four,
and no code that names them writes them.
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

FILE = REPO / "db" / "migrate_067_pv_grid_from_dbt_prod.sql"
ROLLBACK_FILE = REPO / "db" / "rollback" / "067_pv_grid_from_dbt_prod_before.sql"
SQL = FILE.read_text(encoding="utf-8")
# the migrations that drop the view and its model for a rebuild by the DAG pgdt_dbt (dbt/README.md), and create the view again
REBUILD = ("migrate_087_fit_month_drop_pv_models.sql", "migrate_088_fit_month_pv_views.sql")
ROLLBACK = ROLLBACK_FILE.read_text(encoding="utf-8")
M031 = (REPO / "db" / "migrate_031_grid_pv_capacity.sql").read_text(encoding="utf-8")
# the readers' names, their models, migrate_031's columns with their types (format_type()), the key, and the floating-point sums; in dependency order
RELATIONS = [
    ("grid.pv_capacity_cell", "dbt_prod.pv_capacity_cell", "pv_capacity_cell", ["mesh_code", "pv_res_kw", "pv_com_kw"],
     "mesh_code text, pv_res_kw double precision, pv_com_kw double precision", "mesh_code", []),
    ("grid.substation_pv_area_weighted", "dbt_prod.substation_pv_area_weighted", "substation_pv_area_weighted",
     ["utility", "station_id", "station_key", "pv_res_kw", "pv_com_kw", "pv_total_kw"],
     "utility text, station_id text, station_key text, pv_res_kw double precision, pv_com_kw double precision, pv_total_kw double precision",
     "utility, station_id", ["pv_res_kw", "pv_com_kw", "pv_total_kw"]),
    ("grid.pv_rollup_report", "dbt_prod.pv_rollup_report", "pv_rollup_report", ["item", "pv_res_kw", "pv_com_kw", "note"],
     "item text, pv_res_kw double precision, pv_com_kw double precision, note text", "item", ["pv_res_kw", "pv_com_kw"]),
    ("grid.pv_rollup_movement", "dbt_prod.pv_rollup_movement", "pv_rollup_movement",
     ["class", "meshes", "pv_res_kw", "pv_res_moved", "pv_com_kw", "pv_com_moved"],
     "class text, meshes bigint, pv_res_kw double precision, pv_res_moved double precision, pv_com_kw double precision, pv_com_moved double precision",
     "class", ["pv_res_kw", "pv_res_moved", "pv_com_kw", "pv_com_moved"]),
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


def _created_by_031(stored):
    """The columns and types migrate_031's CREATE TABLE gives `stored`, as format_type() names them."""
    start = M031.index(f"CREATE TABLE {stored} (")
    body = M031[start:M031.index(");", start)]
    return ", ".join(f"{c} {t}" for c, t in re.findall(r"^\s+(\w+)\s+(text|double precision|bigint)\b", body, re.M))


def test_it_reads_the_schema_of_the_prod_target():
    project = yaml.safe_load((REPO / "dbt" / "dbt_project.yml").read_text(encoding="utf-8"))
    assert project["vars"]["target_schemas"]["prod"] == "dbt_prod"
    for _, model, *_ in RELATIONS:
        assert f"FROM {model};" in SQL


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one_with_its_ledger_row():
    assert mer.refusals(SQL) == [] and mer.refusals(ROLLBACK) == []


def test_no_other_file_claims_the_number():
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(67) == 1


def test_the_hash_the_ledger_records_is_the_hash_of_the_committed_lf_blob_on_an_lf_or_a_crlf_checkout():
    for path in (FILE, ROLLBACK_FILE):
        assert b"\r" not in path.read_bytes().replace(b"\r\n", b"\n"), path.name
    assert re.search(r"^\*\.sql\s+text\s*$", (REPO / ".gitattributes").read_text(encoding="utf-8"), re.M)


def test_no_engine_query_names_a_relation_of_the_file():
    """The engine reads no relation of the grid schema, and no engine query names the four models, so the rehearsal does not apply."""
    named = {rel for (stored, model, *_) in RELATIONS for rel in (stored, model)}
    queries = mer.engine_queries()
    engine_reads = {o for _, _, s in queries for o in mer.objects(s)}
    assert "canonical.substation_pv" in engine_reads                                           # the recording works: the engine's PV input is there
    assert not named & engine_reads
    assert not any(re.search(r"\b(?:grid|dbt_prod)\.", s.lower()) for _, _, s in queries)      # mer.objects() does not look in grid; this does


def test_the_code_that_names_the_four_only_reads_them():
    """The readers the header names: the internal grid page queries the four (FROM or JOIN) in Python, and contract C35 reads them as the dbt tests
    dbt/tests/contracts/c35_*.sql, through sources; no code that names them writes one. dt/grid/pvweights.py names the roll-up in a docstring only:
    pure functions on frames, no database."""
    names = r"(?:" + "|".join(re.escape(n) for n in NAMES) + r")\b"
    write = re.compile(r"\b(?:insert\s+into|update|delete\s+from|truncate(?:\s+table)?|drop\s+(?:table|view)|alter\s+(?:table|view)|create\s+(?:table|view))\s+"
                       + names, re.I)
    query = re.compile(r"\b(?:from|join)\s+" + names, re.I)
    readers = []
    for top in ("dt", "governance", "orchestration", "db", "dbt", "web", "api"):
        root = REPO / top
        if not root.exists():
            continue
        for f in root.rglob("*.py"):
            if {".venv", "archive", "target", "dbt_packages"} & set(f.parts):
                continue
            text = f.read_text(encoding="utf-8", errors="replace")
            if any(n in text for n in NAMES):
                assert not write.search(text), f
                if query.search(text):
                    readers.append(f.relative_to(REPO).as_posix())
    assert sorted(readers) == ["dt/publish/grid_platform.py"], readers
    for f in (REPO / "db").glob("migrate_*.sql"):
        if f.name in (FILE.name, "migrate_031_grid_pv_capacity.sql") + REBUILD:
            continue
        text = _strings_out(_code(f.read_text(encoding="utf-8")))
        assert not write.search(text), f.name                                                   # 033 and 034 read and grant them; nothing else writes them
        assert not re.search(r"references\s+" + names, text, re.I), f.name                     # no foreign key to them
        assert not re.search(r"create\s+(?:or\s+replace\s+)?(?:materialized\s+)?view\s+[^;]*?\b(?:from|join)\s+" + names, text, re.I), f.name   # no view over them


def test_the_pinned_columns_are_migrate_031s_and_the_models_in_both_blocks_and_each_model_is_a_materialized_view_dbt_never_replaces():
    blocks = _code(SQL).split("DO $$")
    for block in (blocks[2], blocks[3]):                                                         # the preconditions and the closing assertions
        assert _array(block, "stored") == NAMES
        assert _array(block, "model") == [r[1] for r in RELATIONS]
        assert _array(block, "typed") == [r[4] for r in RELATIONS]
    assert _array(blocks[2], "cols") == [", ".join(r[3]) for r in RELATIONS]
    assert _array(blocks[2], "keys") == [r[5] for r in RELATIONS]
    models = _models()
    for stored, _, name, columns, typed, _, _ in RELATIONS:
        assert _created_by_031(stored) == typed, stored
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
    for precondition in ("apply migrate_061 first", "migrate_031 is not in the ledger", "migrate_034 is not in the ledger",
                         "does not exist: trigger the DAG pgdt_dbt", "is not a materialized view (relkind", "not by dbt_runner", "is not populated",
                         "EXECUTE format('SELECT 1 FROM %s LIMIT 1', model[i])", "expected migrate_031''s", "which is not a superuser", "the columns differ",
                         "has row-level security", "the trigger(s)", "depend(s) on %: a DROP would stop on it", "the foreign key(s)",
                         "IN SHARE ROW EXCLUSIVE MODE", "one row per key", "only: the difference must be zero", "a duplicate in the table",
                         "differ between % and % in a column", "beyond the last digits of a sum"):
        assert code.index(precondition) < drop, precondition
    assert code.index("already the views over dbt_prod") < drop and "RETURN;" in code[:drop]       # a second run skips the swap
    assert code.index("a state no run of this file leaves") < drop                                   # and a mixture refuses
    assert code.index("EXECUTE format('SELECT 1 FROM %s LIMIT 1', model[i])") < code.index("LOCK TABLE")
    lock = re.search(r"LOCK TABLE ([^;]*?) IN SHARE ROW EXCLUSIVE MODE;", code).group(1)
    assert [t.strip() for t in lock.split(",")] == NAMES
    assert "AND NOT (i =" not in code                                                                # no dependent view is allowed on any of the four


def test_the_bound_is_zero_rows_the_cells_exactly_and_only_the_floating_point_sums_to_one_literal_1e_12():
    code = _code(SQL)
    block = code.split("DO $$")[2]
    assert "The Lead counts the differences read only on" in SQL and "any difference outside the bound, of any size, refuses" in SQL
    diffs = re.findall(r"EXECUTE format\('SELECT count\(\*\) FROM \(\(SELECT %1\$s FROM %2\$s EXCEPT SELECT %1\$s FROM %3\$s\) UNION ALL "
                       r"\(SELECT %1\$s FROM %3\$s EXCEPT SELECT %1\$s FROM %2\$s\)\) \w',\s+(\w+)\[i\], model\[i\], stored\[i\]\) INTO (\w+);", code)
    assert diffs == [("keys", "diff"), ("cols", "last_digits")]                                     # both ways, on the key and on every column
    assert "IF n_stored <> n_rows THEN" in code and "IF n_rows = 0 OR n_rows <> n_keys THEN" in code
    assert "IF approx[i] = '' THEN\n      IF last_digits <> 0 THEN" in code                              # the cells: every column exactly
    approx = _array(block, "approx")
    exact = _array(block, "exact")
    for (stored, _, _, columns, typed, keys, sums), a, e in zip(RELATIONS, approx, exact, strict=True):
        assert a == ", ".join(sums), stored
        floats = [c.split(" ")[0] for c in typed.split(", ") if c.endswith("double precision")]
        assert sums == ([] if stored == "grid.pv_capacity_cell" else floats), stored                 # the tolerance is for the sums and for nothing else
        rest = [c for c in columns if c not in keys.split(", ") and c not in sums]
        assert e == ("" if stored == "grid.pv_capacity_cell" else ", ".join(rest)), stored          # every other column is compared exactly
    assert code.count("1e-12") == 3 and "> 1e-12 * greatest(abs(s.%1$I), abs(d.%1$I))" in code     # one literal in the comparison, two in messages
    assert "(s.%1$I IS NULL) <> (d.%1$I IS NULL)" in code and "s.%1$I IS DISTINCT FROM d.%1$I" in code
    assert "expected_" not in code and "max_" not in code


def test_the_tolerance_is_the_strangler_macros():
    macro = (REPO / "dbt" / "macros" / "strangler.sql").read_text(encoding="utf-8")
    assert "{%- set tol = '1e-12' -%}" in macro
    assert "dbt/macros/strangler.sql" in SQL and "migrate_063" in SQL


def test_the_swap_drops_four_tables_in_dependency_order_and_creates_four_views_with_the_readers_grants():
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
    assert "insert into metadata.table_catalog" not in code and len(re.findall(r"source = 'migrate_067' where", code)) == 4   # rows updated where they exist, none added
    assert re.findall(r"insert into ([\w.]+)", code) == ["canonical.correction_log"]                # one per relation, in a loop
    assert "for i in 1 .. 4 loop" in code and "for i in 1 .. 3 loop" not in code


def test_the_closing_assertions_check_each_view_its_readers_and_the_count():
    code = _code(SQL)
    tail = code[code.rindex("DO $$"):]
    for asserted in ("is not a view (relkind", "is not owned by a superuser", "security_invoker", "does not read % alone", "is not a materialized view",
                     "is not owned by dbt_runner", "expected migrate_031''s", "differ in their columns or types",
                     "grants more than SELECT, or anything to PUBLIC", "PUBLIC holds a privilege on %", "holds a privilege on the schema dbt_prod",
                     "SET LOCAL ROLE %I", "reads no row of it", "dbt_runner owns % or is a member of its owner", "before the swap it held",
                     "has no line for % from migrate_067", "does not name migrate_067", "the grant of migrate_034", "can create objects in grid"):
        assert asserted in tail, asserted
    assert "RESET ROLE" in tail and tail.index("SET LOCAL ROLE") < tail.index("RESET ROLE")


def test_no_nda_data_is_named():
    for text in (SQL, ROLLBACK):
        code = _code(text)
        assert "proprietary" not in code
    reads = set(re.findall(r"\b(?:from|join)\s+([a-z_]{3,}\.[a-z_0-9]+)", _strings_out(_code(SQL)), re.I))   # a schema, not an alias; comments and texts out
    assert reads <= set(NAMES) | {r[1] for r in RELATIONS} | {"metadata.schema_migrations", "metadata.table_catalog", "canonical.correction_log"}, reads


def test_the_rollback_restores_migrate_031s_tables_and_runs_before_the_code_is_reverted():
    code = _norm(ROLLBACK)
    for stored, model, _, columns, _, keys, _ in RELATIONS:
        assert code.count(f"create table {stored} as select {', '.join(columns)} from {model};") == 1, stored
        assert f"alter table {stored} add primary key ({keys});" in code, stored
        assert code.index(f"drop view {stored};") < code.index(f"create table {stored} as"), stored
    assert [n for _, n in re.findall(r"\bdrop (view) ([\w.]+);", _strings_out(code))] == NAMES[::-1]     # the reverse of the swap's order
    assert "alter table grid.pv_capacity_cell add foreign key (mesh_code) references grid.cell_500m (mesh_code);" in code
    assert "execute format('grant select on %s to %i', stored[i], r);" in code
    assert "cascade" not in _strings_out(code)
    assert ROLLBACK.count("7715257019992313899") == 2 and "7652183840304943142" not in ROLLBACK   # the guard names the record
    assert "DELETE FROM metadata.schema_migrations WHERE version = '067'" in ROLLBACK
    assert "pg_control_system()" in ROLLBACK and ROLLBACK.index("pg_control_system()") < ROLLBACK.index("DROP VIEW")
    assert ROLLBACK.index("expected migrate_067''s view") < ROLLBACK.index("DROP VIEW")
    assert "BEFORE the code of migrate_067's pull request is reverted" in ROLLBACK
    assert "db/rollback/067_pv_grid_from_dbt_prod_before.sql" in SQL


def test_the_four_strangler_proofs_and_the_report_are_retired_and_the_twin_of_migrate_033_is_left_to_its_own_file():
    tests = REPO / "dbt" / "tests"
    for _, _, name, *_ in RELATIONS:
        assert not (tests / f"strangler_{name}_identical.sql").exists(), name
    assert not (tests / "strangler_substation_pv_area_weighted_report.sql").exists()
    assert "grid.pv_cell_weight" not in _code(SQL)                                                   # migrate_033's table is migrate_069's change
