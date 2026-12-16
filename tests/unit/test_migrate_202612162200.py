"""migrate_202612162200 (the 2020 population census half-mesh tables dt/ingest/estat_pop_census_2020.py loads through dlt, #1223): what needs no
database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests keep
the file in the form both run, keep the refusal, the lock timeout and the preconditions first, tie the relations it creates and their columns to the
loader's, keep the grants to what dlt runs and to the layer roles alone, and tie the declarations (dbt/grants.yml, the dbt source, the staging model, the
catalogue rows and their cadence, the rollback) to the same relations.
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

from dt.ingest import estat_econ_census_2021 as ec  # noqa: E402
from dt.ingest import estat_pop_census_2020 as pc  # noqa: E402

VERSION = "202612162200"
FILE = REPO / "db" / f"migrate_{VERSION}_estat_pop_census_2020.sql"
SQL = FILE.read_text(encoding="utf-8")
ROLLBACK = REPO / "db" / "rollback" / f"{VERSION}_estat_pop_census_2020_before.sql"
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
INPUTS = yaml.safe_load(
    (REPO / "dbt" / "models" / "sources_inputs.yml").read_text(encoding="utf-8")
)["sources"]
RECORD_ID = "7715257019992313899"
PUBLIC = [f"public_data.{t}" for t in pc.TABLES]
STAGING = [f"staging.{t}" for t in pc.TABLES]
PG_TYPE = {"text": "text", "bool": "boolean"}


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
        out.append([name, rest.split()[0].rstrip(",")])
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
    numbers = [
        int(re.match(r"migrate_(\d+)_", p.name).group(1))
        for p in (REPO / "db").glob("migrate_*.sql")
    ]
    assert numbers.count(int(VERSION)) == 1 and int(VERSION) == max(n for n in numbers if n < 202612162300)


def test_the_committed_file_is_lf_and_has_no_placeholder():
    assert b"\r" not in FILE.read_bytes()
    assert "{" not in SQL and "}" not in SQL


def test_the_first_statement_refuses_any_server_but_the_warehouse_of_record_and_the_preconditions_come_before_the_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert (
        "pg_control_system()" in code[first : first + 400]
        and RECORD_ID in code[first : first + 400]
    )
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
    assert (
        sorted(created)
        == sorted(PUBLIC + STAGING)
        == sorted(r for r in ec.relations_of(pc.TABLES) if r not in ec.DLT_RELATIONS)
    )
    assert "CREATE SCHEMA" not in _code(SQL)
    for rel in ec.DLT_RELATIONS:  # dlt's own, the pilot's: read, never made here
        assert f"'{rel}'" in _code(SQL.split("-- 2. ")[0])
    for t in pc.TABLES:  # each table is in the five lists of the DO blocks and in the two catalogue rows
        assert _code(SQL).count(f"'{t}'") == 7, t


def test_each_table_and_its_staging_copy_have_the_loaders_columns_and_types():
    columns = ec.columns_of(pc.DATA_TABLES, pc.LOOKUP)
    for t in pc.TABLES:
        want = [[c["name"], _pg_type(c)] for c in columns[t].values()]
        assert _created(f"public_data.{t}") == want, t
        assert _created(f"staging.{t}") == want, t
        copy = re.search(rf"CREATE TABLE staging.{t} \((.*?)\n\);", _code(SQL), re.S).group(1)
        assert (
            "NOT NULL" not in copy and "PRIMARY KEY" not in copy and "CHECK" not in copy
        )  # a staging copy holds what dlt lands, unconstrained


def test_the_keys_the_census_year_and_the_suppression_rule_are_the_loaders():
    code = _code(SQL)
    assert (
        code.count("PRIMARY KEY (mesh_code, indicator_code),") == 3
    )  # one row per mesh and indicator
    assert (
        code.count("CHECK ((value IS NULL) = suppressed)") == 3
    )  # null exactly when suppressed: never imputed
    assert code.count(f"CHECK (survey_year = {pc.SURVEY_YEAR})") == 3
    assert re.search(
        r"indicator_code\s+text\s+NOT NULL PRIMARY KEY", code
    )  # the lookup: one row per indicator
    for stats_id, item in pc.STATS.items():
        body = re.search(
            rf"CREATE TABLE public_data.{item['table']} \((.*?)\n\);", code, re.S
        ).group(1)
        assert f"'^{stats_id}[0-9]+$'" in body, stats_id
    assert "stats_id IN ('T001141', 'T001144', 'T001194')" in code
    assert "unit IN ('households', 'persons')" in code
    units = {unit for en, unit in pc.TERMS.values()} | {"households"}
    assert units == {"households", "persons"}  # every unit label_en gives is one the CHECK takes
    assert "REFERENCES" not in code  # a key to the lookup would stop its TRUNCATE


def test_it_grants_what_dlt_runs_to_the_layer_roles_alone():
    grants = [
        " ".join(g.split()) for g in re.findall(r"^\s*GRANT ([^;]*);", _before_assertions(), re.M)
    ]
    assert grants == [
        f"SELECT, INSERT, TRUNCATE ON {', '.join(PUBLIC)} TO pgdt_ingest",
        f"SELECT, INSERT, TRUNCATE ON {', '.join(STAGING)} TO pgdt_ingest",
        f"SELECT ON {', '.join(PUBLIC)} TO {GRANTS['layer_role']}",
    ]
    assert {r for r, p in ec.privileges_of(pc.TABLES) if p == "TRUNCATE"} == set(PUBLIC + STAGING)
    assert (
        "UPDATE" not in " ".join(grants)
        and "DELETE" not in " ".join(grants)
        and "pgdt_platform" not in " ".join(grants)
    )
    assert "WITH GRANT OPTION" not in SQL and "ADMIN" not in _code(SQL)
    statements = set(re.findall(r"^\s*([A-Z]+)\b", _before_assertions(), re.M))
    assert not statements & {"DROP", "UPDATE", "DELETE", "TRUNCATE", "COPY", "ALTER"}
    code = _before_assertions()
    assert code.index("EXECUTE format('REVOKE ALL ON %s FROM %s', v, g);") < code.index(
        "GRANT SELECT, INSERT, TRUNCATE ON"
    )
    assert "EXECUTE format('REVOKE ALL ON %s FROM PUBLIC', v);" in code


def test_the_catalogue_rows_and_the_cadence_of_each_table_of_public_data():
    rows = re.findall(
        r"\('(public_data|staging)', '(\w+)',\s+('once'|NULL), '(\w+)', '((?:[^']|'')*)'\)",
        _code(SQL),
    )
    assert sorted((s, t) for s, t, *_ in rows) == sorted(
        tuple(r.split(".")) for r in PUBLIC + STAGING
    )
    for schema, _, cadence, usage, _ in rows:
        assert (cadence, usage) == (
            ("'once'", "reference") if schema == "public_data" else ("NULL", "source")
        )
    for schema, t, _, _, d in rows:  # every data table of public_data is attributed
        if schema == "public_data" and t in pc.DATA_TABLES:
            assert "attribution required" in d, t
    assert (
        "households not dwellings"
        in dict(((s, t), d) for s, t, _, _, d in rows)["public_data", pc.STATS[pc.HOUSING]["table"]]
    )


def test_grants_yml_and_the_dbt_source_declare_the_four_tables_of_public_data_under_this_version():
    assert GRANTS["select_by_migration"][VERSION] == PUBLIC
    for key in ("usage_by_migration", "views_by_migration", "policies_by_migration"):
        assert VERSION not in (GRANTS.get(key) or {}), key
    sources = [s for s in INPUTS if (s.get("meta") or {}).get("grant_migration") == VERSION]
    assert [s["name"] for s in sources] == ["estat_pop_census_2020"]
    declared = {f"{s['schema']}.{t['name']}": t for s in sources for t in s["tables"]}
    assert sorted(declared) == sorted(PUBLIC)
    for rel, t in declared.items():  # the source's columns are the ones the migration creates
        assert [c["name"] for c in t["columns"]] == [name for name, _ in _created(rel)], rel
        assert all(c.get("description") for c in t["columns"]) and t.get("description"), rel
    for stats_id, item in pc.STATS.items():
        assert declared[f"public_data.{item['table']}"]["meta"] == {"stats_id": stats_id}
    assert (
        "not dwellings" in declared[f"public_data.{pc.STATS[pc.HOUSING]['table']}"]["description"]
    )


def test_the_sources_meta_names_the_licence_and_the_attribution():
    (source,) = [s for s in INPUTS if s["name"] == "estat_pop_census_2020"]
    meta = source["meta"]
    assert {
        k: meta[k]
        for k in (
            "publisher",
            "page",
            "download_url",
            "edition",
            "license",
            "license_url",
            "attribution",
            "consent",
        )
    } == {
        "publisher": pc.PUBLISHER,
        "page": ec.PAGE.format(stats_id="<stats_id>"),
        "download_url": ec.FILE_URL.format(stats_id="<stats_id>", code="<first-level mesh>"),
        "edition": "2020",
        "license": ec.LICENSE,
        "license_url": ec.TERMS_URL,
        "attribution": pc.ATTRIBUTION,
        "consent": "none",
    }


def test_the_staging_model_pivots_the_four_indicators_by_the_loaders_labels():
    sql = (REPO / "dbt" / "models" / "staging" / "stg_estat__census_2020_mesh500.sql").read_text(
        encoding="utf-8"
    )
    for column, (stats_id, label) in pc.STAGED.items():
        assert f"filter (where label_en = '{label}') as {column}," in sql, column
        assert f"filter (where label_en = '{label}') as {column}_suppressed" in sql, column
        assert re.search(
            rf"stats_id = '{stats_id}' and label_en in \([^)]*'{re.escape(label)}'", sql
        ), column
    assert "source('estat_pop_census_2020', 'estat_pop_census_2020_indicator')" in sql
    for stats_id in {s for s, _ in pc.STAGED.values()}:
        assert f"source('estat_pop_census_2020', '{pc.STATS[stats_id]['table']}')" in sql
    assert not re.search(r"'T0011\d{5}'", sql)  # no e-Stat column code typed
    models = yaml.safe_load(
        (REPO / "dbt" / "models" / "staging" / "_staging__models.yml").read_text(encoding="utf-8")
    )["models"]
    (model,) = [m for m in models if m["name"] == "stg_estat__census_2020_mesh500"]
    assert [c["name"] for c in model["columns"]] == ["mesh_code", "survey_year"] + [
        n for col in pc.STAGED for n in (col, f"{col}_suppressed")
    ]
    assert "not dwellings" in model["description"]


def test_the_header_and_the_rollback_name_the_reversal():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert (
        ROLLBACK.name in header
        and re.findall(r"history row\s+(?:--\s+)?for (\d+)", header) == [VERSION]
        and "#1223" in header
    )
    code = _code(ROLLBACK.read_text(encoding="utf-8"))
    assert f"IS DISTINCT FROM '{RECORD_ID}'" in code and code.index(
        "pg_control_system()"
    ) < code.index("DROP TABLE")
    assert " ".join(re.search(r"DROP TABLE ([^;]*);", code).group(1).split()) == ", ".join(
        PUBLIC + STAGING
    )
    assert f"DELETE FROM metadata.flyway_schema_history WHERE version = '{VERSION}';" in code
    assert not any(r in code for r in ec.DLT_RELATIONS)  # dlt's own tables are the pilot's and stay
