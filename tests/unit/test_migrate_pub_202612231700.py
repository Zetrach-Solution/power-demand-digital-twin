"""db/pub/migrate_pub_202612231700_scenario_run_display_name.sql: a member names a scenario run of their own (#1727). Read as text; nothing runs
against a database.

What is held here: the version is the newest of both databases; the file refuses any database but pgdt_pub, one without the run table and a second run;
it adds one nullable checked column, one column-level UPDATE grant to pub_scenario_w and one UPDATE policy keyed on pddt.organisation, and nothing
else; the reversal is named; the closing assertions read the column, the policies and the privileges back; grants.yml declares the same.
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

FILE = PUB / "migrate_pub_202612231700_scenario_run_display_name.sql"
SQL = FILE.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", line) for line in SQL.splitlines())
FLAT = " ".join(CODE.split())
TABLE = "scenario.scenario_run"
KEY = "organisation = current_setting('pddt.organisation', true)"


def test_the_version_is_the_newest_of_both_databases_and_flyway_takes_it():
    # a later migration's pull request bounds this to the versions below its own: pub_202612231900 (#1742) came after it
    assert apply_pub.version_of(FILE) == "pub_202612231700" == [v for v in (apply_pub.version_of(p) for p in apply_pub.files()) if v < "pub_202612231900"][-1]
    versions = [int(v) for p in REPO.joinpath("db").rglob("migrate_*.sql") for v in re.findall(r"(?<!\d)(2026\d{8})(?!\d)", p.name)]
    assert versions.count(202612231700) == 1 and max(v for v in versions if v < 202612231700) == 202612231600   # the newest on main when it was written
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above[above.index(FILE.name) + 1] == "migrate_pub_202612231900_scenario_run_base_build.sql" and migrate.TARGETS["pub"]["pattern"].match(FILE.name)


def test_it_runs_only_in_pgdt_pub_after_the_run_table_once():
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == "" and "current_database() <> 'pgdt_pub'" in CODE[first : first + 300]
    assert f"IF to_regclass('{TABLE}') IS NULL THEN" in FLAT and "already has the column display_name" in FLAT
    assert ("Reversal (before any name is relied on): DROP POLICY scenario_run_rename_own ON scenario.scenario_run;  "
            "REVOKE UPDATE (display_name) ON scenario.scenario_run FROM pub_scenario_w;") in SQL
    assert f"ALTER TABLE {TABLE} DROP COLUMN display_name;" in SQL


def test_it_adds_the_column_the_grant_and_the_policy_as_the_owner_and_nothing_else():
    statements = re.findall(r"(?m)^([A-Z]+(?: [A-Z]+)?)\b", CODE)
    assert [s for s in statements if s not in ("BEGIN", "IF", "END", "RAISE", "END IF", "OR", "DECLARE", "SELECT", "WHERE")] == [
        "DO", "SET ROLE", "ALTER TABLE", "COMMENT ON", "CREATE POLICY", "GRANT UPDATE", "RESET ROLE", "DO"]
    assert (f"ALTER TABLE {TABLE} ADD COLUMN display_name text CHECK (display_name IS NULL OR "
            "(char_length(display_name) BETWEEN 1 AND 80 AND display_name !~ '[[:cntrl:]]'));") in FLAT
    assert f"CREATE POLICY scenario_run_rename_own ON {TABLE} FOR UPDATE TO pub_scenario_w USING ({KEY}) WITH CHECK ({KEY});" in FLAT
    assert re.findall(r"GRANT ([^;]+);", FLAT) == [f"UPDATE (display_name) ON {TABLE} TO pub_scenario_w"]   # the one column, to the one role
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("ALTER TABLE") < FLAT.index("GRANT") < FLAT.index("RESET ROLE;")
    head = CODE[: CODE.index("RESET ROLE;")]
    for word in ("REVOKE", "DEFAULT", "NOT NULL", "INSERT INTO", "UPDATE scenario", "DROP", "ALTER POLICY"):
        assert word not in head, word                                        # runs already stored keep null; no other privilege or policy changes


def test_the_closing_assertions_read_the_column_the_policies_and_the_privileges_back():
    tail = FLAT[FLAT.index("RESET ROLE;"):]
    assert "IS DISTINCT FROM ARRAY['display_name:text:YES']" in tail
    assert ("ARRAY['scenario_run_insert_own:INSERT:pub_scenario_w', 'scenario_run_read_own:SELECT:pub_scenario_w', "
            "'scenario_run_rename_own:UPDATE:pub_scenario_w']") in tail
    assert "column_name <> 'display_name' AND has_column_privilege('pub_scenario_w', 'scenario.scenario_run', column_name::text, 'UPDATE')" in tail
    assert "has_table_privilege('pub_scenario_w', 'scenario.scenario_run', 'UPDATE')" in tail
    assert "has_table_privilege('pub_scenario_w', 'scenario.scenario_run', 'DELETE')" in tail


def test_grants_yml_declares_the_one_column_and_the_api_updates_only_it():
    grants = yaml.safe_load((PUB / "grants.yml").read_text(encoding="utf-8"))
    # status and updated_at came later, for the cancel alone (migrate_pub_202612251200, #2189)
    assert grants["roles"]["pub_scenario_w"]["update"] == {TABLE: ["display_name", "status", "updated_at"]}
    store = (REPO / "dt" / "api" / "store.py").read_text(encoding="utf-8")
    joined = re.sub(r'"\s*\n\s*f?"', "", store)
    assert re.findall(r"UPDATE scenario\.scenario_run SET (\w+) = %s", joined) == ["display_name"]
