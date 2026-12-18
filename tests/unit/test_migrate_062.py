"""migrate_062 (public_data.input_coverage reads the prod target's build, dbt_prod.input_coverage) and its rollback file: what needs no database.

The database side is not run here. These tests keep the refusal, the lock timeout and every precondition before the repoint, pin the one view it replaces to the
model's eight columns over dbt_prod, keep the closing assertions, and keep the rollback equal to migrate_058's view, comment and
catalogue row.
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

FILE = REPO / "db" / "migrate_062_input_coverage_from_dbt_prod.sql"
ROLLBACK_FILE = REPO / "db" / "rollback" / "062_input_coverage_from_dbt_prod_before.sql"
SQL = FILE.read_text(encoding="utf-8")
ROLLBACK = ROLLBACK_FILE.read_text(encoding="utf-8")
M058 = (REPO / "db" / "migrate_058_input_coverage_from_dbt.sql").read_text(encoding="utf-8")
COLUMNS = ["utility", "fiscal_year", "n_rows", "n_devices", "min_ts", "max_ts", "loaded_at", "refreshed_at"]
SEVEN = "utility, fiscal_year, n_rows, n_devices, min_ts, max_ts, loaded_at"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _norm(text):
    return re.sub(r"\s+", " ", _code(text)).strip().lower()


def test_it_reads_the_schema_of_the_prod_target():
    project = yaml.safe_load((REPO / "dbt" / "dbt_project.yml").read_text(encoding="utf-8"))
    assert project["vars"]["target_schemas"]["prod"] == "dbt_prod" and "FROM dbt_prod.input_coverage;" in SQL


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one_with_its_ledger_row():
    assert mer.refusals(SQL) == [] and mer.refusals(ROLLBACK) == []


def test_the_hash_the_ledger_records_is_the_hash_of_the_committed_lf_blob_on_an_lf_or_a_crlf_checkout():
    # the ledger (metadata.schema_migrations, up to Flyway's baseline) recorded the file's hash with CRLF read as LF, and .gitattributes keeps *.sql as text, so the committed blob is LF: the hash a GO names
    # (sha256 of the blob) is the ledger's on any checkout. The Windows runner checks *.sql out with CRLF, so the working file is normalised first, as the ledger does.
    for path in (FILE, ROLLBACK_FILE):
        norm = path.read_bytes().replace(b"\r\n", b"\n")
        assert b"\r" not in norm, path.name                                                       # a lone CR would survive the ledger's normalisation
    assert re.search(r"^\*\.sql\s+text\s*$", (REPO / ".gitattributes").read_text(encoding="utf-8"), re.M)


def test_the_first_statement_refuses_any_server_but_the_development_one_and_every_precondition_comes_before_the_repoint():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first:first + 400] and "'7652183840304943142'" in code[first:first + 700]
    repoint = code.index("CREATE OR REPLACE VIEW public_data.input_coverage AS")
    assert code.index("SET LOCAL lock_timeout = '10s'") < repoint
    for precondition in ("apply migrate_061 first", "dbt_prod.input_coverage does not exist", "is not a materialized view (relkind", "not by dbt_runner",
                         "is not populated", "PERFORM 1 FROM dbt_prod.input_coverage", "PERFORM 1 FROM public_data.input_coverage",
                         "expected migrate_058''s view over dbt_dev.input_coverage alone", "which is not a superuser", "the columns differ",
                         "have different defining queries", "was built before the newest successful flow_measured batch", "differ in % row(s)"):
        assert code.index(precondition) < repoint, precondition
    assert code.index("already the view over dbt_prod.input_coverage") < repoint and "RETURN;" in code[:repoint]     # a second run skips the repoint
    assert code.index("PERFORM 1 FROM dbt_prod.input_coverage") < code.index("PERFORM 1 FROM public_data.input_coverage")


def test_the_comparison_is_the_defining_query_always_and_the_seven_data_columns_both_ways_when_both_builds_are_fresh():
    code = _code(SQL)
    assert "pg_get_viewdef('dbt_prod.input_coverage'::regclass)" in code and "pg_get_viewdef('dbt_dev.input_coverage'::regclass)" in code
    proof = code[code.index("SELECT count(*) INTO differ"):code.index("IF differ <> 0")]
    assert proof.count("EXCEPT") == 2 and proof.count(f"SELECT {SEVEN} FROM dbt_prod.input_coverage") == 2
    assert proof.count(f"SELECT {SEVEN} FROM dbt_dev.input_coverage") == 2 and "refreshed_at" not in proof
    assert code.index("IF dev_fresh THEN") < code.index("SELECT count(*) INTO differ")


def test_the_repoint_replaces_the_one_view_in_place_over_the_model_s_eight_columns_and_drops_nothing():
    code = _norm(SQL)
    view = "create or replace view public_data.input_coverage as select " + ", ".join(COLUMNS) + " from dbt_prod.input_coverage;"
    assert code.count(view) == 1 and re.sub(r"'(?:[^']|'')*'", "''", code).count("create ") == 1    # one statement creates (a message may say "create")
    model = next(m for m in yaml.safe_load((REPO / "dbt" / "models" / "schema.yml").read_text(encoding="utf-8"))["models"] if m["name"] == "input_coverage")
    assert [c["name"] for c in model["columns"]] == COLUMNS
    assert {k: v for k, v in model["config"].items() if k != "meta"} == {"materialized": "materialized_view"}        # the view's base is refreshed in place, never replaced
    assert not re.search(r"\bdrop\b", re.sub(r"'(?:[^']|'')*'", "''", code))                      # no statement drops (a message may say DROP)
    assert not re.search(r"\b(grant|revoke)\b", re.sub(r"'(?:[^']|'')*'", "''", code))             # the view keeps its grants: dbt_prod opens to no role
    assert "alter view" not in code                                                                 # the owner, a superuser, is kept
    assert "source = 'migrate_062'" in code and "insert into metadata.table_catalog" not in code     # the existing catalogue row is updated, none is added


def test_the_closing_assertions_check_the_view_its_readers_and_the_freshness():
    code = _code(SQL)
    tail = code[code.rindex("DO $$"):]
    for asserted in ("is not a view (relkind", "is not owned by a superuser", "security_invoker", "expected dbt_prod.input_coverage alone",
                     "dbt_prod.input_coverage is not owned by dbt_runner",
                     "'utility,fiscal_year,n_rows,n_devices,min_ts,max_ts,loaded_at,refreshed_at'", "differ in their column types",
                     "grants more than SELECT, or anything to PUBLIC", "PUBLIC holds a privilege on dbt_prod.input_coverage",
                     "holds a privilege on the schema dbt_prod", "SET LOCAL ROLE %I", "reads no row of it",
                     "dbt_runner owns public_data.input_coverage", "dbt_runner can create objects in public_data", "is stale", "does not name migrate_062"):
        assert asserted in tail, asserted
    assert "RESET ROLE" in tail and tail.index("SET LOCAL ROLE") < tail.index("RESET ROLE")


def test_no_nda_data_is_named():
    for text in (SQL, ROLLBACK):
        code = _code(text)
        assert "proprietary" not in code
    assert "target_table = 'flow_measured'" in _code(SQL)                                         # the load record is read, never the table it names


def test_the_rollback_restores_migrate_058_s_view_comment_and_catalogue_row_and_runs_before_the_code_is_reverted():
    def comment(text):
        return re.search(r"COMMENT ON VIEW public_data\.input_coverage IS\s*'((?:[^']|'')*)';", text).group(1)

    def catalogue(text):
        return re.search(r"SET description = '((?:[^']|'')*)',\s*source = '(migrate_\d+)'", text).groups()
    assert comment(ROLLBACK) == comment(M058) and catalogue(ROLLBACK) == catalogue(M058)
    view = "create or replace view public_data.input_coverage as select " + ", ".join(COLUMNS) + " from dbt_dev.input_coverage;"
    assert _norm(ROLLBACK).count(view) == 1 and not re.search(r"\b(drop|grant|revoke)\b", re.sub(r"'(?:[^']|'')*'", "''", _norm(ROLLBACK)))
    assert ROLLBACK.count("7715257019992313899") == 2 and "7652183840304943142" not in ROLLBACK   # the guard names the record
    assert "DELETE FROM metadata.schema_migrations WHERE version = '062'" in ROLLBACK
    assert "pg_control_system()" in ROLLBACK and ROLLBACK.index("pg_control_system()") < ROLLBACK.index("CREATE OR REPLACE VIEW")
    assert ROLLBACK.index("expected migrate_062''s view over dbt_prod.input_coverage") < ROLLBACK.index("CREATE OR REPLACE VIEW")
    assert "BEFORE the code of migrate_062's pull request is reverted" in ROLLBACK
    assert "db/rollback/062_input_coverage_from_dbt_prod_before.sql" in SQL                       # the migration names its reversal
