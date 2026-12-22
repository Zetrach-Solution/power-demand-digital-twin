"""migrate_034 (what dbt_runner may read of the grid): what needs no database.

The database side is rehearsed on a throwaway copy that has 030 to 033 applied and recorded in the pull request: the grants appear, the
role reads exactly the declared grid tables and no other relation of grid, and the preconditions stop a window that lacks 030, 031 or 033.
These tests keep the committed file tied to what dbt/grants.yml says and keep the refusal and the preconditions first.
"""
import pathlib
import re

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]

FILE = REPO / "db" / "migrate_034_dbt_grid_grants.sql"
SQL = FILE.read_text(encoding="utf-8")
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
SELECT = GRANTS["select_by_migration"]["034"]


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def test_the_first_statement_refuses_any_server_but_the_development_one_and_the_preconditions_come_before_any_grant():
    code = _code(SQL)
    first = code.index("DO $$")
    assert "pg_control_system()" in code[first:first + 400] and "RAISE EXCEPTION" in code[first:first + 700]
    assert code[:first].strip() == ""
    assert code.index("the role dbt_runner does not exist") < code.index("GRANT USAGE")
    assert code.index("these tables do not exist yet") < code.index("GRANT SELECT")


def test_it_grants_usage_on_grid_and_select_on_exactly_the_declared_tables():
    code = _code(SQL)
    assert re.findall(r"GRANT USAGE ON SCHEMA ([a-z_, ]+) TO", code) == ["grid"]
    start = code.index("GRANT SELECT ON")
    grant = code[start:code.index("TO dbt_runner;", start)]
    assert sorted(re.findall(r"grid\.[a-z_0-9]+", grant)) == sorted(SELECT)
    assert re.findall(r"GRANT (?!USAGE ON SCHEMA grid|SELECT ON)\w+", code) == []          # no other privilege is granted


def test_the_sql_is_tied_to_select_by_migration_table_by_table_in_every_place_it_names_the_tables():
    """The grant list, the precondition list, the 'can read N of the declared' list and the 'not declared' list are the same
    nine tables as grants.yml's select_by_migration '034', one by one (no table can be added in the SQL alone)."""
    code = _code(SQL)
    names = sorted(t.split(".")[1] for t in SELECT)
    pairs = re.findall(r"\('grid', '([a-z_0-9]+)'\)", code)
    assert len(pairs) == 3 * len(names)                                   # the VALUES block appears in three places
    for i in range(3):
        assert sorted(pairs[i * len(names):(i + 1) * len(names)]) == names, i
    start = code.index("GRANT SELECT ON")
    assert sorted(re.findall(r"grid\.([a-z_0-9]+)", code[start:code.index("TO dbt_runner;", start)])) == names
    assert f"declared int := {len(names)};" in code


def test_the_file_declares_only_the_schema_grid_in_this_migration():
    assert GRANTS["usage_by_migration"]["034"] == ["grid"]
    assert all(t.startswith("grid.") for t in SELECT)
    assert len(SELECT) == len(set(SELECT))


def test_the_030_keys_it_does_not_own_are_untouched_by_the_034_keys():
    assert "grid" not in GRANTS["usage"] and not any(t.startswith("grid.") for t in GRANTS["select"])
