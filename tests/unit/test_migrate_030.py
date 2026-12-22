"""migrate_030 (the dbt_dev schema and the dbt_runner role, IWA-123): what needs no database.

The database side is rehearsed on a throwaway container and recorded in the pull request: the file refuses on
a server whose identity is not pgdt-db's and writes nothing; applied there, the role can read exactly the
declared sources, is refused everywhere else, has a connection limit of 2, and each broken grant makes the
migration's own assertions stop it. These tests keep the committed file tied to what dbt/grants.yml says, and keep
the refusal first.
"""
import pathlib
import re

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]

FILE = REPO / "db" / "migrate_030_dbt_dev_schema_and_role.sql"
SQL = FILE.read_text(encoding="utf-8")
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))


def _code(sql):
    """The statements, without comments."""
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def test_the_first_statement_refuses_any_server_but_the_development_one_and_nothing_precedes_it():
    code = _code(SQL)
    first = code.index("DO $$")
    assert "pg_control_system()" in code[first:first + 400] and "RAISE EXCEPTION" in code[first:first + 700]
    assert code[:first].strip() == ""                       # no statement before the refusal
    assert code.index("CREATE ROLE") > first and code.index("CREATE SCHEMA") > first


def test_the_pinned_identity_is_the_windows_warehouses_where_it_was_applied():
    # Applied on the Windows warehouse before E13's cut-over; its ledger row came to the warehouse of record with the dump, so it never runs
    # there. An applied migration is not edited (its checksum is in the ledger), so it keeps that server's identity, not dbt's pin today.
    pin = str(yaml.safe_load((REPO / "dbt" / "dbt_project.yml").read_text(encoding="utf-8"))["vars"]["pinned_system_identifier"])
    assert "'7652183840304943142'" in SQL and f"'{pin}'" not in SQL


def test_it_sets_no_password_and_no_privilege_that_grants_yml_does_not_declare():
    code = _code(SQL)
    assert not re.search(r"\bPASSWORD\s+['\"]", code, re.I)  # a password is set outside the repository
    assert "SUPERUSER" in code and "NOSUPERUSER" in code and "CONNECTION LIMIT 2" in code
    grants = re.findall(r"GRANT\s+(.*?)\s+(?:ON|TO)\b", code, re.I | re.S)
    assert set(g.split()[0].upper() for g in grants) <= {"USAGE", "SELECT"}      # only USAGE and SELECT are ever granted
    sel = re.search(r"GRANT SELECT ON (.*?)\s+TO dbt_runner", code, re.S).group(1)
    assert sorted(x.strip() for x in sel.split(",")) == sorted(GRANTS["select"])
    use = re.search(r"GRANT USAGE ON SCHEMA (.*?) TO dbt_runner", code).group(1)
    assert sorted(x.strip() for x in use.split(",")) == sorted(GRANTS["usage"])


def test_the_no_access_schemas_are_asserted_and_none_is_granted():
    for s in GRANTS["no_access"]:
        assert f"'{s}'" in SQL
        assert not re.search(rf"GRANT[^;]*\b{s}\b", _code(SQL), re.I)


def _later_grants(grants):
    """Every table a LATER migration grants (usage_by_migration / select_by_migration), as one list."""
    return [rel for names in grants.get("select_by_migration", {}).values() for rel in names]


def _violations(grants):
    """What is wrong with a grants.yml: a declared or later-granted table that sits in a schema the role must not touch, and a later USAGE on
    such a schema. A later migration's grant is accepted only because it is checked here."""
    bad = []
    later_schemas = {s for names in grants.get("usage_by_migration", {}).values() for s in names}
    for rel in list(grants["select"]) + _later_grants(grants):
        schema = rel.split(".")[0]
        opened = (grants.get("no_access_opened_by_migration") or {}).get(schema)
        if rel.startswith(("validation.", "proprietary.", "raw_data.", "lab_data.")) and not (opened and rel in grants["select_by_migration"][opened]):
            bad.append(f"{rel}: granted from a schema the role must not touch")           # lab_data only by the migration that opens it, and only the relations it names
    for s in sorted(later_schemas & set(grants["no_access"])):
        if (grants.get("no_access_opened_by_migration") or {}).get(s) not in (grants.get("usage_by_migration") or {}):
            bad.append(f"{s}: a later migration grants USAGE on a schema the role must not touch")
    return bad


def test_no_declared_source_sits_in_a_schema_the_role_must_not_touch():
    """The migration grants SELECT on the declared sources only and asserts that nothing else is readable: check that no grant, in this
    migration's list or in a later one, reaches into a refused schema."""
    assert _violations(GRANTS) == []


def test_the_check_bites_a_later_grant_from_a_refused_schema():
    import copy
    g = copy.deepcopy(GRANTS)
    g["select_by_migration"]["034"].append("lab_data.pv1_accuracy")
    assert _violations(g)                                                  # a grant from a refused schema
    g = copy.deepcopy(GRANTS)
    name = "validation.a_table_in_a_refused_schema"
    g["select_by_migration"]["034"].append(name)
    assert any(name in v and "must not touch" in v for v in _violations(g))
    # a later USAGE on a refused schema is a violation too
    g = copy.deepcopy(GRANTS)
    g["usage_by_migration"]["035"] = ["proprietary"]
    assert any("proprietary" in v and "USAGE" in v for v in _violations(g))


def test_the_assertions_cover_attributes_schemas_relations_writes_creates_ownership_and_the_guards_question():
    for needle in ("rolsuper", "rolconnlimit", "rolpassword IS NOT NULL", "pg_auth_members",
                   "has_schema_privilege", "has_table_privilege", "can write outside dbt_dev",
                   "can create objects in schemas it does not own", "nspowner", "aclexplode",
                   "has_function_privilege('dbt_runner', 'pg_control_system()'"):
        assert needle in SQL, needle


def test_the_reversal_and_the_window_it_rides_are_stated():
    assert "DROP OWNED BY dbt_runner" in SQL and "DROP ROLE dbt_runner" in SQL
    assert "later write window, not D4" in SQL


def test_the_header_and_the_readme_say_inert_holds_from_outside_the_container_only():
    assert "from OUTSIDE the container" in SQL and "ONLY" in SQL and "docker exec" in SQL
    readme = (REPO / "dbt" / "README.md").read_text(encoding="utf-8")
    assert "from outside the container only" in readme and "D22 option f" in readme
