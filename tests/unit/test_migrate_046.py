"""migrate_046 (the catalogue row for opcap_mva): what needs no database. The SQL itself is rehearsed in an Operator window."""
import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parents[2]

SQL = (REPO / "db" / "migrate_046_opcap_operating_capacity.sql").read_text(encoding="utf-8")
CODE = re.sub(r"--[^\n]*", "", SQL)
INIT = (REPO / "db" / "init" / "06_tables_lab_data.sql").read_text(encoding="utf-8")


def test_it_updates_one_catalogue_row_and_nothing_else():
    assert re.findall(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|GRANT|REVOKE|COMMENT|TRUNCATE)\b", CODE) == ["UPDATE"]
    assert "UPDATE metadata.column_catalog" in CODE
    assert "WHERE schema_name = 'lab_data' AND table_name = 'substation_master' AND column_name = 'opcap_mva'" in CODE


def test_it_writes_the_text_db_init_now_writes_and_that_text_says_operating_capacity():
    desc = re.search(r"SET description = '([^']*)'", CODE).group(1)
    notes = re.search(r"notes = '([^']*)'", CODE).group(1)
    assert f"('lab_data','substation_master','opcap_mva','{desc}','MVA','{notes}')," in INIT
    assert desc.startswith("operating capacity") and "not the equipment capacity" in desc
    assert "-- operating capacity (MVA)" in INIT


def test_no_cjk_in_the_file_and_the_reversal_is_stated():
    assert not [c for c in SQL if ord(c) > 127]
    assert "DELETE FROM metadata.schema_migrations WHERE version = '046'" in SQL
