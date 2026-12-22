"""db/pub/migrate_pub_202612230200_scenario_result_hourly.sql: the served hours of a scenario run (#1564). Read as text; nothing runs against a database.

What is held here, on the KPI table's model (test_migrate_pub_202612211600.py): the version sorts last, above every warehouse version; the file refuses any
database but pgdt_pub and a second run; the table's columns, key and hour bound; row-level security enabled, forced and keyed on the run's row; the grants
are the ones grants.yml declares and no more; the catalogue row; the closing assertions read the privileges back and probe FORCE.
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
from test_pub_db import end_state  # noqa: E402

FILE = PUB / "migrate_pub_202612230200_scenario_result_hourly.sql"
SQL = FILE.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", line) for line in SQL.splitlines())
FLAT = " ".join(CODE.split())
GRANTS = yaml.safe_load((PUB / "grants.yml").read_text(encoding="utf-8"))
TABLE = "scenario.scenario_result_hourly"
RUN = "SELECT 1 FROM scenario.scenario_run r WHERE r.run_id = scenario_result_hourly.run_id"


def test_the_version_is_the_newest_and_flyway_takes_it():
    # a later migration's pull request bounds this to the versions below its own: pub_202612230300 (#1580) came after it
    versions = [v for v in (apply_pub.version_of(p) for p in apply_pub.files()) if v < "pub_202612230300"]
    assert apply_pub.version_of(FILE) == "pub_202612230200" == versions[-1]
    # bounded to the warehouse versions below a later one: 202612231100 (#1629) came after it
    warehouse = [n for p in (REPO / "db").glob("migrate_2026*.sql") if (n := int(re.match(r"migrate_(\d+)_", p.name)[1])) < 202612231100]
    assert max(warehouse) < 202612230200                                                                         # versions are unique across both databases
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above[above.index(FILE.name) + 1] == "migrate_pub_202612230300_service_area_build.sql" and migrate.TARGETS["pub"]["pattern"].match(FILE.name)


def test_it_runs_only_in_pgdt_pub_after_the_kpi_table_and_refuses_a_second_run():
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == "" and "current_database() <> 'pgdt_pub'" in CODE[first : first + 300]
    assert f"IF to_regclass('{TABLE}') IS NOT NULL THEN" in FLAT and "IF to_regclass('scenario.scenario_result_kpi') IS NULL THEN" in FLAT
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE) and "Reversal" in SQL
    assert "CREATE ROLE" not in CODE and "scenario_result_kpi" not in FLAT.split("SET ROLE pub_owner;")[1]                # no new role, the KPI table untouched


def test_the_table_is_keyed_on_run_station_and_hour_and_references_the_run():
    body = re.search(r"CREATE TABLE scenario\.scenario_result_hourly \((.*?)\n\);", CODE, re.S).group(1)
    assert re.findall(r"(?m)^\s{2}([a-z_]+)\s+(?:uuid|text|int|double precision)\b", body) == [
        "run_id", "scenario_version", "station_id", "hour", "net_flow_kw", "demand_kw", "pv_kw"]
    for fragment in ("run_id uuid NOT NULL REFERENCES scenario.scenario_run (run_id)", "scenario_version text NOT NULL CHECK (scenario_version ~ '^[0-9a-f]{64}$')",
                     "hour int NOT NULL CHECK (hour BETWEEN 0 AND 8759)", "pv_kw double precision NOT NULL", "PRIMARY KEY (run_id, station_id, hour)"):
        assert fragment in FLAT, fragment
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index(f"CREATE TABLE {TABLE}") < FLAT.index("RESET ROLE;")


def test_row_level_security_is_forced_and_takes_the_organisation_from_the_runs_row():
    assert f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY;" in FLAT and f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY;" in FLAT
    policies = dict(((n, c, r), e) for n, c, r, e in re.findall(r"CREATE POLICY (\w+) ON scenario\.scenario_result_hourly FOR (\w+) TO (\w+) (?:USING|WITH CHECK) \((.*?)\);", FLAT))
    assert policies == {
        ("scenario_result_hourly_read_own", "SELECT", "pub_scenario_w"):
            f"EXISTS ({RUN} AND r.organisation = current_setting('pddt.organisation', true) AND r.status = 'succeeded')",
        ("scenario_result_hourly_runner_read", "SELECT", "pub_scenario_runner"): "true",
        ("scenario_result_hourly_runner_serve", "INSERT", "pub_scenario_runner"):
            f"EXISTS ({RUN} AND r.spec_hash = scenario_result_hourly.scenario_version AND r.status = 'running')",
    }
    assert "WHEN insufficient_privilege THEN refused := (SQLERRM LIKE 'new row violates row-level security policy%');" in FLAT


def test_the_grants_are_select_for_the_reader_and_select_and_insert_for_the_runner_as_grants_yml_declares():
    grants = re.findall(r"(?m)^GRANT ([A-Z, ]+) ON ([^;]+?) TO ([a-z_, ]+);", CODE)
    assert grants == [("SELECT", TABLE, "pub_scenario_w"), ("SELECT, INSERT", TABLE, "pub_scenario_runner")]
    assert GRANTS["added_scenario_hourly"] == {"version": apply_pub.version_of(FILE), "tables": ["scenario_result_hourly"]}
    _, _, roles = end_state()
    assert TABLE in roles["pub_scenario_w"]["select"] and TABLE not in roles["pub_scenario_w"]["insert"]
    assert TABLE in roles["pub_scenario_runner"]["select"] and TABLE in roles["pub_scenario_runner"]["insert"]
    assert all(TABLE not in roles[r]["select"] + roles[r]["insert"] for r in roles if r not in ("pub_scenario_w", "pub_scenario_runner"))
    for fragment in ("unnest(ARRAY['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER'])",
                     "unnest(ARRAY['pub_api_ro', 'pub_api_internal', 'pub_log_w', 'pub_log_r', 'pub_build_w'])"):
        assert fragment in FLAT, fragment


def test_the_table_is_catalogued_as_internal_and_left_out_of_the_snapshot():
    row = re.search(r"VALUES \('scenario', 'scenario_result_hourly', '(?:[^']|'')*', '(\w+)', 'migrate_pub_202612230200'\);", FLAT)
    assert row and row.group(1) != "public"                                                                    # internal only, never served as content
    import make_snapshot

    assert TABLE in make_snapshot.EXCLUDED_DATA
