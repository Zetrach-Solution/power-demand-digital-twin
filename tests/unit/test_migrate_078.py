"""migrate_078 (the layer roles pgdt_ingest and pgdt_read hold the privileges of pgdt_platform and pgdt_ci_ro, which join them; decision 0065): what
needs no database.

The database side is not run here: applying the file on the warehouse of record proves it, and its closing block compares each login role's effective
privileges, policies and attributes with what they were at the start. These tests keep the committed file in the form Flyway and the rehearsal run,
keep the refusal, the lock timeout and the snapshot before any change, hold the memberships and the role attributes to decision 0065, hold every
replaced policy to the one it replaces, and keep the header's list of grants tied to the migrations that made them.
"""

import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

FILE = REPO / "db" / "migrate_078_layer_roles.sql"
SQL = FILE.read_text(encoding="utf-8")
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI (dbt/dbt_project.yml pinned_system_identifier)
WINDOWS_ID = "7652183840304943142"         # the retired Windows server: no new migration is pinned to it
LAYERS = {"pgdt_platform": "pgdt_ingest", "pgdt_ci_ro": "pgdt_read"}
POLICY = re.compile(r"^\s*CREATE POLICY (\w+) ON ([\w.]+)\s+FOR (\w+) TO (\w+)( USING \(true\))?( WITH CHECK \(true\))?;", re.M)


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _header():
    return SQL[: SQL.index("-- 0. the refusal")]


def _number(p):
    return int(re.match(r"migrate_(\d+)_", p.name).group(1))


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []


def test_no_other_file_claims_the_number_and_it_follows_077():
    numbers = [_number(p) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(78) == 1
    assert 77 in numbers


def test_the_committed_file_is_lf_and_has_no_placeholder():
    assert b"\r" not in FILE.read_bytes()
    assert "{" not in SQL and "}" not in SQL


def test_the_first_statement_refuses_any_server_but_the_warehouse_of_record_and_the_snapshot_comes_before_the_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and "RAISE EXCEPTION" in code[first : first + 700]
    assert RECORD_ID in code[first : first + 400] and WINDOWS_ID not in SQL
    lock = code.index("SET LOCAL lock_timeout = '10s';")
    preconditions = code.index("PostgreSQL 16 or later is needed")
    snapshot = code.index("CREATE TEMP TABLE m078_before_effective AS SELECT * FROM m078_effective;")
    first_change = code.index("CREATE ROLE")
    assert first < lock < preconditions < snapshot < first_change
    assert code.index("CREATE TEMP TABLE m078_before_policies") < first_change
    assert code.index("CREATE TEMP TABLE m078_before_attributes") < first_change
    assert "these login roles do not exist" in code[:first_change] and "so their policies cannot be replaced" in code[:first_change]


def test_the_layer_roles_are_nologin_and_their_login_roles_join_them_with_inherit():
    code = _code(SQL)
    for layer in LAYERS.values():
        assert f"CREATE ROLE {layer} NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;" in code
        assert f"COMMENT ON ROLE {layer} IS" in code
    for login, layer in LAYERS.items():
        assert f"GRANT {layer} TO {login} WITH INHERIT TRUE;" in code
    assert "ALTER ROLE" not in code                  # default_transaction_read_only, CONNECTION LIMIT and NOINHERIT stay on the login roles
    assert "pgdt_service_ro" not in code and "dbt_runner" not in code and "pgdt_transform" not in code and "pgdt_engine" not in code
    assert "pgdt_estimation" not in code


def test_the_move_reads_the_catalogue_grants_first_and_revokes_without_cascade():
    code = _code(SQL)
    move = code[code.index("FOR g IN SELECT * FROM m078_grants WHERE movable"):]
    for acl in ("aclexplode(n.nspacl)", "aclexplode(c.relacl)", "aclexplode(a.attacl)", "aclexplode(d.defaclacl)"):
        assert acl in code, acl
    assert "x.grantee <> n.nspowner" in code and "x.grantee <> c.relowner" in code                 # an owner's rights are not grants
    assert code.count("x.grantor = c.relowner AND pg_has_role(current_user, c.relowner, 'USAGE')") == 2
    grant = move.index("EXECUTE format('GRANT %s%s ON %s %s TO %I%s'")
    revoke = move.index("EXECUTE format('REVOKE %s%s ON %s %s FROM %I'")
    assert grant < revoke
    assert "CASCADE" not in code
    assert "d.defaclrole = to_regrole(current_user) AND NOT" in code                                  # its own default privileges, not a superuser's


def test_default_privileges_of_another_role_are_listed_for_the_operator_not_changed():
    code = _code(SQL)
    closing = code.index("owned, not granted, so they stay with the login role")
    assert "FOR ROLE" not in code[:closing]
    assert "ALTER DEFAULT PRIVILEGES FOR ROLE %I%s GRANT %s ON %s TO %I%s;" in code[closing:]
    assert "FROM m078_defaults WHERE NOT movable" in code[closing:] and "FROM m078_grants WHERE NOT movable" in code[closing:]


def test_the_assertions_compare_every_effective_privilege_policy_and_attribute_before_and_after():
    code = _code(SQL)
    for fn in ("has_schema_privilege(l.login", "has_table_privilege(l.login", "has_sequence_privilege(l.login", "has_column_privilege(l.login"):
        assert fn in code, fn
    for kept in ("effective", "policies", "attributes"):
        assert f"SELECT * FROM m078_before_{kept} EXCEPT SELECT * FROM m078_{kept}" in code, kept
        assert f"SELECT * FROM m078_{kept} EXCEPT SELECT * FROM m078_before_{kept}" in code, kept
    for message in ("effective privileges changed", "row-level policies that apply to a login role changed", "attributes changed",
                    "no inheriting membership", "still holds directly", "still name a login role", "no longer read-only by default"):
        assert message in code, message
    assert code.index("m078_before_effective EXCEPT") > code.index("CREATE POLICY")


def _policies(path):
    return {name: (table, cmd, role, using, check) for name, table, cmd, role, using, check in POLICY.findall(path.read_text(encoding="utf-8"))}


def test_each_policy_that_names_a_login_role_is_replaced_by_the_same_one_for_its_layer_role():
    old = {**_policies(REPO / "db" / "migrate_021_agent_row_policies.sql"), **_policies(REPO / "db" / "migrate_072_ci_ro_role.sql")}
    old = {name: p for name, p in old.items() if p[2] in LAYERS}
    assert len(old) == 7
    new = _policies(FILE)
    code = _code(SQL)
    for name, (table, cmd, role, using, check) in old.items():
        assert f"DROP POLICY IF EXISTS {name} ON {table};" in code, name
        replacement = name.replace(role, LAYERS[role])                    # p_run_pgdt_ci_ro_read -> p_run_pgdt_read_read
        assert new[replacement] == (table, cmd, LAYERS[role], using, check), name
    assert len(new) == 7 and all(p[2] in LAYERS.values() for p in new.values())


def test_the_header_names_every_migration_that_granted_to_the_two_login_roles():
    grant = re.compile(r"\bTO\s+(?:[\w.]+\s*,\s*)*(pgdt_platform|pgdt_ci_ro)\b")
    granted = sorted(f"{_number(p):03d}" for p in (REPO / "db").glob("migrate_*.sql")
                     if _number(p) < 78 and grant.search(_code(p.read_text(encoding="utf-8"))))
    assert {"018", "019", "021", "023", "026", "072"} <= set(granted)
    header = _header()
    for number in granted:
        assert re.search(rf"(?<!\d){number}(?!\d)", header), number


def test_the_temporary_objects_are_dropped_at_the_end():
    code = _code(SQL)
    made = re.findall(r"CREATE TEMP (TABLE|VIEW) (\w+)", code)
    tail = code[code.index("DROP TABLE m078_"):]
    for kind, name in made:
        assert re.search(rf"DROP {kind} [\w, ]*\b{name}\b", tail), name
