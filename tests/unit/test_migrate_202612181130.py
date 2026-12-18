"""migrate_202612181130 (the residential PV models in dbt_prod and the eight views in front of them are dropped, so that a manual run of the DAG pgdt_dbt builds
the models again with the pinned feed-in-tariff month; the next pgdt_dbt run rebuilds them (#1247)): what needs no database.

The database side is not run here: the Lead's rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests
keep the refusal, the lock timeout and every precondition before the first DROP; keep the set of models exactly fit_pv_city_solar and every model that reads
it by ref, in dbt's dependency order, each with the view migrate_066, 067, 069 or 070 put in front of it and that view's columns; keep the record (row
count, fingerprint over the exact columns, both ACLs, the comment) written before the drop; and keep the drop in the reverse order, views as their owner,
models as dbt_runner, never CASCADE.

The file is applied history: Flyway's checksum covers every line, comments included, so its header is never reworded. Where it names a later migration that
creates the eight views again from the record, #1247 replaced that plan: the next pgdt_dbt run rebuilds them (#1247), as models of dbt/models/reader_views/.
These tests therefore hold no step of that plan.
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

FILE = REPO / "db" / "migrate_202612181130_fit_month_drop_pv_models.sql"
SQL = FILE.read_text(encoding="utf-8")
DBT = REPO / "dbt"
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI
WINDOWS_ID = "7652183840304943142"         # the retired Windows server: no new migration is pinned to it
ROOT_MODEL = "fit_pv_city_solar"
# the migration that put each view in front of its model
VIEW_MIGRATION = {"staging.fit_pv_city_solar": "066", "public_data.pv_mesh_1km": "066", "grid.pv_capacity_cell": "067",
                  "canonical.substation_pv": "070", "grid.pv_rollup_movement": "067", "grid.substation_pv_area_weighted": "067",
                  "grid.pv_cell_weight": "069", "grid.pv_rollup_report": "067"}
RECORD_KEYS = ["model", "owner", "rows", "fingerprint", "exact", "view_acl", "model_acl", "comment"]


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _strings_out(text):
    return re.sub(r"'(?:[^']|'')*'", "''", text)


def _array(block, name):
    m = re.search(rf"{name} constant text\[\] := ARRAY\[(.*?)\];", block, re.S)
    return re.findall(r"'([^']*)'", m.group(1))


def _blocks():
    return _code(SQL).split("DO $$")


def _refs():
    return {p.stem: set(re.findall(r"ref\('([a-z_0-9]+)'\)", p.read_text(encoding="utf-8"))) for p in (DBT / "models").glob("*.sql")}


def _migration(number):
    (path,) = (REPO / "db").glob(f"migrate_{number}_*.sql")
    return path.read_text(encoding="utf-8")


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []


def test_no_other_file_claims_the_version_and_it_sorts_after_every_applied_one():
    # outOfOrder is false (db/flyway/warehouse.toml): the version sorts after 202612162300, the latest on main when it was rebased, and no
    # file may take a version between the two, which Flyway would refuse once this one is applied
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(202612181130) == 1 and max(n for n in numbers if n < 202612181130) == 202612162300


def test_the_committed_file_is_lf_and_has_no_placeholder():
    assert b"\r" not in FILE.read_bytes().replace(b"\r\n", b"\n")
    assert re.search(r"^\*\.sql\s+text\s*$", (REPO / ".gitattributes").read_text(encoding="utf-8"), re.M)
    assert "{" not in SQL and "}" not in SQL                                               # Flyway's placeholders, and no regular expression with braces


def test_the_header_names_why_the_gap_the_host_sequence_and_the_reversal():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert "#376" in header and "#1004" in header and "dbt/README.md" in header
    assert "-- Reversal: forward only." in header
    for step in ("deploy the release that carries this file; Flyway applies it as pgdt_migrator", "trigger the DAG pgdt_dbt by hand",
                 "verify read only", "governance/verify.py"):
        assert step in header, step
    assert header.index("1. deploy") < header.index("2. trigger") < header.index("3. verify") < header.index("5. governance")
    assert "start no\n-- estimate in it" in header or "start no estimate" in re.sub(r"\n-- ", " ", header)
    assert "governance/migration_engine_reads.py does not apply" in header
    for stored, number in VIEW_MIGRATION.items():
        assert re.search(rf"--     {re.escape(stored)}\s+over dbt_prod\.\w+\s+\(migrate_{number}", header), stored


def test_the_models_are_the_city_totals_and_every_model_that_reads_them_in_dependency_order():
    refs = _refs()
    downstream = {ROOT_MODEL}
    while True:
        more = {m for m, r in refs.items() if r & downstream} - downstream
        if not more:
            break
        downstream |= more
    blocks = _blocks()
    for block in (blocks[2], blocks[3]):                                                       # the preconditions and the closing assertions
        model = _array(block, "model")
        assert sorted(model) == sorted(f"dbt_prod.{m}" for m in downstream)
        order = [m.split(".")[1] for m in model]
        assert order[0] == ROOT_MODEL
        for i, name in enumerate(order):                                                      # each model after every model of the set it reads
            assert refs[name] & downstream <= set(order[:i]), name
        assert _array(block, "stored") == list(VIEW_MIGRATION)
    models = {m["name"]: m for m in yaml.safe_load((DBT / "models" / "schema.yml").read_text(encoding="utf-8"))["models"]}
    for name in downstream:                                                                    # full_refresh false ended with #1245
        assert {k: v for k, v in models[name]["config"].items() if k != "meta"} == {"materialized": "materialized_view"}, name
    assert "mesh_city_map" not in downstream                                                   # upstream of pv_mesh_1km: it stays


def test_each_view_and_its_columns_are_the_ones_its_migration_created():
    block = _blocks()[2]
    stored, model, typed, exact = (_array(block, n) for n in ("stored", "model", "typed", "exact"))
    for v, m, t, e in zip(stored, model, typed, exact, strict=True):
        made = re.search(rf"CREATE VIEW {re.escape(v)} AS\s+SELECT ([^;]*?)\s+FROM {re.escape(m)};", _migration(VIEW_MIGRATION[v]))
        assert made, v
        columns = [c.split(" ")[0] for c in t.split(", ")]
        assert ", ".join(columns) == made.group(1), v
        assert e == ", ".join(c.split(" ")[0] for c in t.split(", ") if not c.endswith("double precision")), v    # every column but a floating-point one
        models = {x["name"]: x for x in yaml.safe_load((DBT / "models" / "schema.yml").read_text(encoding="utf-8"))["models"]}
        assert [c["name"] for c in models[m.split(".")[1]]["columns"]] == columns, m


def test_the_first_statement_refuses_any_server_but_the_warehouse_of_record_and_every_precondition_comes_before_the_first_drop():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first:first + 400] and RECORD_ID in code[first:first + 400] and WINDOWS_ID not in SQL
    drop = code.index("DROP VIEW")
    assert code.index("SET LOCAL lock_timeout = '10s';") < drop
    for precondition in ("is not the session''s login", "cannot SET ROLE dbt_runner", "dbt_prod does not exist or is not owned by dbt_runner",
                         "already holds a line of migrate_202612181130", "is not a view (relkind", "not by the running role", "is not a materialized view (relkind",
                         "not by dbt_runner', model[i]", "is not populated", "does not read % alone", "has the columns (%), expected (%)', stored[i]",
                         "has the columns (%), expected (%)', model[i]", "other than the view''s owner", "a grant made by a role other than dbt_runner",
                         "depend on a relation this file drops", "holds no row"):
        assert code.index(precondition) < drop, precondition


def test_the_record_is_written_before_the_drop_with_every_key():
    code = _code(SQL)
    drop = code.index("DROP VIEW")
    record = code.index("INSERT INTO canonical.correction_log")
    assert record < drop
    built = code[record:drop]
    for key in RECORD_KEYS:
        assert f"'{key}'," in built, key
    assert "; record %s'" in built and "jsonb_build_object(" in built
    assert "coalesce(v.relacl, acldefault('r', v.relowner))::text" in built and "coalesce(m.relacl, acldefault('r', m.relowner))::text" in built
    assert "obj_description(to_regclass(stored[i]), 'pg_class')" in built
    # the fingerprint is governance/migration_engine_reads.py's, over the view as its readers read it
    assert "coalesce(sum((''x'' || substr(md5(q::text), 1, 16))::bit(64)::bigint), 0) FROM (SELECT %s FROM %s) q', exact[i], stored[i]" in code
    assert "sum(('x' || substr(md5(q::text), 1, 16))::bit(64)::bigint), 0)" in mer.fingerprint_sql(0, "x", "SELECT 1")
    # and the assertions read each line back as JSON
    assert "substr(l.action, strpos(l.action, '; record ') + length('; record '))::jsonb" in code
    assert "rec ?& ARRAY[" + ", ".join(f"'{k}'" for k in RECORD_KEYS) + "]" in code


def test_the_drop_runs_in_the_reverse_order_views_as_their_owner_then_models_as_dbt_runner_and_never_cascades():
    code = _code(SQL)
    stored = _array(_blocks()[2], "stored")
    model = _array(_blocks()[2], "model")
    drops = re.findall(r"^(DROP VIEW|DROP MATERIALIZED VIEW|SET LOCAL ROLE|RESET ROLE)\s*([\w.]*);", code, re.M)
    assert drops == ([("DROP VIEW", s) for s in stored[::-1]] + [("SET LOCAL ROLE", "dbt_runner")]
                     + [("DROP MATERIALIZED VIEW", m) for m in model[::-1]] + [("RESET ROLE", "")])
    assert "cascade" not in _strings_out(code).lower()
    statements = re.findall(r"^([A-Z]+)\b", code, re.M)
    assert set(statements) <= {"DO", "SET", "DROP", "RESET", "DECLARE", "BEGIN", "END", "IF", "RAISE", "SELECT", "FOR", "INSERT", "EXECUTE"}


def test_the_assertions_hold_the_drop_the_record_and_the_city_map():
    code = _code(SQL.split("-- 3. the assertions")[1])
    for message in ("after RESET ROLE, not the session''s login", "these relations still exist", "dbt_prod is no longer owned by dbt_runner",
                    "canonical.mesh_city_map is gone", "lines of migrate_202612181130 for % (expected one)", "the record of % is incomplete",
                    "lines of migrate_202612181130 (expected eight)"):
        assert message in code, message
    assert "SELECT r FROM unnest(stored) r WHERE to_regclass(r) IS NOT NULL" in code
    assert "c.relname IN (SELECT split_part(x, '.', 2) FROM unnest(model) x)" in code


def test_no_name_in_dbt_prod_is_resolved_as_the_running_role_which_has_no_usage_on_it():
    """to_regclass() and ::regclass check USAGE on the schema, and pgdt_migrator holds none on dbt_prod (db/flyway/handover_warehouse.sql): the models are
    found through pg_class and pg_namespace, and only dbt_runner, their owner, names them, to drop them."""
    code = _strings_out(_code(SQL))
    assert not re.search(r"to_regclass\(\s*model|model\[i\]\)?::regclass|'dbt_prod\.[a-z_]+'::regclass", _code(SQL))
    assert "to_regclass(''dbt_prod" not in code
    assert _code(SQL).count("WHERE n.nspname = 'dbt_prod' AND c.relname = split_part(model[i], '.', 2)") == 2
    names = re.findall(r"\bdbt_prod\.\w+", code)
    before, after = code.index("SET LOCAL ROLE dbt_runner;"), code.index("RESET ROLE;")
    assert all(before < m.start() < after for m in re.finditer(r"\bdbt_prod\.\w+", code)) and len(names) == 8
