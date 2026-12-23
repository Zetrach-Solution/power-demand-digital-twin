"""db/pub/migrate_pub_202612231500_scenario_result_hourly_curtailed.sql: the served hours carry the curtailment profiles (#1704). Read as text; nothing runs
against a database.

What is held here: the version is the newest of both databases; the file refuses any database but pgdt_pub, one without the hourly table and a second run;
it adds the two nullable double columns and nothing else, no grant, no policy, no default and no row; the reversal is named; the closing assertions read
the columns back; the columns are the lake's optional fields and the dbt model's.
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

FILE = PUB / "migrate_pub_202612231500_scenario_result_hourly_curtailed.sql"
SQL = FILE.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", line) for line in SQL.splitlines())
FLAT = " ".join(CODE.split())
TABLE = "scenario.scenario_result_hourly"
COLUMNS = ["pv_curtailed_kw", "load_curtailed_kw"]


def test_the_version_is_the_newest_of_both_databases_and_flyway_takes_it():
    # a later migration's pull request bounds this to the versions below its own: pub_202612231700 (#1727) came after it
    assert apply_pub.version_of(FILE) == "pub_202612231500" == [v for v in (apply_pub.version_of(p) for p in apply_pub.files()) if v < "pub_202612231700"][-1]
    versions = [int(v) for p in REPO.joinpath("db").rglob("migrate_*.sql") for v in re.findall(r"(?<!\d)(2026\d{8})(?!\d)", p.name)]
    assert versions.count(202612231500) == 1 and max(v for v in versions if v < 202612231500) == 202612231400   # the newest on main when it was written
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above[above.index(FILE.name) + 1] == "migrate_pub_202612231700_scenario_run_display_name.sql" and migrate.TARGETS["pub"]["pattern"].match(FILE.name)


def test_it_runs_only_in_pgdt_pub_after_the_hourly_table_once_without_transaction_control():
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == "" and "current_database() <> 'pgdt_pub'" in CODE[first : first + 300]
    assert f"IF to_regclass('{TABLE}') IS NULL THEN" in FLAT and "already has a curtailment column" in FLAT
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE)
    assert f"Reversal (before any row is relied on): ALTER TABLE {TABLE} DROP COLUMN pv_curtailed_kw, DROP COLUMN load_curtailed_kw;" in SQL


def test_it_adds_the_two_nullable_columns_as_the_owner_and_nothing_else():
    statements = re.findall(r"(?m)^([A-Z]+(?: [A-Z]+)?)\b", CODE)
    assert [s for s in statements if s not in ("BEGIN", "IF", "END", "RAISE", "END IF", "OR")] == [
        "DO", "SET ROLE", "ALTER TABLE", "COMMENT ON", "COMMENT ON", "RESET ROLE", "DO"]
    assert f"ALTER TABLE {TABLE} ADD COLUMN pv_curtailed_kw double precision, ADD COLUMN load_curtailed_kw double precision;" in FLAT
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("ALTER TABLE") < FLAT.index("RESET ROLE;")
    for word in ("GRANT", "REVOKE", "POLICY", "DEFAULT", "NOT NULL", "INSERT INTO", "UPDATE scenario", "CREATE"):
        assert word not in CODE, word                                         # rows already served keep null; the table's grants cover the columns


def test_the_closing_assertions_read_the_columns_and_the_readers_privileges_back():
    tail = FLAT[FLAT.index("RESET ROLE;"):]
    assert "IS DISTINCT FROM ARRAY['pv_curtailed_kw:double precision:YES', 'load_curtailed_kw:double precision:YES']" in tail
    assert "has_column_privilege('pub_scenario_w', 'scenario.scenario_result_hourly', 'load_curtailed_kw', 'SELECT')" in tail


def test_the_columns_are_the_lakes_optional_fields_and_the_models():
    model = (REPO / "dbt" / "models" / "scenario" / "scenario_result_hourly.sql").read_text(encoding="utf-8")
    assert all(f"h.{c} as {c}" in model for c in COLUMNS) and "on_schema_change='fail'" in model
    lake = (REPO / "packages" / "scenario-engine" / "src" / "pddt_scenarios" / "lake.py").read_text(encoding="utf-8")
    assert re.search(r'8,\s*"pv_curtailed_kw",\s*DoubleType\(\),\s*required=False', lake)
    assert re.search(r'9,\s*"load_curtailed_kw",\s*DoubleType\(\),\s*required=False', lake)
