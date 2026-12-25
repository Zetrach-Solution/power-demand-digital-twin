"""db/pub/migrate_pub_202612181611_scenario_runner_reads_base_case.sql: the scenario runner reads a published build's base case (#1269). Read as text;
nothing runs against a database.

What is held here: the version is above every migration's on main; the file refuses any database but pgdt_pub and one without the runner's role;
it grants USAGE on pub and metadata and SELECT on the three tables pddt_scenarios.pub_source reads, as grants.yml declares, and nothing else; the
closing assertions read exactly those privileges back. The source reads those three and, since #1305, the two that migrate_pub_202612211300 grants.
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
from test_pub_db import end_state  # noqa: E402  (same folder: one resolution of grants.yml for both files)

FILE = PUB / "migrate_pub_202612181611_scenario_runner_reads_base_case.sql"
SQL = FILE.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", line) for line in SQL.splitlines())
FLAT = " ".join(CODE.split())
SOURCE = (REPO / "packages" / "scenario-engine" / "src" / "pddt_scenarios" / "pub_source.py").read_text(encoding="utf-8")
TABLES = ["pub.station", "pub.station_series", "metadata.build_info"]


def test_the_version_is_above_every_migration_on_main():
    assert apply_pub.version_of(FILE) == "pub_202612181611"
    versions = [int(v) for p in REPO.joinpath("db").rglob("*.sql") for v in re.findall(r"(?<!\d)(2026\d{8})(?!\d)", p.name)]
    # a later migration's pull request bounds this to the versions below its own: the warehouse's 202612181620 (#479 slice 3) came after it
    assert max(v for v in versions if v != 202612181611 and v < 202612181620) < 202612181611
    above = [p.name for p in migrate.files_above_baseline("pub")]
    # the pub migration 202612211300 (#1372) came after it
    assert above[above.index(FILE.name) + 1].startswith("migrate_pub_202612211300_") and migrate.TARGETS["pub"]["pattern"].match(FILE.name)


def test_it_runs_only_in_pgdt_pub_after_the_runners_role():
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == ""
    assert "current_database() <> 'pgdt_pub'" in CODE[first : first + 300]
    assert "rolname = 'pub_scenario_runner'" in FLAT
    assert "Reversal" in SQL and "REVOKE SELECT ON pub.station, pub.station_series, metadata.build_info FROM pub_scenario_runner" in SQL


def test_it_grants_usage_and_select_on_the_base_cases_three_tables_only_as_their_owner():
    grants = re.findall(r"(?m)^GRANT ([A-Z]+) ON ([^;]+?) TO ([a-z_]+);", CODE)
    assert grants == [
        ("USAGE", "SCHEMA pub", "pub_scenario_runner"),
        ("USAGE", "SCHEMA metadata", "pub_scenario_runner"),
        *[("SELECT", t, "pub_scenario_runner") for t in TABLES],
    ]
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("GRANT") < FLAT.index("RESET ROLE;")
    assert "CREATE" not in re.sub(r"'[^']*'", "", CODE) and "REVOKE" not in CODE and "POLICY" not in CODE
    for fragment in ("IS DISTINCT FROM 'metadata.build_info,pub.station,pub.station_series'",
                     "unnest(ARRAY['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER'])",
                     "unnest(ARRAY['pub_internal', 'tenancy'])"):
        assert fragment in FLAT, fragment


def test_grants_yml_declares_what_the_migration_grants_and_the_source_reads():
    _, _, roles = end_state()
    # migrate_pub_202612211300 grants more after it (pub_internal and the build definitions): what this one granted is the start of each list
    assert roles["pub_scenario_runner"]["usage"][:3] == ["scenario", "pub", "metadata"]
    assert roles["pub_scenario_runner"]["select"][:4] == ["scenario.scenario_run", *TABLES]
    # the source reads this migration's three tables, for the headroom inputs of tier 1 (#1305) the two migrate_pub_202612211300 grants,
    # and for an arbitrage store with no curve (#2102) the area prices migrate_pub_202612242301 grants
    read = set(re.findall(r"(?:FROM|JOIN) ([a-z_]+\.[a-z_]+)", SOURCE))
    assert read == {*TABLES, "metadata.build_definition", "pub_internal.station_internal", "pub.area_price"}, read
    assert read <= set(roles["pub_scenario_runner"]["select"]), read
