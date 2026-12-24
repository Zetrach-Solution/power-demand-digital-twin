"""migrate_049 (what dbt_runner may read of canonical for the mesh models: canonical.substation_mesh): what needs no database.

The database side is rehearsed on a throwaway server and recorded in the pull request: the grant appears, the role reads the table, a table added to canonical and not declared stops the
migration, and a row-secured table with no policy for the role stops it at the readable check. These tests keep the committed file tied to what dbt/grants.yml says, keep the refusal and the preconditions
first, and pin the one relation.
"""

import pathlib
import re

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]

FILE = REPO / "db" / "migrate_049_dbt_substation_mesh.sql"
SQL = FILE.read_text(encoding="utf-8")
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
REL = "canonical.substation_mesh"
# The one relation this file granted, which grants.yml no longer lists, and the migration that dropped it (#1998): the file is history and still names it.
DROPPED_LATER = {REL: "202612242110"}
SELECT = GRANTS["select_by_migration"].get("049", []) + list(DROPPED_LATER)


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def test_the_first_statement_refuses_any_server_but_the_development_one_and_the_preconditions_come_before_the_grant():
    code = _code(SQL)
    first = code.index("DO $$")
    assert "pg_control_system()" in code[first : first + 400] and "RAISE EXCEPTION" in code[first : first + 700]
    assert code[:first].strip() == ""
    grant = code.index("GRANT SELECT")
    assert code.index("the role dbt_runner does not exist") < grant
    assert code.index("has no USAGE on canonical") < grant
    assert code.index("does not exist yet") < grant


def test_it_grants_select_on_the_one_relation_and_no_schema_privilege():
    code = _code(SQL)
    assert SELECT == [REL]
    assert re.findall(r"GRANT USAGE", code) == []                                          # USAGE on canonical came from 030
    assert re.findall(r"GRANT (?!SELECT ON)\w+", code) == [] and len(re.findall(r"GRANT", code)) == 1
    start = code.index("GRANT SELECT ON")
    assert re.findall(r"[a-z_0-9]+\.[a-z_0-9]+", code[start : code.index("TO dbt_runner;", start)]) == [REL]
    assert "PUBLIC" not in code.split("-- 3. the assertions")[0]                          # and nothing to PUBLIC
    assert not (GRANTS.get("usage_by_migration") or {}).get("049") and "049" not in (GRANTS.get("views_by_migration") or {}) and "049" not in (GRANTS.get("policies_by_migration") or {})


def test_the_assertions_check_the_declared_relations_of_canonical_no_write_and_the_rows_as_the_role():
    code = _code(SQL)
    declared = sorted(set([t for t in GRANTS["select"] if t.startswith("canonical.")] + [t for m, rels in GRANTS["select_by_migration"].items() if m <= "049" for t in rels if t.startswith("canonical.")]
                          + list(DROPPED_LATER)))
    for rel, mig in DROPPED_LATER.items():
        assert any((REPO / "db").glob(f"migrate_{mig}_*.sql")), mig
        assert rel not in [t for rels in GRANTS["select_by_migration"].values() for t in rels], rel   # gone from grants.yml
    assert REL in declared
    pairs = re.findall(r"\('canonical', '([a-z_0-9]+)'\)", code)
    assert sorted(pairs) == sorted(t.split(".")[1] for t in declared)                      # the 'not declared' list is every canonical relation grants.yml grants, this one included
    assert "SET LOCAL ROLE dbt_runner" in code and "RESET ROLE" in code and "reads no row of it" in code      # readable, not only granted (migrate_048's lesson)
    assert "INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER" in code and "can create objects in canonical" in code
    assert "s NOT IN ('lab_data')" in code                                                 # the schema 047 opened by name is left out of the no-USAGE check, and only that one


