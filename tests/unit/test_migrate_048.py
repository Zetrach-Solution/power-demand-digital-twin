"""migrate_048 (dbt_runner reads the rows of the register, which has row-level security): what needs no database.

Rehearsed on a throwaway server with the role, the schemas, a row-secured register with three rows and migration 047 applied: the file applies and the role counts
three rows where it counted none before. Each of six planted changes stops it at its own assertion: no policy, a policy to PUBLIC, one that shows only some rows, FOR ALL,
a restrictive one, and a second policy that names the role; and a granted relation that is row-secured and has no policy fails the readable-rows check.
These tests keep that structure in the file and the policy declared in dbt/grants.yml, and add the check that was missing: a relation granted to dbt_runner that has row-level security needs a policy that names it.
"""

import pathlib
import re

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]

FILE = REPO / "db" / "migrate_048_dbt_register_rows.sql"
SQL = FILE.read_text(encoding="utf-8")
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
REGISTER = "lab_data.substation_master"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _granted():
    out = set(GRANTS.get("select", []))
    for rels in GRANTS.get("select_by_migration", {}).values():
        out |= set(rels)
    return out


def _all_sql():
    return {p: p.read_text(encoding="utf-8") for p in sorted((REPO / "db").rglob("*.sql"))}


def test_it_stops_if_the_policy_exists_and_never_replaces_one():
    code = _code(SQL)
    assert code.index("already exists; this migration never replaces a policy") < code.index("CREATE POLICY")
    assert "DROP POLICY" not in code.upper() and "OR REPLACE" not in code.upper()


def test_the_first_statement_refuses_any_server_but_the_development_one_and_the_preconditions_come_before_the_policy():
    code = _code(SQL)
    first = code.index("DO $$")
    assert "pg_control_system()" in code[first : first + 400] and "RAISE EXCEPTION" in code[first : first + 700]
    assert code[:first].strip() == ""
    policy = code.index("CREATE POLICY")
    assert code.index("the role dbt_runner does not exist") < policy
    assert code.index("migrate_047 has not been applied") < policy
    assert code.index("has no row-level security") < policy


def test_it_adds_one_select_policy_to_dbt_runner_and_nothing_else():
    code = _code(SQL)
    assert re.findall(r"CREATE POLICY (\w+) ON (\S+)\s+FOR (\w+) TO (\w+) USING \((\w+)\);", code) == [("p_sub_dbt_runner_read", REGISTER, "SELECT", "dbt_runner", "true")]
    assert len(re.findall(r"CREATE POLICY", code)) == 1
    assert GRANTS["policies_by_migration"]["048"] == {REGISTER: {"name": "p_sub_dbt_runner_read", "command": "SELECT", "using": "true", "reads": "047"}}   # the declaration says what the file does
    assert not re.search(r"\b(GRANT|REVOKE|ALTER|INSERT|UPDATE|DELETE|TRUNCATE)\b", code, re.I)         # no grant changes, no write, no other object touched


def test_the_assertions_check_the_policy_shape_and_that_the_rows_are_readable_not_only_granted():
    code = _code(SQL)
    assert "p.polcmd = 'r' AND p.polpermissive AND p.polwithcheck IS NULL" in code
    assert "= 'true'" in code
    assert "another policy names dbt_runner" in code
    assert "SET LOCAL ROLE dbt_runner" in code and "RESET ROLE" in code
    assert "reads no row of it" in code and "role_rows IS DISTINCT FROM owner_rows" in code
    for rel in ("lab_data.estimated_demand_fy2024", "lab_data.estimated_demand_fy2024_v5r", "canonical.station_features", "canonical.v_station_key_master"):
        assert rel in _granted() and f"'{rel}'" in code


def test_every_relation_granted_to_dbt_runner_that_has_row_level_security_has_a_policy_that_names_it():
    """Granted is not readable: a role that no policy names sees no rows of a row-secured table, without an error (migrate_021, migrate_048)."""
    sources = _all_sql()
    secured = set()
    for text in sources.values():
        for m in re.finditer(r"ALTER TABLE\s+(?:IF EXISTS\s+)?(?:ONLY\s+)?([a-z_][a-z0-9_]*\.[a-z_][a-z0-9_]*)\s+ENABLE ROW LEVEL SECURITY", text, re.I):
            secured.add(m.group(1).lower())
    named = set()
    for text in sources.values():
        for m in re.finditer(r"CREATE POLICY\s+\w+\s+ON\s+(\S+)\s+(?:AS\s+\w+\s+)?FOR\s+(?:SELECT|ALL)\s+TO\s+([\w, ]+?)\s+USING", _code(text), re.I | re.S):
            if "dbt_runner" in [r.strip() for r in m.group(2).split(",")]:
                named.add(m.group(1).lower())
    missing = sorted((_granted() & secured) - named)
    assert missing == [], f"granted to dbt_runner, row-secured, and no policy names the role: {missing}"
    assert REGISTER in _granted() & secured, "the register is the case this test exists for"
