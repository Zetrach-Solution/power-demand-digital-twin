#!/usr/bin/env python3
"""Probe what each agent role can and cannot do, and leave nothing behind.

The roles are role_probes.LAYERS and role_probes.DIRECT_HOLDERS. pgdt_engine's probes are skipped, loudly, while it does not
exist, and so is a probe naming the grid or exp_estimation on a database without that schema (#842), and pgdt_engine's two probes of
the calibration step's reads while db/migrate_202612181300 is unapplied; a skip is never a pass.
One checker, two sides, one list of probes (governance/role_probes.py), so the two sides cannot come to assert different things:

  --container NAME  the superuser side. Each probe runs as the superuser inside BEGIN ... ROLLBACK, takes the role's identity with
                    SET ROLE, and attempts one thing. SET ROLE applies the role's privileges exactly as a login would, and the rollback
                    means a probe that succeeds still writes nothing. So the same check runs against a rehearsal container before the
                    migration is applied, and against the development database after. The container is required: no database is guessed.
  --agent           the agent's own session, run by the agent once the project lead has set up its login (RUNBOOK.md, "Per-role
                    database login"). Everything goes through dt.db, the way the agent's modules reach the database, on both routes:
                    psycopg (text) and the psql client (psql). It stops before touching the database when DT_DSN is not set (the
                    session would not be the role this check is about), or when DT_DSN carries a password (passwords live in
                    pgpass.conf, never in a DSN, a settings file or the repository); dt.db stops its first query without a psql client.

Two kinds of evidence on the superuser side:
  coverage   has_table_privilege over every table, and the catalogue's grants. Estimation reads everything in canonical, lab_data,
             public_data and validation, with nothing withheld (decision 0003), and no write privilege on any table outside
             exp_estimation except INSERT on the two run-registry logs (role_probes.APPENDS, migrate_019). No view in lab_data grants a
             write privilege to anyone but its owner (IWA-100, migrate_024): lab_data's default privileges give every new view the
             warehouse roles' table writes, so each migration that creates a view there must revoke them.
             Each login of role_probes.LAYERS inherits its layer role (decision 0065) and holds no direct privilege but DECLARED_DIRECT;
             every other login role is one of role_probes.DIRECT_HOLDERS.
  behaviour  real statements: each role's own probes from governance/role_probes.py,
             which the agent side runs too, and the two probes that need both roles.

If the roles of migrate_018 are missing, it stops at the first check and says so.
It does not skip: a checker that quietly narrows is worse than one that fails.

A probe expected to be refused passes only on "permission denied". Any other
error means the probe itself is broken, and that counts as a failure too.

Usage:  python governance/check_role_grants.py --container NAME
        python governance/check_role_grants.py --agent
Exit 0 when no check fails.
"""
import argparse
import os
import pathlib
import re
import subprocess
import sys

_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    if _R.parent == _R:
        raise RuntimeError("repository root not found above " + __file__)
    _R = _R.parent
sys.path.insert(0, str(_R))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from role_probes import (  # noqa: E402
    APPENDS,
    CALIB_PRESENT_SQL,
    DECLARED_DIRECT,
    DIRECT_GRANTS_SQL,
    DIRECT_HOLDERS,
    ENGINE,
    ENGINE_PRESENT_SQL,
    EST,
    EXP_PRESENT_SQL,
    GRID_PRESENT_SQL,
    LAYERS,
    PLAT,
    PROBE,
    PROPRIETARY_PRESENT_SQL,
    READS,
    needs_calib,
    needs_exp,
    needs_grid,
    stray_writes_sql,
)
from role_probes import PROBES as ROLE_PROBES

from dt import db as _db  # noqa: E402  values bound by _db.bind, names composed by _db.sql (psycopg.sql), never formatted into the SQL (#345)

# Decision 0003: estimation reads these four schemas, nothing withheld. A sealed
# set, if one is ruled, is withheld row by row, so it does not appear here.
READ_SCHEMAS = READS[EST]
SHORT = {EST: "estimation", PLAT: "platform", ENGINE: "engine"}

# Japanese text through both routes of the agent's session (IWA-84). CI and the superuser side only take the docker route, where a non-ASCII
# command always worked. On the DSN route psql's command line arrived in cp932 and every such query failed, and no gate walked that path.
JA = "\u914d\u5909"
JA_SQL = "SELECT '\u914d\u5909'::text;"

# 'N|tables': how many row-secured tables in the schemas bound to %s there are, and those with no SELECT policy for the current user. A grant
# without a policy shows a role no rows and raises no error (IWA-86). The agent's session cannot count what it cannot see, but it can read the
# catalogue: a row-secured table it reads must carry a policy for it, directly, through a role it belongs to, or for public.
UNPOLICED_SQL = """WITH rls AS (
        SELECT n.nspname AS s, c.relname AS t FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relrowsecurity AND c.relkind IN ('r','p') AND n.nspname::text = ANY(%s::text[]))
      SELECT count(*) || '|' || coalesce(string_agg(s || '.' || t, ' ' ORDER BY s, t)
               FILTER (WHERE NOT EXISTS (
                 SELECT 1 FROM pg_policies p, unnest(p.roles) r
                 WHERE p.schemaname = rls.s AND p.tablename = rls.t AND p.cmd IN ('SELECT', 'ALL')
                   AND CASE WHEN r = 'public' THEN true
                            ELSE pg_has_role(current_user, r, 'MEMBER') END)), '')
      FROM rls"""


def hidden_rows(run, role, schemas):
    """Row-secured tables in `schemas` where `role` sees fewer rows than the table holds.

    `run(sql)` executes as the superuser and returns (returncode, output). The
    superuser bypasses row-level security, so its count is the table's; the same
    count under SET ROLE is what the role sees. A grant without a policy shows a
    role no rows and raises no error, which is how estimation_run and
    substation_master read as empty to both roles on 2026-09-11 (IWA-86).
    Returns ([(table, visible, total), ...] for each mismatch, tables checked).
    """
    rc, out = run(_db.bind("""SELECT coalesce(string_agg(n.nspname||'.'||c.relname, ' '
                                              ORDER BY n.nspname, c.relname), '')
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relrowsecurity AND c.relkind IN ('r','p') AND n.nspname::text = ANY(%s::text[]);""", [list(schemas)]))
    tables = out.split() if rc == 0 else []
    bad = []
    for t in tables:
        rc1, total = run(_db.sql.SQL("SELECT count(*) FROM {};").format(_db.sql.Identifier(*t.split(".", 1))).as_string())
        rc2, seen = run(as_role(role, _db.sql.SQL("SELECT count(*) FROM {};").format(_db.sql.Identifier(*t.split(".", 1))).as_string()))
        if rc1 or rc2 or total != seen:
            bad.append((t, seen if rc2 == 0 else "error", total if rc1 == 0 else "error"))
    return bad, len(tables)


def layer_coverage(run, report):
    """Decision 0065 (db/migrate_078, 082): each login role of LAYERS inherits its layer role, and holds no privilege directly on a schema,
    relation, column or routine but its DECLARED_DIRECT. `run(sql)` runs as the superuser and returns (returncode, output); a missing role fails."""
    rc_direct, direct = run(DIRECT_GRANTS_SQL + ";")
    for role, layer in LAYERS.items():
        rc, out = run(f"SELECT pg_has_role('{role}', '{layer}', 'USAGE');")
        report(rc == 0 and out == "t", f"{role} inherits the privileges of its layer role {layer}", "" if rc == 0 and out == "t" else out[:160])
        mine = (o.split(":", 1)[1] for o in sorted(direct.splitlines()) if o.startswith(role + ":"))
        held = "; ".join(o for o in mine if o not in DECLARED_DIRECT.get(role, ())) if rc_direct == 0 else direct
        report(rc_direct == 0 and held == "", f"{role} holds no direct privilege: all of it comes through {layer}", held[:300])


def login_coverage(run, report):
    """False, the stop, when the roles of migrate_018 are missing, cannot log in or are superusers; else reports each login role of
    pg_authid in neither LAYERS nor DIRECT_HOLDERS (decision 0065) and returns True. `run(sql)` runs as the superuser."""
    rc, out = run(_db.bind("""SELECT string_agg(rolname||':login='||rolcanlogin||',super='||rolsuper||',password='||(rolpassword IS NOT NULL),
                      ' ' ORDER BY rolname) FROM pg_authid WHERE rolcanlogin OR rolname IN (%s,%s);""", [EST, PLAT]))
    if not report(rc == 0 and all(f" {r}:login=true,super=false" in f" {out}" for r in (EST, PLAT)),
                  "both roles exist, can log in, are not superusers", out or "no such roles"):
        return False
    other = [r for r in (o.split(":")[0] for o in out.split()) if r not in LAYERS and r not in DIRECT_HOLDERS]
    report(not other, "every login role is a layer member or a declared direct holder", " ".join(other))
    return True


def as_role(role, stmt):      # `stmt` taken as `role`: SET ROLE with the role composed as an identifier (#345)
    return _db.sql.SQL("SET ROLE {}; {}").format(_db.sql.Identifier(role), _db.sql.SQL(stmt)).as_string()


# Each role's own probes, taken as that role; then the two that need both roles.
PROBES = [(f"{SHORT[role]} {what}", expect, as_role(role, sql))
          for role in (EST, PLAT, ENGINE) for what, expect, sql in ROLE_PROBES[role]] + [
    ("platform sees a table estimation created", "ok",
     as_role(EST, "CREATE TABLE exp_estimation._probe(x int); RESET ROLE; ") + as_role(PLAT, "SELECT * FROM exp_estimation._probe;")),
    ("estimation sees a table platform created in public_data", "ok",
     as_role(PLAT, "CREATE TABLE public_data._probe(x int); RESET ROLE; ") + as_role(EST, "SELECT * FROM public_data._probe;")),
]


# the cross-role probes create tables too: the same per-process name as role_probes' (IWA-150)
PROBES = [(what, expect, sql if PROBE in sql else sql.replace("._probe", "." + PROBE)) for what, expect, sql in PROBES]


def dsn_has_password(dsn):
    """True when a key=value DSN has password=, or a URI carries user:password@."""
    return bool(re.search(r"(^|\s)password\s*=", dsn, re.I)
                or re.match(r"postgres(ql)?://[^/@]*:[^/@]*@", dsn, re.I))


def dsn_user(dsn):
    """The user a key=value DSN or a URI names, or None."""
    m = re.search(r"(?:^|\s)user\s*=\s*'?([^\s']+)", dsn)
    if m:
        return m.group(1)
    m = re.match(r"postgres(?:ql)?://([^:@/]+)@", dsn)
    return m.group(1) if m else None


def preflight(env=os.environ):
    """The agent side: the DSN's role, or stop with the reason. Touches nothing. A missing psql client is dt.db's to refuse: its psql route
    stops before it starts one, and the agent side's first query takes that route."""
    dsn = env.get("DT_DSN")
    if not dsn:
        sys.exit("[check_role_grants --agent] DT_DSN is not set, so this session is not an agent role. "
                 "Set it as RUNBOOK.md describes, then run this again.")
    if dsn_has_password(dsn):
        sys.exit("[check_role_grants --agent] DT_DSN carries a password. Remove it: the password belongs "
                 "in %APPDATA%\\postgresql\\pgpass.conf only.")
    user = dsn_user(dsn)
    if user not in ROLE_PROBES:
        sys.exit(f"[check_role_grants --agent] DT_DSN names user {user!r}; expected one of {sorted(ROLE_PROBES)}.")
    return user


def wrapped(sql):
    """The command line text of run(): the statement inside BEGIN ... ROLLBACK.

    It is closed by one semicolon whether or not it brought its own.
    """
    return f"BEGIN; {sql.strip().rstrip(';').rstrip()}; ROLLBACK;"


# What psql prints when dt.db moves a non-ASCII command to stdin: it runs that script with -1 (dt/db/client.py, _command_to_stdin), so
# wrapped()'s BEGIN and ROLLBACK nest inside psql's own transaction. Notices about the wrapping, never a result: run() drops them.
NESTED_TRANSACTION_NOTICES = ("WARNING:  there is already a transaction in progress", "WARNING:  there is no transaction in progress")


def run(sql):
    """One statement inside BEGIN ... ROLLBACK through dt.db's psql route: (returncode, stdout and stderr).

    -q keeps psql from echoing command tags; the filter catches any that still arrive, so that BEGIN and ROLLBACK never read as query results.
    """
    p = _db.psql(["-q", "-v", "ON_ERROR_STOP=1", "-tAc", wrapped(sql)], capture_output=True)
    out = (p.stdout + p.stderr).decode("utf-8", "replace")
    out = "\n".join(l for l in out.splitlines()
                    if l.strip() not in ("BEGIN", "ROLLBACK", "SET", "RESET") and l.strip() not in NESTED_TRANSACTION_NOTICES)
    return p.returncode, out.strip()


def reporter():
    """(report, fails): report(ok, what, detail) prints PASS or FAIL and returns ok; fails lists what failed."""
    fails = []

    def report(ok, what, detail=""):
        if not ok:
            fails.append(what)
        print(f"  {'PASS' if ok else 'FAIL'}  {what}" + (f"  - {detail}" if detail else ""))
        return ok
    return report, fails


DENIALS = ("permission denied", "must be owner of")   # the second: a statement only an owner may run (COMMENT ON)


def judge(report, what, expect, rc, out):
    """A probe's verdict: "ok" holds when it succeeded, "denied" only on a refusal of DENIALS."""
    last = out.splitlines()[-1][:160] if out else ""
    if expect == "ok":
        report(rc == 0, what, "" if rc == 0 else last)
    else:
        refused = any(d in out for d in DENIALS)
        report(rc != 0 and refused, what, "succeeded" if rc == 0 else ("" if refused else "wrong error: " + last))


def engine_absent(sql, present):
    """True for a probe that takes pgdt_engine's identity while the role does not exist yet (migrate_080 not applied): skipped, never passed."""
    return not present and as_role(ENGINE, "") in sql


def skip_reason(sql, grid_present, exp_present, engine_present=True, proprietary_present=True, calib_present=True):
    """Why a probe cannot run on this database, or None when it runs. Both sides print it as SKIP; a skipped probe is never a pass."""
    if needs_grid(sql) and not grid_present:
        return "the grid schema is not applied yet: migrate_026/027"
    if (needs_exp(sql) and not exp_present) or ("proprietary." in sql and not proprietary_present):
        return f"the schema {'exp_estimation' if needs_exp(sql) else 'proprietary'} does not exist on this database"
    if engine_absent(sql, engine_present):
        return f"the role {ENGINE} does not exist yet: migrate_080"
    if needs_calib(sql) and not calib_present:
        return "migrate_202612181300 is not applied yet: validation.v_tepco_truth_key does not exist, nor pgdt_engine's grants on TEPCO's truth"
    return None


def summary(fails):
    print(f"\n{'all passed' if not fails else f'{len(fails)} FAILED'}")
    return 1 if fails else 0


def agent_main():
    role = preflight()
    report, fails = reporter()

    print(f"=== {role}, route {_db.describe()['route']}")
    report(_db.describe()["route"] == "dsn", "dt.db uses the DSN, not docker exec")
    rc, via_psql = run("SELECT current_user;")          # first, so that dt.db stops here when there is no psql client
    via_psycopg = _db.text("SELECT current_user")
    report(via_psycopg == role, "psycopg route connects as the role", via_psycopg)
    report(rc == 0 and via_psql == role, "psql route connects as the role", via_psql[:160])
    try:
        got = _db.text(JA_SQL)
    except SystemExit as e:
        got = f"failed: {str(e.code)[:140]}"
    report(got == JA, "Japanese text in a query, through text()", "" if got == JA else got)
    rc, got = run(JA_SQL)
    report(rc == 0 and got == JA, "Japanese text in a query, through psql()", "" if got == JA else got[:160])
    checked, unpoliced = _db.text(UNPOLICED_SQL, params=[list(READS[role])]).split("|", 1)
    report(unpoliced == "", f"every row-secured table it reads ({checked}) has a policy for it",
           f"no SELECT policy for {role}: {unpoliced}" if unpoliced else "")
    if role == EST:
        stray = _db.text(stray_writes_sql(role))         # the same query the superuser side runs
        report(stray == "", "writes nothing outside exp_estimation but appending run registrations", stray[:300])
    grid_present = _db.text(GRID_PRESENT_SQL).strip() == "t"
    exp_present, proprietary_present, calib_present = (_db.text(q).strip() == "t" for q in (EXP_PRESENT_SQL, PROPRIETARY_PRESENT_SQL, CALIB_PRESENT_SQL))
    for what, expect, sql in ROLE_PROBES[role]:
        why = skip_reason(sql, grid_present, exp_present, proprietary_present=proprietary_present, calib_present=calib_present)
        if why:
            print(f"  SKIP  {what} ({why})")
            continue
        rc, out = run(sql)
        judge(report, what, expect, rc, out)
    return summary(fails)


def superuser_main(container):
    if os.environ.get("DT_DSN"):
        sys.exit("[check_role_grants] unset DT_DSN: the probes switch roles with SET ROLE, "
                 "which needs the superuser route.")
    os.environ["DT_DB_CONTAINER"] = container
    os.environ["DT_DB_SUPERUSER"] = "1"      # SET ROLE needs the superuser; dt/db logs the opt-in
    from dt.db import client as _client
    report, fails = reporter()

    print(f"=== roles on {container}")
    if not login_coverage(run, report):
        print(f"\n1 FAILED - the agent roles are not set up on {container}. Apply "
              "db/migrate_018_agent_roles.sql. Every check below would fail on the missing "
              "roles, so it stops here rather than print them.")
        return 1

    print("=== coverage (has_table_privilege over every table)")
    rc, out = run(_db.bind("""SELECT coalesce(string_agg(n.nspname||'.'||c.relname, ' ' ORDER BY 1), '')
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relkind IN ('r','p','v','m','f') AND n.nspname::text = ANY(%s::text[])
          AND NOT has_table_privilege(%s, c.oid, 'SELECT');""", [list(READ_SCHEMAS), EST]))
    denied = set(out.split()) if rc == 0 else None
    report(denied == set(), "estimation reads everything in " + ", ".join(READ_SCHEMAS)
           + ", nothing withheld (decision 0003)", "" if denied == set() else f"denied={sorted(denied or [])}")
    rc, out = run(stray_writes_sql(EST) + ";")
    report(rc == 0 and out == "", "estimation writes nothing outside exp_estimation but appends to "
           + " and ".join(APPENDS[EST]), out[:300])
    # IWA-100: default privileges cannot tell a view from a table, so each new lab_data
    # view arrives with the warehouse roles' INSERT, UPDATE and DELETE. A simple view is
    # writable, and its writes reach the base table with the owner's rights.
    rc, out = run("""SELECT coalesce(string_agg(DISTINCT c.relname || ':' || a.grantee::regrole::text, ' '), '')
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, aclexplode(c.relacl) a
        WHERE n.nspname = 'lab_data' AND c.relkind IN ('v', 'm') AND a.grantee <> c.relowner
          AND a.privilege_type IN ('INSERT', 'UPDATE', 'DELETE', 'TRUNCATE');""")
    report(rc == 0 and out == "", "no lab_data view grants a write privilege beyond its owner "
           "(IWA-100; a migration that creates a view must revoke them, as migrate_024 does)", out[:300])
    layer_coverage(run, report)

    rce, oute = run(ENGINE_PRESENT_SQL)
    engine_present = rce == 0 and oute.strip() == "t"

    print("=== row visibility (row-level security, IWA-86)")
    for role in (EST, PLAT, ENGINE):
        if role == ENGINE and not engine_present:
            print(f"  SKIP  {role} sees every row it reads (the role does not exist yet: migrate_080)")
            continue
        bad, n = hidden_rows(run, role, READS[role])
        report(not bad, f"{role} sees every row of the {n} row-secured table(s) it reads",
               "; ".join(f"{t}: {v} of {tot} rows visible" for t, v, tot in bad))

    print("=== behaviour (each probe inside BEGIN ... ROLLBACK)")
    rcg, outg = run(GRID_PRESENT_SQL)
    grid_present = rcg == 0 and outg.strip() == "t"
    exp_present, proprietary_present, calib_present = ((rc, out.strip()) == (0, "t")
                                                       for rc, out in map(run, (EXP_PRESENT_SQL, PROPRIETARY_PRESENT_SQL, CALIB_PRESENT_SQL)))
    for what, expect, sql in PROBES:
        why = skip_reason(sql, grid_present, exp_present, engine_present, proprietary_present, calib_present)
        if why:
            print(f"  SKIP  {what} ({why})")
            continue
        rc, out = run(sql)
        judge(report, what, expect, rc, out)
    rc, out = run("""SELECT string_agg(n.nspname||'.'||c.relname, ' ' ORDER BY 1)
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relkind IN ('r','p') AND n.nspname = 'validation';""")
    for t in out.split():
        rc2, out2 = run(as_role(EST, _db.sql.SQL("SELECT count(*) FROM (SELECT 1 FROM {} LIMIT 1) s;").format(_db.sql.Identifier(*t.split(".", 1))).as_string()))
        report(rc2 == 0, f"estimation reads {t}", "" if rc2 == 0 else out2.splitlines()[-1][:160])

    print("=== the default docker-exec session (dt/db without DT_DB_SUPERUSER)")

    def as_default(sql):
        """Run one statement on the route a session without DT_DSN and without the opt-in takes."""
        os.environ.pop("DT_DB_SUPERUSER", None)
        try:
            argv = _client._docker_argv(["-q", "-v", "ON_ERROR_STOP=1", "-tAc", sql])
        finally:
            os.environ["DT_DB_SUPERUSER"] = "1"
        pr = subprocess.run(argv, capture_output=True)
        return pr.returncode, (pr.stdout + pr.stderr).decode("utf-8", "replace").strip()

    rc, out = as_default("SELECT current_user || '|' || (SELECT rolsuper FROM pg_roles WHERE rolname = current_user)")
    report(rc == 0 and out == f"{_client.DEFAULT_USER}|false", "it connects as the default role, not a superuser",
           out[:160])
    for what, sql in (("it cannot create a table", "BEGIN; CREATE TABLE lab_data._default_probe(x int); ROLLBACK;"),
                      ("it cannot delete from lab_data.estimated_demand",
                       "BEGIN; DELETE FROM lab_data.estimated_demand WHERE false; ROLLBACK;")):
        rc, out = as_default(sql)
        report(rc != 0 and "permission denied" in out, what, out.splitlines()[0][:160] if out else "succeeded")
    rc, out = run("SELECT current_user;")
    report(rc == 0 and out == "postgres", "with DT_DB_SUPERUSER=1 it is the superuser (the opt-in works)", out[:160])
    return summary(fails)


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    side = ap.add_mutually_exclusive_group(required=True)
    side.add_argument("--container", help="the superuser side, on this database container")
    side.add_argument("--agent", action="store_true", help="the agent's own session, through its DT_DSN")
    a = ap.parse_args(argv)
    return agent_main() if a.agent else superuser_main(a.container)


if __name__ == "__main__":
    sys.exit(main())
