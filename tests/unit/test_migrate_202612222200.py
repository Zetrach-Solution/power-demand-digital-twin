"""migrate_202612222200 (the layer role pgdt_transform may read public_data.fit_area_pv, so dbt derives FIT PV capacity for every fiscal year; #1548)
and what rides it in dbt: what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove the migration,
and the deploy's `dbt build` proves the model, its unit tests and its reconciliation with the FY2024 seed. These tests keep the file in the form both
run, keep the refusal and the preconditions first, grant SELECT on the one table to dbt's layer role alone, and hold grants.yml, the source, the seed
and the model to the same table and to build_fit_regional.py's rule.
"""

import ast
import csv
import pathlib
import re

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]

ID = "202612222200"
FILE = REPO / "db" / f"migrate_{ID}_fit_area_pv_dbt_read.sql"
SQL = FILE.read_text(encoding="utf-8")
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI
TABLE = "public_data.fit_area_pv"
DBT = REPO / "dbt"
UTILITIES = ["HOKKAIDO", "TOHOKU", "TEPCO", "CHUBU", "HOKURIKU", "KANSAI", "CHUGOKU", "SHIKOKU", "KYUSHU", "OKINAWA"]


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def test_its_version_is_unique_and_after_every_migration_of_both_databases():
    # Flyway runs with outOfOrder off: a version below one already applied is skipped and fails validation. A later migration's pull request bounds
    # this to the versions below its own.
    # One version sequence covers the warehouse and pgdt_pub (RUNBOOK.md, "Migrations through Flyway"): a collision renumbers the
    # unapplied file, as #1563 renumbered pgdt_pub's area build to 202612222201, so this version is counted across both.
    numbers = [int(re.match(r"migrate_(?:pub_)?(\d+)_", p.name)[1]) for p in [*(REPO / "db").glob("migrate_*.sql"), *(REPO / "db" / "pub").glob("migrate_pub_*.sql")]]
    assert numbers.count(int(ID)) == 1 and max(n for n in numbers if n < int(ID)) == 202612222100


def test_the_committed_file_is_lf_and_names_its_reversal():
    assert b"\r" not in FILE.read_bytes()
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert f"-- Reversal: REVOKE SELECT ON {TABLE} FROM pgdt_transform;" in header and "#1548" in header


def test_the_refusal_comes_first_then_the_lock_timeout_then_the_preconditions():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and RECORD_ID in code[first : first + 400]
    grant = code.index("\nGRANT ")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < grant
    for message in ("the role pgdt_transform does not exist", f"{TABLE} does not exist", "pgdt_transform has no USAGE on public_data",
                    f"cannot grant SELECT on {TABLE}", f"pgdt_transform reads {TABLE} already"):
        assert code.index(message) < grant, message


def test_it_grants_select_on_the_one_table_to_dbts_layer_role_alone_and_writes_nothing():
    code = _code(SQL)
    statements = set(re.findall(r"^\s*([A-Z]+)\b", code, re.M))
    assert not statements & {"CREATE", "ALTER", "DROP", "REVOKE", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "COPY", "COMMENT"}
    assert re.findall(r"^\s*GRANT ([^;]*);", code, re.M) == [f"SELECT ON {TABLE} TO {GRANTS['layer_role']}"]
    tail = code[code.rindex("DO $$") :]
    for message in ("pgdt_transform holds more than SELECT", "pgdt_transform cannot read", "a dbt login holds a privilege of its own",
                    "a dbt login cannot read"):
        assert message in tail, message
    assert f"ARRAY['{GRANTS['role']}', '{GRANTS['dev_role']}']" in tail


def test_grants_yml_declares_the_table_under_the_migration_and_nothing_else():
    assert GRANTS["select_by_migration"][ID] == [TABLE]
    for key in ("views_by_migration", "usage_by_migration", "policies_by_migration"):
        assert ID not in (GRANTS.get(key) or {}), key


def _source():
    sources = yaml.safe_load((DBT / "models" / "sources.yml").read_text(encoding="utf-8"))["sources"]
    (src,) = [s for s in sources if s["name"] == "public_data"]
    (table,) = [t for t in src["tables"] if t["name"] == "fit_area_pv"]
    return table


def test_the_source_is_read_by_dbt_with_the_quarterly_freshness_and_every_column_of_the_table():
    table = _source()
    meta = table["config"]["meta"]
    assert "catalogue_only" not in meta and "no_freshness" not in meta and meta["update_freq"] == "quarterly"
    assert table["loaded_at_field"] == "loaded_at"
    assert table["freshness"] == {"warn_after": {"count": 184, "period": "day"}, "error_after": {"count": 276, "period": "day"}}
    ddl = (REPO / "db" / "migrate_043_fit_area_pv.sql").read_text(encoding="utf-8")
    body = ddl[ddl.index("CREATE TABLE IF NOT EXISTS public_data.fit_area_pv (") : ddl.index("PRIMARY KEY")]
    columns = re.findall(r"^\s{2}(\w+)\s+(?:date|text|boolean|double precision|bigint|timestamptz)\b", body, re.M)
    assert [c["name"] for c in table["columns"]] == columns and len(columns) == 14


# --- the seed: build_fit_regional.py's prefecture defaults and exceptions, copied, not typed -----------------------------------------------------

def _build_fit_regional_maps():
    """(defaults, exceptions) of dt/foundation/build_fit_regional.py, read from its syntax tree (the script is never run)."""
    tree = ast.parse((REPO / "dt" / "foundation" / "build_fit_regional.py").read_text(encoding="utf-8"))
    defaults, exceptions = [], []
    for node in tree.body:
        if isinstance(node, ast.For) and isinstance(node.iter, ast.List) and isinstance(node.target, ast.Tuple):
            for elt in node.iter.elts:
                prefs, u = ast.literal_eval(elt)
                defaults.extend((p, u) for p in prefs)
        elif isinstance(node, ast.For) and isinstance(node.iter, ast.List) and len(node.body) == 1 and isinstance(node.body[0], ast.Assign) \
                and getattr(node.body[0].targets[0].value, "id", "") == "EXC":
            target = node.body[0].targets[0].slice
            exceptions.extend((target.left.value, c, node.body[0].value.value) for c in ast.literal_eval(node.iter))
        elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Subscript) and getattr(node.targets[0].value, "id", "") == "EXC":
            key = node.targets[0].slice.value
            pref = next(p for p, _ in defaults if key.startswith(p))
            exceptions.append((pref, key[len(pref) :], node.value.value))
    return defaults, exceptions


def test_the_seed_is_build_fit_regionals_47_defaults_and_26_exceptions():
    with (DBT / "seeds" / "utility_area_of_place.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    defaults, exceptions = _build_fit_regional_maps()
    assert len(defaults) == 47 and len(exceptions) == 26
    assert [(r["prefecture_ja"], r["utility"]) for r in rows if not r["municipality_ja"]] == defaults
    assert [(r["prefecture_ja"], r["municipality_ja"], r["utility"]) for r in rows if r["municipality_ja"]] == exceptions
    assert {r["utility"] for r in rows} == set(UTILITIES)
    assert not any(" " in v or "\U00003000" in v for r in rows for v in r.values())       # names as the model compares them: without spaces


# --- the model: the rule of build_fit_regional.py, in dbt -------------------------------------------------------------------------------------------

def _model():
    (m,) = yaml.safe_load((DBT / "models" / "fit_pv_installed_capacity.yml").read_text(encoding="utf-8"))["models"]
    return m


def test_the_model_is_a_contracted_table_keyed_by_fiscal_year_and_label_with_the_four_bands():
    m = _model()
    assert m["config"]["contract"] == {"enforced": True} and "materialized" not in m["config"]          # the project's default: a table
    assert [c["name"] for c in m["columns"]] == ["fiscal_year", "area_label_ja", "prefecture_ja", "utility", "lt10_kw", "from_10_to_50_kw",
                                                 "from_50_to_2000_kw", "from_2000_kw"]
    assert m["data_tests"][0]["dbt_utils.unique_combination_of_columns"]["arguments"]["combination_of_columns"] == ["fiscal_year", "area_label_ja"]
    cols = {c["name"]: c for c in m["columns"]}
    assert "not_null" in cols["utility"]["data_tests"]
    assert cols["utility"]["data_tests"][1]["accepted_values"]["arguments"]["values"] == UTILITIES
    for band in ("lt10_kw", "from_10_to_50_kw", "from_50_to_2000_kw", "from_2000_kw"):
        assert cols[band]["data_tests"][0]["dbt_utils.accepted_range"]["arguments"] == {"min_value": 0}, band


def test_the_model_reads_table_b_installed_capacity_at_30_september_and_never_a_subset_band():
    sql = re.sub(r"--[^\n]*", "", (DBT / "models" / "fit_pv_installed_capacity.sql").read_text(encoding="utf-8"))
    assert re.findall(r"\{\{\s*(\w+\([^)]*\))\s*\}\}", sql) == ["source('public_data', 'fit_area_pv')"] + ["ref('utility_area_of_place')"] * 3
    flat = " ".join(sql.split())
    for clause in ("table_code = 'B'", "and not is_total", "quantity = 'capacity_kw'", "measure in ('installed_new', 'installed_transferred')",
                   "extract(month from snapshot_end) = 9", "extract(day from snapshot_end) = 30", "extract(year from snapshot_end)::integer as fiscal_year"):
        assert clause in flat, clause
    assert "lt10kw_with_onsite_generation" not in sql and "'ge10kw'" not in sql
    assert "size_band in ('ge50kw_lt500kw', 'ge500kw_lt1000kw', 'ge1000kw_lt2000kw')" in flat
    assert "coalesce(exact.utility, no_district.utility, prefecture.utility)" in flat      # muni2u's order: the label, then without its district
    assert sql.isascii() and "U&'^.{1,6}?\\90E1'" in sql                                     # build_fit_regional.py's district pattern, escaped


def test_the_unit_tests_cover_the_rule():
    tests = {t["name"]: t for t in yaml.safe_load((DBT / "models" / "fit_pv_installed_capacity.yml").read_text(encoding="utf-8"))["unit_tests"]}
    assert all(t["model"] == "fit_pv_installed_capacity" for t in tests.values())
    for t in tests.values():
        assert [g["input"] for g in t["given"]] == ["source('public_data', 'fit_area_pv')", "ref('utility_area_of_place')"]
    rows = [r for t in tests.values() for r in t["given"][0]["rows"]]
    assert {r["size_band"] for r in rows} >= {"lt10kw_with_onsite_generation", "ge10kw", "ge50kw_lt500kw", "ge500kw_lt1000kw", "ge1000kw_lt2000kw"}
    assert {r["measure"] for r in rows} == {"installed_new", "installed_transferred", "certified_new"} and any(r["is_total"] for r in rows)
    assert {r["snapshot_end"] for r in rows} >= {"2025-06-30", "2025-09-30"}
    expected = [r for t in tests.values() for r in t["expect"]["rows"]]
    assert {r["utility"] for r in expected} == {"TEPCO", "CHUBU"} and {r["fiscal_year"] for r in expected} == {2024, 2025}
    assert any(r["area_label_ja"].count("\U000090e1") == 1 and r["utility"] == "TEPCO" for r in expected)     # a district-prefixed exception


def test_the_reconciliation_compares_fy2024_with_the_seed_per_utility_and_band_at_one_decimal_and_fails_the_build():
    sql = (DBT / "tests" / "fit_pv_installed_capacity_reconciles_with_the_fy2024_seed.sql").read_text(encoding="utf-8")
    flat = " ".join(re.sub(r"--[^\n]*", "", sql).split())
    assert "{{ config(severity='error') }}" in flat
    assert "{{ ref('fit_pv_installed_capacity') }}" in flat and "{{ ref('fit_regional_capacity_202409') }}" in flat
    assert "round((sum(kw) / 1000)::numeric, 1)" in flat and "where fiscal_year = 2024" in flat
    assert "full join seed as s on s.utility = m.utility and s.band = m.band where m.mw is distinct from s.mw" in flat
    for column in ("ac_lt10_mw", "ac_10_50_mw", "ac_50_2000_mw", "ac_ge2000_mw"):
        assert column in flat, column


def test_no_model_but_the_new_one_reads_the_table_and_the_size_bands_alone_of_the_engine_inputs_read_the_model():
    """#1641: the cutover moved the PV size-band engine input, and no other, from the seed to the model.

    #2093 re-pointed the residential PV city totals (fit_pv_city_solar) at Table B of the same table.
    """
    readers = sorted(p.relative_to(DBT).as_posix() for p in (DBT / "models").rglob("*.sql") if "'fit_area_pv'" in p.read_text(encoding="utf-8"))
    assert readers == ["models/fit_pv_city_solar.sql", "models/fit_pv_installed_capacity.sql"]
    consumers = [p.stem for p in (DBT / "models" / "engine_inputs").rglob("*.sql") if "ref('fit_pv_installed_capacity')" in p.read_text(encoding="utf-8")]
    assert consumers == ["substation_load_pv_registry_size_bands"]
    for p in (DBT / "models" / "engine_inputs").rglob("*.sql"):
        assert "fit_regional_capacity_202409" not in p.read_text(encoding="utf-8"), p.name
