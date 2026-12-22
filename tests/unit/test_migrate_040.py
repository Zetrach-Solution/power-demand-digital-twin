"""migrate_040 (what dbt_runner may read of public_data.flow_estimation_input): what needs no database.

The database side is rehearsed on a throwaway copy that has 030 and 034 applied and recorded in the pull request: the grant appears, the role reads
exactly the declared relations of public_data and nothing else there, and the preconditions stop a window that lacks 030 or the view. These tests keep
the committed file tied to what dbt/grants.yml says and keep the refusal and the preconditions first.
"""

import pathlib
import re

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]

FILE = REPO / "db" / "migrate_040_dbt_flow_estimation_input.sql"
SQL = FILE.read_text(encoding="utf-8")
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
SELECT = GRANTS["select_by_migration"]["040"]


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def test_the_first_statement_refuses_any_server_but_the_development_one_and_the_preconditions_come_before_the_grant():
    code = _code(SQL)
    first = code.index("DO $$")
    assert "pg_control_system()" in code[first : first + 400] and "RAISE EXCEPTION" in code[first : first + 700]
    assert code[:first].strip() == ""
    assert code.index("the role dbt_runner does not exist") < code.index("GRANT SELECT")
    assert code.index("has no USAGE on public_data") < code.index("GRANT SELECT")
    assert code.index("these relations do not exist yet") < code.index("GRANT SELECT")


def test_it_grants_select_on_exactly_the_declared_relation_and_no_schema_privilege():
    code = _code(SQL)
    assert re.findall(r"GRANT USAGE", code) == []  # USAGE on public_data came from 030
    start = code.index("GRANT SELECT ON")
    grant = code[start : code.index("TO dbt_runner;", start)]
    assert sorted(re.findall(r"public_data\.[a-z_0-9]+", grant)) == sorted(SELECT)
    assert re.findall(r"GRANT (?!SELECT ON)\w+", code) == []  # no other privilege is granted


def test_the_sql_is_tied_to_the_grants_file_in_every_place_it_names_a_relation():
    """The grant, the precondition list and the 'can read N of the declared' list are the declared relation(s) of select_by_migration '040'; the
    'not declared' list is those plus the public_data tables 030 grants, so no relation can be added in the SQL alone."""
    code = _code(SQL)
    names = sorted(t.split(".")[1] for t in SELECT)
    pairs = re.findall(r"\('public_data', '([a-z_0-9]+)'\)", code)
    thirty = sorted(t.split(".")[1] for t in GRANTS["select"] if t.startswith("public_data."))
    assert len(pairs) == 2 * len(names) + len(names) + len(thirty)
    assert sorted(pairs[: len(names)]) == names  # the precondition list
    assert sorted(pairs[len(names) : 2 * len(names)]) == names  # the declared count
    assert sorted(pairs[2 * len(names) :]) == sorted(names + thirty)  # the 'not declared' list
    assert f"declared int := {len(names)};" in code


def test_the_file_declares_only_public_data_in_this_migration_and_030s_keys_are_untouched():
    assert not (GRANTS.get("usage_by_migration") or {}).get("040")
    assert all(t.startswith("public_data.") for t in SELECT) and len(SELECT) == len(set(SELECT))
    assert "public_data" in GRANTS["usage"]  # the USAGE this migration relies on is 030's
    assert not any(t in GRANTS["select"] for t in SELECT)  # a relation is granted by exactly one migration
