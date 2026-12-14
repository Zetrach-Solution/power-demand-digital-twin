"""migrate_058 (public_data.input_coverage becomes a view over the dbt model input_coverage) and its rollback file: what needs no database.

The database side is not run here. These tests keep the refusal, the lock timeout and every precondition before the first DROP, pin the one view the swap creates to
the model's eight columns, keep the closing assertions, and keep the rollback file equal to migrate_054's definition and 055's function.
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

FILE = REPO / "db" / "migrate_058_input_coverage_from_dbt.sql"
SQL = FILE.read_text(encoding="utf-8")
ROLLBACK = (REPO / "db" / "rollback" / "058_input_coverage_before.sql").read_text(encoding="utf-8")
COLUMNS = ["utility", "fiscal_year", "n_rows", "n_devices", "min_ts", "max_ts", "loaded_at", "refreshed_at"]


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _norm(text):
    return re.sub(r"\s+", " ", _code(text)).strip().lower()


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one_with_its_ledger_row():
    assert mer.refusals(SQL) == []


def test_the_hash_the_ledger_records_is_the_hash_of_the_committed_lf_blob_on_an_lf_or_a_crlf_checkout():
    # the ledger (metadata.schema_migrations, up to Flyway's baseline) recorded the file's hash with CRLF read as LF, and .gitattributes keeps *.sql as text, so the committed blob is LF: the hash a GO names
    # (sha256 of the blob) is the ledger's on any checkout. The Windows runner checks *.sql out with CRLF, so the working file is normalised first, as the ledger does.
    norm = FILE.read_bytes().replace(b"\r\n", b"\n")
    assert b"\r" not in norm                                                                  # a lone CR would survive the ledger's normalisation
    assert re.search(r"^\*\.sql\s+text\s*$", (REPO / ".gitattributes").read_text(encoding="utf-8"), re.M)


def test_the_first_statement_refuses_any_server_but_the_development_one_and_every_precondition_comes_before_the_first_drop():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first:first + 400] and "'7652183840304943142'" in code[first:first + 700]
    drop = code.index("DROP FUNCTION")
    assert code.index("SET LOCAL lock_timeout = '10s'") < drop
    for precondition in ("dbt_dev.input_coverage does not exist", "is not a materialized view (relkind", "not by dbt_runner", "is not populated",
                         "PERFORM 1 FROM dbt_dev.input_coverage", "PERFORM 1 FROM public_data.input_coverage", "which is not a superuser",
                         "the columns differ", "EXCEPT SELECT utility, fiscal_year, n_rows, n_devices, min_ts, max_ts, loaded_at FROM public_data.input_coverage",
                         "was built before the newest successful flow_measured batch", "a.privilege_type = 'SELECT'"):
        assert code.index(precondition) < drop, precondition
    assert code.index("already the view over dbt_dev.input_coverage") < drop and "RETURN;" in code[:drop]     # a second run skips the swap
    assert drop < code.index("DROP MATERIALIZED VIEW public_data.input_coverage;") < code.index("CREATE VIEW public_data.input_coverage AS")


def test_the_proof_inside_the_swap_compares_the_seven_data_columns_both_ways_and_leaves_out_the_build_time():
    code = _code(SQL)
    proof = code[code.index("SELECT count(*) INTO differ"):code.index("IF differ <> 0")]
    seven = "utility, fiscal_year, n_rows, n_devices, min_ts, max_ts, loaded_at"
    assert proof.count("EXCEPT") == 2 and proof.count(f"SELECT {seven} FROM dbt_dev.input_coverage") == 2
    assert proof.count(f"SELECT {seven} FROM public_data.input_coverage") == 2 and "refreshed_at" not in proof


def test_the_swap_creates_one_view_of_the_model_s_eight_columns_and_drops_nothing_else():
    code = _norm(SQL)
    view = "create view public_data.input_coverage as select " + ", ".join(COLUMNS) + " from dbt_dev.input_coverage;"
    assert code.count(view) == 1
    model = next(m for m in yaml.safe_load((REPO / "dbt" / "models" / "schema.yml").read_text(encoding="utf-8"))["models"] if m["name"] == "input_coverage")
    assert [c["name"] for c in model["columns"]] == COLUMNS                                         # the view selects exactly what the model declares
    assert re.findall(r"\bdrop (\w+(?: \w+)?) ([\w.()]+)", code) == [("function", "public_data.refresh_input_coverage()"),
                                                                        ("materialized view", "public_data.input_coverage")]
    assert "cascade" not in code                                                                     # RESTRICT: a relation that depends on the stored copy stops it
    assert "alter view public_data.input_coverage owner to %i" in code                              # the matview's owner, a superuser
    assert "on schema dbt_dev" not in code and not re.search(r"grant [^;]* on [^;]*dbt_dev", code)  # dbt_dev stays closed to every other role
    assert "revoke all on public_data.input_coverage from public" in code
    assert "grant select on public_data.input_coverage to %i" in code and "researcher_rw" in code and "pi_admin" in code
    assert "source = 'migrate_058'" in code and "insert into metadata.table_catalog" not in code     # the existing catalogue row is updated, none is added


def test_the_closing_assertions_check_the_view_its_readers_the_function_and_the_freshness():
    code = _code(SQL)
    tail = code[code.rindex("DO $$"):]                                                            # the last block: it runs on every apply
    for asserted in ("is not a view (relkind", "is not owned by a superuser", "security_invoker", "expected dbt_dev.input_coverage alone",
                     "'utility,fiscal_year,n_rows,n_devices,min_ts,max_ts,loaded_at,refreshed_at'", "differ in their column types",
                     "grants more than SELECT, or anything to PUBLIC", "PUBLIC holds a privilege on dbt_dev.input_coverage",
                     "SET LOCAL ROLE %I", "reads no row of it", "refresh_input_coverage() still exists",
                     "dbt_runner owns public_data.input_coverage", "dbt_runner can create objects in public_data", "is stale", "does not name migrate_058"):
        assert asserted in tail, asserted
    assert "RESET ROLE" in tail and tail.index("SET LOCAL ROLE") < tail.index("RESET ROLE")


def test_no_nda_data_is_named():
    code = _code(SQL)
    assert "proprietary" not in code
    assert "target_table = 'flow_measured'" in code                                                 # the load record is read, never the table it names


def test_the_rollback_restores_migrate_054_s_view_and_055_s_function_and_runs_before_the_code_is_reverted():
    def body(text, head, end):
        start = text.index(head)
        return _norm(text[start:text.index(end, start) + len(end)])
    head, end = "CREATE MATERIALIZED VIEW public_data.input_coverage AS", "WITH DATA;"
    assert body(ROLLBACK, head, end) == body((REPO / "db" / "migrate_054_input_coverage_stored.sql").read_text(encoding="utf-8"), head, end)
    m55 = (REPO / "db" / "migrate_055_refresh_function_search_path.sql").read_text(encoding="utf-8")
    assert "LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp" in ROLLBACK and "SET search_path = pg_catalog, pg_temp" in m55
    assert "REFRESH MATERIALIZED VIEW public_data.input_coverage; END" in ROLLBACK
    assert "REVOKE ALL ON FUNCTION public_data.refresh_input_coverage() FROM PUBLIC" in ROLLBACK
    assert "GRANT EXECUTE ON FUNCTION public_data.refresh_input_coverage() TO pgdt_platform" in ROLLBACK
    assert ROLLBACK.count("7715257019992313899") == 2 and "7652183840304943142" not in ROLLBACK   # the guard names the record
    assert "DELETE FROM metadata.schema_migrations WHERE version = '058'" in ROLLBACK and "source = 'migrate_054'" in ROLLBACK
    assert "pg_control_system()" in ROLLBACK and ROLLBACK.index("pg_control_system()") < ROLLBACK.index("DROP VIEW")
    assert "BEFORE the code of migrate_058's pull request is reverted" in ROLLBACK
    assert "db/rollback/058_input_coverage_before.sql" in SQL                                       # the migration names its reversal
