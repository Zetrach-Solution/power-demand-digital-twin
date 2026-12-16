"""migrate_202612161200 (the KSJ railway tables dt/ingest/ksj_railway.py loads through dlt, #1217): what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests keep
the file in the form both run, keep the refusal, the lock timeout and the preconditions first, tie the relations it creates and their columns to the
loader's, keep the grants to what dlt runs and to the layer roles alone, and tie the declarations (dbt/grants.yml, the dbt sources, the catalogue rows and
their cadence, the rollback) to the same relations.
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

from dt.ingest import ksj_railway as kr  # noqa: E402

VERSION = "202612161200"
FILE = REPO / "db" / f"migrate_{VERSION}_ksj_railway.sql"
SQL = FILE.read_text(encoding="utf-8")
ROLLBACK = REPO / "db" / "rollback" / f"{VERSION}_ksj_railway_before.sql"
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
RECORD_ID = "7715257019992313899"
PUBLIC = [f"public_data.{t}" for t in kr.TABLES]
STAGING = [f"staging.{t}" for t in kr.TABLES]
# dlt's type of each column as the migration writes it: bigint with precision 16 is smallint, and the geometry is a LineString in EPSG:4326
GEOMETRY = "geometry(LineString, 4326)"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _before_assertions():
    return _code(SQL.split("-- 6. the assertions")[0])


def _created(rel):
    """[[column, type]] of `rel` as the migration creates it; the geometry type is read whole."""
    body = re.search(rf"CREATE TABLE {re.escape(rel)} \((.*?)\n\);", _code(SQL), re.S).group(1)
    out = []
    for line in body.strip().splitlines():
        if line.strip().startswith("PRIMARY KEY"):
            continue
        name, rest = line.split(None, 1)
        out.append([name, GEOMETRY if rest.startswith("geometry(") else rest.split()[0].rstrip(",")])
    return out


def _pg_type(col):
    if col["name"] == "geometry":
        return GEOMETRY
    if col["data_type"] == "bigint":
        return "smallint" if col.get("precision") == 16 else "bigint"
    return col["data_type"]


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []
    assert mer.refusals(ROLLBACK.read_text(encoding="utf-8")) == []


def test_the_version_is_a_timestamp_after_every_earlier_migration():
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(int(VERSION)) == 1 and int(VERSION) > 202612160021


def test_the_committed_file_is_lf_and_has_no_placeholder():
    assert b"\r" not in FILE.read_bytes()
    assert "{" not in SQL and "}" not in SQL


def test_the_first_statement_refuses_any_server_but_the_warehouse_of_record_and_the_preconditions_come_before_the_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and RECORD_ID in code[first : first + 400]
    change = code.index("CREATE TABLE")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < change
    for message in ("these roles do not exist", "is not an inheriting member of pgdt_ingest", "dlt''s own tables are missing",
                    "cannot create in public_data and staging", "the PostGIS type geometry", "these relations exist already"):
        assert code.index(message) < change, message


def test_it_creates_every_relation_the_loader_needs_and_nothing_else():
    created = re.findall(r"CREATE TABLE (\S+) \(", _code(SQL))
    assert sorted(created) == sorted(PUBLIC + STAGING) == sorted(r for r in kr.RELATIONS if r not in kr.DLT_RELATIONS)
    assert "CREATE SCHEMA" not in _code(SQL)
    for rel in kr.DLT_RELATIONS:                                                       # dlt's own, the pilot's: read, never made here
        assert f"'{rel}'" in _code(SQL.split("-- 2. ")[0])


def test_each_table_and_its_staging_copy_have_the_loaders_columns_and_types():
    for t in kr.TABLES:
        want = [[c["name"], _pg_type(c)] for c in kr.COLUMNS[t].values()]
        assert _created(f"public_data.{t}") == want, t
        assert _created(f"staging.{t}") == want, t
        copy = re.search(rf"CREATE TABLE staging.{t} \((.*?)\n\);", _code(SQL), re.S).group(1)
        assert "NOT NULL" not in copy and "PRIMARY KEY" not in copy and "CHECK" not in copy      # a staging copy holds what dlt lands, unconstrained


def test_the_keys_are_the_loaders():
    code = _code(SQL)
    assert "PRIMARY KEY (station_code, year)" in code                                           # one ridership row per station and year
    assert re.search(r"station_code\s+text\s+NOT NULL UNIQUE", code)                             # one row per line-station
    assert code.count("feature_no            bigint                     NOT NULL PRIMARY KEY") == 2
    assert "REFERENCES" not in code                                                              # a key to a code list would stop its TRUNCATE


def test_it_grants_what_dlt_runs_to_the_layer_roles_alone():
    grants = [" ".join(g.split()) for g in re.findall(r"^\s*GRANT ([^;]*);", _before_assertions(), re.M)]
    assert grants == [f"SELECT, INSERT, TRUNCATE ON {', '.join(PUBLIC)} TO pgdt_ingest",
                      f"SELECT, INSERT, TRUNCATE ON {', '.join(STAGING)} TO pgdt_ingest",
                      f"SELECT ON {', '.join(PUBLIC)} TO {GRANTS['layer_role']}"]
    assert {r for r, p in kr.PRIVILEGES if p == "TRUNCATE"} == set(PUBLIC + STAGING)             # what the loader checks is what this file grants
    assert "UPDATE" not in " ".join(grants) and "DELETE" not in " ".join(grants) and "pgdt_platform" not in " ".join(grants)
    assert "WITH GRANT OPTION" not in SQL and "ADMIN" not in _code(SQL)
    statements = set(re.findall(r"^\s*([A-Z]+)\b", _before_assertions(), re.M))
    assert not statements & {"DROP", "UPDATE", "DELETE", "TRUNCATE", "COPY", "ALTER"}
    code = _before_assertions()
    assert code.index("EXECUTE format('REVOKE ALL ON %s FROM %s', v, g);") < code.index("GRANT SELECT, INSERT, TRUNCATE ON")
    assert "EXECUTE format('REVOKE ALL ON %s FROM PUBLIC', v);" in code


def test_the_catalogue_rows_and_the_cadence_of_each_table_of_public_data():
    rows = re.findall(r"\('(public_data|staging)', '(\w+)',\s+('irregular'|NULL), '(\w+)', '((?:[^']|'')*)'\)", _code(SQL))
    assert sorted((s, t) for s, t, *_ in rows) == sorted(tuple(r.split(".")) for r in PUBLIC + STAGING)
    for schema, _, cadence, usage, _ in rows:
        assert (cadence, usage) == (("'irregular'", "reference") if schema == "public_data" else ("NULL", "source"))
    for rel in PUBLIC:                                                                          # every table of public_data is attributed
        if rel.split(".")[1] in kr.DATA_TABLES:
            assert any(t == rel.split(".")[1] and "CC BY 4.0, attribution required" in d for _, t, _, _, d in rows), rel
    c43 = (REPO / "dbt" / "tests" / "contracts" / "c43_every_relation_is_declared_or_on_the_baseline.sql").read_text(encoding="utf-8")
    assert "k.usage in ('evaluation_only', 'source')" in c43                                    # the staging copies are left out of C43 as source


def test_grants_yml_and_the_dbt_sources_declare_the_seven_tables_of_public_data_under_this_version():
    assert GRANTS["select_by_migration"][VERSION] == PUBLIC
    for key in ("usage_by_migration", "views_by_migration", "policies_by_migration"):
        assert VERSION not in (GRANTS.get(key) or {}), key
    assert not any(r.startswith("staging.") for rels in GRANTS["select_by_migration"].values() for r in rels)
    inputs = yaml.safe_load((REPO / "dbt" / "models" / "sources_inputs.yml").read_text(encoding="utf-8"))["sources"]
    sources = [s for s in inputs if (s.get("meta") or {}).get("grant_migration") == VERSION]
    assert sorted(s["name"] for s in sources) == ["ksj_railway", "ksj_station_ridership"]
    declared = {f"{s['schema']}.{t['name']}": t for s in sources for t in s["tables"]}
    assert sorted(declared) == sorted(PUBLIC)
    for rel, t in declared.items():                                                             # the source's columns are the ones the migration creates
        assert [c["name"] for c in t["columns"]] == [name for name, _ in _created(rel)], rel
        assert all(c.get("description") for c in t["columns"]) and t.get("description"), rel


def test_the_sources_meta_names_the_licence_and_the_attribution_of_each_item():
    inputs = yaml.safe_load((REPO / "dbt" / "models" / "sources_inputs.yml").read_text(encoding="utf-8"))["sources"]
    by_name = {s["name"]: s for s in inputs}
    for name, key in (("ksj_railway", "n02"), ("ksj_station_ridership", "s12")):
        meta, item = by_name[name]["meta"], kr.ITEMS[key]
        assert {k: meta[k] for k in ("publisher", "page", "download_url", "edition", "license", "license_url", "attribution", "consent")} == {
            "publisher": kr.PUBLISHER, "page": item["page"], "download_url": item["download_url"], "edition": item["edition"],
            "license": "CC-BY-4.0", "license_url": kr.TERMS_URL, "attribution": item["attribution"], "consent": "none"}
    assert "duplicate_code = 1" in by_name["ksj_station_ridership"]["description"]


def test_the_header_and_the_rollback_name_the_reversal():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert ROLLBACK.name in header and re.findall(r"history row\s+(?:--\s+)?for (\d+)", header) == [VERSION] and "#1217" in header
    code = _code(ROLLBACK.read_text(encoding="utf-8"))
    assert f"IS DISTINCT FROM '{RECORD_ID}'" in code and code.index("pg_control_system()") < code.index("DROP TABLE")
    assert " ".join(re.search(r"DROP TABLE ([^;]*);", code).group(1).split()) == ", ".join(PUBLIC + STAGING)
    assert f"DELETE FROM metadata.flyway_schema_history WHERE version = '{VERSION}';" in code
    assert not any(r in code for r in kr.DLT_RELATIONS)                                          # dlt's own tables are the pilot's and stay
