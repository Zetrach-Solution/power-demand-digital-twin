"""db/pub/migrate_pub_202612231900_scenario_run_base_build.sql: a scenario run records the build its base case was read from (#1742). Read as text;
nothing runs against a database.

What is held here: the version is the newest of both databases; the file refuses any database but pgdt_pub, one without the run table and a second run;
it adds one nullable text column and one column-level UPDATE grant to pub_scenario_runner, and nothing else (no policy, no backfill); the reversal is
named; the closing assertions read the column and the privileges back; grants.yml declares the same, and the job's one statement that writes it is bound.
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

FILE = PUB / "migrate_pub_202612231900_scenario_run_base_build.sql"
SQL = FILE.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", line) for line in SQL.splitlines())
FLAT = " ".join(CODE.split())
TABLE = "scenario.scenario_run"


def test_the_version_is_the_newest_of_both_databases_and_flyway_takes_it():
    # a later migration's pull request bounds this to the versions below its own: pub_202612232100 (#1832) came after it
    assert apply_pub.version_of(FILE) == "pub_202612231900" == [v for v in (apply_pub.version_of(p) for p in apply_pub.files()) if v < "pub_202612232100"][-1]
    versions = [int(v) for p in REPO.joinpath("db").rglob("migrate_*.sql") for v in re.findall(r"(?<!\d)(2026\d{8})(?!\d)", p.name)]
    assert versions.count(202612231900) == 1 and max(v for v in versions if v < 202612231900) == 202612231800   # migrate_202612231800, the newest on main when it was written
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above[above.index(FILE.name) + 1] == "migrate_pub_202612232100_scenario_result_hourly_storage.sql" and migrate.TARGETS["pub"]["pattern"].match(FILE.name)


def test_it_runs_only_in_pgdt_pub_after_the_run_table_once_without_transaction_control():
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == "" and "current_database() <> 'pgdt_pub'" in CODE[first : first + 300]
    assert f"IF to_regclass('{TABLE}') IS NULL THEN" in FLAT and "already has the column base_build" in FLAT
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE)
    assert "Reversal (before any build is relied on): REVOKE UPDATE (base_build) ON scenario.scenario_run FROM pub_scenario_runner;" in SQL
    assert f"ALTER TABLE {TABLE} DROP COLUMN base_build;" in SQL


def test_it_adds_the_column_and_the_grant_as_the_owner_and_nothing_else():
    statements = re.findall(r"(?m)^([A-Z]+(?: [A-Z]+)?)\b", CODE)
    assert [s for s in statements if s not in ("BEGIN", "IF", "END", "RAISE", "END IF", "OR", "DECLARE", "SELECT", "WHERE")] == [
        "DO", "SET ROLE", "ALTER TABLE", "COMMENT ON", "GRANT UPDATE", "RESET ROLE", "DO"]
    assert f"ALTER TABLE {TABLE} ADD COLUMN base_build text;" in FLAT
    assert re.findall(r"GRANT ([^;]+);", FLAT) == [f"UPDATE (base_build) ON {TABLE} TO pub_scenario_runner"]   # the one column, to the one role
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("ALTER TABLE") < FLAT.index("GRANT") < FLAT.index("RESET ROLE;")
    head = CODE[: CODE.index("RESET ROLE;")]
    for word in ("REVOKE", "DEFAULT", "NOT NULL", "INSERT INTO", "UPDATE scenario", "DROP", "POLICY"):
        assert word not in head, word                                        # runs already stored keep null; no other privilege or policy changes


def test_the_closing_assertions_read_the_column_and_the_privileges_back():
    tail = FLAT[FLAT.index("RESET ROLE;"):]
    assert "IS DISTINCT FROM ARRAY['display_name:text:YES', 'base_build:text:YES']" in tail
    assert "IS DISTINCT FROM 'base_build,dag_run_id,error,status,updated_at'" in tail
    assert "has_table_privilege('pub_scenario_runner', 'scenario.scenario_run', 'UPDATE')" in tail
    assert "has_table_privilege('pub_scenario_runner', 'scenario.scenario_run', 'DELETE')" in tail
    assert "has_column_privilege('pub_scenario_w', 'scenario.scenario_run', 'base_build', 'UPDATE')" in tail


def test_grants_yml_declares_the_column_and_the_job_writes_it_bound_on_a_running_row():
    grants = yaml.safe_load((PUB / "grants.yml").read_text(encoding="utf-8"))
    assert grants["roles"]["pub_scenario_runner"]["update"] == {TABLE: ["status", "updated_at", "dag_run_id", "error", "base_build"]}
    assert grants["roles"]["pub_scenario_w"]["update"] == {TABLE: ["display_name"]}
    job = (REPO / "packages" / "scenario-engine" / "src" / "pddt_scenarios" / "job.py").read_text(encoding="utf-8")
    joined = re.sub(r'"\s*\n\s*"', "", job)
    assert "UPDATE scenario.scenario_run SET base_build = %s WHERE run_id = %s::uuid AND status = 'running'" in joined
