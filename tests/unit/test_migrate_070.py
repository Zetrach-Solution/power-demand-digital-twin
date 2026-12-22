"""migrate_070 (canonical.substation_pv, the engine's PV input, becomes a view over the prod target's build of the dbt model, dbt_prod.substation_pv) and
its rollback file: what needs no database.

The database side is not run here. These tests keep the refusal, the lock timeout and every precondition before the DROP, the bound on the difference from
the hand-built table (none: the keys both ways, the rows both ways on all six columns by value and as text, the same row count, and the model's keys the
register allocation's), pin the one view the swap creates to the builder's six columns over dbt_prod, keep the readers' grants and the closing assertions,
keep the rollback equal to the builder's table, keep the builder, the
proof and the DAG's proof task retired, and hold what the header says: who reads the name, the engine first, and how the engine's reads are rehearsed.
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

FILE = REPO / "db" / "migrate_070_substation_pv_from_dbt_prod.sql"
ROLLBACK_FILE = REPO / "db" / "rollback" / "070_substation_pv_from_dbt_prod_before.sql"
SQL = FILE.read_text(encoding="utf-8")
# the migrations that drop the view and its model for a rebuild by the DAG pgdt_dbt (dbt/README.md), and create the view again
REBUILD = ("migrate_202612181130_fit_month_drop_pv_models.sql",)
ROLLBACK = ROLLBACK_FILE.read_text(encoding="utf-8")
NAME = "canonical.substation_pv"
MODEL = "dbt_prod.substation_pv"
COLUMNS = ["utility", "station_id", "pv_res_kw", "pv_com_kw", "pv_total_kw", "n_com_mesh"]
TYPED = "utility text, station_id text, pv_res_kw numeric, pv_com_kw numeric, pv_total_kw numeric, n_com_mesh bigint"   # the builder's CREATE TABLE AS
# The code that queries the name (FROM or JOIN), read only, each named in the header. The retired input fingerprint read it through a list, not a query;
# the list moved to pipelines/persist_stage2_fy2024.py (ENGINE_TABLES) when the fingerprint retired (#1241).
READERS = ["dt/engine/estimate/v6_5/engine.py",                                   # the header also names dt/publish/grid_platform.py, deleted in #1677
           "dt/validate/stage2_monthly_blend.py", "governance/empty_keys.py"]     # C35, which the header names in the runner, reads it as dbt tests (SQL)
HEADER = re.sub(r"\n--\s*", " ", SQL.split("\n\n", 1)[0])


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
    assert project["vars"]["target_schemas"]["prod"] == "dbt_prod" and f"FROM {MODEL};" in SQL


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one_with_its_ledger_row():
    assert mer.refusals(SQL) == [] and mer.refusals(ROLLBACK) == []


def test_no_other_file_claims_the_number():
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(70) == 1


def test_the_hash_the_ledger_records_is_the_hash_of_the_committed_lf_blob_on_an_lf_or_a_crlf_checkout():
    for path in (FILE, ROLLBACK_FILE):
        assert b"\r" not in path.read_bytes().replace(b"\r\n", b"\n"), path.name
    assert re.search(r"^\*\.sql\s+text\s*$", (REPO / ".gitattributes").read_text(encoding="utf-8"), re.M)


def test_the_engine_reads_the_name_and_the_header_says_how_its_reads_are_rehearsed():
    """The engine's covariates() reads canonical.substation_pv once per area. The rehearsal of governance/migration_engine_reads.py therefore applies:
    the header gives its command on the warehouse and what the Lead expects, SAME for all the engine's queries, the ten on this name among them."""
    queries = mer.engine_queries()
    areas = {a for a, _, _ in queries}
    on_name = [(a, r) for a, r, s in queries if NAME in mer.objects(s)]
    assert len(on_name) == len(areas) and {r for _, r in on_name} == {"covariates"}             # one query per area, in covariates (ten, fifty in all, today)
    assert not any(MODEL in s.lower() for _, _, s in queries)                                   # the engine names the view, never the model
    assert "DT_DB_CONTAINER=pgdt-db python governance/migration_engine_reads.py --execute db/migrate_070_substation_pv_from_dbt_prod.sql" in HEADER
    assert "expects SAME (exit 0): all fifty results unchanged, the ten covariates queries on canonical.substation_pv among them, in rows and in hash" in HEADER
    assert "MOVED (exit 1), could not rehearse (2) or ESCAPED (3) stops the apply" in HEADER
    engine = (REPO / "dt" / "engine" / "estimate" / "v6_5" / "engine.py").read_text(encoding="utf-8")
    query = engine[engine.index("FROM canonical.substation_pv p") - 300:engine.index("FROM canonical.substation_pv p") + 300]
    assert 'ORDER BY coalesce(m.station_name, m.station_id) COLLATE "C", m.station_id COLLATE "C"' in query   # an explicit order: no reliance on storage
    for col in ("pv_total_kw", "pv_res_kw", "pv_com_kw"):
        assert f"p.{col}" in query, col


def test_every_code_reader_is_named_in_the_header_and_none_writes_the_name():
    names = re.escape(NAME) + r"\b"
    write = re.compile(r"\b(?:insert\s+into|update|delete\s+from|truncate(?:\s+table)?|drop\s+(?:table|view)|alter\s+(?:table|view)|create\s+(?:table|view)(?:\s+if\s+not\s+exists)?)\s+"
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
            if NAME in text:
                assert not write.search(text), f                                                # no Python writes it: the builder is gone
                if query.search(text):
                    readers.append(f.relative_to(REPO).as_posix())
    assert sorted(readers) == READERS
    for path in READERS + ["db/rehearsal/window2_checksums.sql", "dbt/models/sources.yml", "dbt/catalogue_facts.yml"]:
        assert path in HEADER or path.split("/")[-1] in HEADER, path
    assert NAME in (REPO / "pipelines" / "persist_stage2_fy2024.py").read_text(encoding="utf-8")   # ENGINE_TABLES: the run's input, which the view keeps
    for f in (REPO / "db").glob("migrate_*.sql"):
        if f.name in (FILE.name,) + REBUILD:
            continue
        text = _strings_out(_code(f.read_text(encoding="utf-8")))
        assert not write.search(text), f.name                                                   # no migration writes it
        assert not re.search(r"references\s+" + names, text, re.I), f.name                      # no foreign key to it
        assert not re.search(r"create\s+(?:or\s+replace\s+)?(?:materialized\s+)?view\s+[^;]*?\b(?:from|join)\s+" + names, text, re.I), f.name   # no view over it


def test_both_definitions_round_at_the_same_place_and_the_comparison_is_exact():
    """The builder's statement and the model's SQL were the same text: each column rounds a sum of exact numerics to 0.1 kW, the total adds the two sums
    before rounding. So the bound has no tolerance: every column is compared exactly, and as text."""
    model = re.sub(r"\s+", " ", re.sub(r"--[^\n]*", "", (REPO / "dbt" / "models" / "substation_pv.sql").read_text(encoding="utf-8")))
    rounds = re.findall(r"round\((.*?)::numeric, 1\) as (\w+)", model)
    assert [c for _, c in rounds] == ["pv_res_kw", "pv_com_kw", "pv_total_kw"]
    assert all("a.weight::numeric" in expr for expr, _ in rounds)
    assert "+ coalesce(sum(c.pv_com_kw * a.weight::numeric), 0))::numeric, 1) as pv_total_kw" in model   # summed before rounding
    assert "Both definitions round at the same place" in HEADER and "no tolerance" in HEADER
    assert "1e-12" not in SQL and "abs(" not in _code(SQL)


def test_the_pinned_columns_are_the_builders_and_the_models_in_both_blocks_and_the_model_is_a_materialized_view_dbt_never_replaces():
    blocks = _code(SQL).split("DO $$")
    assert _typed(blocks[2]) == TYPED and _typed(blocks[3]) == TYPED                            # the preconditions and the closing assertions
    assert ", ".join(c.split(" ")[0] for c in TYPED.split(", ")) == ", ".join(COLUMNS)
    model = next(m for m in yaml.safe_load((REPO / "dbt" / "models" / "schema.yml").read_text(encoding="utf-8"))["models"] if m["name"] == "substation_pv")
    assert [c["name"] for c in model["columns"]] == COLUMNS
    assert {k: v for k, v in model["config"].items() if k != "meta"} == {"materialized": "materialized_view"}


def test_the_first_statement_refuses_any_server_but_the_development_one_and_every_precondition_comes_before_the_drop():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first:first + 400] and "'7652183840304943142'" in code[first:first + 700]
    drop = code.index(f"DROP TABLE {NAME};")
    assert code.count("DROP TABLE") == 1
    assert code.index("SET LOCAL lock_timeout = '10s'") < drop
    for precondition in ("apply migrate_061 first", "migrate_030 is not in the ledger", "migrate_066 is not in the ledger",
                         "does not exist: trigger the DAG pgdt_dbt", "is not a materialized view (relkind", "not by dbt_runner", "is not populated",
                         f"PERFORM 1 FROM {MODEL} LIMIT 1;", "expected the builder''s (%)", "which is not a superuser", "the columns differ",
                         "has row-level security", "the trigger(s)", "depend(s) on canonical.substation_pv: a DROP would stop on it", "the foreign key(s)",
                         "has no catalogue row", "IN SHARE ROW EXCLUSIVE MODE", "one row per key", "the build is older than the allocation",
                         "only: the difference must be zero", "in a column: the difference must be zero", "written differently (the scale of a value)",
                         "a duplicate in the table"):
        assert code.index(precondition) < drop, precondition
    assert code.index("already the view over dbt_prod.substation_pv") < drop and "RETURN;" in code[:drop]   # a second run skips the swap
    assert code.index(f"PERFORM 1 FROM {MODEL} LIMIT 1;") < code.index("LOCK TABLE")
    assert re.search(r"LOCK TABLE ([^;]*?) IN SHARE ROW EXCLUSIVE MODE;", code).group(1) == NAME


def test_the_bound_is_zero_rows_on_the_keys_every_column_and_every_column_as_text_both_ways():
    code = _code(SQL)
    block = code.split("DO $$")[2]
    cols = ", ".join(COLUMNS)
    as_text = "utility, station_id, " + ", ".join(f"{c}::text" for c in COLUMNS[2:])
    for select in ("SELECT utility, station_id", f"SELECT {cols}", f"SELECT {as_text}"):
        for a, b in ((MODEL, NAME), (NAME, MODEL)):
            assert re.search(rf"\({re.escape(select)} FROM {re.escape(a)}\s+EXCEPT {re.escape(select)} FROM {re.escape(b)}\)", block), (select, a)
    for a, b in (("dbt_prod.substation_pv", "canonical.mesh_substation_allocation"), ("canonical.mesh_substation_allocation", "dbt_prod.substation_pv")):
        assert re.search(rf"\(SELECT utility, station_id FROM {re.escape(a)}\s+EXCEPT SELECT utility, station_id FROM {re.escape(b)}\)", block), a
    for zero in ("IF only_one_side <> 0 THEN", "IF rows_differ <> 0 THEN", "IF text_differ <> 0 THEN", "IF stale <> 0 THEN", "IF n_stored <> n_rows THEN",
                 "IF n_rows = 0 OR n_rows <> n_keys THEN"):
        assert zero in block, zero
    assert "The Lead counts it read only on pgdt-db before applying; any difference, of any size, refuses" in HEADER
    assert "expected_" not in code and "max_" not in code


def test_the_swap_drops_one_table_and_creates_one_view_with_the_readers_grants():
    code = _norm(SQL)
    drops = re.findall(r"\bdrop (\w+) ([\w.()]+)", _strings_out(code))
    assert drops == [("table", NAME)]
    created = re.findall(r"create view ([\w.]+) as select ([^;]*?) from ([\w.]+);", code)
    assert created == [(NAME, ", ".join(COLUMNS), MODEL)]
    assert "cascade" not in _strings_out(code)
    assert "execute format('alter view canonical.substation_pv owner to %i', owner_);" in code   # the table's owner, a superuser
    assert "on schema dbt_prod" not in code and not re.search(r"grant [^;]* on [^;]*dbt_prod", code)
    assert "revoke all on canonical.substation_pv from public;" in code
    assert "execute format('revoke insert, update, delete, truncate, references, trigger on canonical.substation_pv from %i', r);" in code
    assert "execute format('revoke select on canonical.substation_pv from %i', r);" in code         # a read a default privilege added
    assert "execute format('grant select on canonical.substation_pv to %i', r);" in code
    assert code.index("revoke select on canonical.substation_pv") < code.index("grant select on canonical.substation_pv")
    assert "comment on view canonical.substation_pv is" in code
    assert "insert into metadata.table_catalog" not in code and code.count("source = 'migrate_070' where") == 1
    assert re.findall(r"insert into ([\w.]+)", code) == ["canonical.correction_log"]


def test_the_closing_assertions_check_the_view_its_readers_and_the_count():
    code = _code(SQL)
    tail = code[code.rindex("DO $$"):]
    for asserted in ("is not a view (relkind", "is not owned by a superuser", "security_invoker", "(expected dbt_prod.substation_pv alone)",
                     "is not a materialized view", "is not owned by dbt_runner", "expected the builder''s (%)", "differ in their columns or types",
                     "grants more than SELECT, or anything to PUBLIC", "PUBLIC holds a privilege on dbt_prod.substation_pv",
                     "holds a privilege on the schema dbt_prod", "the grant of migrate_030", "SET LOCAL ROLE %I", "reads no row of it",
                     "dbt_runner owns canonical.substation_pv or is a member of its owner", "can create objects in canonical",
                     "one row per key, and some rows", "before the swap it held", "has no line for migrate_070", "does not name migrate_070"):
        assert asserted in tail, asserted
    assert "RESET ROLE" in tail and tail.index("SET LOCAL ROLE") < tail.index("RESET ROLE")


def test_no_nda_data_is_named():
    for text in (SQL, ROLLBACK):
        code = _code(text)
        assert "proprietary" not in code
    reads = set(re.findall(r"\b(?:from|join)\s+([a-z_]{3,}\.[a-z_0-9]+)", _strings_out(_code(SQL)), re.I))   # a schema, not an alias; comments and texts out
    assert reads <= {NAME, MODEL, "canonical.mesh_substation_allocation", "metadata.schema_migrations", "metadata.table_catalog",
                     "canonical.correction_log"}, reads


def test_the_rollback_restores_the_builders_table_and_runs_before_the_code_is_reverted():
    code = _norm(ROLLBACK)
    cols = ", ".join(COLUMNS)
    assert code.count(f"create table canonical.substation_pv as select {cols} from {MODEL};") == 1   # the builder's CREATE TABLE AS, from the model
    assert "alter table canonical.substation_pv add primary key (utility, station_id);" in code      # and its key
    assert code.index("drop view canonical.substation_pv;") < code.index("create table canonical.substation_pv as")
    assert "execute format('grant select on canonical.substation_pv to %i', r);" in code
    assert "execute format('alter table canonical.substation_pv owner to %i', owner_);" in code
    assert "cascade" not in _strings_out(code)
    assert ROLLBACK.count("7715257019992313899") == 2 and "7652183840304943142" not in ROLLBACK   # the guard names the record
    assert "DELETE FROM metadata.schema_migrations WHERE version = '070'" in ROLLBACK
    assert "pg_control_system()" in ROLLBACK and ROLLBACK.index("pg_control_system()") < ROLLBACK.index("DROP VIEW")
    assert ROLLBACK.index("expected migrate_070''s view over dbt_prod.substation_pv") < ROLLBACK.index("DROP VIEW")
    assert "BEFORE the code of migrate_070's pull request is reverted" in ROLLBACK
    assert "db/rollback/070_substation_pv_from_dbt_prod_before.sql" in SQL                      # the migration names its reversal


def test_the_builder_the_proof_its_report_and_the_dags_proof_task_are_retired():
    assert not (REPO / "dt" / "foundation" / "build_substation_pv.py").exists()
    tests = REPO / "dbt" / "tests"
    assert not (tests / "strangler_substation_pv_identical.sql").exists()
    assert not (tests / "strangler_known_differences_report.sql").exists()
    assert not [f.name for f in tests.glob("*.sql") if "source('canonical', 'substation_pv')" in f.read_text(encoding="utf-8")]
    dag = (REPO / "orchestration" / "dags" / "pgdt_dbt.py").read_text(encoding="utf-8")
    assert "strangler_proof" not in dag and "tag:strangler" not in dag
    assert "build_substation_pv" not in (REPO / "RUNBOOK.md").read_text(encoding="utf-8")
