"""migrate_064 (canonical.substation_mesh becomes a view over the prod target's build of the dbt model, dbt_prod.substation_mesh) and its rollback file: what
needs no database.

The database side is not run here. These tests keep the refusal, the lock timeout and every precondition before the DROP, the bound on the difference from the
hand-built table (none: the keys both ways, the rows both ways on all four columns, the same row count, and the model's keys the register's), pin the one view
the swap creates to the builder's four columns over dbt_prod, keep the readers' grants and the closing assertions, keep the
rollback equal to the builder's table, and keep the builder retired.
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

FILE = REPO / "db" / "migrate_064_substation_mesh_from_dbt_prod.sql"
ROLLBACK_FILE = REPO / "db" / "rollback" / "064_substation_mesh_from_dbt_prod_before.sql"
SQL = FILE.read_text(encoding="utf-8")
ROLLBACK = ROLLBACK_FILE.read_text(encoding="utf-8")
COLUMNS = ["utility", "station_id", "mesh_1km", "mesh_500m"]
TYPED = "utility text, station_id text, mesh_1km text, mesh_500m text"     # the builder's CREATE TABLE, as format_type() prints it


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _norm(text):
    return re.sub(r"\s+", " ", _code(text)).strip().lower()


def _strings_out(text):
    return re.sub(r"'(?:[^']|'')*'", "''", text)


def _typed(block):
    m = re.search(r"typed constant text := ((?:'[^']*'\s*)+);", block)
    return "".join(re.findall(r"'([^']*)'", m.group(1)))


def test_it_reads_the_schema_of_the_prod_target():
    project = yaml.safe_load((REPO / "dbt" / "dbt_project.yml").read_text(encoding="utf-8"))
    assert project["vars"]["target_schemas"]["prod"] == "dbt_prod" and "FROM dbt_prod.substation_mesh;" in SQL


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one_with_its_ledger_row():
    assert mer.refusals(SQL) == [] and mer.refusals(ROLLBACK) == []


def test_no_other_file_claims_the_number():
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(64) == 1


def test_the_hash_the_ledger_records_is_the_hash_of_the_committed_lf_blob_on_an_lf_or_a_crlf_checkout():
    for path in (FILE, ROLLBACK_FILE):
        norm = path.read_bytes().replace(b"\r\n", b"\n")
        assert b"\r" not in norm, path.name
    assert re.search(r"^\*\.sql\s+text\s*$", (REPO / ".gitattributes").read_text(encoding="utf-8"), re.M)


def test_the_pinned_columns_are_the_models_in_both_blocks_and_the_model_is_a_materialized_view_dbt_never_replaces():
    blocks = _code(SQL).split("DO $$")
    assert _typed(blocks[2]) == TYPED and _typed(blocks[3]) == TYPED                                # the preconditions and the closing assertions
    assert ", ".join(f"{c} text" for c in COLUMNS) == TYPED
    model = next(m for m in yaml.safe_load((REPO / "dbt" / "models" / "schema.yml").read_text(encoding="utf-8"))["models"] if m["name"] == "substation_mesh")
    assert [c["name"] for c in model["columns"]] == COLUMNS
    assert {k: v for k, v in model["config"].items() if k != "meta"} == {"materialized": "materialized_view"}        # the view's base is refreshed in place, never replaced


def test_the_first_statement_refuses_any_server_but_the_development_one_and_every_precondition_comes_before_the_drop():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first:first + 400] and "'7652183840304943142'" in code[first:first + 700]
    drop = code.index("DROP TABLE canonical.substation_mesh;")
    assert code.index("SET LOCAL lock_timeout = '10s'") < drop
    for precondition in ("apply migrate_061 first", "migrate_059 is not in the ledger", "dbt_prod.substation_mesh does not exist",
                         "is not a materialized view (relkind", "not by dbt_runner", "is not populated", "PERFORM 1 FROM dbt_prod.substation_mesh",
                         "expected the builder''s", "which is not a superuser", "the columns differ", "has row-level security", "the trigger(s)",
                         "depend(s) on canonical.substation_mesh", "the foreign key(s)", "has no catalogue row",
                         "LOCK TABLE canonical.substation_mesh IN SHARE ROW EXCLUSIVE MODE", "one row per key", "the build is older than the register",
                         "are in one of dbt_prod.substation_mesh and canonical.substation_mesh only", "differ between dbt_prod.substation_mesh and canonical.substation_mesh",
                         "a duplicate in the table"):
        assert code.index(precondition) < drop, precondition
    assert code.index("already the view over dbt_prod.substation_mesh") < drop and "RETURN;" in code[:drop]   # a second run skips the swap
    assert code.index("PERFORM 1 FROM dbt_prod.substation_mesh") < code.index("LOCK TABLE canonical.substation_mesh")
    assert drop < code.index("CREATE VIEW canonical.substation_mesh AS")


def test_the_bound_on_the_difference_is_zero_rows_with_no_count_pinned_and_no_tolerance():
    code = _code(SQL)
    assert "The difference must be zero rows: the Lead counts it read only on pgdt-db before applying" in SQL
    keys = code[code.index("SELECT count(*) INTO only_one_side"):code.index("IF only_one_side <> 0")]
    assert keys.count("EXCEPT") == 2 and keys.count("SELECT utility, station_id FROM dbt_prod.substation_mesh") == 2
    rows = code[code.index("SELECT count(*) INTO rows_differ"):code.index("IF rows_differ <> 0")]
    assert rows.count("EXCEPT") == 2 and rows.count("SELECT utility, station_id, mesh_1km, mesh_500m FROM dbt_prod.substation_mesh") == 2   # every column, exactly
    assert "IF only_one_side <> 0 THEN" in code and "IF rows_differ <> 0 THEN" in code and "IF n_stored <> n_rows THEN" in code
    assert "1e-12" not in code and "expected_" not in code and "max_" not in code                  # nothing is tolerated: a code is text
    register = code[code.index("SELECT count(*) INTO stale"):code.index("IF stale <> 0")]
    assert register.count("FROM lab_data.substation_master WHERE node_type = 'haihen' AND lon IS NOT NULL") == 2   # the model's own filter, both ways


def test_the_swap_drops_the_table_alone_and_creates_one_view_of_the_four_columns_with_the_readers_grants():
    code = _norm(SQL)
    view = "create view canonical.substation_mesh as select " + ", ".join(COLUMNS) + " from dbt_prod.substation_mesh;"
    assert code.count(view) == 1
    assert re.findall(r"\bdrop (\w+) ([\w.()]+)", _strings_out(code)) == [("table", "canonical.substation_mesh")]
    assert "cascade" not in _strings_out(code)                                                     # RESTRICT: a relation that depends on the table stops it
    assert "alter view canonical.substation_mesh owner to %i" in code                             # the table's owner, a superuser
    assert "on schema dbt_prod" not in code and not re.search(r"grant [^;]* on [^;]*dbt_prod", code)   # dbt_prod stays closed to every other role
    assert "revoke all on canonical.substation_mesh from public" in code
    assert "revoke insert, update, delete, truncate, references, trigger on canonical.substation_mesh from %i" in code
    assert "grant select on canonical.substation_mesh to %i" in code
    assert "source = 'migrate_064'" in code and "insert into metadata.table_catalog" not in code     # the existing catalogue row is updated, none is added
    assert re.findall(r"insert into ([\w.]+)", code) == ["canonical.correction_log"]                # the only row the file adds


def test_the_closing_assertions_check_the_view_its_readers_the_register_and_the_count():
    code = _code(SQL)
    tail = code[code.rindex("DO $$"):]
    for asserted in ("is not a view (relkind", "is not owned by a superuser", "security_invoker", "expected dbt_prod.substation_mesh alone",
                     "dbt_prod.substation_mesh is not a materialized view", "dbt_prod.substation_mesh is not owned by dbt_runner",
                     "expected the builder''s", "differ in their columns or types", "grants more than SELECT, or anything to PUBLIC",
                     "PUBLIC holds a privilege on dbt_prod.substation_mesh", "holds a privilege on the schema dbt_prod",
                     "the grant of migrate_049", "SET LOCAL ROLE %I", "reads no row of it", "dbt_runner owns canonical.substation_mesh",
                     "dbt_runner can create objects in canonical", "not a register station with coordinates", "before the swap it held",
                     "has no line for migrate_064", "does not name migrate_064"):
        assert asserted in tail, asserted
    assert "RESET ROLE" in tail and tail.index("SET LOCAL ROLE") < tail.index("RESET ROLE")


def test_no_nda_data_is_named():
    for text in (SQL, ROLLBACK):
        code = _code(text)
        assert "proprietary" not in code and "public_data." not in code
    reads = set(re.findall(r"\b(?:from|join)\s+([a-z_]{3,}\.[a-z_0-9]+)", _code(SQL), re.I))       # a schema, not a one-letter alias
    assert reads <= {"dbt_prod.substation_mesh", "canonical.substation_mesh", "lab_data.substation_master", "metadata.schema_migrations",
                     "metadata.table_catalog", "canonical.correction_log"}, reads


def test_the_rollback_restores_the_builders_table_and_runs_before_the_code_is_reverted():
    start = ROLLBACK.index("CREATE TABLE canonical.substation_mesh (")
    body = ROLLBACK[start:ROLLBACK.index(");", start)]
    assert re.findall(r"^\s+(\w+)\s+text,?$", body, re.M) == COLUMNS and "PRIMARY KEY (utility, station_id)" in body
    assert _norm(ROLLBACK).count("select " + ", ".join(COLUMNS) + " from dbt_prod.substation_mesh;") == 1
    assert "grant select on canonical.substation_mesh to %i" in _norm(ROLLBACK)
    assert "cascade" not in _strings_out(_norm(ROLLBACK))
    assert ROLLBACK.count("7715257019992313899") == 2 and "7652183840304943142" not in ROLLBACK   # the guard names the record
    assert "DELETE FROM metadata.schema_migrations WHERE version = '064'" in ROLLBACK
    assert "pg_control_system()" in ROLLBACK and ROLLBACK.index("pg_control_system()") < ROLLBACK.index("DROP VIEW")
    assert ROLLBACK.index("expected migrate_064''s view over dbt_prod.substation_mesh") < ROLLBACK.index("DROP VIEW")
    assert "BEFORE the code of migrate_064's pull request is reverted" in ROLLBACK
    assert "db/rollback/064_substation_mesh_from_dbt_prod_before.sql" in SQL                      # the migration names its reversal


def test_the_builder_its_test_and_the_strangler_proof_are_retired():
    assert not (REPO / "dt" / "foundation" / "build_mesh_foundation.py").exists()
    assert not (REPO / "tests" / "unit" / "test_build_mesh_foundation.py").exists()
    tests = REPO / "dbt" / "tests"
    assert not [f.name for f in tests.glob("*.sql") if "strangler" in f.name and "substation_mesh" in f.read_text(encoding="utf-8")]
