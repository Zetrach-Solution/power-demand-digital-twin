"""migrate_079 (the layer role pgdt_transform holds the privileges of dbt_runner, which joins it; decision 0065, V9 slice 4): what needs no database.

The database side is not run here: applying the file on the warehouse of record proves it, and its closing block compares dbt_runner's effective
privileges, policies and attributes with what they were at the start, then holds what it can read to dbt/grants.yml. These tests keep the committed file
in the form Flyway and the rehearsal run, keep the refusal, the lock timeout and the snapshot before any change, hold the membership and the role
attributes to decision 0065, and keep the file's declared lists equal to what dbt/grants.yml says, read here at test time (as test_migrate_073 does).
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "db"))
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402
import migration_txn  # noqa: E402

FILE = REPO / "db" / "migrate_079_transform_layer.sql"
SQL = FILE.read_text(encoding="utf-8")
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI (dbt/dbt_project.yml pinned_system_identifier)
WINDOWS_ID = "7652183840304943142"         # the retired Windows server: no new migration is pinned to it


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _header():
    return SQL[: SQL.index("-- 0. the refusal")]


def _number(p):
    return int(re.match(r"migrate_(\d+)_", p.name).group(1))


def _values(view):
    """The single-quoted names of the temporary VALUES view `view`, in the file's order."""
    code = _code(SQL)
    start = code.index(f"CREATE TEMP VIEW {view} ")
    return re.findall(r"[(]'([a-z_0-9.]+)'[)]", code[start : code.index(";", start)])


def _declared_select():
    """What grants.yml declares up to 079: the file is history, and a later migration (083) asserts its own grant."""
    return list(GRANTS["select"]) + [rel for m, rels in (GRANTS.get("select_by_migration") or {}).items() if m <= "079" for rel in rels]


def _declared_usage():
    return list(GRANTS["usage"]) + [s for m, names in (GRANTS.get("usage_by_migration") or {}).items() if m <= "079" for s in names]


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []
    assert migration_txn.plan(SQL) == "single"


def test_no_other_file_claims_the_number_and_it_follows_078():
    numbers = [_number(p) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(79) == 1 and 78 in numbers


def test_the_committed_file_is_lf_and_has_no_placeholder():
    assert b"\r" not in FILE.read_bytes()
    assert "{" not in SQL and "}" not in SQL


def test_grants_yml_names_the_layer_role_beside_the_login_role():
    assert GRANTS["role"] == "dbt_runner" and GRANTS["layer_role"] == "pgdt_transform"
    assert "Since migrate_079" in (REPO / "dbt" / "grants.yml").read_text(encoding="utf-8")


def test_the_first_statement_refuses_any_server_but_the_warehouse_of_record_and_the_snapshot_comes_before_the_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and "RAISE EXCEPTION" in code[first : first + 700]
    assert RECORD_ID in code[first : first + 400] and WINDOWS_ID not in SQL
    lock = code.index("SET LOCAL lock_timeout = '10s';")
    preconditions = code.index("PostgreSQL 16 or later is needed")
    snapshot = code.index("CREATE TEMP TABLE m079_before_effective AS SELECT * FROM m079_effective;")
    first_change = code.index("CREATE ROLE")
    assert first < lock < preconditions < snapshot < first_change
    assert code.index("CREATE TEMP TABLE m079_before_policies") < first_change
    assert code.index("CREATE TEMP TABLE m079_before_attributes") < first_change
    assert "the role dbt_runner does not exist" in code[:first_change] and "are not both owned by dbt_runner" in code[:first_change]


def test_the_layer_role_is_nologin_and_dbt_runner_is_its_only_member_with_inherit():
    code = _code(SQL)
    layer, login = GRANTS["layer_role"], GRANTS["role"]
    assert f"CREATE ROLE {layer} NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;" in code
    assert f"COMMENT ON ROLE {layer} IS" in code
    memberships = re.findall(r"^\s*GRANT (\w+) TO (\w+)\b(.*);", code, re.M)
    assert memberships == [(layer, login, " WITH INHERIT TRUE")]          # one membership, the login role's, and nobody else's
    assert "ALTER ROLE" not in code                                       # the login, CONNECTION LIMIT, NOINHERIT and statement_timeout stay on dbt_runner
    for other in ("pgdt_platform", "pgdt_ci_ro", "pgdt_ingest", "pgdt_read", "pgdt_engine", "pgdt_estimation", "pgdt_service_ro"):
        assert other not in code, other
    for message in ("pgdt_transform has a member other than dbt_runner", "dbt_runner is a member of a role other than pgdt_transform",
                    "no inheriting membership", "pgdt_transform has the wrong attributes"):
        assert message in code, message


def test_the_move_reads_the_catalogue_grants_to_the_layer_role_first_and_revokes_without_cascade():
    code = _code(SQL)
    move = code[code.index("FOR g IN SELECT * FROM m079_grants WHERE movable"):]
    for acl in ("aclexplode(n.nspacl)", "aclexplode(c.relacl)", "aclexplode(a.attacl)", "aclexplode(d.defaclacl)"):
        assert acl in code, acl
    assert "x.grantee <> n.nspowner" in code and "x.grantee <> c.relowner" in code                 # an owner's rights (dbt_dev, dbt_prod) are not grants
    assert code.count("x.grantor = c.relowner AND pg_has_role(current_user, c.relowner, 'USAGE')") == 2
    grant = move.index("EXECUTE format('GRANT %s%s ON %s %s TO pgdt_transform%s'")
    revoke = move.index("EXECUTE format('REVOKE %s%s ON %s %s FROM dbt_runner'")
    assert grant < revoke
    assert "CASCADE" not in code
    assert "FOR ROLE" not in code[: code.index("granted by a role % does not act for")]          # another role's default privileges are listed, not changed
    assert "DROP POLICY" not in code and "CREATE POLICY" not in code                               # migrate_048's policy stays on dbt_runner


def test_the_file_declares_exactly_what_grants_yml_declares():
    select = _values("m079_declared_select")
    assert select == _declared_select()                  # the same relations, in grants.yml's order: select, then select_by_migration by number
    assert len(select) == len(set(select))
    assert _values("m079_declared_usage") == _declared_usage()
    assert not set(_values("m079_declared_usage")) & {"validation", "proprietary"}


def test_the_assertions_hold_dbt_runner_to_grants_yml_and_compare_everything_before_and_after():
    code = _code(SQL)
    for fn in ("has_schema_privilege('dbt_runner'", "has_table_privilege('dbt_runner'", "has_sequence_privilege('dbt_runner'",
               "has_column_privilege('dbt_runner'"):
        assert fn in code, fn
    for kept in ("effective", "policies", "attributes"):
        assert f"SELECT * FROM m079_before_{kept} EXCEPT SELECT * FROM m079_{kept}" in code, kept
        assert f"SELECT * FROM m079_{kept} EXCEPT SELECT * FROM m079_before_{kept}" in code, kept
    for message in ("effective privileges changed", "row-level policies that apply to dbt_runner changed", "attributes changed",
                    "still holds directly", "cannot read relations grants.yml declares", "can read relations that grants.yml does not declare",
                    "cannot use schemas grants.yml declares", "can use schemas that grants.yml does not declare",
                    "a privilege on a schema it must not touch", "a privilege on relations in validation or proprietary",
                    "pgdt_transform can write", "pgdt_transform can create objects"):
        assert message in code, message
    assert "(VALUES ('validation'), ('proprietary'))" in code
    assert code.count("(VALUES ('dbt_runner'), ('pgdt_transform')) r(role)") == 4        # readable, usable, and the two no_access checks: both roles
    assert code.index("m079_before_effective EXCEPT") > code.index("GRANT pgdt_transform TO dbt_runner")


def test_the_header_names_every_migration_that_granted_to_dbt_runner():
    grant = re.compile(r"\bTO\s+(?:[\w.]+\s*,\s*)*dbt_runner\b")
    granted = sorted(f"{_number(p):03d}" for p in (REPO / "db").glob("migrate_*.sql")
                     if _number(p) < 79 and grant.search(_code(p.read_text(encoding="utf-8"))))
    assert {"030", "034", "040", "047", "048", "073"} <= set(granted)
    header = _header()
    for number in granted:
        assert re.search(rf"(?<!\d){number}(?!\d)", header), number
    later = {m for m in set(GRANTS.get("select_by_migration") or {}) | set(GRANTS.get("usage_by_migration") or {}) if m <= "079"}
    for number in later:                                                     # and every migration grants.yml keys a grant by
        assert re.search(rf"(?<!\d){number}(?!\d)", header), number


def test_the_temporary_objects_are_dropped_at_the_end():
    code = _code(SQL)
    made = re.findall(r"CREATE TEMP (TABLE|VIEW) (\w+)", code)
    tail = code[code.index("DROP TABLE m079_"):]
    for kind, name in made:
        assert re.search(rf"DROP {kind} [\w,\s]*\b{name}\b", tail), name
