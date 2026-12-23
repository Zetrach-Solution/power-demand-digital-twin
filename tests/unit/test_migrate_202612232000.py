"""migrate_202612232000 (the catalogue's cadence of the area supply-demand tables is monthly, #1764): what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests
keep the file in the form both run, keep the refusal and the preconditions before the change, set the cadence on occto_supply_demand's one row and
insert pv_curtailment's and nothing else, end on the assertion that both hold it, name the reversal, and hold both cadences equal to the dbt
declaration's.
"""

import pathlib
import re

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]

VERSION = "202612232000"
FILE = REPO / "db" / f"migrate_{VERSION}_area_supply_cadence.sql"
SQL = FILE.read_text(encoding="utf-8")
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI
OCCTO = "schema_name = 'public_data' AND table_name = 'occto_supply_demand'"
CURTAIL = "schema_name = 'public_data' AND table_name = 'pv_curtailment'"
WRITTEN = "U&'\\6708\\6B21'"                # the word 05_tables_public_data.sql wrote, as an escape


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _flat(sql):
    return " ".join(_code(sql).split())


def test_the_version_is_a_timestamp_after_every_migration_of_both_databases():
    # Flyway runs with outOfOrder off: a version below one already applied is skipped and fails validation.
    numbers = [int(re.match(r"migrate_(?:pub_)?(\d+)_", p.name)[1]) for p in [*(REPO / "db").glob("migrate_*.sql"), *(REPO / "db" / "pub").glob("migrate_pub_*.sql")]]
    warehouse = [int(re.match(r"migrate_(\d+)_", p.name)[1]) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(int(VERSION)) == 1 == warehouse.count(int(VERSION))                    # one version in both databases' files
    assert max(n for n in warehouse if n < int(VERSION)) == 202612231800                          # migrate_202612231800, the newest on main when written
    assert max(n for n in numbers if n < int(VERSION)) == 202612231900                            # migrate_pub_202612231900, the newest of either


def test_the_committed_file_is_lf_and_holds_no_cjk_character():
    assert b"\r" not in FILE.read_bytes()
    assert SQL.isascii()
    # the escape is the word 05_tables_public_data.sql wrote on the row
    word = "".join(chr(int(h, 16)) for h in re.findall(r"\\([0-9A-F]{4})", WRITTEN))
    init = (REPO / "db" / "init" / "05_tables_public_data.sql").read_text(encoding="utf-8")
    table_rows = init.split("INSERT INTO metadata.table_catalog ", 1)[1].split(";", 1)[0]
    [row] = [line for line in table_rows.splitlines() if line.lstrip().startswith("('public_data','occto_supply_demand',")]
    assert row.rstrip(",").split(",")[5] == f"'{word}'"


def test_the_refusal_and_the_preconditions_come_before_the_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and RECORD_ID in code[first : first + 400]
    change = code.index("\nUPDATE ")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < change < code.index("\nINSERT ")
    before = _flat(SQL)[: _flat(SQL).index("UPDATE ")]
    assert f"IF (SELECT count(*) FROM metadata.table_catalog WHERE {OCCTO}) <> 1 THEN RAISE EXCEPTION" in before
    assert f"IF NOT EXISTS (SELECT 1 FROM metadata.table_catalog WHERE {OCCTO} AND update_freq = {WRITTEN}) THEN RAISE EXCEPTION" in before
    assert f"IF EXISTS (SELECT 1 FROM metadata.table_catalog WHERE {CURTAIL}) THEN RAISE EXCEPTION" in before


def test_it_sets_one_rows_cadence_and_inserts_the_other_and_nothing_else():
    statements = set(re.findall(r"^\s*([A-Z]+)\b", _code(SQL), re.M))
    assert not statements & {"CREATE", "ALTER", "DROP", "GRANT", "REVOKE", "DELETE", "TRUNCATE", "COPY", "COMMENT"}
    flat = _flat(SQL)
    assert re.findall(r"UPDATE ([\w.]+) SET ([^;]*?) WHERE ([^;]*);", flat) == [
        ("metadata.table_catalog", "update_freq = 'monthly', updated_at = now()", OCCTO)
    ]
    inserts = re.findall(r"INSERT INTO ([\w.]+) \(([^)]*)\) VALUES (.*?);", flat)
    assert [(t, c) for t, c, _ in inserts] == [
        ("metadata.table_catalog", "schema_name, table_name, update_freq, description, source, sensitivity, owner")
    ]
    assert inserts[0][2].startswith("('public_data', 'pv_curtailment', 'monthly', ") and inserts[0][2].count("),") == 0   # one row


def test_the_inserted_row_fills_the_columns_05_tables_fills_with_the_dbt_declarations_facts():
    init = (REPO / "db" / "init" / "05_tables_public_data.sql").read_text(encoding="utf-8")
    [columns] = re.findall(r"INSERT INTO metadata\.table_catalog \(([^)]*)\) VALUES", init)
    flat = _flat(SQL)
    [(mine, values)] = re.findall(r"INSERT INTO metadata\.table_catalog \(([^)]*)\) VALUES \((.*?)\);", flat)
    assert sorted(mine.split(", ")) == sorted(columns.split(", "))
    row = dict(zip(mine.split(", "), (v.replace("''", "'") for v in re.findall(r"'((?:[^']|'')*)'", values)), strict=True))
    meta = _declared("pv_curtailment")
    assert row["description"] == meta["description"]
    assert {k: row[k] for k in ("source", "sensitivity", "owner", "update_freq")} == {k: meta["config"]["meta"][k] for k in ("source", "sensitivity", "owner", "update_freq")}


def test_it_ends_on_the_assertion_that_both_rows_are_monthly():
    flat = _flat(SQL)
    assert flat.rindex("INSERT ") < flat.rindex("DO $$")
    tail = flat[flat.rindex("DO $$") :]
    assert ("IF (SELECT count(*) FROM metadata.table_catalog WHERE schema_name = 'public_data' AND table_name IN ('occto_supply_demand', 'pv_curtailment') "
            "AND update_freq = 'monthly') <> 2 THEN RAISE EXCEPTION") in tail


def test_the_reversal_is_named_in_the_header():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert (f"-- Reversal: UPDATE metadata.table_catalog SET update_freq = {WRITTEN}, updated_at = now() WHERE {OCCTO}; "
            f"DELETE FROM metadata.table_catalog WHERE {CURTAIL}; and Flyway's history row for {VERSION}.") in header


def _declared(name):
    sources = yaml.safe_load((REPO / "dbt" / "models" / "sources.yml").read_text(encoding="utf-8"))["sources"]
    [table] = [t for s in sources if s["name"] == "public_data" for t in s.get("tables") or [] if t["name"] == name]
    return table


def test_both_cadences_are_the_dbt_declarations():
    # that the due task reads the word is tests/unit/test_cadence.py's; one cadence for the family's two tables is test_pgdt_loaders.py's
    assert _declared("occto_supply_demand")["config"]["meta"]["update_freq"] == "monthly"
    assert _declared("pv_curtailment")["config"]["meta"]["update_freq"] == "monthly"
    assert re.search(r"SET update_freq = 'monthly'[^;]*WHERE " + re.escape(OCCTO), _flat(SQL))
