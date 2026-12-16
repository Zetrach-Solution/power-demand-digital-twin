"""migrate_202612152345 (the catalogue row of public_data.pv_mesh_1km says certified PV capacity, #30): what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests keep
the file in the form both run, keep the refusal and the precondition before the change, keep the change to one catalogue row and nothing else, and keep
the new description in step with the dbt model's.
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

VERSION = "202612152345"
FILE = REPO / "db" / f"migrate_{VERSION}_catalogue_pv_mesh_certified.sql"
SQL = FILE.read_text(encoding="utf-8")
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []


def test_the_version_is_a_timestamp_after_every_earlier_migration():
    # a later timestamp version may follow it (migrate_202612160021); Flyway orders them (tests/unit/test_flyway_config.py)
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(int(VERSION)) == 1 and int(VERSION) > max(n for n in numbers if n < int(VERSION))


def test_the_committed_file_is_lf():
    assert b"\r" not in FILE.read_bytes()


def test_the_refusal_and_the_precondition_come_before_the_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and RECORD_ID in code[first : first + 400]
    change = code.index("\nUPDATE ")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < code.index("has no row for public_data.pv_mesh_1km") < change


def test_it_changes_one_catalogue_row_and_nothing_else():
    code = _code(SQL)
    statements = set(re.findall(r"^\s*([A-Z]+)\b", code, re.M))
    assert "UPDATE" in statements
    assert not statements & {"CREATE", "ALTER", "DROP", "GRANT", "REVOKE", "INSERT", "DELETE", "TRUNCATE", "COPY", "COMMENT"}
    updates = re.findall(r"UPDATE ([\w.]+)\s+SET ([^;]*?)\s+WHERE ([^;]*);", code)
    assert len(updates) == 1
    table, sets, where = updates[0]
    assert table == "metadata.table_catalog"
    assert where == "schema_name = 'public_data' AND table_name = 'pv_mesh_1km'"
    assert f"source = 'migrate_{VERSION}'" in sets


def test_the_description_says_certified_as_the_model_and_the_view_comment_do():
    new = re.search(r"SET description = '((?:[^']|'')*)'", _code(SQL)).group(1)
    assert new.startswith("Residential PV capacity (FIT certified under 10 kW, kW) of each 1 km mesh cell")
    models = {m["name"]: m for m in yaml.safe_load((REPO / "dbt" / "models" / "schema.yml").read_text(encoding="utf-8"))["models"]}
    assert "certified" in models["pv_mesh_1km"]["description"]
    view_comment = (REPO / "db" / "migrate_066_pv_mesh_from_dbt_prod.sql").read_text(encoding="utf-8")
    assert "'Residential PV capacity (FIT certified under 10 kW, kW) of each 1 km mesh cell" in view_comment


def test_the_header_names_its_reversal_and_the_closing_assertions():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert "-- Reversal: UPDATE metadata.table_catalog SET description = 'Residential PV capacity (FIT under 10 kW)" in header
    assert re.findall(r"history row for\s*(?:--\s*)?(\d+)", header) == [VERSION]
    code = _code(SQL.split("-- 3. the assertions")[1])
    assert "does not say certified or does not name migrate_202612152345" in code
    assert "the comment on public_data.pv_mesh_1km does not say certified" in code
