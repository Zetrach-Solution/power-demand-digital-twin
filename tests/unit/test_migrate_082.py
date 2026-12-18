"""migrate_082 (the grants migrate_078 could not move pass to the layer roles, so pgdt_platform and pgdt_ci_ro hold nothing directly; #559): what
needs no database.

The database side is not run here: the superuser's run on the warehouse of record proves it, and its closing block compares each role's effective
privileges with what they were at the start. These tests keep the file in the form Flyway and the superuser's psql -1 both run, keep it to
revocation and grant, keep the snapshot before any change, the superuser's strict ending and the non-superuser's notice, and keep the header's list
tied to the migrations that made the grants.
"""

import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402
from role_probes import LAYERS, OPS_RO  # noqa: E402

FILE = REPO / "db" / "migrate_082_layer_role_grants.sql"
SQL = FILE.read_text(encoding="utf-8")
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI (dbt/dbt_project.yml pinned_system_identifier)


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _header():
    return SQL[: SQL.index("-- 0. the refusal")]


def _number(p):
    return int(re.match(r"migrate_(\d+)_", p.name).group(1))


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []


def test_no_other_file_claims_the_number_and_it_follows_081():
    numbers = [_number(p) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(82) == 1
    assert 81 in numbers


def test_the_committed_file_is_lf_and_has_no_placeholder():
    assert b"\r" not in FILE.read_bytes()
    assert "{" not in SQL and "}" not in SQL


def test_the_roles_are_the_layers_the_checker_holds():
    code = _code(SQL)
    pairs = re.search(r"CREATE TEMP VIEW m082_logins \(login, layer\) AS VALUES (.*);", code).group(1)
    # the transform layer's are migrate_079's (#479); pgdt_ops_ro joined pgdt_read later, created with no grant of its own (migrate_202612181620)
    moved = {login: layer for login, layer in LAYERS.items() if layer != "pgdt_transform" and login != OPS_RO}
    assert dict(re.findall(r"\('(\w+)'::name, '(\w+)'::name\)", pairs)) == moved


def test_the_refusal_comes_first_then_one_transaction_and_the_snapshot_before_any_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and RECORD_ID in code[first : first + 400]
    lock = code.index("SET LOCAL lock_timeout = '10s';")
    one_txn = code.index("IF now() = statement_timestamp() THEN")
    snapshot = code.index("CREATE TEMP TABLE m082_before_effective AS SELECT * FROM m082_effective;")
    first_change = code.index("EXECUTE format('GRANT")
    assert first < lock < one_txn < snapshot < first_change
    assert "run it with psql -1" in code[one_txn : one_txn + 300]
    assert "psql -1 -v ON_ERROR_STOP=1 -f db/migrate_082_layer_role_grants.sql" in _header()


def test_it_is_revocation_and_grant_only_and_grants_to_the_layer_roles_alone():
    code = _code(SQL)
    for verb in ("CREATE ROLE", "ALTER ROLE", "DROP ROLE", "OWNER TO", "REASSIGN", "DROP OWNED", "POLICY", "SET ROLE", "SET LOCAL ROLE", "CASCADE"):
        assert verb not in code, verb
    assert not re.search(r"\bGRANT\s+pgdt_\w+\s+TO\b", code)                               # no membership is granted
    statements = re.findall(r"EXECUTE format\('(GRANT|REVOKE|ALTER DEFAULT PRIVILEGES)[^']*'", code)
    assert sorted(set(statements)) == ["ALTER DEFAULT PRIVILEGES", "GRANT", "REVOKE"]
    assert "TO %I%s', g.privilege, coalesce(' (' || g.columns || ')', ''), g.kind, g.object, g.layer," in code
    assert "g.privilege, g.objects, g.layer, CASE WHEN g.grantable" in code
    for role in ("pgdt_engine", "pgdt_estimation", "pgdt_transform", "dbt_runner", "pgdt_service_ro", "pgdt_migrator"):
        assert role not in code, role
    for undeclared in ("demo_student", "mcp_agent", "mcp_claude", "proprietary_ro"):                # their removal waits until 2026-12-21
        assert undeclared not in SQL, undeclared


def test_the_move_reads_the_catalogue_and_grants_before_it_revokes():
    code = _code(SQL)
    for acl in ("aclexplode(n.nspacl)", "aclexplode(c.relacl)", "aclexplode(a.attacl)", "aclexplode(d.defaclacl)"):
        assert acl in code, acl
    assert "x.grantee <> n.nspowner" in code and "x.grantee <> c.relowner" in code                 # an owner's rights are not grants
    assert code.count("x.grantor = c.relowner AND pg_has_role(current_user, c.relowner, 'USAGE')") == 2
    assert "x.grantor = n.nspowner AND pg_has_role(current_user, n.nspowner, 'USAGE')" in code
    move = code[code.index("FOR g IN SELECT * FROM m082_grants WHERE movable"):]
    grant = move.index("EXECUTE format('GRANT %s%s ON %s %s TO %I%s'")
    revoke = move.index("EXECUTE format('REVOKE %s%s ON %s %s FROM %I'")
    default_grant = move.index("EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE %I%s GRANT")
    default_revoke = move.index("EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE %I%s REVOKE")
    assert grant < default_grant < revoke < default_revoke
    assert move.count("WHERE movable ORDER BY") == 4


def test_a_default_privilege_of_another_creator_moves_only_for_a_superuser():
    # decision 0064: Flyway's run names no statement that needs a superuser; FOR ROLE runs for the running role's own entries, or as a superuser
    code = _code(SQL)
    assert ("d.defaclrole = to_regrole(current_user) OR (SELECT r.rolsuper FROM pg_roles r WHERE r.rolname = current_user) AS movable" in code)
    assert not re.search(r"FOR\s+ROLE\s+(?!%I)", code)


def test_the_assertions_compare_effective_privileges_and_are_strict_for_the_superuser():
    code = _code(SQL)
    for fn in ("has_schema_privilege(w.role", "has_table_privilege(w.role", "has_sequence_privilege(w.role", "has_column_privilege(w.role"):
        assert fn in code, fn
    assert "SELECT login AS role, login FROM m082_logins UNION ALL SELECT layer, login FROM m082_logins" in code
    assert "SELECT * FROM m082_before_effective WHERE role = login\n" in code
    assert "EXCEPT SELECT * FROM m082_effective WHERE role = login" in code
    assert "EXCEPT SELECT * FROM m082_before_effective WHERE role = login" in code
    assert "EXCEPT SELECT login, kind, object, priv FROM m082_before_effective WHERE role = login" in code     # a layer role gains nothing new
    assert "m.member <> to_regrole(l.login) AND (m.inherit_option OR m.set_option)" in code
    assert code.count("OR as_superuser;") == 2                                                             # as the superuser, nothing is left
    for message in ("effective privileges changed", "holds more than its login role held", "inherits or may SET to a layer role",
                    "still holds directly", "a default privilege still names a login role"):
        assert message in code, message
    assert code.index("CREATE TEMP TABLE m082_before_effective") < code.index("as_superuser boolean :=")


def test_a_run_that_cannot_move_everything_names_the_superuser_step_and_does_not_stop():
    code = _code(SQL)
    closing = code[code.index("SELECT format('%s grants (granted by %s)"):]
    assert "RAISE NOTICE" in closing and "RAISE EXCEPTION" not in closing[: closing.index("END $$;")]
    assert "DT_DB_SUPERUSER=1, psql -1 -v ON_ERROR_STOP=1 -f db/migrate_082_layer_role_grants.sql" in closing


def test_the_header_names_every_migration_that_left_a_grant_and_has_a_one_line_reversal():
    header = _header()
    for number in ("018", "072", "078"):
        assert re.search(rf"(?<!\d){number}(?!\d)", header), number
    for schema in ("validation", "raw_data", "release", "public_data", "exp_estimation"):
        assert schema in header, schema
    reversal = [line for line in header.splitlines() if line.startswith("-- Reversal")]
    assert len(reversal) == 1 and "pgdt_platform or pgdt_ci_ro" in reversal[0]


def test_the_temporary_objects_are_dropped_at_the_end():
    code = _code(SQL)
    made = re.findall(r"CREATE TEMP (TABLE|VIEW) (\w+)", code)
    tail = code[code.index("DROP TABLE m082_"):]
    for kind, name in made:
        assert re.search(rf"DROP {kind} [\w, ]*\b{name}\b", tail), name
