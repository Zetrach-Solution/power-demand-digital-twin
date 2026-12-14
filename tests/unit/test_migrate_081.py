"""migrate_081 (dbt's dev target logs in as dbt_dev_runner, which builds in dbt_dev; dbt_runner stays the prod target's login; #808): what needs no database.

The database side is not run here: applying the file on the warehouse of record proves it, and its closing block holds (a) to (e) of the issue. These
tests keep the committed file in the form Flyway and the rehearsal run, keep the refusal, the lock timeout, the preconditions and the snapshot before any
change, hold the role's attributes and its one membership, the move by a catalogue loop (never REASSIGN OWNED, nothing dropped), the policy swap and the
closing assertions (the membership filter is run by SQLite over catalogue rows, the creating role's implicit ADMIN membership among them), and keep what the file names equal to dbt/grants.yml and dbt/profiles.yml.
"""

import pathlib
import re
import sqlite3
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

FILE = REPO / "db" / "migrate_081_dbt_target_roles.sql"
SQL = FILE.read_text(encoding="utf-8")
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
PROFILE = yaml.safe_load((REPO / "dbt" / "profiles.yml").read_text(encoding="utf-8"))["pgdt"]["outputs"]
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI (dbt/dbt_project.yml pinned_system_identifier)
WINDOWS_ID = "7652183840304943142"         # the retired Windows server: no new migration is pinned to it
# the register whose policy the file swaps, read from the file itself (its first to_regclass), so this test names no retired schema
REGISTER = re.search(r"to_regclass\('([a-z_]+\.substation_master)'\)", SQL).group(1)
ASSERTIONS = "DECLARE\n  bad text;\n  before_n bigint;"    # the closing block's opening, as the code reads without comments


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _header():
    return SQL[: SQL.index("-- 0. the refusal")]


def _number(p):
    return int(re.match(r"migrate_(\d+)_", p.name).group(1))


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []


def test_no_other_file_claims_the_number_and_it_follows_080():
    numbers = [_number(p) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(81) == 1 and 80 in numbers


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
    snapshot = code.index("CREATE TEMP TABLE m081_before_outside AS SELECT * FROM m081_outside WHERE role = 'dbt_runner';")
    counted = code.index("INSERT INTO m081_counts VALUES ('before', n);")
    first_change = code.index("CREATE ROLE")
    assert first < lock < preconditions < snapshot < counted < first_change
    pre = code[:first_change]
    for message in ("the role dbt_runner does not exist", "the role pgdt_transform does not exist", "are not both owned by dbt_runner",
                    "cannot SET ROLE dbt_runner", "so its policies cannot be changed", f"p_sub_dbt_runner_read on {REGISTER} does not exist",
                    "objects outside dbt_dev depend on it"):
        assert message in pre, message


def test_the_stop_rule_reads_the_views_outside_dbt_dev_that_depend_on_it_and_nothing_is_dropped():
    code = _code(SQL)
    pre = code[: code.index("CREATE ROLE")]
    assert "pg_rewrite rw ON d.classid = 'pg_rewrite'::regclass" in pre and "rn.nspname = 'dbt_dev' AND vn.nspname <> 'dbt_dev'" in pre
    assert not re.search(r"\bDROP\s+(TABLE|VIEW|MATERIALIZED|SCHEMA|OWNED|ROLE|SEQUENCE|TYPE|FUNCTION|ROUTINE)\b",
                         code[: code.index("DROP TABLE m081_before_outside")])
    assert "REASSIGN OWNED" not in code and "CASCADE" not in code


def test_the_role_is_the_dev_targets_login_with_dbt_runners_attributes_and_one_inheriting_membership():
    code = _code(SQL)
    role, layer = GRANTS["dev_role"], GRANTS["layer_role"]
    assert role == PROFILE["dev"]["user"] == "dbt_dev_runner" and GRANTS["role"] == PROFILE["prod"]["user"] == "dbt_runner"
    assert f"CREATE ROLE {role} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT {GRANTS['connection_limit']};" in code
    assert f"ALTER ROLE {role} SET statement_timeout = '{GRANTS['statement_timeout']}';" in code
    assert "PASSWORD" not in code                                                            # the Lead sets it
    assert f"COMMENT ON ROLE {role} IS" in code and f"COMMENT ON ROLE {layer} IS" in code
    memberships = re.findall(r"^\s*GRANT (\w+) TO (\w+)\b(.*);", code, re.M)
    assert memberships == [(layer, role, " WITH INHERIT TRUE"), (role, "dbt_runner", " WITH INHERIT FALSE, SET TRUE")]
    assert "REVOKE dbt_dev_runner FROM dbt_runner;" in code and "EXECUTE format('REVOKE dbt_dev_runner FROM %I', current_user);" in code
    for message in ("dbt_dev_runner has the wrong attributes", "no inheriting membership: dbt_dev_runner in pgdt_transform",
                    "a membership other than the two logins in pgdt_transform", "dbt_dev_runner cannot connect to the database"):
        assert message in code, message
    # the two memberships of this file alone are gone before the assertions read the memberships
    assert code.index("REVOKE dbt_dev_runner FROM dbt_runner;") < code.index(ASSERTIONS)


MIGRATOR = "pgdt_migrator"                 # the running role on the warehouse (decision 0064), a non-superuser with CREATEROLE
BOOTSTRAP = 10                             # the bootstrap superuser's oid, the grantor of PostgreSQL 16's implicit ADMIN membership


def _bad_memberships(rows):
    """The closing block's membership filter, run by SQLite over rows of pg_auth_members (role names stand for oids, the grantor's 10 for oid 10)."""
    code = _code(SQL)
    head = "INTO bad FROM pg_auth_members m\n"
    start = code.index(head, code.index(ASSERTIONS)) + len(head)
    where = code[start : code.index(";", start)].replace("current_user", f"'{MIGRATOR}'")
    db = sqlite3.connect(":memory:")
    db.create_function("to_regrole", 1, lambda name: name, deterministic=True)
    db.execute("CREATE TABLE pg_auth_members (roleid, member, grantor, admin_option, inherit_option, set_option)")
    db.executemany("INSERT INTO pg_auth_members VALUES (?, ?, ?, ?, ?, ?)", rows)
    found = db.execute(f"SELECT m.member || ' in ' || m.roleid FROM pg_auth_members m {where} ORDER BY 1").fetchall()
    db.close()
    return [r[0] for r in found]


LAYER_ROWS = [("pgdt_transform", "dbt_runner", MIGRATOR, False, True, False),
              ("pgdt_transform", "dbt_dev_runner", MIGRATOR, False, True, False)]
IMPLICIT = ("dbt_dev_runner", MIGRATOR, BOOTSTRAP, True, False, False)   # CREATE ROLE by a non-superuser with CREATEROLE, PostgreSQL 16


def test_the_creating_roles_implicit_admin_membership_passes_the_membership_assertion():
    assert _bad_memberships(LAYER_ROWS + [IMPLICIT]) == []
    assert _bad_memberships(LAYER_ROWS) == []                              # a superuser that runs CREATE ROLE gets no such membership


def test_every_other_membership_in_dbt_dev_runner_or_of_the_two_logins_stops_the_file():
    others = {
        "another member": ("dbt_dev_runner", "dbt_runner", BOOTSTRAP, True, False, False),
        "another grantor": ("dbt_dev_runner", MIGRATOR, MIGRATOR, True, False, False),
        "no admin option": ("dbt_dev_runner", MIGRATOR, BOOTSTRAP, False, False, False),
        "SET left on": ("dbt_dev_runner", MIGRATOR, BOOTSTRAP, True, False, True),
        "INHERIT left on": ("dbt_dev_runner", MIGRATOR, BOOTSTRAP, True, True, False),
        "the step 4 grant left": ("dbt_dev_runner", MIGRATOR, MIGRATOR, False, False, True),
        "dbt_dev_runner in another role": ("pgdt_read", "dbt_dev_runner", BOOTSTRAP, False, True, False),
        "dbt_runner in another role": ("pgdt_ingest", "dbt_runner", BOOTSTRAP, False, True, False),
    }
    for case, row in others.items():
        assert _bad_memberships(LAYER_ROWS + [IMPLICIT, row]) == [f"{row[1]} in {row[0]}"], case


def test_the_objects_of_dbt_dev_move_by_a_catalogue_loop_as_their_owner_and_dbt_prod_is_not_touched():
    code = _code(SQL)
    move = code[code.index("SET LOCAL ROLE dbt_runner;\n  GRANT USAGE, CREATE ON SCHEMA dbt_dev TO dbt_dev_runner;"):]
    move = move[: move.index("END $$;")]
    for kind in ("'VIEW'", "'MATERIALIZED VIEW'", "'FOREIGN TABLE'", "'SEQUENCE'", "'TYPE'", "'TABLE'"):
        assert kind in move, kind
    assert "ALTER %s %I.%I OWNER TO dbt_dev_runner" in move and "ALTER ROUTINE %s OWNER TO dbt_dev_runner" in move
    assert "ALTER TYPE %I.%I OWNER TO dbt_dev_runner" in move
    assert move.count("n.nspname = 'dbt_dev'") == 3 and "dbt_prod" not in move
    assert "c.relowner = to_regrole('dbt_runner')" in move and "FOREACH o IN ARRAY objs LOOP" in move
    assert "ALTER SCHEMA" not in code                                                       # the schema stays dbt_runner's: the header says why
    assert "dbt_prod" not in re.sub(r"'[^']*'", "", code[code.index("CREATE ROLE"):code.index(ASSERTIONS)])   # no statement names dbt_prod
    revoke = code[code.index("SET LOCAL ROLE dbt_dev_runner;\n  SELECT coalesce(array_agg(DISTINCT"):]
    assert "REVOKE ALL ON %s %I.%I FROM dbt_runner" in revoke and "REVOKE ALL ON ROUTINE %s FROM dbt_runner" in revoke


def test_the_policy_swap_is_the_one_grants_yml_declares():
    code = _code(SQL)
    declared = GRANTS["policies_by_migration"]["081"]
    assert list(declared) == [REGISTER]
    p = declared[REGISTER]
    assert p == {"name": "p_sub_pgdt_transform_read", "to": GRANTS["layer_role"], "command": "SELECT", "using": "true",
                 "drops": GRANTS["policies_by_migration"]["048"][REGISTER]["name"]}
    create = f"CREATE POLICY {p['name']} ON {REGISTER} FOR {p['command']} TO {p['to']} USING ({p['using']});"
    drop = f"DROP POLICY {p['drops']} ON {REGISTER};"
    assert re.findall(r"CREATE POLICY [^;]*;", code) == [create] and re.findall(r"DROP POLICY [^;]*;", code) == [drop]
    assert code.index(create) < code.index(drop)
    assert code.index("INSERT INTO m081_counts VALUES ('before', n);") < code.index(create)            # dbt_runner counted before the swap
    assert code.index(drop) < code.index("INSERT INTO m081_counts VALUES ('dbt_dev_runner', n);")
    assert "the policy p_sub_pgdt_transform_read is missing" in code and "still name a login role" in code


def test_grants_yml_names_the_dev_role_and_its_schema_and_keeps_every_older_key():
    assert GRANTS["role"] == "dbt_runner" and GRANTS["dev_role"] == "dbt_dev_runner" and GRANTS["layer_role"] == "pgdt_transform"
    assert GRANTS["owns_schema"] == PROFILE["dev"]["schema"] == "dbt_dev"                   # migrate_030's key, unchanged: the schema stays dbt_runner's
    assert GRANTS["owns_schema_by_migration"] == {"061": PROFILE["prod"]["schema"]}
    assert GRANTS["dev_schema_by_migration"] == {"081": PROFILE["dev"]["schema"]}
    assert "048" in GRANTS["policies_by_migration"]                                          # migrate_048's declaration stays as its test reads it
    text = (REPO / "dbt" / "grants.yml").read_text(encoding="utf-8")
    assert "Since migrate_081" in text and "Since migrate_079" in text


def test_the_closing_block_holds_a_to_e():
    code = _code(SQL)
    tail = code[code.index(ASSERTIONS):]
    for message in ("dbt_runner''s effective privileges outside dbt_dev changed",                        # (a)
                    "dbt_dev_runner does not read what dbt_runner reads",                                 # (b)
                    "dbt_dev_runner cannot use or create in dbt_dev", "dbt_dev_runner can create objects in",
                    "dbt_dev_runner can write outside dbt_dev", "dbt_dev_runner holds a privilege on the schema dbt_prod",
                    "dbt_dev_runner holds a privilege on relations in dbt_prod",                          # (c)
                    "dbt_runner still owns in dbt_dev", "dbt_runner holds a privilege on objects in dbt_dev",  # (d)
                    f"{REGISTER}: dbt_runner counted"):                                    # (e)
        assert message in tail, message
    assert "SELECT * FROM m081_before_outside EXCEPT SELECT * FROM m081_outside WHERE role = 'dbt_runner'" in tail
    assert "SELECT * FROM m081_outside WHERE role = 'dbt_runner' EXCEPT SELECT * FROM m081_before_outside" in tail
    assert tail.count("nsp <> 'dbt_prod'") == 4                                                          # (b) compares outside dbt_prod too
    counts = code[code.index("DROP POLICY"):code.index("REVOKE dbt_dev_runner FROM dbt_runner;")]
    assert counts.index("SET LOCAL ROLE dbt_runner;") < counts.index("SET LOCAL ROLE dbt_dev_runner;")
    assert counts.count(f"SELECT count(*) INTO n FROM {REGISTER};") == 2


def test_the_header_carries_the_reversal_the_lock_note_and_why_the_schema_stays():
    header = _header()
    assert "Reversal" in header and "REASSIGN OWNED BY dbt_dev_runner TO dbt_runner" in header and "DROP ROLE dbt_dev_runner" in header
    assert f"CREATE POLICY p_sub_dbt_runner_read ON {REGISTER} FOR SELECT TO dbt_runner USING (true)" in header
    assert "10 s" in header and "no dbt run" in header and "Flyway runs it in one transaction" in header
    assert "CREATE on the" in header and "ALTER SCHEMA dbt_dev OWNER TO dbt_dev_runner" in header


def test_the_temporary_objects_are_dropped_at_the_end():
    code = _code(SQL)
    made = re.findall(r"CREATE TEMP (TABLE|VIEW) (\w+)", code)
    tail = code[code.index("DROP TABLE m081_"):]
    for kind, name in made:
        assert re.search(rf"DROP {kind} [\w,\s]*\b{name}\b", tail), name
