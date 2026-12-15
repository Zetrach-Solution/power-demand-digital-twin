"""db/pub/migrate_pub_011_check_result.sql: the append-only check-result table (backend modernisation, slice 1). Read as text; nothing runs against a database.

What is held here: the columns (the OpenLineage and dbt shape plus subject, scope and audience), the constraint that keeps validation figures off the publication side, the
append-only triggers, the row-level security that separates the two audiences, the grants (SELECT for the two API roles and nothing else), and that grants.yml grants the table while the
frozen migrate_pub_003 never names it.
"""
import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
PUB = REPO / "db" / "pub"
sys.path.insert(0, str(PUB))
import apply_pub  # noqa: E402
from test_pub_db import end_state  # noqa: E402  (same folder: one resolution of grants.yml for both files)

SQL = (PUB / "migrate_pub_011_check_result.sql").read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", line) for line in SQL.splitlines())          # the statements, without the comments
FLAT = " ".join(CODE.split())
GRANTS = yaml.safe_load((PUB / "grants.yml").read_text(encoding="utf-8"))


def test_it_is_the_next_migration_and_runs_only_in_pgdt_pub():
    assert apply_pub.version_of(PUB / "migrate_pub_011_check_result.sql") == "pub_011"
    versions = [apply_pub.version_of(p) for p in apply_pub.files()]
    assert versions[versions.index("pub_011") - 1] == "pub_010"                 # the next one after pub_010 (pub_012 followed it)
    assert "current_database() <> 'pgdt_pub'" in CODE and "refuses to run in database" in CODE
    assert "to_regclass('metadata.check_result') IS NOT NULL" in CODE            # refuses a second run
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE)            # no transaction control: apply_pub runs it with psql -1
    assert "Reversal" in SQL


def test_the_table_has_exactly_these_columns_in_this_order():
    body = re.search(r"CREATE TABLE metadata\.check_result \((.*?)\n\);", CODE, re.S).group(1)
    cols = [m.group(1) for m in re.finditer(r"(?m)^\s{2}([a-z_]+)\s+(?:uuid|timestamptz|text|jsonb|boolean|integer)\b", body)]
    assert cols == ["result_id", "checked_at", "check_id", "subject", "column_name", "source", "failures", "scope", "status", "audience",
                    "reads_restricted", "measured", "threshold", "detail", "run_id", "producer", "duration_ms"]
    assert "result_id uuid PRIMARY KEY DEFAULT gen_random_uuid()" in FLAT
    assert "source text NOT NULL CHECK (source IN ('dbt', 'contract', 'freshness', 'restore', 'probe'))" in FLAT
    assert "status text NOT NULL CHECK (status IN ('pass', 'fail', 'warn', 'skipped'))" in FLAT
    assert "audience text NOT NULL DEFAULT 'internal' CHECK (audience IN ('member', 'internal'))" in FLAT
    assert "scope jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(scope) = 'object')" in FLAT
    assert "failures integer CHECK (failures >= 0)" in FLAT and "duration_ms integer CHECK (duration_ms >= 0)" in FLAT
    assert "check_id text NOT NULL CHECK (check_id ~ '^[A-Za-z0-9_.:-]{1,80}$')" in FLAT and "subject text NOT NULL CHECK (subject ~ '^[a-z0-9_.-]{1,80}$')" in FLAT
    assert "column_name text," in FLAT and "producer text NOT NULL" in FLAT


def test_a_row_that_read_restricted_data_carries_a_status_only_and_is_internal():
    assert "CONSTRAINT restricted_rows_carry_status_only CHECK (NOT reads_restricted OR (measured IS NULL AND threshold IS NULL AND detail IS NULL AND failures IS NULL AND audience = 'internal'))" in FLAT


def test_the_table_is_append_only_by_trigger_and_by_grant():
    assert "BEFORE UPDATE OR DELETE ON metadata.check_result FOR EACH ROW EXECUTE FUNCTION metadata.check_result_append_only()" in FLAT
    assert "BEFORE TRUNCATE ON metadata.check_result FOR EACH STATEMENT EXECUTE FUNCTION metadata.check_result_append_only()" in FLAT
    assert "RAISE EXCEPTION 'metadata.check_result is append-only" in CODE
    grants = re.findall(r"(?im)^\s*GRANT\s+(\w+)[^;]*;", CODE)
    assert grants == ["SELECT"]                                                   # the one grant of the file
    assert "GRANT SELECT ON metadata.check_result TO pub_api_ro, pub_api_internal;" in FLAT
    assert not re.search(r"(?i)\bGRANT\b[^;]*\b(UPDATE|DELETE|TRUNCATE|INSERT|ALL)\b", CODE)
    assert "SET ROLE pub_owner;" in CODE and "RESET ROLE;" in CODE


def test_row_level_security_gives_the_member_role_member_rows_only():
    assert "ALTER TABLE metadata.check_result ENABLE ROW LEVEL SECURITY;" in FLAT
    assert "CREATE POLICY member_sees_member_rows ON metadata.check_result FOR SELECT TO pub_api_ro USING (audience = 'member');" in FLAT
    assert "CREATE POLICY internal_sees_all ON metadata.check_result FOR SELECT TO pub_api_internal USING (true);" in FLAT
    assert len(re.findall(r"CREATE POLICY", CODE)) == 2


def test_no_new_login_role_and_the_table_is_catalogued_as_lab_data():
    assert not re.search(r"(?i)CREATE ROLE", CODE)
    assert "VALUES ('metadata', 'check_result'," in FLAT and "'lab', 'migrate_pub_011'" in FLAT
    assert not re.search(r"(?i)\b(proprietary|validation)\.", CODE)             # nothing is read from the NDA or the validation schema


def test_the_closing_assertions_probe_the_constraint_the_triggers_and_the_grants():
    for needle in ("a restricted row carrying a measured value was accepted", "a restricted row carrying a failure count was accepted",
                   "a restricted row for the member audience was accepted", "a valid row was refused", "TRUNCATE of metadata.check_result was not refused",
                   "a role can write to metadata.check_result", "a log role can read metadata.check_result", "the two row-level security policies are not exactly",
                   "the append-only triggers are missing", "a probe row was kept", "UPDATE or DELETE of a row of metadata.check_result was not refused"):
        assert needle in CODE, needle


def test_a_probe_counts_as_refused_only_for_the_reason_it_probes():
    # a figure on a restricted row: only a violation of the named constraint, never any check_violation
    handlers = re.findall(r"WHEN check_violation THEN ([^\n]*)", CODE)
    assert len(handlers) == 3
    assert all(h == "GET STACKED DIAGNOSTICS cname = CONSTRAINT_NAME; refused := (cname = 'restricted_rows_carry_status_only');" for h in handlers), handlers
    # UPDATE, DELETE and TRUNCATE: only the append-only trigger's own message, each for its own operation
    for op in ("UPDATE", "DELETE", "TRUNCATE"):
        assert f"(SQLERRM LIKE 'metadata.check_result is append-only: {op} is refused%')" in CODE, op
    assert "UPDATE metadata.check_result SET status = 'fail' WHERE producer = 'migrate_pub_011';" in CODE
    assert "DELETE FROM metadata.check_result WHERE producer = 'migrate_pub_011';" in CODE
    assert "RAISE EXCEPTION 'metadata.check_result is append-only: % is refused (a correction is a later row)', TG_OP;" in CODE


def test_grants_yml_grants_the_new_table_and_the_frozen_migrate_pub_003_never_names_it():
    assert GRANTS["added_metadata"] == {"version": "pub_011", "tables": ["check_result"]}
    for role in ("pub_api_ro", "pub_api_internal"):
        assert "metadata.check_result" in GRANTS["roles"][role]["select"]
    for role in ("pub_log_w", "pub_log_r", "pub_owner"):
        assert "metadata.check_result" not in (GRANTS["roles"][role].get("select") or []) + (GRANTS["roles"][role].get("insert") or [])
    _, _, end = end_state()
    for role in ("pub_api_ro", "pub_api_internal"):
        assert "metadata.check_result" in end[role]["select"]
    assert "check_result" not in (PUB / "migrate_pub_003_grants.sql").read_text(encoding="utf-8")    # 003 is frozen (its sha256 pin: test_pub_db.py)
