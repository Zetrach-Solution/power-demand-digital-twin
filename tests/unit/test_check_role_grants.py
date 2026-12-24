"""Tests for the role checker (governance/check_role_grants.py): what its agent side refuses before it touches anything (IWA-74), and the
row-visibility checks of both sides (IWA-86).

The agent side refuses a session with no DT_DSN, a DSN with a password in it, and a DSN naming a role it does not know. The live probes need a
role that exists, so they run in the agent's own session, as RUNBOOK.md describes.

A grant without a row-level policy shows a role no rows and raises no error. On 2026-09-11 both agent roles read lab_data.estimation_run and
lab_data.substation_master as empty that way, while every grant check passed. The live proof, with rows in the tables and a dropped policy as
the negative control, is the rehearsal recorded on IWA-86.
"""
import pathlib
import re
import sys

import pytest
import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "governance"))
import check_role_grants as c  # noqa: E402
from role_probes import (  # noqa: E402
    CALIB_PRESENT_SQL,
    CI_RO,
    DECLARED_DIRECT,
    DIRECT_GRANTS_SQL,
    DIRECT_HOLDERS,
    DIRECT_READS,
    ENGINE,
    EST,
    EXP_PRESENT_SQL,
    GATES,
    GRID_PRESENT_SQL,
    LAYERS,
    OPS_RO,
    PLAT,
    PROJECTION,
    READS,
    VERIFY_RO,
    needs,
)

from dt.db import bind  # noqa: E402

KV = "host=localhost port=5432 dbname=lab_database user=pgdt_estimation"


@pytest.mark.parametrize("dsn", [
    KV + " password=secret", "password=x " + KV, KV + " PASSWORD = x",
    "postgresql://pgdt_estimation:secret@localhost:5432/lab_database",
    "postgres://u:p@h/db",
])
def test_a_password_in_the_dsn_is_found(dsn):
    assert c.dsn_has_password(dsn)


@pytest.mark.parametrize("dsn", [KV, "postgresql://pgdt_estimation@localhost:5432/lab_database"])
def test_a_dsn_without_a_password_passes(dsn):
    assert not c.dsn_has_password(dsn)


@pytest.mark.parametrize("dsn,user", [
    (KV, "pgdt_estimation"), ("user=pgdt_platform host=localhost", "pgdt_platform"),
    ("postgresql://pgdt_platform@localhost/lab_database", "pgdt_platform"), ("host=x", None),
])
def test_the_role_is_read_from_the_dsn(dsn, user):
    assert c.dsn_user(dsn) == user


def test_no_dsn_means_not_an_agent_role_and_is_refused():
    with pytest.raises(SystemExit):
        c.preflight(env={})


def test_a_password_in_the_dsn_is_refused_before_anything_connects():
    with pytest.raises(SystemExit) as e:
        c.preflight(env={"DT_DSN": KV + " password=secret"})
    assert "pgpass" in str(e.value.code)


def test_an_unknown_role_is_refused():
    with pytest.raises(SystemExit):
        c.preflight(env={"DT_DSN": "host=localhost user=postgres"})


def test_a_good_setup_names_its_role():
    assert c.preflight(env={"DT_DSN": KV}) == "pgdt_estimation"


def test_the_two_sides_are_one_choice_of_the_command_line():
    for argv in ([], ["--agent", "--container", "x"]):
        with pytest.raises(SystemExit):
            c.main(argv)


def test_the_japanese_query_is_the_text_it_expects():
    assert c.JA == "\u914d\u5909" and c.JA in c.JA_SQL and c.JA_SQL.endswith(";")


def test_estimation_probes_follow_decision_0003():
    # Estimation reads validation truth; writes outside exp_estimation stay
    # refused. A probe expecting a validation read to be
    # refused would contradict docs/decisions/0003-truth-for-analysis.md.
    probes = c.ROLE_PROBES["pgdt_estimation"]
    reads = [(e, sql) for _, e, sql in probes if sql.startswith("SELECT")]
    assert all(e == "ok" for e, sql in reads if "validation." in sql)
    assert any(e == "denied" and sql.startswith("DELETE FROM validation.") for _, e, sql in probes)


@pytest.mark.parametrize("expect,rc,out,ok", [
    ("ok", 0, "", True), ("ok", 1, "ERROR:  syntax error", False),
    ("denied", 1, "ERROR:  permission denied for table t", True), ("denied", 0, "", False),
    ("denied", 1, "ERROR:  relation does not exist", False), ("denied", 1, "", False),
    ("denied", 1, "ERROR:  must be owner of table estimated_demand", True),          # COMMENT ON by a role that does not own the table
    ("denied", 1, 'ERROR:  role "pgdt_engine" does not exist', False),
])
def test_a_probe_is_judged_by_its_expectation(expect, rc, out, ok):
    seen = []
    c.judge(lambda passed, what, detail="": seen.append(passed), "p", expect, rc, out)
    assert seen == [ok]


def test_the_engines_probes_take_its_identity_and_are_skipped_only_while_it_is_absent():
    engine = [(what, sql) for what, _, sql in c.PROBES if sql.startswith(c.as_role(ENGINE, ""))]
    assert len(engine) == len(c.ROLE_PROBES[ENGINE]) and all(what.startswith("engine ") for what, _ in engine)
    for _, sql in engine:
        assert c.skip_reason(sql, _present("engine")) == f"the role {ENGINE} does not exist yet: migrate_080" and not c.skip_reason(sql, _present())
    others = [sql for _, _, sql in c.PROBES if not sql.startswith(c.as_role(ENGINE, ""))]
    assert others and not any(needs("engine", sql) for sql in others)                    # the other roles' probes are never skipped for it
    assert list(GATES)[0] == "engine"                                                    # the missing role is named first, as the cause


def _fake_run(tables, total, visible):
    """A stand-in for the superuser's run(sql): a table list, then counts per table."""
    def run(sql):
        if "relrowsecurity" in sql:
            return 0, " ".join(tables)
        t = sql.rstrip(";").split(" FROM ")[-1].replace('"', "")      # the table is a quoted identifier (#345)
        return 0, str(visible[t] if sql.startswith("SET ROLE") else total[t])
    return run


def test_a_table_the_role_sees_empty_is_reported():
    run = _fake_run(["lab_data.estimation_run", "lab_data.substation_master"],
                    {"lab_data.estimation_run": 12, "lab_data.substation_master": 6378},
                    {"lab_data.estimation_run": 0, "lab_data.substation_master": 6378})
    bad, n = c.hidden_rows(run, EST, READS[EST])
    assert n == 2
    assert bad == [("lab_data.estimation_run", "0", "12")]


def test_every_row_visible_is_clean():
    run = _fake_run(["lab_data.estimation_run"], {"lab_data.estimation_run": 12},
                    {"lab_data.estimation_run": 12})
    assert c.hidden_rows(run, PLAT, READS[PLAT]) == ([], 1)


def test_a_count_that_errors_is_reported_not_skipped():
    def run(sql):
        if "relrowsecurity" in sql:
            return 0, "lab_data.estimation_run"
        return (1, "ERROR:  permission denied") if sql.startswith("SET ROLE") else (0, "12")
    bad, _ = c.hidden_rows(run, EST, READS[EST])
    assert bad == [("lab_data.estimation_run", "error", "12")]


def test_the_table_list_is_limited_to_the_schemas_the_role_reads():
    seen = []
    c.hidden_rows(lambda sql: (seen.append(sql), (0, ""))[1], EST, READS[EST])
    assert "relrowsecurity" in seen[0]
    assert "n.nspname::text = ANY('{" + ",".join(READS[EST]) + "}'::text[])" in seen[0]       # one bound array (#345)


def test_the_policy_query_accepts_membership_and_public_and_binds_its_schemas():
    sql = c.UNPOLICED_SQL
    assert "relrowsecurity" in sql
    assert "pg_has_role(current_user, r, 'MEMBER')" in sql
    assert "r = 'public'" in sql
    assert "p.cmd IN ('SELECT', 'ALL')" in sql
    assert sql.count("%s") == 1 and "ANY(%s::text[])" in sql          # the schemas are a bound value, never text put into the statement


def test_estimation_reads_the_four_schemas_of_decision_0003_and_the_grid_of_0019():
    assert set(READS[EST]) == {"canonical", "grid", "lab_data", "public_data", "validation"}


def test_the_superuser_check_reads_the_same_schemas():
    assert c.READ_SCHEMAS == READS[EST]


@pytest.mark.parametrize("sql", [GRID_PRESENT_SQL, "SELECT 1;", "SELECT 1 ;  \n"])
def test_the_statement_is_closed_before_rollback(sql):
    """A probe with no trailing semicolon (GRID_PRESENT_SQL) used to run as `... NOT NULL ROLLBACK;`.

    That is a syntax error, so the superuser side always read the grid as absent and skipped its probes.
    """
    text = c.wrapped(sql)
    assert text.startswith("BEGIN; ") and text.endswith("; ROLLBACK;")
    body = text[len("BEGIN; "):-len(" ROLLBACK;")]
    assert body.endswith(";") and not body.endswith(";;") and body.count(";") == 1


# ---- the layer roles (decision 0065, migrate_078) -------------------------------------------------------------------------------------


def test_each_login_role_has_the_layer_role_of_decision_0065():
    assert LAYERS == {PLAT: "pgdt_ingest", CI_RO: "pgdt_read", OPS_RO: "pgdt_read", VERIFY_RO: "pgdt_read", "dbt_runner": "pgdt_transform",
                      "dbt_dev_runner": "pgdt_transform"}
    assert EST not in LAYERS                                   # the research lane's role joins no layer role


def test_the_transform_logins_and_the_declared_direct_grant_are_the_ones_dbt_grants_yml_names():
    grants = yaml.safe_load((pathlib.Path(__file__).resolve().parents[2] / "dbt" / "grants.yml").read_text(encoding="utf-8"))
    assert {r for r, layer in LAYERS.items() if layer == grants["layer_role"]} == {grants["role"], grants["dev_role"]}
    assert DECLARED_DIRECT == {grants["dev_role"]: tuple(f"schema {s}" for s in grants["dev_schema_by_migration"].values()),
                               grants["role"]: tuple(f"schema {s}" for schemas in grants["reader_schemas_by_migration"].values() for s in schemas)}
    assert set(DECLARED_DIRECT) <= set(LAYERS)


def test_the_direct_grant_query_reads_schema_relation_column_and_routine_grants_of_the_login_roles_and_leaves_out_what_they_own():
    sql = bind(DIRECT_GRANTS_SQL, [list(LAYERS)])                       # the checker binds the logins it finds present
    for kind, owner, acl in (("schema", "nspowner", "nspacl"), ("relation", "relowner", "relacl"), ("column", "c.relowner", "a.attacl"),
                             ("routine", "proowner", "proacl")):
        assert re.search(rf"SELECT '{kind} ' \|\| .+, {owner}, {acl}\s", sql), kind
    roles = "'{" + ",".join(LAYERS) + "}'::regrole[]"                  # an unknown role is an error, never an empty answer; one bound array (#345)
    assert sql.count(f"x.grantee = ANY({roles})") == 1 and sql.count("aclexplode(") == 1
    assert sql.count("::regrole") == 2 and sql.count("{") == 1              # every login of LAYERS and no other: the grantees come from it
    assert "x.grantee <> o.owner" in sql                                # an owner's rights are not grants
    assert "string_agg(DISTINCT x.grantee::regrole::text || ':' || o.name, E'\\n')" in sql      # one per line: a routine's name has spaces


def _layer_run(member, direct, logins=tuple(LAYERS)):
    """A stand-in for the superuser's run(sql): pg_has_role answers from `member`, the direct-grant query of `logins` with `direct`."""
    def run(sql):
        if sql.startswith("SELECT pg_has_role"):
            return member[sql.split("'")[1]]
        assert sql == bind(DIRECT_GRANTS_SQL, [list(logins)]) + ";"
        return direct
    return run


def _cover(run, report, present=None):
    c.layer_coverage(run, report, present or {gate: True for gate in GATES})


def _report():
    seen = []
    return seen, (lambda ok, what, detail="": seen.append((ok, what, detail)) or ok)     # returns ok, as reporter()'s report does


MEMBERS = {role: (0, "t") for role in {**LAYERS, **DIRECT_READS}}
DEV = "dbt_dev_runner"


def test_a_login_role_with_its_layer_and_no_direct_grant_passes():
    seen, report = _report()
    _cover(_layer_run(MEMBERS, (0, "")), report)
    assert len(seen) == 13 and all(ok for ok, _, _ in seen)
    assert [what for _, what, _ in seen][4:] == [
        f"{OPS_RO} inherits the privileges of its layer role pgdt_read",
        f"{OPS_RO} holds no direct privilege: all of it comes through pgdt_read",
        f"{VERIFY_RO} inherits the privileges of its layer role pgdt_read",
        f"{VERIFY_RO} holds no direct privilege: all of it comes through pgdt_read",
        "dbt_runner inherits the privileges of its layer role pgdt_transform",
        "dbt_runner holds no direct privilege: all of it comes through pgdt_transform",
        f"{DEV} inherits the privileges of its layer role pgdt_transform",
        f"{DEV} holds no direct privilege: all of it comes through pgdt_transform",
        f"{PROJECTION} inherits the privileges of its layer role pgdt_read"]          # a direct holder: its own writes are not reported


def test_the_declared_direct_grant_of_the_dev_login_passes():
    seen, report = _report()
    _cover(_layer_run(MEMBERS, (0, f"{DEV}:schema dbt_dev")), report)
    assert len(seen) == 13 and all(ok for ok, _, _ in seen)


@pytest.mark.parametrize("grant", ["schema dbt_prod", "relation dbt_dev.some_model", "schema dbt_dev_other", "routine dbt_dev.f(integer)"])
def test_any_other_direct_grant_on_the_dev_login_fails_and_the_declared_one_is_not_named(grant):
    seen, report = _report()
    _cover(_layer_run(MEMBERS, (0, f"{DEV}:schema dbt_dev\n{DEV}:{grant}")), report)
    assert [(what, detail) for ok, what, detail in seen if not ok] == [
        (f"{DEV} holds no direct privilege: all of it comes through pgdt_transform", grant)]


def test_the_dev_logins_declared_grant_is_not_admitted_for_the_prod_login():
    seen, report = _report()
    _cover(_layer_run(MEMBERS, (0, "dbt_runner:schema dbt_dev")), report)
    assert [(what, detail) for ok, what, detail in seen if not ok] == [
        ("dbt_runner holds no direct privilege: all of it comes through pgdt_transform", "schema dbt_dev")]


def test_a_direct_grant_left_on_a_login_role_fails_and_is_named_for_that_role_only_whatever_the_object():
    seen, report = _report()
    _cover(_layer_run(MEMBERS,
                                (0, f"{CI_RO}:relation public_data.some_table\n{PLAT}:routine public_data.f(integer, text)\n"
                                    f"{CI_RO}:column metadata.raw_ingestion.status\n{CI_RO}:schema validation")), report)
    failed = [(what, detail) for ok, what, detail in seen if not ok]
    assert failed == [(f"{PLAT} holds no direct privilege: all of it comes through pgdt_ingest", "routine public_data.f(integer, text)"),
                      (f"{CI_RO} holds no direct privilege: all of it comes through pgdt_read",
                       "column metadata.raw_ingestion.status; relation public_data.some_table; schema validation")]


@pytest.mark.parametrize("answer", [(0, "f"), (1, 'ERROR:  role "pgdt_read" does not exist')])
def test_a_login_role_outside_its_layer_or_a_missing_layer_fails(answer):
    seen, report = _report()
    _cover(_layer_run({**MEMBERS, CI_RO: answer}, (0, "")), report)
    assert [what for ok, what, _ in seen if not ok] == [f"{CI_RO} inherits the privileges of its layer role pgdt_read"]


def test_a_direct_grant_query_that_errors_fails_for_every_login_role():
    seen, report = _report()
    _cover(_layer_run(MEMBERS, (1, 'ERROR:  role "dbt_dev_runner" does not exist')), report)
    assert [what for ok, what, _ in seen if not ok] == [f"{role} holds no direct privilege: all of it comes through {layer}"
                                                        for role, layer in LAYERS.items()]


def test_without_the_nightly_login_its_layer_rows_are_skipped_left_out_of_the_query_and_nothing_fails(capsys):
    """migrate_202612241900 is not applied (the development copy): the login is SKIP, by its gate, and the other logins are still checked."""
    seen, report = _report()
    others = {role: answer for role, answer in MEMBERS.items() if role != VERIFY_RO}       # pg_has_role on it would err: it is never asked
    _cover(_layer_run(others, (0, ""), logins=[r for r in LAYERS if r != VERIFY_RO]), report, _present("verify"))
    assert len(seen) == 11 and all(ok for ok, _, _ in seen) and not [what for _, what, _ in seen if what.startswith(VERIFY_RO)]
    assert f"  SKIP  {VERIFY_RO} inherits the privileges of its layer role pgdt_read and holds no direct privilege " \
           f"(the role {VERIFY_RO} does not exist yet: migrate_202612241900)" in capsys.readouterr().out.splitlines()
    seen, report = _report()
    assert c.login_coverage(_logins(*(r for r in LAYERS if r != VERIFY_RO), *DIRECT_HOLDERS), report) is True
    assert all(ok for ok, _, _ in seen)


def test_the_nightly_login_without_its_membership_fails():
    seen, report = _report()
    _cover(_layer_run({**MEMBERS, VERIFY_RO: (0, "f")}, (0, "")), report)
    assert [what for ok, what, _ in seen if not ok] == [f"{VERIFY_RO} inherits the privileges of its layer role pgdt_read"]


def test_only_a_gated_login_is_skipped_and_an_ungated_one_that_is_missing_still_fails():
    seen, report = _report()
    _cover(_layer_run({**MEMBERS, PLAT: (1, f'ERROR:  role "{PLAT}" does not exist')}, (0, ""), logins=[r for r in LAYERS if r not in (OPS_RO, VERIFY_RO)]), report,
           _present(*GATES))
    skipped = {role for role in {**LAYERS, **DIRECT_READS} if not any(what.startswith(role + " ") for _, what, _ in seen)}
    assert skipped == {OPS_RO, VERIFY_RO, PROJECTION}                                    # the logins a gate names, and no other
    assert [what for ok, what, _ in seen if not ok] == [f"{PLAT} inherits the privileges of its layer role pgdt_ingest"]


# ---- every login role of the cluster: a layer member or a declared direct holder (#479) -----------------------------------------------

STOP, EVERY = "both roles exist, can log in, are not superusers", "every login role is a layer member or a declared direct holder"


def _logins(*roles, rc=0):
    """A stand-in for run(sql) on the pg_authid query: each role a non-superuser login, as the query prints it."""
    def run(sql):
        assert "FROM pg_authid WHERE rolcanlogin OR rolname IN" in sql
        return rc, " ".join(f"{r}:login=true,super={str(r == 'postgres').lower()},password=true" for r in sorted(roles))
    return run


def test_the_layer_members_and_the_direct_holders_pass():
    seen, report = _report()
    assert c.login_coverage(_logins(*LAYERS, *DIRECT_HOLDERS), report) is True
    assert seen == [(True, STOP, seen[0][2]), (True, EVERY, "")]


@pytest.mark.parametrize("extra", [("pub_restored",), ("pgdt_old", "zz_by_hand")])
def test_an_unlisted_login_fails_and_is_named(extra):
    seen, report = _report()
    assert c.login_coverage(_logins(*LAYERS, *DIRECT_HOLDERS, *extra), report) is True      # reported, not a stop
    assert [(what, detail) for ok, what, detail in seen if not ok] == [(EVERY, " ".join(sorted(extra)))]


@pytest.mark.parametrize("run", [_logins(PLAT), _logins(EST, PLAT, rc=1),
                                 lambda sql: (0, f"{EST}:login=true,super=true,password=true {PLAT}:login=true,super=false")])
def test_missing_or_superuser_agent_roles_stop_before_the_login_check(run):
    seen, report = _report()
    assert c.login_coverage(run, report) is False
    assert [(ok, what) for ok, what, _ in seen] == [(False, STOP)]


# ---- the agent side as a role that does not read the grid, over a DSN (#559) --------------------------------------------------------


def test_the_grid_check_reads_only_the_catalogue():
    """to_regclass needs USAGE on the schema: as pgdt_engine it raised "permission denied for schema grid" and stopped the agent side."""
    sql = GRID_PRESENT_SQL
    assert "to_regclass" not in sql
    assert "pg_catalog.pg_class" in sql and "pg_catalog.pg_namespace" in sql
    assert "n.nspname = 'grid'" in sql and "'cell_500m'" in sql and "'crosswalk_substation'" in sql
    assert sql.startswith("SELECT count(*) = 2 ")


# ---- exp_estimation, absent on the ESI warehouse of record (#842) ---------------------------------------------------------------------

EXP_REASON = "the schema exp_estimation does not exist on this database"
EXP_PROBES = {"estimation creates, writes and drops a table in exp_estimation", "platform cannot create tables in exp_estimation",
              "platform sees a table estimation created"}


def _present(*absent):
    """skip_reason's `present`: every gate of role_probes.GATES finds its relations but those named."""
    return {gate: gate not in absent for gate in GATES}


def _skipped(probes, exp_present):
    return {what: c.skip_reason(sql, _present() if exp_present else _present("exp_estimation")) for what, _, sql in probes}


def test_without_exp_estimation_its_three_probes_are_skipped_and_say_why_on_the_superuser_side():
    reasons = _skipped(c.PROBES, exp_present=False)
    assert {what for what, why in reasons.items() if why} == EXP_PROBES          # and no other probe
    assert all(reasons[what] == EXP_REASON for what in EXP_PROBES)


@pytest.mark.parametrize("role,mine", [(EST, {"creates, writes and drops a table in exp_estimation"}),
                                       (PLAT, {"cannot create tables in exp_estimation"}), (ENGINE, set())])
def test_without_exp_estimation_the_agent_side_skips_its_own_probes_that_name_it_and_no_other(role, mine):
    reasons = _skipped(c.ROLE_PROBES[role], exp_present=False)
    assert {what for what, why in reasons.items() if why} == mine
    assert all(reasons[what] == EXP_REASON for what in mine)


def test_with_exp_estimation_every_probe_runs():
    assert not any(_skipped(c.PROBES, exp_present=True).values())
    for role in (EST, PLAT, ENGINE):
        assert not any(_skipped(c.ROLE_PROBES[role], exp_present=True).values())


def test_the_grid_and_engine_skips_are_unchanged():
    grid = [sql for _, _, sql in c.PROBES if "grid." in sql]
    assert grid and all(c.skip_reason(sql, _present("grid")) == "the grid schema is not applied yet: migrate_026/027" for sql in grid)
    engine = [sql for _, _, sql in c.PROBES if sql.startswith(c.as_role(ENGINE, ""))]
    assert all(c.skip_reason(sql, _present("engine")) == f"the role {ENGINE} does not exist yet: migrate_080" for sql in engine)


def test_the_projections_probes_alone_are_skipped_while_its_role_is_absent_and_named_as_projection():
    """migrate_202612181600 creates pgdt_projection: until then its probes are skipped through the gate, loudly, and no other probe is."""
    mine = {what for what, _, sql in c.PROBES if sql.startswith(c.as_role(PROJECTION, ""))}
    assert mine and all(what.startswith("projection ") for what in mine) and len(mine) == len(c.ROLE_PROBES[PROJECTION])
    reasons = {what: c.skip_reason(sql, _present("projection")) for what, _, sql in c.PROBES}
    assert {what for what, why in reasons.items() if why} == mine
    assert set(filter(None, reasons.values())) == {f"the role {PROJECTION} does not exist yet: migrate_202612181600"}
    assert not any(c.skip_reason(sql, _present()) for _, _, sql in c.ROLE_PROBES[PROJECTION])     # the agent side, its own session


def test_the_read_logins_probes_alone_are_skipped_while_its_role_is_absent_and_named_as_ops_ro():
    """migrate_202612181620 creates pgdt_ops_ro: until then its probes are skipped through the gate, loudly, and no other probe is."""
    mine = {what for what, _, sql in c.PROBES if sql.startswith(c.as_role(OPS_RO, ""))}
    assert mine and all(what.startswith("ops_ro ") for what in mine) and len(mine) == len(c.ROLE_PROBES[OPS_RO])
    reasons = {what: c.skip_reason(sql, _present("ops")) for what, _, sql in c.PROBES}
    assert {what for what, why in reasons.items() if why} == mine
    assert set(filter(None, reasons.values())) == {f"the role {OPS_RO} does not exist yet: migrate_202612181620"}


def test_the_nightly_logins_probes_alone_are_skipped_while_its_role_is_absent_and_named_as_verify_ro():
    """migrate_202612241900 creates pgdt_verify_ro: until then its probes are skipped through the gate, loudly, and no other probe is."""
    mine = {what for what, _, sql in c.PROBES if sql.startswith(c.as_role(VERIFY_RO, ""))}
    assert mine and all(what.startswith("verify_ro ") for what in mine) and len(mine) == len(c.ROLE_PROBES[VERIFY_RO])
    reasons = {what: c.skip_reason(sql, _present("verify")) for what, _, sql in c.PROBES}
    assert {what for what, why in reasons.items() if why} == mine
    assert set(filter(None, reasons.values())) == {f"the role {VERIFY_RO} does not exist yet: migrate_202612241900"}
    assert not any(c.skip_reason(sql, _present()) for _, _, sql in c.PROBES)


CALIB_REASON = ("migrate_202612181410 is not applied yet: validation.v_tepco_truth_key does not exist, "
                "nor pgdt_engine's grants on TEPCO's truth")
CALIB_PROBES = {"reads TEPCO's truth banks", "reads the TEPCO truth keys"}


def test_without_the_calibration_view_the_engines_two_reads_of_it_alone_are_skipped_and_name_the_migration():
    """pgdt_engine exists (migrate_080) but migrate_202612181410 is unapplied: its two 'ok' probes would FAIL, so they are skipped, loudly."""
    for probes, prefix in ((c.PROBES, "engine "), (c.ROLE_PROBES[ENGINE], "")):
        reasons = {what: c.skip_reason(sql, _present("calib")) for what, _, sql in probes}
        assert {what for what, why in reasons.items() if why} == {prefix + what for what in CALIB_PROBES}
        assert set(filter(None, reasons.values())) == {CALIB_REASON}
        assert not any(c.skip_reason(sql, _present()) for _, _, sql in probes)
    # the missing role is named first: it is the cause, and migrate_080 comes before migrate_202612181410
    engine = [sql for what, _, sql in c.PROBES if what in {"engine " + w for w in CALIB_PROBES}]
    assert len(engine) == 2
    assert all(c.skip_reason(sql, _present("calib", "engine")) == f"the role {ENGINE} does not exist yet: migrate_080"
               for sql in engine)


def test_the_calibration_check_reads_only_the_catalogue_for_the_view():
    sql = CALIB_PRESENT_SQL
    assert "to_regclass" not in sql and "information_schema" not in sql
    assert "n.nspname = 'validation'" in sql and "c.relname = 'v_tepco_truth_key'" in sql and "c.relkind = 'v'" in sql
    assert sql.startswith("SELECT count(*) = 1 ")
    assert set(re.findall(r"\b(\w+)\.\w+", sql.replace("n.nspname", "").replace("c.relname", "").replace("c.relkind", "")
                          .replace("c.relnamespace", "").replace("n.oid", ""))) == {"pg_catalog"}


def test_the_exp_estimation_check_reads_only_the_catalogue():
    sql = EXP_PRESENT_SQL
    assert "to_regnamespace" not in sql and "to_regclass" not in sql and "information_schema" not in sql
    assert "FROM pg_catalog.pg_namespace" in sql and "n.nspname = 'exp_estimation'" in sql
    assert sql.startswith("SELECT count(*) = 1 ")
    assert set(re.findall(r"\b(\w+)\.\w+", sql.replace("n.nspname", ""))) == {"pg_catalog"}


REGISTRY_REASON = GATES["registry"][2]
REGISTRY_PROBES = {"estimation cannot append a run registration (retired, decision 0082 point 2)",
                   "estimation cannot append a run input (retired, decision 0082 point 2)",
                   "engine cannot append a run registration (retired, decision 0082 point 2)", "platform cannot append a run registration"}


def test_until_migrate_202612242113_the_retired_appends_alone_are_skipped_and_name_it():
    """The grants stay until the release applies the migration: the three refusals would FAIL, so they, and platform's, are skipped, loudly."""
    reasons = {what: c.skip_reason(sql, _present("registry")) for what, _, sql in c.PROBES}
    assert {what for what, why in reasons.items() if why} == REGISTRY_PROBES
    assert set(filter(None, reasons.values())) == {REGISTRY_REASON} and "migrate_202612242113" in REGISTRY_REASON
    assert not any(c.skip_reason(sql, _present()) for _, _, sql in c.PROBES)
    assert c.skip_reason(next(sql for what, _, sql in c.PROBES if what.startswith("engine cannot append")),
                         _present("registry", "engine")) == f"the role {ENGINE} does not exist yet: migrate_080"


def test_the_stray_write_line_skips_only_the_inserts_a_closed_gate_names(capsys):
    stray = "lab_data.champion:INSERT lab_data.run_input:INSERT lab_data.run_registration:INSERT,DELETE"
    assert c.stray_line(stray, _present()) == stray                                       # the gate open: every write fails the line
    assert c.stray_line(stray, _present("registry")) == "lab_data.champion:INSERT lab_data.run_registration:DELETE"
    out = capsys.readouterr().out
    assert f"SKIP  lab_data.run_input:INSERT ({REGISTRY_REASON})" in out and f"SKIP  lab_data.run_registration:INSERT ({REGISTRY_REASON})" in out
    assert "champion" not in out and c.stray_line("", _present("registry")) == ""


def test_until_migrate_202612242114_the_two_sequence_probes_alone_are_skipped_and_name_it():
    """pgdt_ingest holds USAGE on every sequence until the release applies the migration: its two sequence probes would FAIL, so they are skipped."""
    why = GATES["ingest_sequences"][2]
    reasons = {what: c.skip_reason(sql, _present("ingest_sequences")) for what, _, sql in c.PROBES}
    assert {what for what, r in reasons.items() if r} == {"platform uses no sequence that none of its inserts draws from (decision 0065)",
                                                          "platform cannot draw an id of the retired run registration (decision 0082 point 2)"}
    assert set(filter(None, reasons.values())) == {why} and "migrate_202612242114" in why
    sql = GATES["ingest_sequences"][1]
    assert "to_regclass" not in sql and "information_schema" not in sql and "strpos(obj_description(c.oid, 'pg_class'), 'migrate_202612242114') > 0" in sql


def test_the_registry_check_reads_the_marker_from_the_catalogue_alone():
    sql = GATES["registry"][1]
    assert "to_regclass" not in sql and "information_schema" not in sql and sql.startswith("SELECT count(*) = 1 ")
    assert "n.nspname = 'lab_data'" in sql and "c.relname = 'run_registration'" in sql
    assert "strpos(obj_description(c.oid, 'pg_class'), 'migrate_202612242113') > 0" in sql      # the marker (test_migrate_202612242113)


def test_run_drops_the_notices_of_a_command_moved_to_stdin(monkeypatch):
    """A non-ASCII probe goes to psql on stdin with -1, so BEGIN and ROLLBACK nest; the two warnings are not the probe's answer."""
    import subprocess

    from dt import db

    def fake_psql(args, **kw):
        out = (c.JA + "\n").encode("utf-8")
        err = ("\n".join(c.NESTED_TRANSACTION_NOTICES) + "\n").encode("utf-8")
        return subprocess.CompletedProcess(args, 0, out, err)

    monkeypatch.setattr(db, "psql", fake_psql)
    assert c.run(c.JA_SQL) == (0, c.JA)


def test_run_keeps_an_error_the_probe_is_judged_by(monkeypatch):
    import subprocess

    from dt import db

    monkeypatch.setattr(db, "psql", lambda args, **kw: subprocess.CompletedProcess(args, 1, b"", b"ERROR:  permission denied for table x\n"))
    assert c.run("SELECT 1 FROM x;") == (1, "ERROR:  permission denied for table x")
