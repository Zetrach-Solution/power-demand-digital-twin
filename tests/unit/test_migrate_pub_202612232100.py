"""db/pub/migrate_pub_202612232100_scenario_result_hourly_storage.sql: the served hours carry the storage operating profile (#1832). Read as text;
nothing runs against a database.

What is held here: the version is the newest of both databases; the file refuses any database but pgdt_pub, one without the hourly table or its curtailment
columns, and a second run; it adds the two nullable double columns and nothing else, no grant, no policy, no default and no row; the reversal is named; the
closing assertions read the columns back; the columns are the lake's optional fields and the dbt model's.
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

FILE = PUB / "migrate_pub_202612232100_scenario_result_hourly_storage.sql"
SQL = FILE.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", line) for line in SQL.splitlines())
FLAT = " ".join(CODE.split())
TABLE = "scenario.scenario_result_hourly"
COLUMNS = ["storage_kw", "storage_soc_kwh"]


def test_the_version_is_the_newest_of_both_databases_and_flyway_takes_it():
    # a later migration's pull request bounds this to the versions below its own: pub_202612232330 (#1395) came after it
    assert apply_pub.version_of(FILE) == "pub_202612232100" == [v for v in (apply_pub.version_of(p) for p in apply_pub.files()) if v < "pub_202612232330"][-1]
    versions = [int(v) for p in REPO.joinpath("db").rglob("migrate_*.sql") for v in re.findall(r"(?<!\d)(2026\d{8})(?!\d)", p.name)]
    assert versions.count(202612232100) == 1 and max(v for v in versions if v < 202612232100) == 202612232000   # migrate_202612232000, the newest on main when it was written
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert [n for n in above if n < "migrate_pub_202612232330"][-1] == FILE.name and migrate.TARGETS["pub"]["pattern"].match(FILE.name)


def test_it_runs_only_in_pgdt_pub_after_the_curtailment_columns_once():
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == "" and "current_database() <> 'pgdt_pub'" in CODE[first : first + 300]
    assert f"IF to_regclass('{TABLE}') IS NULL THEN" in FLAT and "already has a storage column" in FLAT
    assert "table_name = 'scenario_result_hourly') <> 9 THEN" in FLAT                     # migrate_pub_202612231500's nine columns come first
    assert f"Reversal (before any row is relied on): ALTER TABLE {TABLE} DROP COLUMN storage_kw, DROP COLUMN storage_soc_kwh;" in SQL


def test_it_adds_the_two_nullable_columns_as_the_owner_and_nothing_else():
    statements = re.findall(r"(?m)^([A-Z]+(?: [A-Z]+)?)\b", CODE)
    assert [s for s in statements if s not in ("BEGIN", "IF", "END", "RAISE", "END IF", "OR")] == [
        "DO", "SET ROLE", "ALTER TABLE", "COMMENT ON", "COMMENT ON", "RESET ROLE", "DO"]
    assert f"ALTER TABLE {TABLE} ADD COLUMN storage_kw double precision, ADD COLUMN storage_soc_kwh double precision;" in FLAT
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("ALTER TABLE") < FLAT.index("RESET ROLE;")
    for word in ("GRANT", "REVOKE", "POLICY", "DEFAULT", "NOT NULL", "INSERT INTO", "UPDATE scenario", "CREATE"):
        assert word not in CODE, word                                         # rows already served keep null; the table's grants cover the columns


def test_the_closing_assertions_read_the_columns_and_the_readers_privileges_back():
    tail = FLAT[FLAT.index("RESET ROLE;"):]
    assert "ordinal_position > 9) IS DISTINCT FROM ARRAY['storage_kw:double precision:YES', 'storage_soc_kwh:double precision:YES']" in tail
    assert "has_column_privilege('pub_scenario_w', 'scenario.scenario_result_hourly', 'storage_soc_kwh', 'SELECT')" in tail


def test_the_columns_are_the_lakes_optional_fields_and_the_models():
    model = (REPO / "dbt" / "models" / "scenario" / "scenario_result_hourly.sql").read_text(encoding="utf-8")
    assert all(f"h.{c} as {c}" in model for c in COLUMNS) and "on_schema_change='fail'" in model
    lake = (REPO / "packages" / "scenario-engine" / "src" / "pddt_scenarios" / "lake.py").read_text(encoding="utf-8")
    assert re.search(r'10,\s*"storage_kw",\s*DoubleType\(\),\s*required=False', lake)
    assert re.search(r'11,\s*"storage_soc_kwh",\s*DoubleType\(\),\s*required=False', lake)


def test_the_committed_file_is_lf_and_ascii():
    assert b"\r" not in FILE.read_bytes() and SQL.isascii()
