"""migrate_202612162000 (the e-Stat municipal statistics tables dt/ingest/estat_municipal_stats.py loads through dlt, #1226): what needs no
database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests keep
the file in the form both run, keep the refusal, the lock timeout and the preconditions first, tie the relations it creates and their columns to the
loader's, keep the grants to what dlt runs and to the layer roles alone, and tie the declarations (dbt/grants.yml, the three dbt sources with their
licence, attribution and comparability note, the catalogue rows and their cadence, the rollback) to the same relations.
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

from dt.ingest import estat_municipal_stats as ms  # noqa: E402

VERSION = "202612162000"
FILE = REPO / "db" / f"migrate_{VERSION}_estat_municipal_stats.sql"
SQL = FILE.read_text(encoding="utf-8")
ROLLBACK = REPO / "db" / "rollback" / f"{VERSION}_estat_municipal_stats_before.sql"
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
INPUTS = yaml.safe_load(
    (REPO / "dbt" / "models" / "sources_inputs.yml").read_text(encoding="utf-8")
)["sources"]
RECORD_ID = "7715257019992313899"
PUBLIC = [f"public_data.{t}" for t in ms.TABLES]
STAGING = [f"staging.{t}" for t in ms.TABLES]
PG_TYPE = {"text": "text", "bool": "boolean", "double": "double"}
SOURCES = {
    ms.HOUSING: "estat_housing_2023",
    ms.MANUFACTURES_2020: "estat_manufactures_2020",
    ms.MANUFACTURING_2025: "estat_manufacturing_2025",
}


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
    numbers = [
        int(re.match(r"migrate_(\d+)_", p.name).group(1))
        for p in (REPO / "db").glob("migrate_*.sql")
    ]
    assert numbers.count(int(VERSION)) == 1 and int(VERSION) > 202612161800


def test_the_committed_file_is_lf_ascii_and_has_no_placeholder():
    assert b"\r" not in FILE.read_bytes() and FILE.read_bytes().isascii()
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
        == sorted(r for r in ms.RELATIONS if r not in ms.DLT_RELATIONS)
    )
    assert "CREATE SCHEMA" not in _code(SQL)
    for rel in ms.DLT_RELATIONS:  # dlt's own, the pilot's: read, never made here
        assert f"'{rel}'" in _code(SQL.split("-- 2. ")[0])
    for listed in re.findall(
        r"unnest\(ARRAY\[('estat_[^\]]*)\]\) t", _code(SQL)
    ):  # every list of the twelve names all six tables
        assert sorted(re.findall(r"'(\w+)'", listed)) == sorted(ms.TABLES)


def test_each_table_and_its_staging_copy_have_the_loaders_columns_and_types():
    for t in ms.TABLES:
        want = [[c["name"], _pg_type(c)] for c in ms.COLUMNS[t].values()]
        assert _created(f"public_data.{t}") == want, t
        assert _created(f"staging.{t}") == want, t
        copy = re.search(rf"CREATE TABLE staging.{t} \((.*?)\n\);", _code(SQL), re.S).group(1)
        assert (
            "NOT NULL" not in copy and "PRIMARY KEY" not in copy and "CHECK" not in copy
        )  # a staging copy holds what dlt lands


def test_the_keys_the_suppression_rule_and_the_vintages_are_the_loaders():
    code = _code(SQL)
    for key, ds in ms.DATASETS.items():
        body = re.search(rf"CREATE TABLE public_data.{ds['table']} \((.*?)\n\);", code, re.S).group(
            1
        )
        key_cols = (
            "municipality_code, industry_code, indicator_code"
            if key in ms.MANUFACTURING
            else "municipality_code, indicator_code"
        )
        assert f"PRIMARY KEY ({key_cols})," in body, key
        assert (
            "CHECK ((value IS NULL) = suppressed)" in body
            and "CHECK ((mark IS NOT NULL) = suppressed)" in body
        )  # never imputed
        assert f"CHECK (municipality_code_vintage = '{ds['code_vintage']}')" in body
        periods = sorted(p for p in (ds["count_period"], ds["money_period"]) if p)
        assert re.search(r"CHECK \(reference_period (?:= '[^']+'|IN \([^)]*\))\)", body)
        assert (
            sorted(re.findall(r"'([0-9-]+)'", re.search(r"reference_period[^\n]*", body).group(0)))
            == periods
        )
        for f in ds["files"]:  # every workbook's indicators are admitted
            assert f"'{f['stat_inf_id']}_'" in body, f["stat_inf_id"]
        lookup = re.search(
            rf"CREATE TABLE public_data.{ds['lookup']} \((.*?)\n\);", code, re.S
        ).group(1)
        assert "PRIMARY KEY (dimension, code)," in lookup
    assert "REFERENCES" not in code  # a key to a lookup would stop its TRUNCATE


def test_it_grants_what_dlt_runs_to_the_layer_roles_alone():
    grants = [
        " ".join(g.split()) for g in re.findall(r"^\s*GRANT ([^;]*);", _before_assertions(), re.M)
    ]
    assert grants == [
        f"SELECT, INSERT, TRUNCATE ON {', '.join(PUBLIC)} TO pgdt_ingest",
        f"SELECT, INSERT, TRUNCATE ON {', '.join(STAGING)} TO pgdt_ingest",
        f"SELECT ON {', '.join(PUBLIC)} TO {GRANTS['layer_role']}",
    ]
    assert {r for r, p in ms.PRIVILEGES if p == "TRUNCATE"} == set(
        PUBLIC + STAGING
    )  # what the loader checks is what this file grants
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
    for schema, t, cadence, usage, d in rows:
        assert (cadence, usage) == (
            ("'once'", "reference") if schema == "public_data" else ("NULL", "source")
        )
        if schema == "public_data" and t in ms.DATA_TABLES:
            assert "attribution required" in d, t


def test_grants_yml_and_the_dbt_sources_declare_the_six_tables_of_public_data_under_this_version():
    assert GRANTS["select_by_migration"][VERSION] == PUBLIC
    for key in ("usage_by_migration", "views_by_migration", "policies_by_migration"):
        assert VERSION not in (GRANTS.get(key) or {}), key
    sources = [s for s in INPUTS if (s.get("meta") or {}).get("grant_migration") == VERSION]
    assert [s["name"] for s in sources] == list(SOURCES.values())
    declared = {f"{s['schema']}.{t['name']}": t for s in sources for t in s["tables"]}
    assert sorted(declared) == sorted(PUBLIC)
    for rel, t in declared.items():  # the sources' columns are the ones the migration creates
        assert [c["name"] for c in t["columns"]] == [name for name, _ in _created(rel)], rel
        assert all(c.get("description") for c in t["columns"]) and t.get("description"), rel


def test_each_source_names_its_licence_attribution_and_files_and_the_manufacturing_ones_say_they_are_not_comparable():
    for key, name in SOURCES.items():
        ds = ms.DATASETS[key]
        (source,) = [s for s in INPUTS if s["name"] == name]
        meta = source["meta"]
        assert {
            k: meta[k]
            for k in (
                "publisher",
                "download_url",
                "license",
                "license_url",
                "attribution",
                "consent",
            )
        } == {
            "publisher": ds["publisher"],
            "download_url": ms.FILE_URL.format(stat_inf_id="<statInfId>", file_kind="<fileKind>"),
            "license": ms.LICENSE,
            "license_url": ms.TERMS_URL,
            "attribution": ds["attribution"],
            "consent": "none",
        }, name
        assert meta["stat_inf_ids"] == [f["stat_inf_id"] for f in ds["files"]]
        assert (
            ds["code_vintage"] in source["description"]
            and "never remapped" in source["description"]
        )
        if key in ms.MANUFACTURING:
            assert (
                "covers establishments with 4 or more persons, while the 2025 Economic Structure Survey"
                in source["description"]
                or "covers establishments with 4 or more persons, while the 2025 survey covers all establishments"
                in source["description"]
            ), name
            assert (
                "not directly comparable" in source["description"]
                and meta["coverage"] == ds["coverage"]
            )


def test_the_header_and_the_rollback_name_the_reversal():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert (
        ROLLBACK.name in header
        and re.findall(r"history row\s+(?:--\s+)?for (\d+)", header) == [VERSION]
        and "#1226" in header
    )
    code = _code(ROLLBACK.read_text(encoding="utf-8"))
    assert f"IS DISTINCT FROM '{RECORD_ID}'" in code and code.index(
        "pg_control_system()"
    ) < code.index("DROP TABLE")
    assert " ".join(re.search(r"DROP TABLE ([^;]*);", code).group(1).split()) == ", ".join(
        PUBLIC + STAGING
    )
    assert f"DELETE FROM metadata.flyway_schema_history WHERE version = '{VERSION}';" in code
    assert f"WHERE source = 'migrate_{VERSION}'" in code
    assert not any(r in code for r in ms.DLT_RELATIONS)  # dlt's own tables are the pilot's and stay
