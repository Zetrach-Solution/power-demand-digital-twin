"""migrate_202612232200 (the catalogue's cadence of the FIT per-facility list is monthly, #1835): what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests
keep the file in the form both run, keep the refusal and the precondition before the change, set the cadence on fit_setsubi_pv's one row and nothing
else, end on the assertion that it holds it, name the reversal, and hold the cadence equal to the dbt declaration's.
"""

import pathlib
import re

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]

VERSION = "202612232200"
FILE = REPO / "db" / f"migrate_{VERSION}_fit_setsubi_cadence.sql"
SQL = FILE.read_text(encoding="utf-8")
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI
ROW = "schema_name = 'public_data' AND table_name = 'fit_setsubi_pv'"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _flat(sql):
    return " ".join(_code(sql).split())


def test_the_version_is_a_timestamp_after_every_migration_of_both_databases():
    # Flyway runs with outOfOrder off: a version below one already applied is skipped and fails validation.
    numbers = [int(re.match(r"migrate_(?:pub_)?(\d+)_", p.name)[1]) for p in [*(REPO / "db").glob("migrate_*.sql"), *(REPO / "db" / "pub").glob("migrate_pub_*.sql")]]
    warehouse = [int(re.match(r"migrate_(\d+)_", p.name)[1]) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(int(VERSION)) == 1 == warehouse.count(int(VERSION))
    assert max(n for n in numbers if n < int(VERSION)) == 202612232100                            # migrate_pub_202612232100, the newest of either on main when written


def test_the_committed_file_is_lf_and_ascii():
    assert b"\r" not in FILE.read_bytes()
    assert SQL.isascii()


def test_the_precondition_is_the_word_migrate_076_wrote():
    m076 = (REPO / "db" / "migrate_076_loader_cadence.sql").read_text(encoding="utf-8")
    assert re.search(r"\('public_data', 'fit_setsubi_pv',\s+'irregular',", m076)


def test_the_refusal_and_the_precondition_come_before_the_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and RECORD_ID in code[first : first + 400]
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < code.index("\nUPDATE ")
    before = _flat(SQL)[: _flat(SQL).index("UPDATE ")]
    assert f"IF (SELECT count(*) FROM metadata.table_catalog WHERE {ROW} AND update_freq = 'irregular') <> 1 THEN RAISE EXCEPTION" in before


def test_it_sets_one_rows_cadence_and_nothing_else():
    statements = set(re.findall(r"^\s*([A-Z]+)\b", _code(SQL), re.M))
    assert not statements & {"CREATE", "ALTER", "DROP", "GRANT", "REVOKE", "DELETE", "TRUNCATE", "COPY", "COMMENT", "INSERT"}
    assert re.findall(r"UPDATE ([\w.]+) SET ([^;]*?) WHERE ([^;]*);", _flat(SQL)) == [
        ("metadata.table_catalog", "update_freq = 'monthly', updated_at = now()", ROW)
    ]


def test_it_ends_on_the_assertion_that_the_row_is_monthly():
    flat = _flat(SQL)
    assert flat.rindex("UPDATE ") < flat.rindex("DO $$")
    tail = flat[flat.rindex("DO $$") :]
    assert f"IF (SELECT count(*) FROM metadata.table_catalog WHERE {ROW} AND update_freq = 'monthly') <> 1 THEN RAISE EXCEPTION" in tail


def test_the_reversal_is_named_in_the_header():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert (f"-- Reversal: UPDATE metadata.table_catalog SET update_freq = 'irregular', updated_at = now() WHERE {ROW}; "
            f"and Flyway's history row for {VERSION}.") in header


def test_the_cadence_is_the_dbt_declarations():
    sources = yaml.safe_load((REPO / "dbt" / "models" / "sources.yml").read_text(encoding="utf-8"))["sources"]
    [table] = [t for s in sources if s["name"] == "public_data" for t in s.get("tables") or [] if t["name"] == "fit_setsubi_pv"]
    assert table["config"]["meta"]["update_freq"] == "monthly"
