"""migrate_202612161800 (the KSJ A55 zoning tables dt/ingest/ksj_zoning.py loads through dlt, and the 500 m aggregate it builds, #1222): what needs
no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests keep
the file in the form both run, keep the refusal, the lock timeout and the preconditions first, tie the relations it creates and their columns to the
loader's, keep the grants to what the load runs and to the layer roles alone, and tie the declarations (dbt/grants.yml, the dbt source with its licence,
restriction and attribution, the catalogue rows and their cadence, the rollback) to the same relations.
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

from dt.ingest import ksj_zoning as kz  # noqa: E402

VERSION = "202612161800"
FILE = REPO / "db" / f"migrate_{VERSION}_ksj_zoning.sql"
SQL = FILE.read_text(encoding="utf-8")
ROLLBACK = REPO / "db" / "rollback" / f"{VERSION}_ksj_zoning_before.sql"
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
INPUTS = yaml.safe_load((REPO / "dbt" / "models" / "sources_inputs.yml").read_text(encoding="utf-8"))["sources"]
RECORD_ID = "7715257019992313899"
AGGREGATE = f"public_data.{kz.AGGREGATE}"
PUBLIC = [f"public_data.{t}" for t in kz.TABLES] + [AGGREGATE]
STAGING = [f"staging.{t}" for t in kz.TABLES]
GEOMETRY = "geometry(MultiPolygon, 4326)"
PG_TYPE = {"text": "text", "double": "double precision", "date": "date"}


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _before_assertions():
    return _code(SQL.split("-- 6. the assertions")[0])


def _created(rel):
    """[[column, type]] of `rel` as the migration creates it; the table constraints are left out, the geometry and double precision read whole."""
    body = re.search(rf"CREATE TABLE {re.escape(rel)} \((.*?)\n\);", _code(SQL), re.S).group(1)
    out = []
    for line in body.strip().splitlines():
        if line.strip().startswith(("PRIMARY KEY", "CHECK")):
            continue
        name, rest = line.split(None, 1)
        kind = GEOMETRY if rest.startswith("geometry(") else "double precision" if rest.startswith("double precision") else rest.split()[0].rstrip(",")
        out.append([name, kind])
    return out


def _pg_type(col):
    if col["name"] == "geometry":
        return GEOMETRY
    if col["data_type"] == "bigint":
        return "smallint" if col.get("precision") == 16 else "bigint"
    return PG_TYPE[col["data_type"]]


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []
    assert mer.refusals(ROLLBACK.read_text(encoding="utf-8")) == []


def test_the_version_is_a_timestamp_after_every_earlier_migration():
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(int(VERSION)) == 1 and int(VERSION) > 202612161600


def test_the_committed_file_is_lf_ascii_and_has_no_placeholder():
    assert b"\r" not in FILE.read_bytes() and FILE.read_bytes().isascii()
    assert "{" not in SQL and "}" not in SQL


def test_the_first_statement_refuses_any_server_but_the_warehouse_of_record_and_the_preconditions_come_before_the_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and RECORD_ID in code[first : first + 400]
    change = code.index("CREATE TABLE")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < change
    for message in ("these roles do not exist", "is not an inheriting member of pgdt_ingest", "dlt''s own tables are missing",
                    "the grid functions the aggregate calls are missing", "cannot create in public_data and staging",
                    "the PostGIS type geometry or geography", "these relations exist already"):
        assert code.index(message) < change, message
    for f in kz.GRID_FUNCTIONS:                                                       # the functions the loader's aggregate calls, as it names them
        assert f"'{f}'" in code[:change], f


def test_it_creates_every_relation_the_loader_needs_and_nothing_else():
    created = re.findall(r"CREATE TABLE (\S+) \(", _code(SQL))
    assert sorted(created) == sorted(PUBLIC + STAGING) == sorted(r for r in kz.RELATIONS if r not in kz.DLT_RELATIONS)
    assert "CREATE SCHEMA" not in _code(SQL)
    assert re.findall(r"CREATE INDEX (\S+) ON (\S+) USING gist \((\w+)\)", _code(SQL)) == [("ksj_zoning_geometry_idx", "public_data.ksj_zoning", "geometry")]
    for rel in kz.DLT_RELATIONS:                                                       # dlt's own, the pilot's: read, never made here
        assert f"'{rel}'" in _code(SQL.split("-- 2. ")[0])


def test_each_dlt_table_and_its_staging_copy_have_the_loaders_columns_and_types():
    for t in kz.TABLES:
        want = [[c["name"], _pg_type(c)] for c in kz.COLUMNS[t].values()]
        assert _created(f"public_data.{t}") == want, t
        assert _created(f"staging.{t}") == want, t
        copy = re.search(rf"CREATE TABLE staging.{t} \((.*?)\n\);", _code(SQL), re.S).group(1)
        assert "NOT NULL" not in copy and "PRIMARY KEY" not in copy and "CHECK" not in copy      # a staging copy holds what dlt lands, unconstrained


def test_the_aggregate_has_the_columns_the_loaders_sql_writes_and_one_row_per_mesh_and_group():
    assert [name for name, _ in _created(AGGREGATE)] == list(kz.AGGREGATE_COLUMNS)
    body = re.search(rf"CREATE TABLE {AGGREGATE} \((.*?)\n\);", _code(SQL), re.S).group(1)
    assert "PRIMARY KEY (mesh_code, zone_group)" in body and "CHECK (area_m2 > 0)" in body                 # a mesh with no zoning has no row
    groups = "'" + "', '".join(kz.GROUPS) + "'"
    assert _code(SQL).count(f"zone_group IN ({groups})") == 2                                               # the code list and the aggregate


def test_the_keys_and_checks_are_the_loaders():
    code = _code(SQL)
    assert "PRIMARY KEY (source_file, layer, feature_no)" in code
    assert "building_coverage_pct BETWEEN 10 AND 100" in code and kz.RATIO_RANGE["building_coverage_pct"] == (10.0, 100.0)
    assert "floor_area_ratio_pct BETWEEN 10 AND 2000" in code and kz.RATIO_RANGE["floor_area_ratio_pct"] == (10.0, 2000.0)
    assert re.match(r"\^A55-24_\[0-9\]\+_SHP\[\.\]zip\$", re.search(r"source_file ~ '([^']*)'", code).group(1))
    assert re.fullmatch(r"A55-24_[0-9]+_SHP[.]zip", kz.file_name("13"))
    assert "REFERENCES" not in code                                                                         # a key to the code list would stop its TRUNCATE


def test_it_grants_what_the_load_runs_to_the_layer_roles_alone():
    grants = [" ".join(g.split()) for g in re.findall(r"^\s*GRANT ([^;]*);", _before_assertions(), re.M)]
    assert grants == [f"SELECT, INSERT, TRUNCATE ON {', '.join(PUBLIC)} TO pgdt_ingest",
                      f"SELECT, INSERT, TRUNCATE ON {', '.join(STAGING)} TO pgdt_ingest",
                      f"SELECT ON {', '.join(PUBLIC)} TO {GRANTS['layer_role']}"]
    assert {r for r, p in kz.PRIVILEGES if p == "TRUNCATE"} == set(PUBLIC + STAGING)             # what the loader checks is what this file grants
    assert "UPDATE" not in " ".join(grants) and "DELETE" not in " ".join(grants) and "pgdt_platform" not in " ".join(grants)
    assert "WITH GRANT OPTION" not in SQL and "ADMIN" not in _code(SQL) and "ON SCHEMA grid" not in _code(SQL)
    statements = set(re.findall(r"^\s*([A-Z]+)\b", _before_assertions(), re.M))
    assert not statements & {"DROP", "UPDATE", "DELETE", "TRUNCATE", "COPY", "ALTER"}
    code = _before_assertions()
    assert code.index("EXECUTE format('REVOKE ALL ON %s FROM %s', v, g);") < code.index("GRANT SELECT, INSERT, TRUNCATE ON")
    assert "EXECUTE format('REVOKE ALL ON %s FROM PUBLIC', v);" in code


def test_the_assertions_judge_the_zoning_relations_only():
    assertions = _code(SQL.split("-- 6. the assertions")[1])
    assert "LIKE 'ksj\\_zoning%'" in assertions and "LIKE 'ksj\\_%'" not in assertions                 # the railway tables are migrate_202612161200's


def test_the_catalogue_rows_and_the_cadence_of_each_table_of_public_data():
    rows = re.findall(r"\('(public_data|staging)', '(\w+)',\s+('irregular'|NULL), '(\w+)', '((?:[^']|'')*)'\)", _code(SQL))
    assert sorted((s, t) for s, t, *_ in rows) == sorted(tuple(r.split(".")) for r in PUBLIC + STAGING)
    for schema, _, cadence, usage, _ in rows:
        assert (cadence, usage) == (("'irregular'", "reference") if schema == "public_data" else ("NULL", "source"))
    described = {t: d for s, t, _, _, d in rows if s == "public_data"}
    assert "CC BY 4.0, attribution required" in described["ksj_zoning"] and "reference information only" in described["ksj_zoning"]
    assert "no row means no zoning designated" in described["ksj_zoning_mesh500"]


def test_grants_yml_and_the_dbt_source_declare_the_three_tables_of_public_data_under_this_version():
    assert GRANTS["select_by_migration"][VERSION] == PUBLIC
    for key in ("usage_by_migration", "views_by_migration", "policies_by_migration"):
        assert VERSION not in (GRANTS.get(key) or {}), key
    sources = [s for s in INPUTS if (s.get("meta") or {}).get("grant_migration") == VERSION]
    assert [s["name"] for s in sources] == ["ksj_zoning"]
    declared = {f"{s['schema']}.{t['name']}": t for s in sources for t in s["tables"]}
    assert sorted(declared) == sorted(PUBLIC)
    for rel, t in declared.items():                                                             # the source's columns are the ones the migration creates
        assert [c["name"] for c in t["columns"]] == [name for name, _ in _created(rel)], rel
        assert all(c.get("description") for c in t["columns"]) and t.get("description"), rel


def test_the_sources_meta_names_the_licence_the_restriction_and_the_attribution():
    (source,) = [s for s in INPUTS if s["name"] == "ksj_zoning"]
    meta = source["meta"]
    assert {k: meta[k] for k in ("publisher", "page", "edition", "license", "license_url", "restriction", "attribution", "consent")} == {
        "publisher": kz.PUBLISHER, "page": kz.PAGE, "edition": kz.EDITION, "license": "CC-BY-4.0", "license_url": kz.TERMS_URL,
        "restriction": kz.RESTRICTION, "attribution": kz.ATTRIBUTION, "consent": "none"}
    assert meta["download_url"] == kz.FILE_URL.format(pref="<prefecture>")
    for part in ("not for building confirmation or real-estate disclosure", "approximate", "out of date"):
        assert part in source["description"], part
    (mesh,) = [t for t in source["tables"] if t["name"] == kz.AGGREGATE]
    assert "no zoning designated" in mesh["description"] and "not unknown" in mesh["description"]


def test_the_header_and_the_rollback_name_the_reversal():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert ROLLBACK.name in header and re.findall(r"history row\s+(?:--\s+)?for (\d+)", header) == [VERSION] and "#1222" in header
    code = _code(ROLLBACK.read_text(encoding="utf-8"))
    assert f"IS DISTINCT FROM '{RECORD_ID}'" in code and code.index("pg_control_system()") < code.index("DROP TABLE")
    assert " ".join(re.search(r"DROP TABLE ([^;]*);", code).group(1).split()) == ", ".join(PUBLIC + STAGING)
    assert f"DELETE FROM metadata.flyway_schema_history WHERE version = '{VERSION}';" in code
    assert "LIKE 'ksj\\_zoning%'" in code and not any(r in code for r in kz.DLT_RELATIONS)        # dlt's own tables are the pilot's and stay
