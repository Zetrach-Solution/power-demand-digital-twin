"""migrate_050 (what dbt_runner may read for the japan_land and mesh_grid models: public_data.admin_boundaries, canonical.japan_land, canonical.mesh_grid): what needs no database.

The database side was rehearsed on a throwaway server: the grant appears and the role reads the three relations, a relation of either schema added and not declared stops the migration,
a row-secured relation with no policy for the role stops it at the readable check, and a write grant or USAGE on validation stops it. These tests keep the committed file tied to
what dbt/grants.yml says, keep the refusal and the preconditions first, and pin the three relations.
"""

import pathlib
import re

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]

FILE = REPO / "db" / "migrate_050_dbt_land_and_grid.sql"
SQL = FILE.read_text(encoding="utf-8")
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
SELECT = GRANTS["select_by_migration"]["050"]
RELS = ["public_data.admin_boundaries", "canonical.japan_land", "canonical.mesh_grid"]


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def test_the_first_statement_refuses_any_server_but_the_development_one_and_the_preconditions_come_before_the_grant():
    code = _code(SQL)
    first = code.index("DO $$")
    assert "pg_control_system()" in code[first : first + 400] and "RAISE EXCEPTION" in code[first : first + 700]
    assert code[:first].strip() == ""
    grant = code.index("GRANT SELECT")
    assert code.index("the role dbt_runner does not exist") < grant
    assert code.index("lacks USAGE on public_data or canonical") < grant
    assert code.index("these relations do not exist yet") < grant


def test_it_grants_select_on_the_three_relations_and_no_schema_privilege():
    code = _code(SQL)
    assert SELECT == RELS
    assert re.findall(r"GRANT USAGE", code) == []                                          # USAGE on both schemas came from 030
    assert re.findall(r"GRANT (?!SELECT ON)\w+", code) == [] and len(re.findall(r"GRANT", code)) == 1
    start = code.index("GRANT SELECT ON")
    assert sorted(re.findall(r"[a-z_0-9]+\.[a-z_0-9]+", code[start : code.index("TO dbt_runner;", start)])) == sorted(RELS)
    assert "PUBLIC" not in code.split("-- 3. the assertions")[0]
    for key in ("usage_by_migration", "views_by_migration", "policies_by_migration"):
        assert "050" not in (GRANTS.get(key) or {})


def test_the_assertions_check_the_declared_relations_of_both_schemas_no_write_and_the_rows_as_the_role():
    code = _code(SQL)
    for schema in ("public_data", "canonical"):
        declared = sorted(set([t for t in GRANTS["select"] if t.startswith(schema + ".")] + [t for m, rels in GRANTS["select_by_migration"].items() if m <= "050" for t in rels if t.startswith(schema + ".")]
                              + ["canonical.substation_mesh"] * (schema == "canonical")))   # 049's grant, gone from grants.yml since migrate_202612242110 (#1998)
        block = code.split(f"n.nspname = '{schema}' AND c.relkind")[1].split("IF bad IS NOT NULL")[0]
        assert sorted(re.findall(rf"\('{schema}', '([a-z_0-9]+)'\)", block)) == sorted(t.split(".")[1] for t in declared), schema
    assert "SET LOCAL ROLE dbt_runner" in code and "RESET ROLE" in code and "reads no row of it" in code
    assert code.count("'public_data.admin_boundaries', 'canonical.japan_land', 'canonical.mesh_grid'") == 2           # the SELECT check and the readable loop name the same three
    assert "INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER" in code and "can create objects in public_data or canonical" in code
    assert "s NOT IN ('lab_data')" in code


