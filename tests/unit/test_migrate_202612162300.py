"""migrate_202612162300 (the measured devices with their answer-key flag, one view the read layer pgdt_read alone may read, #1230): what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests keep
the file in the form both run, keep the refusal, the lock timeout and the preconditions first, pin the view's text and columns, hold that pgdt_read is
the only role granted on it and that the transform layer is asserted to hold nothing, and tie the dbt side (the target ci_read, the tests that read it,
dbt/grants.yml) and the rollback to the same view.
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

VERSION = "202612162300"
FILE = REPO / "db" / f"migrate_{VERSION}_label_tests_flow_device.sql"
SQL = FILE.read_text(encoding="utf-8")
ROLLBACK = REPO / "db" / "rollback" / f"{VERSION}_label_tests_flow_device_before.sql"
VIEW = "canonical.v_flow_measured_device"
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
LABEL_TESTS = REPO / "dbt" / "tests" / "label_contracts"
RECORD_ID = "7715257019992313899"
TRANSFORM = ("pgdt_transform", "dbt_runner", "dbt_dev_runner")


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _before_assertions():
    return _code(SQL.split("-- 5. the assertions")[0])


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []
    assert mer.refusals(ROLLBACK.read_text(encoding="utf-8")) == []


def test_the_version_is_a_timestamp_after_every_earlier_migration():
    # Flyway runs with outOfOrder off: a version below one already applied is skipped and fails validation. A later migration's pull request
    # changes max(numbers) here to the greatest version below its own.
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(int(VERSION)) == 1 and int(VERSION) == max(n for n in numbers if n < 202612181130)


def test_the_committed_files_are_lf_and_have_no_placeholder():
    for f in (FILE, ROLLBACK):
        assert b"\r" not in f.read_bytes(), f.name
    assert "{" not in SQL and "}" not in SQL


def test_the_first_statement_refuses_any_server_but_the_warehouse_of_record_and_the_preconditions_come_before_the_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first:first + 400] and RECORD_ID in code[first:first + 400]
    change = code.index("CREATE VIEW")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < change
    for message in ("these roles do not exist", "is not an inheriting member of pgdt_read", "pgdt_read lacks USAGE on canonical",
                    "lacks the columns the view is written for", "already exists; this migration never replaces a view"):
        assert code.index(message) < change, message


def test_the_view_is_the_measured_devices_with_the_year_the_views_give_and_the_flag_and_nothing_else():
    code = _code(SQL)
    assert re.findall(r"CREATE VIEW (\S+)", code) == [VIEW] and "OR REPLACE" not in code and "CREATE TABLE" not in code
    body = " ".join(code[code.index("CREATE VIEW"):code.index(";", code.index("CREATE VIEW"))].split())
    assert body.startswith(f"CREATE VIEW {VIEW} WITH (security_barrier = true) AS SELECT utility, CASE WHEN utility = 'KYUSHU'")
    assert body.endswith("ELSE fiscal_year END AS fiscal_year, equipment_id, scope, bool_or(is_lt_truth) AS is_lt_truth "
                         "FROM public_data.flow_measured GROUP BY 1, 2, 3, 4")
    # the year rule is the estimation input's (migrate_041): the same two files and the same two months, casts aside
    m041 = " ".join(_code((REPO / "db" / "migrate_041_flow_truth_year.sql").read_text(encoding="utf-8")).split())
    view_rule = re.search(r"CASE WHEN utility = 'KYUSHU'(.*?) THEN 2024 ELSE fiscal_year END", m041).group(1)
    ours = re.search(r"CASE WHEN utility = 'KYUSHU'(.*?) THEN 2024 ELSE fiscal_year END", body).group(1)
    literals = re.compile(r"'([^']*)'")
    assert literals.findall(ours) == literals.findall(view_rule) == [
        "jisseki_local00_line_2024_09.csv", "jisseki_local00_tr_2024_09.csv", "2024-01-01 00:00:00+09", "2024-03-01 00:00:00+09"]
    assert "ts >= " in ours and "ts < " in ours
    assert "'utility,fiscal_year,equipment_id,scope,is_lt_truth'" in code      # the closing assertion pins the same columns
    assert "'security_barrier=true' = ANY (c.reloptions)" in code


def test_only_pgdt_read_is_granted_on_the_new_view():
    grants = [" ".join(g.split()) for g in re.findall(r"^\s*GRANT ([^;]*);", _before_assertions(), re.M)]
    assert grants == [f"SELECT ON {VIEW} TO pgdt_read"]
    code = _before_assertions()
    assert code.index("EXECUTE format('REVOKE ALL ON canonical.v_flow_measured_device FROM %s', g);") < code.index("GRANT SELECT ON")
    assert "REVOKE ALL ON canonical.v_flow_measured_device FROM PUBLIC" in code
    assert "WITH GRANT OPTION" not in SQL and "ADMIN" not in _code(SQL)
    for role in TRANSFORM + ("pgdt_estimation", "pgdt_platform", "pgdt_ingest"):
        assert f"TO {role}" not in code, role
    statements = set(re.findall(r"^\s*([A-Z]+)\b", code, re.M))
    assert not statements & {"DROP", "UPDATE", "DELETE", "TRUNCATE", "COPY", "ALTER"}


def test_the_assertions_hold_the_grant_to_pgdt_read_and_nothing_for_the_transform_layer():
    tail = _code(SQL.split("-- 5. the assertions")[1])
    assert "AND NOT (a.grantee = to_regrole('pgdt_read') AND a.privilege_type = 'SELECT')" in tail
    assert "a.grantee <> c.relowner" in tail and "'PUBLIC'" in tail                       # PUBLIC is grantee 0, and is reported too
    assert "unnest(ARRAY['pgdt_transform', 'dbt_runner', 'dbt_dev_runner'])" in tail
    assert "has_table_privilege(r, 'canonical.v_flow_measured_device', 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')" in tail
    assert "has_table_privilege('pgdt_ci_ro', 'canonical.v_flow_measured_device', 'SELECT')" in tail


def test_the_catalogue_row_is_evaluation_only():
    """C32 then holds what the view reads (flow_measured is source), and C43 leaves an evaluation_only relation out of the declared-table rule."""
    code = _code(SQL)
    assert re.search(r"VALUES \('canonical', 'v_flow_measured_device',\s+'[^']*',\s+'migrate_202612162300', '\w+', 'platform', 'evaluation_only'\)", code)
    assert "table_name = 'v_flow_measured_device' AND usage = 'evaluation_only'" in _code(SQL.split("-- 5. the assertions")[1])


def test_the_transform_role_is_given_nothing_by_dbt_grants_yml():
    """dbt/grants.yml lists what pgdt_transform may read; the view and the label tables are in none of its lists, and validation stays closed to it."""
    flat = yaml.safe_dump(GRANTS)
    assert VIEW not in flat and "v_flow_measured_device" not in flat and VERSION not in flat
    assert "validation" in GRANTS["no_access"]


def test_the_label_tests_read_the_view_and_run_as_the_read_layer_alone():
    tests = sorted(LABEL_TESTS.glob("c*.sql"))
    assert [p.name[:3] for p in tests] == ["c01", "c33", "c34"]
    assert VIEW in (LABEL_TESTS / next(p.name for p in tests if p.name.startswith("c33"))).read_text(encoding="utf-8")
    profile = yaml.safe_load((REPO / "dbt" / "profiles.yml").read_text(encoding="utf-8"))["pgdt"]["outputs"]["ci_read"]
    assert profile["user"] == "pgdt_ci_ro" and profile["role"] == "pgdt_read"


def test_the_header_and_the_rollback_name_the_reversal():
    header = SQL[:SQL.index("-- 0. the refusal")]
    assert ROLLBACK.name in header and re.findall(r"history row for (\d+)", header) == [VERSION] and "#1230" in header
    code = _code(ROLLBACK.read_text(encoding="utf-8"))
    assert f"IS DISTINCT FROM '{RECORD_ID}'" in code and code.index("pg_control_system()") < code.index("DROP VIEW")
    assert f"DROP VIEW {VIEW};" in code
    assert f"DELETE FROM metadata.flyway_schema_history WHERE version = '{VERSION}';" in code
