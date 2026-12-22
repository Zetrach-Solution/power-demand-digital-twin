"""db/pub/migrate_pub_202612211600_scenario_result_kpi.sql: the served KPIs of a scenario run (#1400). Read as text; nothing runs against a database.

What is held here: the version sorts last; the file refuses any database but pgdt_pub and a second run; the table's columns and key; row-level security
enabled, forced and keyed on the run's row (the reader: its organisation's succeeded runs; the runner: appends to a running run of the same spec hash);
the grants are the ones grants.yml declares and no more; the catalogue row; the closing assertions read the privileges back and probe FORCE.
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

FILE = PUB / "migrate_pub_202612211600_scenario_result_kpi.sql"
SQL = FILE.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", line) for line in SQL.splitlines())
FLAT = " ".join(CODE.split())
GRANTS = yaml.safe_load((PUB / "grants.yml").read_text(encoding="utf-8"))
RUN = "SELECT 1 FROM scenario.scenario_run r WHERE r.run_id = scenario_result_kpi.run_id"


def test_the_version_is_the_newest_and_flyway_takes_it():
    # a later migration's pull request bounds this to the versions below its own: pub_202612212000 (#1439) came after it
    versions = [apply_pub.version_of(p) for p in apply_pub.files()]
    assert apply_pub.version_of(FILE) == "pub_202612211600" == [v for v in versions if v < "pub_202612212000"][-1]
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above.index(FILE.name) > above.index("migrate_pub_202612211300_station_long_feeder_radius.sql") and migrate.TARGETS["pub"]["pattern"].match(FILE.name)


def test_it_runs_only_in_pgdt_pub_after_the_runner_and_refuses_a_second_run():
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == "" and "current_database() <> 'pgdt_pub'" in CODE[first : first + 300]
    assert "IF to_regclass('scenario.scenario_result_kpi') IS NOT NULL THEN" in FLAT and "rolname = 'pub_scenario_runner'" in FLAT
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE) and "Reversal" in SQL
    assert "CREATE ROLE" not in CODE                                                                            # no new login role


def test_the_table_is_keyed_on_run_station_and_kpi_and_references_the_run():
    body = re.search(r"CREATE TABLE scenario\.scenario_result_kpi \((.*?)\n\);", CODE, re.S).group(1)
    assert re.findall(r"(?m)^\s{2}([a-z_]+)\s+(?:uuid|text|double precision)\b", body) == ["run_id", "scenario_version", "station_id", "kpi", "value"]
    for fragment in ("run_id uuid NOT NULL REFERENCES scenario.scenario_run (run_id)", "scenario_version text NOT NULL CHECK (scenario_version ~ '^[0-9a-f]{64}$')",
                     "value double precision NOT NULL", "PRIMARY KEY (run_id, station_id, kpi)"):
        assert fragment in FLAT, fragment
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("CREATE TABLE scenario.scenario_result_kpi") < FLAT.index("RESET ROLE;")


def test_row_level_security_is_forced_and_takes_the_organisation_from_the_runs_row():
    assert "ALTER TABLE scenario.scenario_result_kpi ENABLE ROW LEVEL SECURITY;" in FLAT and "ALTER TABLE scenario.scenario_result_kpi FORCE ROW LEVEL SECURITY;" in FLAT
    policies = dict(((n, c, r), e) for n, c, r, e in re.findall(r"CREATE POLICY (\w+) ON scenario\.scenario_result_kpi FOR (\w+) TO (\w+) (?:USING|WITH CHECK) \((.*?)\);", FLAT))
    assert policies == {
        ("scenario_result_kpi_read_own", "SELECT", "pub_scenario_w"):
            f"EXISTS ({RUN} AND r.organisation = current_setting('pddt.organisation', true) AND r.status = 'succeeded')",
        ("scenario_result_kpi_runner_read", "SELECT", "pub_scenario_runner"): "true",
        ("scenario_result_kpi_runner_serve", "INSERT", "pub_scenario_runner"):
            f"EXISTS ({RUN} AND r.spec_hash = scenario_result_kpi.scenario_version AND r.status = 'running')",
    }
    assert "WHEN insufficient_privilege THEN refused := (SQLERRM LIKE 'new row violates row-level security policy%');" in FLAT    # FORCE, probed on the owner


def test_the_grants_are_select_for_the_reader_and_select_and_insert_for_the_runner_as_grants_yml_declares():
    grants = re.findall(r"(?m)^GRANT ([A-Z, ]+) ON ([^;]+?) TO ([a-z_, ]+);", CODE)
    assert grants == [("SELECT", "scenario.scenario_result_kpi", "pub_scenario_w"), ("SELECT, INSERT", "scenario.scenario_result_kpi", "pub_scenario_runner")]
    assert GRANTS["added_scenario_result"] == {"version": apply_pub.version_of(FILE), "tables": ["scenario_result_kpi"]}
    _, _, roles = end_state()
    assert "scenario.scenario_result_kpi" in roles["pub_scenario_w"]["select"] and "scenario.scenario_result_kpi" not in roles["pub_scenario_w"]["insert"]
    assert roles["pub_scenario_runner"]["insert"][0] == "scenario.scenario_result_kpi"           # pub_202612222300 (#1564) appends the hourly table
    assert all("scenario.scenario_result_kpi" not in roles[r]["select"] for r in roles if r not in ("pub_scenario_w", "pub_scenario_runner"))
    for fragment in ("unnest(ARRAY['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER'])",
                     "unnest(ARRAY['pub_api_ro', 'pub_api_internal', 'pub_log_w', 'pub_log_r'])"):
        assert fragment in FLAT, fragment


def test_the_table_is_catalogued_as_internal_and_left_out_of_the_snapshot():
    row = re.search(r"VALUES \('scenario', 'scenario_result_kpi', '(?:[^']|'')*', '(\w+)', 'migrate_pub_202612211600'\);", FLAT)
    assert row and row.group(1) != "public"                                                                    # internal only, never served as content
    import make_snapshot

    assert "scenario.scenario_result_kpi" in make_snapshot.EXCLUDED_DATA
