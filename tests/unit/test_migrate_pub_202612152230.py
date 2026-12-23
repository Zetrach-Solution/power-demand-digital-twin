"""db/pub/migrate_pub_202612152230_scenario_runner.sql: the role the DAG scenario_run finishes the scenario runs as (#1176). Read as text; nothing runs
against a database.

What is held here: the version follows the API slice's; the file refuses any database but pgdt_pub and a pgdt_pub without scenario.scenario_run; the
runner holds CONNECT, USAGE, SELECT and the UPDATE of four columns, as grants.yml declares and as pddt_scenarios.job.PgRunStore's statements need;
its two policies cover every organisation; the closing assertions read the privileges and all four policies back.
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

FILE = PUB / "migrate_pub_202612152230_scenario_runner.sql"
SQL = FILE.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", line) for line in SQL.splitlines())
FLAT = " ".join(CODE.split())
GRANTS = yaml.safe_load((PUB / "grants.yml").read_text(encoding="utf-8"))
JOB = (REPO / "packages" / "scenario-engine" / "src" / "pddt_scenarios" / "job.py").read_text(encoding="utf-8")
COLUMNS = ["status", "updated_at", "dag_run_id", "error"]


def test_the_version_follows_the_api_slices_migration():
    assert apply_pub.version_of(FILE) == "pub_202612152230"
    versions = [apply_pub.version_of(p) for p in apply_pub.files()]
    assert versions.index("pub_202612152230") > versions.index("pub_202612152201")
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above.index(FILE.name) > above.index("migrate_pub_202612152201_scenario_run.sql")
    assert migrate.TARGETS["pub"]["pattern"].match(FILE.name)


def test_it_runs_only_in_pgdt_pub_after_the_runs_table_and_only_once():
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == ""
    assert "current_database() <> 'pgdt_pub'" in CODE[first : first + 300]
    assert "to_regclass('scenario.scenario_run') IS NULL" in FLAT
    assert "'pub_scenario_runner' = ANY (roles)" in FLAT  # a second run stops before it changes anything
    assert "has_database_privilege('pub_owner', current_database(), 'CONNECT WITH GRANT OPTION')" in FLAT
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE)
    assert "Reversal" in SQL and "DROP ROLE pub_scenario_runner" in SQL


def test_the_runner_holds_connect_usage_select_and_the_update_of_four_columns_only():
    assert "CREATE ROLE pub_scenario_runner LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;" in FLAT
    grants = re.findall(r"(?m)^GRANT ([A-Z, ()a-z_]+?) ON ([^;]+?) TO ([a-z_, ]+);", CODE)
    assert grants == [
        ("CONNECT", "DATABASE pgdt_pub", "pub_scenario_runner"),
        ("USAGE", "SCHEMA scenario", "pub_scenario_runner"),
        ("SELECT", "scenario.scenario_run", "pub_scenario_runner"),
        ("UPDATE (status, updated_at, dag_run_id, error)", "scenario.scenario_run", "pub_scenario_runner"),
    ]
    assert not re.search(r"(?i)password +'|WITH +PASSWORD|ENCRYPTED +PASSWORD", CODE)
    for fragment in ("IS DISTINCT FROM 'dag_run_id,error,status,updated_at'",
                     "unnest(ARRAY['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER'])",
                     "has_any_column_privilege('pub_scenario_runner', 'scenario.scenario_run', 'INSERT,REFERENCES')",
                     "unnest(ARRAY['pub', 'pub_internal', 'metadata', 'tenancy'])", "NOT rolbypassrls",
                     "has_any_column_privilege('pub_scenario_w', 'scenario.scenario_run', 'UPDATE')"):
        assert fragment in FLAT, fragment


def test_its_policies_cover_every_organisation_and_the_writers_are_kept():
    policies = re.findall(r"CREATE POLICY (\w+) ON scenario\.scenario_run FOR (\w+) TO (\w+) (USING \(true\)(?: WITH CHECK \(true\))?);", FLAT)
    assert sorted(policies) == [("scenario_run_runner_finish", "UPDATE", "pub_scenario_runner", "USING (true) WITH CHECK (true)"),
                                ("scenario_run_runner_read", "SELECT", "pub_scenario_runner", "USING (true)")]
    assert FLAT.count("CREATE POLICY") == 2 and "DROP POLICY" not in CODE and "ALTER POLICY" not in CODE
    assert ("ARRAY['scenario_run_insert_own:INSERT:pub_scenario_w', 'scenario_run_read_own:SELECT:pub_scenario_w', "
            "'scenario_run_runner_finish:UPDATE:pub_scenario_runner', 'scenario_run_runner_read:SELECT:pub_scenario_runner']") in FLAT
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("CREATE POLICY") < FLAT.index("RESET ROLE;")


def test_grants_yml_declares_the_runner_as_the_migration_creates_it():
    _, _, roles = end_state()  # migrate_pub_202612181611 adds the base case's reads after this file
    assert roles["pub_scenario_runner"]["usage"][0] == "scenario" and roles["pub_scenario_runner"]["select"][0] == "scenario.scenario_run"
    assert "scenario.scenario_run" not in roles["pub_scenario_runner"]["insert"]       # it appends only the served KPIs (migrate_pub_202612211600)
    assert GRANTS["roles"]["pub_scenario_runner"]["update"] == {"scenario.scenario_run": COLUMNS + ["base_build"]}   # base_build: migrate_pub_202612231800
    assert GRANTS["roles"]["pub_scenario_runner"]["login"] is True


def test_the_job_updates_only_the_columns_the_runner_may_update_and_logs_in_as_it():
    joined = re.sub(r'"\s*\n\s*"', "", JOB)  # the statements are adjacent string literals, one per line
    sets = re.findall(r"UPDATE scenario\.scenario_run SET (.+?) WHERE", joined)
    assert len(sets) == 3   # the claim, the finish and the base build's record (migrate_pub_202612231800)
    for s in sets:
        assert {part.split("=")[0].strip() for part in s.split(",")} <= {*COLUMNS, "base_build"}, s
    assert 'RUNNER_ROLE = "pub_scenario_runner"' in JOB and "INSERT" not in JOB and "DELETE" not in JOB
