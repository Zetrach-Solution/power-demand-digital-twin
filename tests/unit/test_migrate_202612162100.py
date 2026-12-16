"""migrate_202612162100 (the PLATEAU tables dt/ingest/plateau_buildings.py loads through dlt, #1221): what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests keep
the file in the form both run, keep the refusal, the lock timeout and the preconditions first, tie the relations it creates and their columns to the
loader's, keep the grants to what dlt runs and to the layer roles alone, and tie the declarations (dbt/grants.yml, the dbt source, the catalogue rows and
their cadence, the rollback) to the same relations.
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

from dt.ingest import plateau_buildings as pb  # noqa: E402

VERSION = "202612162100"
FILE = REPO / "db" / f"migrate_{VERSION}_plateau_buildings.sql"
SQL = FILE.read_text(encoding="utf-8")
ROLLBACK = REPO / "db" / "rollback" / f"{VERSION}_plateau_buildings_before.sql"
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
INPUTS = yaml.safe_load((REPO / "dbt" / "models" / "sources_inputs.yml").read_text(encoding="utf-8"))["sources"]
RECORD_ID = "7715257019992313899"
PUBLIC = [f"public_data.{t}" for t in pb.TABLES]
STAGING = [f"staging.{t}" for t in pb.TABLES]
PG_TYPE = {"text": "text", "bool": "boolean", "double": "double precision"}


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _before_assertions():
    return _code(SQL.split("-- 6. the assertions")[0])


def _created(rel):
    """[[column, type]] of `rel` as the migration creates it; the table constraints are left out."""
    body = re.search(rf"CREATE TABLE {re.escape(rel)} \((.*?)\n\);", _code(SQL), re.S).group(1)
    out = []
    for line in body.strip().splitlines():
        if line.strip().startswith(("PRIMARY KEY", "CHECK")):
            continue
        name, rest = line.split(None, 1)
        kind = "double precision" if rest.startswith("double precision") else rest.split()[0].rstrip(",")
        out.append([name, kind])
    return out


def _pg_type(col):
    if col["data_type"] == "bigint":
        return "smallint" if col.get("precision") == 16 else "bigint"
    return PG_TYPE[col["data_type"]]


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []
    assert mer.refusals(ROLLBACK.read_text(encoding="utf-8")) == []


def test_the_version_is_a_timestamp_after_every_earlier_migration():
    # Flyway runs with outOfOrder off: a version below one already applied is skipped and fails validation. A later migration's pull request
    # changes max(numbers) here to the greatest version below its own.
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(int(VERSION)) == 1 and int(VERSION) == max(n for n in numbers if n < 202612162200)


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
    for message in (
        "these roles do not exist",
        "is not an inheriting member of pgdt_ingest",
        "dlt''s own tables are missing",
        "cannot create in public_data and staging",
        "these relations exist already",
    ):
        assert code.index(message) < change, message


def test_it_creates_every_relation_the_loader_needs_and_nothing_else():
    created = re.findall(r"CREATE TABLE (\S+) \(", _code(SQL))
    assert sorted(created) == sorted(PUBLIC + STAGING) == sorted(r for r in pb.RELATIONS if r not in pb.DLT_RELATIONS)
    assert "CREATE SCHEMA" not in _code(SQL)
    for rel in pb.DLT_RELATIONS:  # dlt's own, the pilot's: read, never made here
        assert f"'{rel}'" in _code(SQL.split("-- 2. ")[0])


def test_each_table_and_its_staging_copy_have_the_loaders_columns_and_types():
    for t in pb.TABLES:
        want = [[c["name"], _pg_type(c)] for c in pb.COLUMNS[t].values()]
        assert _created(f"public_data.{t}") == want, t
        assert _created(f"staging.{t}") == want, t
        copy = re.search(rf"CREATE TABLE staging.{t} \((.*?)\n\);", _code(SQL), re.S).group(1)
        assert "NOT NULL" not in copy and "PRIMARY KEY" not in copy and "CHECK" not in copy  # a staging copy holds what dlt lands, unconstrained


def test_the_keys_the_groups_and_the_coverage_rule_are_the_loaders():
    code = _code(SQL)
    assert re.search(r"mesh_code\s+text\s+NOT NULL PRIMARY KEY", code)  # one row per half mesh
    assert re.search(r"usage_code\s+text\s+NOT NULL PRIMARY KEY", code) and re.search(r"municipality_code\s+text\s+NOT NULL PRIMARY KEY", code)
    assert "covered                              boolean           NOT NULL CHECK (covered)," in SQL  # a row is a covered mesh; no row is unknown
    assert "CHECK (buildings = " + " + ".join(f"buildings_{g}" for g in pb.GROUPS) + ")" in code
    assert "usage_group = ANY (ARRAY[" + ", ".join(f"'{g}'" for g in pb.GROUPS) + "])" in code
    assert "REFERENCES" not in code  # a key between the tables would stop their TRUNCATE


def test_it_grants_what_dlt_runs_to_the_layer_roles_alone():
    grants = [" ".join(g.split()) for g in re.findall(r"^\s*GRANT ([^;]*);", _before_assertions(), re.M)]
    assert grants == [
        f"SELECT, INSERT, TRUNCATE ON {', '.join(PUBLIC)} TO pgdt_ingest",
        f"SELECT, INSERT, TRUNCATE ON {', '.join(STAGING)} TO pgdt_ingest",
        f"SELECT ON {', '.join(PUBLIC)} TO {GRANTS['layer_role']}",
    ]
    assert {r for r, p in pb.PRIVILEGES if p == "TRUNCATE"} == set(PUBLIC + STAGING)  # what the loader checks is what this file grants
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
    for schema, t, _, _, d in rows:  # the data of public_data is attributed
        if schema == "public_data" and t != pb.USAGE_TABLE:
            assert "attribution required" in d, t


def test_grants_yml_and_the_dbt_source_declare_the_three_tables_of_public_data_under_this_version():
    assert GRANTS["select_by_migration"][VERSION] == PUBLIC
    for key in ("usage_by_migration", "views_by_migration", "policies_by_migration"):
        assert VERSION not in (GRANTS.get(key) or {}), key
    sources = [s for s in INPUTS if (s.get("meta") or {}).get("grant_migration") == VERSION]
    assert [s["name"] for s in sources] == ["plateau"]
    declared = {f"{s['schema']}.{t['name']}": t for s in sources for t in s["tables"]}
    assert sorted(declared) == sorted(PUBLIC)
    for rel, t in declared.items():  # the source's columns are the ones the migration creates
        assert [c["name"] for c in t["columns"]] == [name for name, _ in _created(rel)], rel
        assert all(c.get("description") for c in t["columns"]) and t.get("description"), rel


def test_the_sources_meta_names_the_licence_and_the_attribution_and_its_descriptions_the_rules():
    (source,) = [s for s in INPUTS if s["name"] == "plateau"]
    meta = source["meta"]
    assert {k: meta[k] for k in ("publisher", "page", "catalogue_url", "license", "license_url", "attribution", "consent")} == {
        "publisher": pb.PUBLISHER,
        "page": pb.PAGE,
        "catalogue_url": pb.CATALOGUE_URL,
        "license": "PDL-1.0",
        "license_url": pb.LICENSE_URL,
        "attribution": pb.ATTRIBUTION,
        "consent": "none",
    }
    mesh = next(t for t in source["tables"] if t["name"] == pb.MESH_TABLE)
    assert "unknown, not zero" in mesh["description"] and "never zero" in source["description"]
    assert "designated city" in source["description"] and "14100" in source["description"]
    columns = {c["name"]: c["description"] for c in mesh["columns"]}
    for g in pb.GROUPS:
        text = columns[f"estimated_floor_area_m2_{g}"]
        # the bias in words: a measured ratio is a figure, and figures come from docs/key_numbers.json
        assert "above PLATEAU's own published floor area" in text, g
        assert not re.search(r"\d\s*%|ratio \d", text), g
    assert "unknown, not zero" in columns["covered"]


def test_the_header_and_the_rollback_name_the_reversal():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert ROLLBACK.name in header and re.findall(r"history row\s+(?:--\s+)?for (\d+)", header) == [VERSION] and "#1221" in header
    code = _code(ROLLBACK.read_text(encoding="utf-8"))
    assert f"IS DISTINCT FROM '{RECORD_ID}'" in code and code.index("pg_control_system()") < code.index("DROP TABLE")
    assert " ".join(re.search(r"DROP TABLE ([^;]*);", code).group(1).split()) == ", ".join(PUBLIC + STAGING)
    assert f"DELETE FROM metadata.flyway_schema_history WHERE version = '{VERSION}';" in code
    assert not any(r in code for r in pb.DLT_RELATIONS)  # dlt's own tables are the pilot's and stay
