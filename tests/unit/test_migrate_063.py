"""migrate_063 (canonical.station_features becomes a view over the prod target's build of the dbt model, dbt_prod.station_features) and its rollback file: what needs
no database.

The database side is not run here. These tests keep the refusal, the lock timeout and every precondition before the DROP, the bound on the difference from the
hand-built table (the keys both ways, every column but the tied peak hour, exactly the 1,588 tied rows the Lead counted, each a tie in the estimate), pin the one view the swap creates to
migrate_006's 24 columns over dbt_prod, keep the readers' grants and the closing assertions, and keep the rollback equal to
migrate_006's table.
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

FILE = REPO / "db" / "migrate_063_station_features_from_dbt_prod.sql"
ROLLBACK_FILE = REPO / "db" / "rollback" / "063_station_features_from_dbt_prod_before.sql"
SQL = FILE.read_text(encoding="utf-8")
ROLLBACK = ROLLBACK_FILE.read_text(encoding="utf-8")
M006 = (REPO / "db" / "migrate_006_station_features.sql").read_text(encoding="utf-8")
COLUMNS = ["node_id", "utility", "station_key", "fiscal_year", "product", "run_id", "mean_mw", "peak_mw", "peak_ts", "min_mw", "load_factor", "summer_peak_mw",
           "winter_peak_mw", "peak_month", "min_day_load_mw", "gross_peak_mw", "pv_mean_mw", "pv_peak_mw", "reverse_hours", "reverse_max_mw", "src", "confidence",
           "n_hours", "computed_at"]


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _norm(text):
    return re.sub(r"\s+", " ", _code(text)).strip().lower()


def _strings_out(text):
    return re.sub(r"'(?:[^']|'')*'", "''", text)


def _m006_columns():
    """(name, type) of each column of migrate_006's CREATE TABLE, in order, with the type as format_type() prints it."""
    body = M006[M006.index("CREATE TABLE IF NOT EXISTS canonical.station_features ("):M006.index("PRIMARY KEY (node_id, fiscal_year, product)")]
    types = {"text": "text", "int": "integer", "double precision": "double precision", "timestamptz": "timestamp with time zone"}
    out = []
    for line in body.splitlines()[1:]:
        m = re.match(r"\s+(\w+)\s+(text|int|double precision|timestamptz)\b", line)
        if m:
            out.append((m.group(1), types[m.group(2)]))
    return out


def _typed(block):
    m = re.search(r"typed constant text := ((?:'[^']*'\s*)+);", block)
    return "".join(re.findall(r"'([^']*)'", m.group(1)))


def test_it_reads_the_schema_of_the_prod_target():
    project = yaml.safe_load((REPO / "dbt" / "dbt_project.yml").read_text(encoding="utf-8"))
    assert project["vars"]["target_schemas"]["prod"] == "dbt_prod" and "FROM dbt_prod.station_features;" in SQL


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one_with_its_ledger_row():
    assert mer.refusals(SQL) == [] and mer.refusals(ROLLBACK) == []


def test_no_other_file_claims_the_number():
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(63) == 1                                                                   # a gap below it (060) is normal: Flyway applies by version


def test_the_hash_the_ledger_records_is_the_hash_of_the_committed_lf_blob_on_an_lf_or_a_crlf_checkout():
    for path in (FILE, ROLLBACK_FILE):
        norm = path.read_bytes().replace(b"\r\n", b"\n")
        assert b"\r" not in norm, path.name
    assert re.search(r"^\*\.sql\s+text\s*$", (REPO / ".gitattributes").read_text(encoding="utf-8"), re.M)


def test_the_pinned_columns_are_migrate_006_s_and_the_model_s_in_both_blocks():
    want = ", ".join(f"{n} {t}" for n, t in _m006_columns())
    assert [n for n, _ in _m006_columns()] == COLUMNS
    blocks = _code(SQL).split("DO $$")
    assert _typed(blocks[2]) == want and _typed(blocks[3]) == want                                  # the preconditions and the closing assertions
    model = next(m for m in yaml.safe_load((REPO / "dbt" / "models" / "schema.yml").read_text(encoding="utf-8"))["models"] if m["name"] == "station_features")
    assert [c["name"] for c in model["columns"]] == COLUMNS
    assert {k: v for k, v in model["config"].items() if k != "meta"} == {"materialized": "materialized_view"}        # the view's base is refreshed in place, never replaced


def test_the_first_statement_refuses_any_server_but_the_development_one_and_every_precondition_comes_before_the_drop():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first:first + 400] and "'7652183840304943142'" in code[first:first + 700]
    drop = code.index("DROP TABLE canonical.station_features;")
    assert code.index("SET LOCAL lock_timeout = '10s'") < drop
    for precondition in ("apply migrate_061 first", "dbt_prod.station_features does not exist", "is not a materialized view (relkind", "not by dbt_runner",
                         "is not populated", "PERFORM 1 FROM dbt_prod.station_features", "expected migrate_006''s", "which is not a superuser",
                         "the columns differ", "has row-level security", "the trigger(s)", "depend(s) on canonical.station_features",
                         "the foreign key(s)", "has no catalogue row", "LOCK TABLE canonical.station_features IN SHARE ROW EXCLUSIVE MODE",
                         "its freshness cannot be judged", "trigger the DAG pgdt_dbt, then apply", "one row per key",
                         "are in one of dbt_prod.station_features and canonical.station_features only", "differ in a column other than peak_ts and peak_month",
                         "differ in peak_month with the same peak_ts", "not the % tied rows the Lead counted", "not a tie", "not the earliest-hour rule"):
        assert code.index(precondition) < drop, precondition
    assert code.index("already the view over dbt_prod.station_features") < drop and "RETURN;" in code[:drop]   # a second run skips the swap
    assert code.index("PERFORM 1 FROM dbt_prod.station_features") < code.index("LOCK TABLE canonical.station_features")
    assert drop < code.index("CREATE VIEW canonical.station_features AS")


def test_the_bound_on_the_difference_is_the_keys_both_ways_every_column_but_the_peak_hour_and_the_counted_ties_each_proven_in_the_estimate():
    code = _code(SQL)
    assert "expected_ties constant bigint := 1588;" in code and "IF n_ties <> expected_ties THEN" in code   # a different count refuses, more or fewer
    assert "max_ties" not in code
    assert "the Lead's read-only count on pgdt-db of 2026-11-28" in SQL and "A different count, or any other" in SQL
    keys = code[code.index("SELECT count(*) INTO only_one_side"):code.index("IF only_one_side <> 0")]
    assert keys.count("EXCEPT") == 2 and keys.count("SELECT node_id, product, fiscal_year FROM dbt_prod.station_features") == 2
    other = code[code.index("SELECT count(*) INTO other_differs"):code.index("IF other_differs <> 0")]
    exact = ["utility", "station_key", "run_id", "peak_mw", "min_mw", "summer_peak_mw", "winter_peak_mw", "min_day_load_mw", "gross_peak_mw", "pv_peak_mw",
             "reverse_hours", "reverse_max_mw", "src", "confidence", "n_hours"]
    for c in exact:
        assert f"s.{c} IS DISTINCT FROM d.{c}" in other, c
    for c in ("mean_mw", "load_factor", "pv_mean_mw"):                                            # the strangler macro's relative tolerance, for the averages alone
        assert f"abs(s.{c} - d.{c}) > 1e-12 * greatest(abs(s.{c}), abs(d.{c}))" in other, c
    assert "peak_ts" not in other and "peak_month" not in other and "computed_at" not in other
    assert set(COLUMNS) - set(exact) - {"mean_mw", "load_factor", "pv_mean_mw"} == {"node_id", "fiscal_year", "product", "peak_ts", "peak_month", "computed_at"}
    tie = code[code.index("WITH tie AS ("):code.index("not the earliest-hour rule")]
    for source in ("lab_data.estimated_demand_fy2024 e", "lab_data.estimated_demand_fy2024_v5r e"):
        assert tie.count(source) == 3, source                                                     # both hours reach the maximum, and no earlier hour does
    assert tie.count("e.utility = t.utility AND e.station_id = t.station_key AND e.run_id = t.run_id") == 6   # the tied stations alone, by the model's keys


def test_the_swap_drops_the_table_alone_and_creates_one_view_of_the_24_columns_with_the_readers_grants():
    code = _norm(SQL)
    view = "create view canonical.station_features as select " + ", ".join(COLUMNS) + " from dbt_prod.station_features;"
    assert code.count(view) == 1
    assert re.findall(r"\bdrop (\w+) ([\w.()]+)", _strings_out(code)) == [("table", "canonical.station_features")]
    assert "cascade" not in _strings_out(code)                                                     # RESTRICT: a relation that depends on the table stops it
    assert "alter view canonical.station_features owner to %i" in code                            # the table's owner, a superuser
    assert "on schema dbt_prod" not in code and not re.search(r"grant [^;]* on [^;]*dbt_prod", code)   # dbt_prod stays closed to every other role
    assert "revoke all on canonical.station_features from public" in code
    assert "revoke insert, update, delete, truncate, references, trigger on canonical.station_features from %i" in code
    assert "grant select on canonical.station_features to %i" in code
    assert "source = 'migrate_063'" in code and "insert into metadata.table_catalog" not in code     # the existing catalogue row is updated, none is added
    assert "insert into canonical.correction_log (actor, target, action, reason)" in code


def test_the_closing_assertions_check_the_view_its_readers_the_counts_and_the_freshness():
    code = _code(SQL)
    tail = code[code.rindex("DO $$"):]
    for asserted in ("is not a view (relkind", "is not owned by a superuser", "security_invoker", "expected dbt_prod.station_features alone",
                     "dbt_prod.station_features is not a materialized view", "dbt_prod.station_features is not owned by dbt_runner",
                     "expected migrate_006''s", "differ in their columns or types", "grants more than SELECT, or anything to PUBLIC",
                     "PUBLIC holds a privilege on dbt_prod.station_features", "holds a privilege on the schema dbt_prod", "SET LOCAL ROLE %I",
                     "reads no row of it", "dbt_runner owns canonical.station_features", "dbt_runner can create objects in canonical",
                     "both products with the same number of rows (C6)", "before the swap it held", "is stale", "has no line for migrate_063",
                     "does not name migrate_063"):
        assert asserted in tail, asserted
    assert "RESET ROLE" in tail and tail.index("SET LOCAL ROLE") < tail.index("RESET ROLE")


def test_no_nda_data_is_named():
    for text in (SQL, ROLLBACK):
        code = _code(text)
        assert "proprietary" not in code and "public_data." not in code
    reads = set(re.findall(r"\b(?:from|join)\s+([a-z_]{3,}\.[a-z_0-9]+)", _code(SQL), re.I))       # a schema, not a one-letter alias
    assert reads <= {"dbt_prod.station_features", "canonical.station_features", "lab_data.estimated_demand_fy2024", "lab_data.estimated_demand_fy2024_v5r",
                     "lab_data.estimation_run", "metadata.table_catalog", "canonical.correction_log"}, reads


def test_the_rollback_restores_migrate_006_s_table_and_runs_before_the_code_is_reverted():
    def table(text, start):
        return [(m.group(1), m.group(2)) for m in re.finditer(r"^\s+(\w+)\s+(text|int|double precision|timestamptz)\b", text[start:text.index("PRIMARY KEY", start)], re.M)]
    assert table(ROLLBACK, ROLLBACK.index("CREATE TABLE canonical.station_features (")) == table(M006, M006.index("CREATE TABLE IF NOT EXISTS canonical.station_features ("))
    assert "PRIMARY KEY (node_id, fiscal_year, product)" in ROLLBACK and "computed_at        timestamptz DEFAULT now()" in ROLLBACK
    assert "CREATE INDEX ix_station_features_utility ON canonical.station_features (utility, fiscal_year, product);" in ROLLBACK
    assert "CREATE INDEX ix_station_features_key ON canonical.station_features (utility, station_key);" in ROLLBACK
    assert _norm(ROLLBACK).count("select " + ", ".join(COLUMNS) + " from dbt_prod.station_features;") == 1
    assert "grant select on canonical.station_features to %i" in _norm(ROLLBACK)
    assert "cascade" not in _strings_out(_norm(ROLLBACK))
    assert ROLLBACK.count("7715257019992313899") == 2 and "7652183840304943142" not in ROLLBACK   # the guard names the record
    assert "DELETE FROM metadata.schema_migrations WHERE version = '063'" in ROLLBACK and "source = 'migrate_006'" in ROLLBACK
    assert "pg_control_system()" in ROLLBACK and ROLLBACK.index("pg_control_system()") < ROLLBACK.index("DROP VIEW")
    assert ROLLBACK.index("expected migrate_063''s view over dbt_prod.station_features") < ROLLBACK.index("DROP VIEW")
    assert "BEFORE the code of migrate_063's pull request is reverted" in ROLLBACK
    assert "db/rollback/063_station_features_from_dbt_prod_before.sql" in SQL                     # the migration names its reversal
