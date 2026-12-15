"""migrate_202612152330 (the relations dlt writes when it loads public_data.national_holiday, made by the migration so the loader's role creates nothing;
#1173, the ingestion pilot of decision 0059): what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests keep
the file in the form both run, keep the refusal, the lock timeout and the preconditions first, tie the relations it creates to the loader's list and its
columns to the loader's hints, keep the grants to what dlt runs and to the layer roles alone, leave public_data.national_holiday's grants alone, and tie the
declarations (dbt/grants.yml, the dbt source, the catalogue rows, the rollback) to the same relations.
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

from dt.ingest import national_holidays as nh  # noqa: E402

VERSION = "202612152330"
FILE = REPO / "db" / f"migrate_{VERSION}_dlt_national_holiday.sql"
SQL = FILE.read_text(encoding="utf-8")
ROLLBACK = REPO / "db" / "rollback" / f"{VERSION}_dlt_national_holiday_before.sql"
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI
DLT_PUBLIC = ["public_data._dlt_loads", "public_data._dlt_version", "public_data._dlt_pipeline_state"]
DLT_STAGING = ["staging.national_holiday", "staging._dlt_version"]


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _before_assertions():
    return _code(SQL.split("-- 7. the assertions")[0])


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []


def test_the_version_is_a_timestamp_after_every_earlier_migration():
    # a later timestamp version may follow it (migrate_202612152345); Flyway orders them (tests/unit/test_flyway_config.py)
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(int(VERSION)) == 1 and int(VERSION) > max(n for n in numbers if n < 1000) and int(VERSION) > 202612152200


def test_the_committed_file_is_lf_and_has_no_placeholder():
    assert b"\r" not in FILE.read_bytes()
    assert "{" not in SQL and "}" not in SQL


def test_the_first_statement_refuses_any_server_but_the_warehouse_of_record_and_the_preconditions_come_before_the_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and RECORD_ID in code[first : first + 400]
    change = code.index("ALTER TABLE")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < change
    for message in ("these roles do not exist", "is not an inheriting member of pgdt_ingest", "public_data.national_holiday does not exist",
                    "cannot add its columns", "cannot create in public_data and staging", "these relations exist already",
                    "already has a column _dlt_load_id or _dlt_id", "on public_data.national_holiday, which dlt''s copy from staging runs"):
        assert code.index(message) < change, message


def test_it_refuses_to_run_unless_pgdt_ingest_already_holds_what_dlts_copy_runs_on_the_table():
    pre = _code(SQL.split("-- 1. the preconditions")[1].split("-- 2. ")[0])
    assert "unnest(ARRAY['SELECT', 'INSERT', 'TRUNCATE']) p" in pre
    assert "WHERE NOT has_table_privilege('pgdt_ingest', 'public_data.national_holiday', p);" in pre
    assert "RAISE NOTICE" not in _code(SQL)                                  # a missing privilege stops the file; it is never only reported
    tables = {r for r, p in nh.PRIVILEGES if p == "TRUNCATE"}
    assert tables == {nh.TABLE, "staging.national_holiday"}                 # what the loader checks is what this file requires or grants


def test_it_creates_every_relation_the_loader_needs_and_nothing_else():
    created = re.findall(r"CREATE TABLE (\S+) \(", _code(SQL))
    assert sorted(created) == sorted(DLT_PUBLIC + DLT_STAGING) == sorted(r for r in nh.RELATIONS if r != nh.TABLE)
    assert "CREATE SCHEMA" not in _code(SQL)                       # pgdt_migrator cannot; dlt's staging dataset is the scratch schema staging
    assert nh.STAGING_SCHEMA == "staging" and all(r.startswith(nh.STAGING_SCHEMA + ".") for r in DLT_STAGING)


def test_the_two_row_columns_and_the_staging_copy_are_the_loaders_columns():
    code = _code(SQL)
    assert "ALTER TABLE public_data.national_holiday ADD COLUMN _dlt_load_id text, ADD COLUMN _dlt_id text;" in code
    copy = re.search(r"CREATE TABLE staging.national_holiday \((.*?)\n\);", code, re.S).group(1)
    columns = [line.split()[0] for line in copy.strip().splitlines()]
    assert columns == list(nh.COLUMNS)
    assert "NOT NULL" not in copy and "PRIMARY KEY" not in copy and "CHECK" not in copy      # a staging copy holds what dlt lands, unconstrained


def test_it_grants_what_dlt_runs_to_the_layer_roles_alone_and_nothing_on_the_table():
    grants = [" ".join(g.split()) for g in re.findall(r"^\s*GRANT ([^;]*);", _before_assertions(), re.M)]
    assert grants == [f"SELECT, INSERT ON {', '.join(DLT_PUBLIC + DLT_STAGING[1:])} TO pgdt_ingest",
                      "SELECT, INSERT, TRUNCATE ON staging.national_holiday TO pgdt_ingest",
                      f"SELECT ON {', '.join(DLT_PUBLIC)} TO {GRANTS['layer_role']}"]
    assert not re.search(r"(GRANT|REVOKE)[^;]*public_data\.national_holiday\b", _before_assertions())   # the table keeps its grants
    assert "UPDATE" not in " ".join(grants) and "DELETE" not in " ".join(grants) and "CREATE" not in " ".join(grants)
    assert "WITH GRANT OPTION" not in SQL and "ADMIN" not in _code(SQL) and "pgdt_platform" not in " ".join(grants)
    statements = set(re.findall(r"^\s*([A-Z]+)\b", _before_assertions(), re.M))
    assert not statements & {"DROP", "UPDATE", "DELETE", "TRUNCATE", "COPY"}


def test_the_default_privileges_are_stripped_before_the_grants():
    code = _before_assertions()
    assert code.index("EXECUTE format('REVOKE ALL ON %s FROM %s', v, g);") < code.index("GRANT SELECT, INSERT ON")
    assert "a.grantee NOT IN (0, c.relowner)" in code
    assert all(f"'{r}'::regclass" in code for r in DLT_PUBLIC + DLT_STAGING)


def test_grants_yml_and_the_dbt_source_declare_the_three_tables_of_public_data_under_this_version():
    assert GRANTS["select_by_migration"][VERSION] == DLT_PUBLIC
    for key in ("usage_by_migration", "views_by_migration", "policies_by_migration"):
        assert VERSION not in (GRANTS.get(key) or {}), key
    inputs = yaml.safe_load((REPO / "dbt" / "models" / "sources_inputs.yml").read_text(encoding="utf-8"))["sources"]
    (source,) = [s for s in inputs if (s.get("meta") or {}).get("grant_migration") == VERSION]
    assert source["schema"] == "public_data" and [f"public_data.{t['name']}" for t in source["tables"]] == DLT_PUBLIC
    for t in source["tables"]:                                     # the source's columns are the ones the migration creates
        body = re.search(rf"CREATE TABLE public_data.{t['name']} \((.*?)\n\);", _code(SQL), re.S).group(1)
        assert [c["name"] for c in t["columns"]] == [line.split()[0] for line in body.strip().splitlines()], t["name"]


def test_the_staging_copies_are_never_granted_to_dbt_and_c43_leaves_them_out_as_source():
    assert "staging" not in GRANTS["usage"] and not any("staging" in u for u in (GRANTS.get("usage_by_migration") or {}).values())
    assert not any(r.startswith("staging.") for r in list(GRANTS["select"]) + [t for rels in GRANTS["select_by_migration"].values() for t in rels])
    code = _code(SQL)
    for rel in DLT_STAGING:
        schema, table = rel.split(".")
        assert re.search(rf"\('{schema}', '{table}', '(?:[^']|'')*', 'migrate_{VERSION}', 'public', 'platform', 'source'\)", code), rel
    for rel in DLT_PUBLIC:
        schema, table = rel.split(".")
        assert re.search(rf"\('{schema}', '{table}', '(?:[^']|'')*', 'migrate_{VERSION}', 'public', 'platform', NULL\)", code), rel
    c43 = (REPO / "dbt" / "tests" / "contracts" / "c43_every_relation_is_declared_or_on_the_baseline.sql").read_text(encoding="utf-8")
    assert "k.usage in ('evaluation_only', 'source')" in c43


def test_the_migration_asserts_the_relations_the_grants_and_the_catalogue_when_it_runs():
    code = _code(SQL.split("-- 7. the assertions")[1])
    for message in ("these relations were not created", "does not have the two nullable text columns",
                    "a grant on a dlt relation is not one this migration makes", "pgdt_ingest does not hold what dlt runs on",
                    "pgdt_platform does not hold SELECT and INSERT, or holds UPDATE or DELETE", "a login role holds a grant on a dlt relation directly",
                    "a catalogue row of the five relations is missing",
                    "pgdt_platform does not hold SELECT, INSERT and TRUNCATE on public_data.national_holiday"):
        assert message in code, message
    assert "coalesce(nullif(a.grantee, 0)::regrole::text, 'PUBLIC')" in code                          # PUBLIC counts as someone else
    assert "has_table_privilege('pgdt_platform', 'public_data.national_holiday', 'TRUNCATE')" in code


def test_the_header_and_the_rollback_name_the_reversal():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert ROLLBACK.name in header and re.findall(r"history row for (\d+)", header) == [VERSION] and "#1173" in header
    assert not ROLLBACK.name.startswith("migrate_")                       # Flyway reads db/migrate_*.sql only
    text = ROLLBACK.read_text(encoding="utf-8")
    code = _code(text)
    assert f"IS DISTINCT FROM '{RECORD_ID}'" in code and code.index("pg_control_system()") < code.index("DROP TABLE")
    assert " ".join(re.search(r"DROP TABLE ([^;]*);", code).group(1).split()) == ", ".join(DLT_PUBLIC + DLT_STAGING)
    assert "ALTER TABLE public_data.national_holiday DROP COLUMN _dlt_load_id, DROP COLUMN _dlt_id;" in code
    assert f"DELETE FROM metadata.flyway_schema_history WHERE version = '{VERSION}';" in code
    assert mer.refusals(text) == []
