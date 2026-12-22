"""migrate_047 (what dbt_runner may read to build the station features, and the master-only view of the register-key bridge): what needs no database.

The database side was rehearsed on a throwaway server with the role, the schemas and a bridge that holds master and truth rows: the clean migration applies and the
role reads exactly the two master keys through the view; each of eight planted widenings (a wider filter, a kind column, no security barrier, a grant on the bridge, an extra
lab_data relation, a grant to PUBLIC, a write grant, USAGE on validation) stops the migration at its own assertion. These tests keep the committed file tied to what dbt/grants.yml says,
and pin the view's definition (the Validator's condition on issue 1585: a later edit cannot widen it).
"""

import pathlib
import re

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]

FILE = REPO / "db" / "migrate_047_dbt_station_inputs.sql"
SQL = FILE.read_text(encoding="utf-8")
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
SELECT = GRANTS["select_by_migration"]["047"]
LAB = ["lab_data.estimated_demand_fy2024", "lab_data.estimated_demand_fy2024_v5r", "lab_data.substation_master"]
VIEW = "canonical.v_station_key_master"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _before_assertions(code):
    return code[: code.rindex("DO $$")]                                                  # everything ahead of the closing assertion block


def test_the_first_statement_refuses_any_server_but_the_development_one_and_the_preconditions_come_before_anything_is_created_or_granted():
    code = _code(SQL)
    first = code.index("DO $$")
    assert "pg_control_system()" in code[first : first + 400] and "RAISE EXCEPTION" in code[first : first + 700]
    assert code[:first].strip() == ""
    create = code.index("CREATE VIEW")
    assert code.index("the role dbt_runner does not exist") < create
    assert code.index("has no USAGE on canonical") < create
    assert code.index("does not have the columns this view is written for") < create
    assert code.index("already exists; this migration never replaces it") < create
    assert "OR REPLACE" not in code.upper()                                               # it never replaces a view: a widened one would not slip in as a replacement


def test_it_grants_usage_on_lab_data_alone_and_select_on_exactly_the_declared_relations():
    code = _code(SQL)
    assert SELECT == LAB + ["canonical.station_features", VIEW]                           # the estimate, the register, the readers' name of the model (migrate_063) and the view
    assert re.findall(r"GRANT USAGE ON SCHEMA (\w+) TO dbt_runner", code) == ["lab_data"]
    assert len(re.findall(r"GRANT USAGE", code)) == 1
    start = code.index("GRANT SELECT ON")
    grant = code[start : code.index("TO dbt_runner;", start)]
    assert sorted(re.findall(r"(?:lab_data|canonical)\.[a-z_0-9]+", grant)) == sorted(SELECT)
    assert re.findall(r"GRANT (?!SELECT ON|USAGE ON SCHEMA lab_data)\w+", code) == []     # no other privilege is granted
    assert len(re.findall(r"GRANT", code)) == 2                                           # one for the schema and one for the four relations: nothing else
    assert "PUBLIC" not in _before_assertions(code)                          # and nothing to PUBLIC


def test_the_bridge_is_never_granted_and_its_schema_stays_closed():
    code = _code(SQL)
    before_assertions = _before_assertions(code)
    assert not re.search(r"GRANT[^;]*validation", before_assertions, re.I)
    assert "validation" not in GRANTS["usage"] and "validation" not in GRANTS["usage_by_migration"]["047"]
    assert "validation" in GRANTS["no_access"] and "validation" not in (GRANTS.get("no_access_opened_by_migration") or {})
    assert not any(r.startswith("validation.") for r in list(GRANTS["select"]) + SELECT)


def test_the_view_is_pinned_to_the_master_rows_and_the_three_key_columns_in_the_file_and_the_block():
    """The Validator's condition: kind = 'master' rows only, key columns only (the engine id, the register key, the utility), no column derived from a truth row, the barrier on."""
    spec = GRANTS["views_by_migration"]["047"]
    assert list(spec) == [VIEW]
    assert spec[VIEW] == {"from": "validation.station_key_map", "columns": ["utility", "src_name", "key"], "where": "kind = 'master'"}
    code = _code(SQL)
    created = re.search(r"CREATE VIEW (\S+) WITH \(security_barrier = true\) AS\s+SELECT ([^;]*?)\s+FROM (\S+)\s+WHERE ([^;]*);", code)
    assert created, "the CREATE VIEW statement is not the pinned one"
    assert created.groups() == (VIEW, "utility, src_name, key", "validation.station_key_map", "kind = 'master'")
    assert len(re.findall(r"CREATE VIEW", code)) == 1
    assert "kind" not in created.group(2)                                                  # no column that says or derives from the kind


def test_the_migration_asserts_the_columns_the_filter_the_barrier_and_the_single_grant_when_it_runs():
    code = _code(SQL)
    assert "IS DISTINCT FROM 'utility,src_name,key'" in code                              # the column list
    assert "security_barrier=true" in code                                                  # the barrier
    assert re.search(r"IS DISTINCT FROM 'SELECT' THEN", code)                               # dbt_runner holds SELECT and nothing else on the view
    assert "a.grantee = 0" in code                                                          # and no PUBLIC grant
    assert "has_table_privilege('dbt_runner', 'validation.station_key_map', 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')" in code
    assert "does not hold exactly the master rows" in code                                  # the row count of the view equals the bridge's master rows


def _filter_regex():
    return re.search(r"\$re\$(.*?)\$re\$", SQL, re.S).group(1)


def _postgres_regex(pattern):
    """The assertion's pattern, as Python reads it (the parts used are the same in Postgres' regular expressions; \\Z is Python's \\Z too)."""
    return re.compile(pattern)


@pytest.mark.parametrize("deparsed", [
    "SELECT utility, src_name, key FROM validation.station_key_map WHERE (kind = 'master'::text);",                          # as Postgres 16 prints the view on the rehearsal server
    "SELECT station_key_map.utility, station_key_map.src_name, station_key_map.key FROM validation.station_key_map WHERE station_key_map.kind = 'master'::text;",
])
def test_the_filter_assertion_accepts_the_view_as_it_is_deparsed(deparsed):
    assert _postgres_regex(_filter_regex()).search(deparsed)


@pytest.mark.parametrize("widened", [
    "SELECT utility, src_name, key FROM validation.station_key_map WHERE (kind = 'master'::text OR kind = 'truth'::text);",
    "SELECT utility, src_name, key FROM validation.station_key_map WHERE (kind <> 'x'::text);",
    "SELECT utility, src_name, key FROM validation.station_key_map;",
    "SELECT utility, kind, src_name, key FROM validation.station_key_map WHERE (kind = 'master'::text);",
    "SELECT utility, src_name, key FROM validation.station_key_map WHERE (kind = 'master'::text) UNION SELECT utility, src_name, key FROM validation.station_key_map;",
    "SELECT utility, src_name, key FROM validation.station_key_map WHERE (kind = 'truth'::text);",
    "SELECT utility, src_name, key FROM validation.station_key_map WHERE (kind = 'master'::text AND true OR true);",
])
def test_the_filter_assertion_refuses_a_widened_definition(widened):
    assert not _postgres_regex(_filter_regex()).search(widened)


def test_the_files_030_034_and_040_are_unchanged_by_this_migration_because_no_access_still_names_lab_data():
    assert "lab_data" in GRANTS["no_access"]                                              # migrations 030 to 046 grant nothing there: their generated assertions are as they were
    assert GRANTS["no_access_opened_by_migration"] == {"lab_data": "047"}
    assert [m for m, u in GRANTS["usage_by_migration"].items() if "lab_data" in u] == ["047"]
