"""db/pub/migrate_pub_202612211300_station_long_feeder_radius.sql: the roster carries the long-feeder radius, and the scenario runner reads the headroom's inputs
(#1372, #1305 dependency 3). Read as text; nothing runs against a database.

What is held here: the version is above every migration's on main; the file refuses any database but pgdt_pub and one without the runner's role; it adds the
column radius_km with its CHECK; it grants USAGE on pub_internal, SELECT on the seven columns of pub_internal.station_internal and on metadata.build_definition, as
grants.yml declares, and nothing else; the closing assertions name validation_tier and rank_eligible_strict as not granted.
"""

import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
PUB = REPO / "db" / "pub"
sys.path.insert(0, str(PUB))
sys.path.insert(0, str(REPO / "db" / "flyway"))
import apply_pub  # noqa: E402
import migrate  # noqa: E402
from test_pub_db import end_state  # noqa: E402  (same folder: one resolution of grants.yml for every file)

FILE = PUB / "migrate_pub_202612211300_station_long_feeder_radius.sql"
SQL = FILE.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", line) for line in SQL.splitlines())
FLAT = " ".join(CODE.split())
COLUMNS = ["run_id", "station_key", "load_eligible", "layer", "series_basis", "ineligible_reason", "radius_km"]


def test_the_version_is_above_every_migration_on_main():
    assert apply_pub.version_of(FILE) == "pub_202612211300"
    versions = [int(v) for p in REPO.joinpath("db").rglob("*.sql") for v in re.findall(r"(?<!\d)(2026\d{8})(?!\d)", p.name)]
    assert max(v for v in versions if v < 202612211300) == 202612211200            # the newest version on main when it was written (pub's or the warehouse's)
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above.index(FILE.name) > above.index("migrate_pub_202612181611_scenario_runner_reads_base_case.sql") and migrate.TARGETS["pub"]["pattern"].match(FILE.name)


def test_it_runs_only_in_pgdt_pub_after_the_runners_role_without_transaction_control():
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == ""
    assert "current_database() <> 'pgdt_pub'" in CODE[first : first + 300]
    assert "rolname = 'pub_scenario_runner'" in FLAT and "already has a radius_km column" in FLAT
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE)
    assert "Reversal" in SQL and "ALTER TABLE pub_internal.station_internal DROP COLUMN radius_km" in SQL
    assert SQL.index("REVOKE USAGE ON SCHEMA pub_internal FROM pub_scenario_runner") < SQL.index("DROP COLUMN radius_km")


def test_the_column_is_a_non_negative_double_with_its_check():
    assert ("ALTER TABLE pub_internal.station_internal ADD COLUMN radius_km double precision CHECK (radius_km IS NULL OR radius_km >= 0);") in FLAT
    assert "DEFAULT" not in CODE and "UPDATE pub_internal" not in CODE                 # rows already loaded keep NULL
    assert "sqrt(inhabited 1 km meshes / pi)" in SQL


def test_it_grants_the_headroom_plans_inputs_only_as_their_owner_and_grants_yml_declares_them():
    grants = re.findall(r"(?m)^GRANT (USAGE|SELECT(?: \([^)]*\))?) ON ([^;]+?) TO ([a-z_]+);", CODE)
    assert grants == [
        ("USAGE", "SCHEMA pub_internal", "pub_scenario_runner"),
        (f"SELECT ({', '.join(COLUMNS)})", "pub_internal.station_internal", "pub_scenario_runner"),
        ("SELECT", "metadata.build_definition", "pub_scenario_runner"),
    ]
    assert len(re.findall(r"(?m)^GRANT ", CODE)) == 3
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("ALTER TABLE") < FLAT.index("GRANT") < FLAT.index("RESET ROLE;")
    assert "REVOKE" not in CODE and "POLICY" not in CODE
    _, _, roles = end_state()
    runner = roles["pub_scenario_runner"]
    # migrate_pub_202612211600 and 202612222300 add the served KPIs and hours after this file's two
    assert runner["usage"][-1] == "pub_internal" and runner["select"][-4:-2] == ["metadata.build_definition", "pub_internal.station_internal"]
    assert runner["columns"] == {"pub_internal.station_internal": COLUMNS}


def test_the_closing_assertions_read_back_exactly_those_privileges_and_name_the_two_columns_not_granted():
    tail = FLAT[FLAT.index("RESET ROLE;"):]
    for fragment in ("IS DISTINCT FROM 'metadata.build_definition,metadata.build_info,pub.station,pub.station_series,pub_internal.station_internal'",
                     "IS DISTINCT FROM 'ineligible_reason,layer,load_eligible,radius_km,run_id,series_basis,station_key'",
                     "unnest(ARRAY['validation_tier', 'rank_eligible_strict'])",
                     "has_table_privilege('pub_scenario_runner', 'pub_internal.station_internal', 'SELECT')",
                     "unnest(ARRAY['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER'])"):
        assert fragment in tail, fragment
    assert sorted(COLUMNS) == "ineligible_reason,layer,load_eligible,radius_km,run_id,series_basis,station_key".split(",")
