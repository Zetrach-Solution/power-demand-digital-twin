"""migrate_202612242300 (the layer role pgdt_transform may read public_data.jepx_spot, and pgdt_read reads it for the extract area_price_input; #2082):
what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests
keep the file in the form both run, keep the refusal and the preconditions first, grant SELECT on the one table to dbt's layer role and to no other
role but pgdt_read where it lacks it, declare the extract's read in a view of its own, and hold grants.yml and the source to the same table.
"""

import pathlib
import re

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]

ID = "202612242300"
FILE = REPO / "db" / f"migrate_{ID}_jepx_spot_read.sql"
SQL = FILE.read_text(encoding="utf-8")
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI
TABLE = "public_data.jepx_spot"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def test_its_version_is_unique_and_after_every_migration_of_both_databases():
    # One version sequence covers the warehouse and pgdt_pub, and Flyway runs with outOfOrder off. A later migration's pull request bounds this
    # to the versions below its own.
    numbers = [int(re.match(r"migrate_(?:pub_)?(\d+)_", p.name)[1]) for p in [*(REPO / "db").glob("migrate_*.sql"), *(REPO / "db" / "pub").glob("migrate_pub_*.sql")]]
    assert numbers.count(int(ID)) == 1 and max(n for n in numbers if n < int(ID)) == 202612242200


def test_the_committed_file_is_lf_names_its_reversal_and_has_its_rollback():
    assert b"\r" not in FILE.read_bytes()
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert f"-- Reversal: REVOKE SELECT ON {TABLE} FROM pgdt_transform;" in header and "#2082" in header
    rollback = _code((REPO / "db" / "rollback" / f"{ID}_jepx_spot_read_before.sql").read_text(encoding="utf-8"))
    assert f"REVOKE SELECT ON {TABLE} FROM pgdt_transform;" in rollback and f"WHERE version = '{ID}';" in rollback and RECORD_ID in rollback


def test_the_refusal_comes_first_then_the_lock_timeout_then_the_preconditions():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and RECORD_ID in code[first : first + 400]
    grant = code.index("\nGRANT ")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < code.index("CREATE TEMP VIEW") < grant
    for message in ("does not exist (migrate_076)", "has no USAGE on public_data", f"cannot grant SELECT on {TABLE}", f"pgdt_transform reads {TABLE} already"):
        assert code.index(message) < grant, message


def test_it_grants_select_to_dbts_layer_role_and_to_pgdt_read_where_it_lacks_it_and_writes_nothing():
    code = _code(SQL)
    statements = set(re.findall(r"^\s*([A-Z]+)\b", code, re.M))
    assert not statements & {"ALTER", "REVOKE", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "COPY", "COMMENT"}
    assert re.findall(r"^\s*CREATE (TEMP (?:TABLE|VIEW) \w+)", code, re.M) == ["TEMP VIEW m202612242300_extract_read", "TEMP TABLE m202612242300_missing"]
    assert re.findall(r"^\s*GRANT ([^;]*);", code, re.M) == [f"SELECT ON {TABLE} TO {GRANTS['layer_role']}"]
    assert "FOR m IN SELECT rel FROM m202612242300_missing ORDER BY rel LOOP" in code
    assert "EXECUTE format('GRANT SELECT ON TABLE %s TO pgdt_read', m.rel);" in code
    assert not re.search(r"\bGRANT\b[^;]*\bTO\s+pgdt_(ingest|ci_ro|platform|service_ro|ops_ro)\b", code)
    tail = code[code.index("GRANT SELECT ON TABLE %s TO pgdt_read") :]                  # the assertions follow both grants
    for message in ("pgdt_transform holds more than SELECT", "pgdt_transform cannot read", "a dbt login holds a privilege of its own",
                    "a dbt login cannot read", "pgdt_read cannot read what the extract reads", "pgdt_ops_ro cannot read what the extract reads"):
        assert message in tail, message
    assert f"ARRAY['{GRANTS['role']}', '{GRANTS['dev_role']}']" in tail


def test_the_extracts_read_is_declared_in_a_view_of_its_own_and_the_temporary_objects_are_dropped():
    code = _code(SQL)
    start = code.index("CREATE TEMP VIEW m202612242300_extract_read (rel, extracts) AS VALUES")
    assert re.findall(r"[(]'([a-z_0-9.]+)', '([a-z_]+)'[)]", code[start : code.index(";", start)]) == [(TABLE, "area_price_input")]
    tail = code[code.rindex("DROP TABLE") :]
    assert "DROP TABLE m202612242300_missing;" in tail and "DROP VIEW m202612242300_extract_read;" in tail


def test_grants_yml_declares_the_table_under_the_migration_and_nothing_else():
    assert GRANTS["select_by_migration"][ID] == [TABLE]
    for key in ("views_by_migration", "usage_by_migration", "policies_by_migration"):
        assert ID not in (GRANTS.get(key) or {}), key


def test_the_source_is_read_by_dbt_with_completeness_freshness_and_its_tests():
    sources = yaml.safe_load((REPO / "dbt" / "models" / "sources.yml").read_text(encoding="utf-8"))["sources"]
    (table,) = [t for s in sources if s["name"] == "public_data" for t in s["tables"] if t["name"] == "jepx_spot"]
    meta = table["config"]["meta"]
    assert "catalogue_only" not in meta and "no_freshness" not in meta
    assert table["freshness"] == {"warn_after": {"count": 732, "period": "day"}, "error_after": {"count": 1098, "period": "day"}}
    query = " ".join(table["loaded_at_query"].split())
    assert "extract(year from delivery_date - interval '3 months')" in query and "as areas where utility <> 'system'" in query
    tests = table["data_tests"]
    assert tests[0]["dbt_utils.unique_combination_of_columns"]["arguments"]["combination_of_columns"] == ["delivery_date", "slot", "area"]
    cols = {c["name"]: c for c in table["columns"]}
    assert all("not_null" in cols[c]["data_tests"] for c in ("delivery_date", "slot", "area", "price_yen_per_kwh"))
    assert cols["slot"]["data_tests"][1]["dbt_utils.accepted_range"]["arguments"] == {"min_value": 1, "max_value": 48}
    assert cols["price_yen_per_kwh"]["data_tests"][1]["dbt_utils.accepted_range"]["arguments"] == {"min_value": 0, "inclusive": False}
