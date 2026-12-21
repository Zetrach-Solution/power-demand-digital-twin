"""db/pub/migrate_pub_202612152201_scenario_run.sql: the scenario runs of the API write path (#1168, slice 1). Read as text; nothing runs against a database.

What is held here: the first timestamp version of db/pub sorts after pub_012 and renders the same in apply_pub and the ledger view; the file refuses any
database but pgdt_pub and names the database owner's two grants it needs; the table's columns; row-level security enabled, forced and keyed on the
transaction's pddt.organisation; the write role holds CONNECT, USAGE, SELECT and INSERT and nothing else, as grants.yml declares; the catalogue row;
the closing assertions read the privileges back.
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
PUB = REPO / "db" / "pub"
sys.path.insert(0, str(PUB))
sys.path.insert(0, str(REPO / "db" / "flyway"))
import apply_pub  # noqa: E402
import migrate  # noqa: E402
from test_pub_db import end_state  # noqa: E402  (same folder: one resolution of grants.yml for both files)

FILE = PUB / "migrate_pub_202612152201_scenario_run.sql"
SQL = FILE.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", line) for line in SQL.splitlines())  # the statements, without the comments
FLAT = " ".join(CODE.split())
GRANTS = yaml.safe_load((PUB / "grants.yml").read_text(encoding="utf-8"))
VIEW = (PUB / "migrate_pub_012_schema_migrations_view.sql").read_text(encoding="utf-8")


def test_the_timestamp_version_follows_pub_012_and_renders_the_same_in_the_library_and_the_ledger_view():
    assert apply_pub.version_of(FILE) == "pub_202612152201"
    versions = [apply_pub.version_of(p) for p in apply_pub.files()]
    assert versions.index("pub_202612152201") > versions.index("pub_012")
    assert int(FILE.name.split("_")[2]) > 202612152200  # later than the newest version on main when it was written
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above.index(FILE.name) > above.index("migrate_pub_012_schema_migrations_view.sql")  # Flyway orders it numerically, after 012
    assert migrate.TARGETS["pub"]["pattern"].match(FILE.name)
    # migrate_pub_012's view pads a version shorter than three digits only, so Flyway's 202612152201 is shown as pub_202612152201
    assert "'pub_' || CASE WHEN length(f.version) < 3 THEN lpad(f.version, 3, '0') ELSE f.version END" in " ".join(VIEW.split())


def test_it_runs_only_in_pgdt_pub_refuses_a_second_run_and_names_the_owners_grants_it_needs():
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == ""
    assert "current_database() <> 'pgdt_pub'" in CODE[first : first + 300]
    assert "IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'scenario') THEN" in FLAT
    assert "has_database_privilege('pub_owner', current_database(), 'CREATE')" in FLAT
    assert "has_database_privilege('pub_owner', current_database(), 'CONNECT WITH GRANT OPTION')" in FLAT
    assert "GRANT CREATE ON DATABASE pgdt_pub TO pub_owner" in SQL and "GRANT CONNECT ON DATABASE pgdt_pub TO pub_owner WITH GRANT OPTION" in SQL
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE)  # Flyway's one transaction
    assert "Reversal" in SQL and "DROP ROLE pub_scenario_w" in SQL


def test_the_table_has_exactly_these_columns_and_constraints():
    body = re.search(r"CREATE TABLE scenario\.scenario_run \((.*?)\n\);", CODE, re.S).group(1)
    cols = [m.group(1) for m in re.finditer(r"(?m)^\s{2}([a-z_]+)\s+(?:uuid|timestamptz|text|jsonb|int)\b", body)]
    assert cols == ["run_id", "spec_hash", "spec_json", "organisation", "subject", "status", "stations", "modifications", "created_at", "updated_at", "dag_run_id", "error"]
    for fragment in (
        "run_id uuid PRIMARY KEY DEFAULT gen_random_uuid()",
        "spec_hash text NOT NULL CHECK (spec_hash ~ '^[0-9a-f]{64}$')",
        "spec_json jsonb NOT NULL",
        "organisation text NOT NULL CHECK (length(organisation) BETWEEN 1 AND 255)",
        "subject text NOT NULL CHECK (length(subject) BETWEEN 1 AND 255)",
        "status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'succeeded', 'failed'))",
        "stations int NOT NULL", "modifications int NOT NULL",
        "created_at timestamptz NOT NULL DEFAULT now()", "updated_at timestamptz,", "dag_run_id text,", "error text",
        "CREATE INDEX scenario_run_organisation_status ON scenario.scenario_run (organisation, status);",
        "CREATE SCHEMA scenario AUTHORIZATION pub_owner;",
    ):
        assert fragment in FLAT, fragment
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("CREATE SCHEMA scenario") < FLAT.index("RESET ROLE;")


def test_row_level_security_is_forced_and_keyed_on_the_transactions_organisation_for_the_write_role_only():
    assert "ALTER TABLE scenario.scenario_run ENABLE ROW LEVEL SECURITY;" in FLAT and "ALTER TABLE scenario.scenario_run FORCE ROW LEVEL SECURITY;" in FLAT
    policies = re.findall(r"CREATE POLICY (\w+) ON scenario\.scenario_run FOR (\w+) TO (\w+) (USING|WITH CHECK) \(([^;]*)\);", FLAT)
    key = "organisation = current_setting('pddt.organisation', true)"
    assert sorted(policies) == [("scenario_run_insert_own", "INSERT", "pub_scenario_w", "WITH CHECK", key),
                                ("scenario_run_read_own", "SELECT", "pub_scenario_w", "USING", key)]
    assert FLAT.count("CREATE POLICY") == 2
    # the closing assertions read both back, and prove FORCE on the owner with a probe only row-level security's refusal counts for
    assert "relrowsecurity AND relforcerowsecurity" in FLAT and "'scenario_run_insert_own:INSERT:pub_scenario_w', 'scenario_run_read_own:SELECT:pub_scenario_w'" in FLAT
    assert "WHEN insufficient_privilege THEN refused := (SQLERRM LIKE 'new row violates row-level security policy%');" in FLAT


def test_the_write_role_holds_connect_usage_select_and_insert_and_nothing_else():
    assert "CREATE ROLE pub_scenario_w LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;" in FLAT
    grants = re.findall(r"(?m)^GRANT ([A-Z, ]+) ON ([^;]+?) TO ([a-z_, ]+);", CODE)
    assert grants == [("CONNECT", "DATABASE pgdt_pub", "pub_scenario_w"), ("USAGE", "SCHEMA scenario", "pub_scenario_w"),
                      ("SELECT, INSERT", "scenario.scenario_run", "pub_scenario_w")]
    assert not re.search(r"(?i)password +'|WITH +PASSWORD|ENCRYPTED +PASSWORD", CODE)
    for fragment in ("unnest(ARRAY['UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER'])", "has_any_column_privilege('pub_scenario_w', 'scenario.scenario_run', 'UPDATE,REFERENCES')",
                     "unnest(ARRAY['pub', 'pub_internal', 'metadata', 'tenancy'])", "unnest(ARRAY['pub_api_ro', 'pub_api_internal', 'pub_log_w', 'pub_log_r'])",
                     "NOT rolbypassrls"):
        assert fragment in FLAT, fragment


def test_grants_yml_declares_the_role_and_the_table_and_the_frozen_003_never_names_them():
    assert GRANTS["added_scenario"] == {"version": apply_pub.version_of(FILE), "tables": ["scenario_run"]}
    _, _, roles = end_state()
    assert roles["pub_scenario_w"]["usage"] == ["scenario"] and roles["pub_scenario_w"]["insert"] == ["scenario.scenario_run"]   # read of the KPIs: migrate_pub_202612211600
    assert "scenario.scenario_run" in roles["pub_scenario_w"]["select"]
    assert GRANTS["roles"]["pub_scenario_w"]["login"] is True
    assert "scenario" not in (PUB / "migrate_pub_003_grants.sql").read_text(encoding="utf-8")


def test_the_table_is_catalogued_as_internal_operational_data():
    assert ("INSERT INTO metadata.table_catalog (schema_name, table_name, description, sensitivity, source) VALUES ('scenario', 'scenario_run', "
            in FLAT)
    sensitivity = re.search(r"VALUES \('scenario', 'scenario_run', '(?:[^']|'')*', '(\w+)', 'migrate_pub_202612152201'\);", FLAT)
    assert sensitivity and sensitivity.group(1) != "public" and "left out of the snapshot" in FLAT     # internal only, never served as content
