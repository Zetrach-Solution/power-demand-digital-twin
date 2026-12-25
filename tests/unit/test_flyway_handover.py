"""db/flyway/handover_warehouse.sql and db/flyway/handover_pub.sql (decision 0064, slice 3 of #478): the scripts the operator runs once, as the superuser, before
Flyway's baseline. Read as text; nothing runs against a database.

What is held here: the schemas handed over are the ones the migrations create objects in, read from the files, and never proprietary, dbt_dev, dbt_prod or
exp_estimation, but for a schema pgdt_migrator creates in by a superuser's grant (GRANTED: one migration each, whose header writes the grant out); each script refuses to run outside one transaction, as a role that is not a superuser, or on the wrong server; the role has the attributes of
decision 0064 and no password; the four traps of issue #550 are handled (the views' reads before the move, the default privileges, dbt_runner and
pg_control_system(), proprietary); and every closing assertion the issue names is present.
"""

import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from dt.db.client import ESTIMATES_SCHEMA  # noqa: E402

FLYWAY = REPO / "db" / "flyway"
WAREHOUSE = (FLYWAY / "handover_warehouse.sql").read_text(encoding="utf-8")
PUB = (FLYWAY / "handover_pub.sql").read_text(encoding="utf-8")
NEVER = {"proprietary", "dbt_dev", "dbt_prod", "exp_estimation"}
# A schema pgdt_migrator creates in by a superuser's grant, not by the handover: the one migration that creates in it, whose header writes the grant out
# (validation was never handed over: migrate_082's header; the grant is the privileged lane's, db/flyway/privileged/migrate_202612250609)
GRANTED = {"validation": "migrate_202612181410_engine_calibration_reads.sql"}
# A schema handed over so that Flyway can drop what db/init made there (#1320's contract steps, #1608): the db/init file that defines it
CONTRACTED = {"digital_twin": "08_tables_digital_twin.sql"}
ROLE = "pgdt_migrator LOGIN NOSUPERUSER CREATEROLE NOCREATEDB NOREPLICATION NOBYPASSRLS"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _flat(sql):
    return " ".join(_code(sql).split())


def _schemas(sql):
    """The schemas a script hands over: the one setting every block reads."""
    m = re.findall(r"set_config\('pgdt\.handover_schemas', '([a-z_,]+)', true\)", _code(sql))
    assert len(m) == 1
    return m[0].split(",")


def _created_in(paths):
    """The schemas the files create objects in: CREATE (OR REPLACE) of a view, table, function, sequence, type or index; CREATE POLICY and CREATE TRIGGER on a
    relation; a table renamed in place. Statements in strings (EXECUTE format) count, comments do not."""
    pattern = re.compile(r"\bCREATE\s+(?:OR\s+REPLACE\s+)?(?:UNIQUE\s+)?(?:MATERIALIZED\s+VIEW|VIEW|TABLE|FUNCTION|PROCEDURE|SEQUENCE|TYPE"
                         r"|INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?\w+\s+ON|POLICY\s+\w+\s+ON|TRIGGER\s+\w+\s+.*?\s+ON)\s+(?:IF\s+NOT\s+EXISTS\s+)?([a-z_]+)\.", re.I)
    found = set()
    for p in paths:
        code = _code(p.read_text(encoding="utf-8"))
        found |= {m.group(1) for m in pattern.finditer(code)}
        found |= {m.group(1) for m in re.finditer(r"\bALTER\s+TABLE\s+([a-z_]+)\.\w+\s+RENAME\b", code)}
    return found - {"pg_temp"}                                                         # a session's temporary tables belong to no schema handed over


def test_the_warehouse_hands_over_exactly_the_schemas_the_migrations_from_060_on_create_objects_in():
    files = [p for p in (REPO / "db").glob("migrate_*.sql") if int(p.name.split("_")[1]) >= 60]
    assert files
    # the estimates schema is not written in the file (a retired name, docs/architecture/model.yaml `names`): it joins the list as the schema of the
    # run register that carries migrate_072's policy, which is where dt/db's ESTIMATES_SCHEMA names it
    assert set(_schemas(WAREHOUSE)) | {ESTIMATES_SCHEMA} | set(GRANTED) == _created_in(files) - NEVER | set(CONTRACTED)
    assert ESTIMATES_SCHEMA not in _schemas(WAREHOUSE)
    for schema, name in CONTRACTED.items():
        assert schema not in _created_in(files) and schema in _schemas(WAREHOUSE), schema
        assert _created_in([REPO / "db" / "init" / name]) == {schema}, name
        assert re.search(rf"(?m)^--   {schema}\s+the contract steps of #1320 drop db/init/{name}'s views", WAREHOUSE), schema
    assert not set(GRANTED) & (set(_schemas(WAREHOUSE)) | NEVER)
    for schema, name in GRANTED.items():
        assert schema not in _created_in([p for p in files if p.name != name]), schema   # no other migration creates in it
        header = (REPO / "db" / name).read_text(encoding="utf-8").split("\n\n")[0]
        assert f"--   GRANT CREATE ON SCHEMA {schema} TO pgdt_migrator;" in header, name
    m072 = _flat((REPO / "db" / "migrate_072_ci_ro_role.sql").read_text(encoding="utf-8"))
    assert f"CREATE POLICY p_run_pgdt_ci_ro_read ON {ESTIMATES_SCHEMA}.estimation_run" in m072
    flat = _flat(WAREHOUSE)
    assert "WHERE p.polname = 'p_run_pgdt_ci_ro_read' AND c.relname = 'estimation_run'), ''), true);" in flat
    assert "cardinality(string_to_array(current_setting('pgdt.handover_schemas'), ',')) <> 7" in flat        # stops if it was not found
    assert len(_schemas(WAREHOUSE)) == 6 and "staging and digital_twin; never proprietary" in flat           # with it, seven; the role's comment names them
    assert _created_in(files) & NEVER <= {"dbt_prod"}                                    # migrate_061 makes dbt_prod's schema, which is dbt's: never handed over
    header = WAREHOUSE.split("-- Never:")[0]
    for s in _schemas(WAREHOUSE):
        assert re.search(rf"(?m)^--   {s}\s{{2,}}\S", header), s                           # each one is named in the header, with its reason


def test_pub_hands_over_the_schemas_of_migrate_pub_001_which_hold_everything_the_pub_migrations_create():
    pub_001 = _code((REPO / "db" / "pub" / "migrate_pub_001_schemas_roles.sql").read_text(encoding="utf-8"))
    created = re.findall(r"CREATE SCHEMA IF NOT EXISTS (\w+)\s+AUTHORIZATION pub_owner;", pub_001)
    assert sorted(_schemas(PUB)) == sorted(created)
    # A schema a migration above the baseline creates is pub_owner's from the start (Flyway runs it after the handover), so it needs no handing over.
    files = sorted((REPO / "db" / "pub").glob("migrate_pub_*.sql"))
    later = {s for p in files if len(p.name.split("_")[2]) == 12 for s in re.findall(r"CREATE SCHEMA (\w+) AUTHORIZATION pub_owner;", _code(p.read_text(encoding="utf-8")))}
    assert "scenario" in later and not later & set(created)
    assert _created_in(files) <= set(created) | later


def test_the_excluded_schemas_are_never_targets():
    for sql in (WAREHOUSE, PUB):
        assert not set(_schemas(sql)) & NEVER
        code = _code(sql)
        # an owner is only ever changed inside the schemas of the setting: no statement names a schema of its own
        assert not re.search(r"ALTER\s+SCHEMA\s+(?!%I)", code)
        for name in NEVER:
            for m in re.finditer(rf"\b{name}\b", code):
                line = code[code.rfind("\n", 0, m.start()) + 1 : code.find("\n", m.start())]
                assert "OWNER TO" not in line and "GRANT" not in line, line
        assert "string_to_array(current_setting('pgdt.handover_schemas'), ',') && ARRAY['proprietary', 'dbt_dev', 'dbt_prod', 'exp_estimation']" in code


def test_each_script_refuses_outside_one_transaction_as_a_non_superuser_and_on_the_wrong_server():
    for sql, server in ((WAREHOUSE, "IF got IS DISTINCT FROM '7715257019992313899' THEN"), (PUB, "IF current_database() <> 'pgdt_pub' THEN")):
        code = _code(sql)
        first = code.index("DO $$")
        refusal = code[first : code.index("END $$;", first)]
        assert "IF now() = statement_timestamp() THEN" in refusal and "run it with psql -1" in refusal
        assert "SELECT rolsuper FROM pg_roles WHERE rolname = current_user" in refusal and server in refusal
        assert code.index("SET LOCAL lock_timeout = '10s';") > first
        assert "psql -1 -v ON_ERROR_STOP=1" in sql[: sql.index("\n\n")]                              # the header says how to run it
        assert not re.search(r"(?im)^\s*(BEGIN|COMMIT|ROLLBACK|START\s+TRANSACTION)\s*;", code)      # psql -1 is the transaction
        assert not re.search(r"(?m)^\s*\\", code)                                                    # no psql meta-command
        assert "Reversal" in sql and "DROP ROLE pgdt_migrator;" in sql


def test_the_role_has_decision_0064s_attributes_and_no_secret():
    for sql in (WAREHOUSE, PUB):
        flat = _flat(sql)
        assert f"CREATE ROLE {ROLE};" in flat and f"ALTER ROLE {ROLE};" in flat
        assert not re.search(r"\bPASSWORD\s+(?:'|E'|\$|NULL)|\bENCRYPTED\b", _code(sql), re.I)       # no secret, and none cleared either
        assert "NOT rolsuper AND rolcreaterole AND NOT rolcreatedb AND NOT rolreplication AND NOT rolbypassrls" in flat


def test_the_warehouse_grants_the_views_reads_before_the_move_and_never_proprietary():
    code = _code(WAREHOUSE)
    grant = code.index("EXECUTE format('GRANT SELECT ON %s TO pgdt_migrator', r);")
    move = code.index("EXECUTE format('ALTER SCHEMA %I OWNER TO pgdt_migrator', o.nspname);")
    assert grant < move
    block = code[code.rfind("DO $$", 0, grant) : grant]
    assert "pg_rewrite" in block and "pg_depend" in block and "'proprietary'" in block
    assert "these views read proprietary and cannot pass to pgdt_migrator" in code[:grant]
    assert "the views would lose these relations under their new owner" in code[grant:move]
    assert code.index("SECURITY DEFINER functions run as a superuser") < move


def test_a_rerun_grants_reads_only_for_the_views_a_superuser_still_owns():
    # #1608: the file is re-run after the baseline; the grant and its "would lose" check cover only the views about to move, so a view already moved,
    # or one dbt_runner owns, gains no read
    code = _code(WAREHOUSE)
    grant = code.index("EXECUTE format('GRANT SELECT ON %s TO pgdt_migrator', r);")
    lose = code.index("the views would lose these relations under their new owner")
    owner = "JOIN pg_class v ON v.oid = w.ev_class\n             JOIN pg_roles vo ON vo.oid = v.relowner AND vo.rolsuper"
    assert owner in code[code.rfind("FOR r IN", 0, grant):grant]
    assert " ".join(owner.split()) in " ".join(code[code.rfind("SELECT string_agg", 0, lose):lose].split())
    header = WAREHOUSE.split("\n\n")[0]
    assert "re-run, by the same route, whenever a schema" in header and "a re-run moves only what a superuser still owns" in header
    assert "Run once" not in header


def test_the_membership_rule_admits_only_the_admin_rows_of_the_roles_pgdt_migrator_created():
    # the exemption names exactly the roles the migrations above the baseline create (they run as pgdt_migrator), each only as the implicit
    # ADMIN-only row the bootstrap superuser grants: an ADMIN row on any other role (pg_execute_server_program, say) still stops the file
    baseline = int(re.search(r'(?m)^baselineVersion = "(\d+)"', (FLYWAY / "warehouse.toml").read_text(encoding="utf-8")).group(1))
    created = set()
    for p in (REPO / "db").glob("migrate_*.sql"):
        if int(p.name.split("_")[1]) > baseline:
            created |= set(re.findall(r"\bCREATE\s+ROLE\s+([a-z_]+)", _code(p.read_text(encoding="utf-8"))))
    flat = _flat(WAREHOUSE)
    m = re.search(r"WHERE m\.member = 'pgdt_migrator'::regrole AND m\.roleid NOT IN \('dbt_runner'::regrole, 'pgdt_ci_ro'::regrole\) "
                  r"AND NOT \(pg_get_userbyid\(m\.roleid\) IN \(([^)]*)\) "
                  r"AND m\.grantor = 10 AND m\.admin_option AND NOT m\.inherit_option AND NOT m\.set_option\);", flat)
    assert m, "the exemption is not limited to named roles, the bootstrap grantor and ADMIN alone"
    assert set(re.findall(r"'([a-z_]+)'", m.group(1))) == created
    assert {"pgdt_engine", "dbt_dev_runner", "pgdt_transform"} <= created and not created & {"pg_execute_server_program", "pg_write_server_files"}
    assert flat.count("m.admin_option AND NOT m.inherit_option AND NOT m.set_option") == 2   # pgdt_ci_ro's row and the exemption: no unrestricted one


def test_digital_twin_is_handed_over_for_its_two_views_alone():
    flat = _flat(WAREHOUSE)
    assert "WHERE n.nspname = 'digital_twin' AND NOT (c.relkind = 'v' AND c.relname IN ('v_latest_demand', 'v_station_summary')) AND c.relkind <> 'i'" in flat
    assert "digital_twin holds more than v_latest_demand and v_station_summary" in flat
    assert flat.index("digital_twin holds more than") < flat.index("CREATE ROLE pgdt_migrator")
    init = _code((REPO / "db" / "init" / CONTRACTED["digital_twin"]).read_text(encoding="utf-8"))
    assert set(re.findall(r"\bCREATE\s+OR\s+REPLACE\s+VIEW\s+digital_twin\.(\w+)", init)) == {"v_latest_demand", "v_station_summary"}
    assert len(re.findall(r"\bCREATE\b", init)) == 2
    runbook = (REPO / "RUNBOOK.md").read_text(encoding="utf-8").split("**Re-apply the handover.**")[1].split("\n\n")[0]
    assert "runs only after the Lead's approval of that re-run is recorded" in " ".join(runbook.split())


def test_the_warehouse_moves_every_kind_of_object_and_copies_the_default_privileges():
    flat = _flat(WAREHOUSE)
    for kind in ("WHEN 'v' THEN 'VIEW'", "WHEN 'm' THEN 'MATERIALIZED VIEW'", "WHEN 'S' THEN 'SEQUENCE'", "WHEN 'f' THEN 'FOREIGN TABLE' ELSE 'TABLE'",
                 "WHEN 'a' THEN 'AGGREGATE' WHEN 'p' THEN 'PROCEDURE' ELSE 'FUNCTION'", "EXECUTE format('ALTER TYPE %s OWNER TO pgdt_migrator', o.typ);"):
        assert kind in flat, kind
    assert "c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f')" in flat and "d.deptype = 'e'" in flat
    assert "ALTER DEFAULT PRIVILEGES FOR ROLE pgdt_migrator IN SCHEMA %I GRANT %s ON %s TO %s%s" in flat
    assert "FROM pg_default_acl d" in flat and "r.rolsuper" in flat


def test_the_warehouse_gives_what_migrate_073_and_075_need_and_pg_control_system():
    flat = _flat(WAREHOUSE)
    assert "GRANT dbt_runner TO pgdt_migrator WITH INHERIT FALSE, SET TRUE;" in flat
    assert "GRANT pgdt_ci_ro TO pgdt_migrator WITH ADMIN TRUE, INHERIT FALSE, SET FALSE;" in flat
    assert ("IF NOT has_function_privilege('pgdt_migrator', 'pg_control_system()', 'EXECUTE') THEN GRANT EXECUTE ON FUNCTION pg_control_system() TO pgdt_migrator;"
            in flat)
    assert "SET LOCAL ROLE dbt_runner" in (REPO / "db" / "migrate_073_dbt_c36_inputs.sql").read_text(encoding="utf-8")
    assert "ALTER ROLE pgdt_ci_ro" in (REPO / "db" / "migrate_075_ci_ro_connection_limit.sql").read_text(encoding="utf-8")


def test_the_warehouse_asserts_what_the_issue_names():
    code = _code(WAREHOUSE)
    tail = code[code.rindex("DO $$"):]
    for message in ("pgdt_migrator has the wrong attributes", "is not a member of dbt_runner WITH INHERIT FALSE, SET TRUE", "does not hold ADMIN on pgdt_ci_ro",
                    "pgdt_migrator is a member of other roles", "cannot call pg_control_system()",
                    "these schemas are still a superuser''s", "these relations are still a superuser''s", "these routines are still a superuser''s",
                    "these types are still a superuser''s", "no longer answers as", "shows none now",
                    "default privileges of the superuser that pgdt_migrator does not have",
                    "pgdt_migrator owns something in proprietary, dbt_dev, dbt_prod or exp_estimation", "pgdt_migrator has USAGE on proprietary"):
        assert message in tail, message
    assert "SET LOCAL ROLE pgdt_ci_ro;" in tail and "EXECUTE format('SELECT * FROM %s LIMIT 0', v.rel);" in tail


def test_pub_grants_pub_owner_instead_of_moving_owners_and_says_why():
    code = _code(PUB)
    flat = _flat(PUB)
    assert "GRANT pub_owner TO pgdt_migrator WITH INHERIT TRUE, SET TRUE;" in flat
    assert "GRANT CONNECT ON DATABASE pgdt_pub TO pgdt_migrator;" in flat
    # a migration that adds a schema or a login role (migrate_pub_202612152201) needs these two of the database owner
    assert "GRANT CREATE ON DATABASE pgdt_pub TO pub_owner;" in flat and "GRANT CONNECT ON DATABASE pgdt_pub TO pub_owner WITH GRANT OPTION;" in flat
    assert "OWNER TO pgdt_migrator" not in code                                        # nothing is given to the migration role itself
    assert "Why it grants pub_owner instead of moving owners." in PUB
    assert "dbt_runner" not in code


def test_pub_asserts_what_the_issue_names():
    code = _code(PUB)
    tail = code[code.rindex("DO $$"):]
    for message in ("pgdt_migrator has the wrong attributes", "is not a member of pub_owner WITH INHERIT TRUE, SET TRUE", "pgdt_migrator is a member of other roles",
                    "cannot connect to pgdt_pub", "these schemas are still a superuser''s", "these relations are still a superuser''s",
                    "these routines are still a superuser''s", "these types are still a superuser''s", "does not answer as",
                    "pgdt_migrator owns something already", "pgdt_pub holds a proprietary schema"):
        assert message in tail, message
