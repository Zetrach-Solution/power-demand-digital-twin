"""The governance checkers of slice 5 bind their values and compose their names (#345, slice 5 of docs/proposals/2026-12-15_db_client_psycopg.md, second part):
level 1 of the plan's proof.

For every statement converted, the text sent is compared with the text the old code built by interpolation, for the values the code passes in production. The
old builders are copied below from the code before the change (`old_...`). Where the text changes on purpose, the test names the change:

- a hand-joined list (schemas, login roles, appended tables) is one bound array: `IN ('a', 'b')` is `= ANY('{a,b}'::...[])`, `NOT IN (...)` is `<> ALL(...)`;
- a role or table name the checker puts into a statement is a quoted identifier: `SET ROLE "pgdt_estimation"`, `FROM "validation"."station_key_map"`.

Neither changes what the server reads: the names are lower case, so quoted and bare spell the same object, and an array holds the same set the list did. No
database: the checkers run against recording stand-ins.
"""

import ast
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import check_flow_sources as cfs  # noqa: E402
import check_role_grants as c  # noqa: E402
import golden  # noqa: E402
import migration_engine_reads as mer  # noqa: E402
import role_probes as rp  # noqa: E402

from dt.db import sql  # noqa: E402
from dt.db.client import ESTIMATES_SCHEMA as E  # noqa: E402  named once: the naming registry retires it

EST, PLAT, ENGINE = rp.EST, rp.PLAT, rp.ENGINE


def quoted(role):
    return f'"{role}"'


def array(items, cast):
    return "'{" + ",".join(items) + "}'::" + cast


# ── governance/check_contracts.py: the Kyushu spill rule, composed into three reads (identical text) ─────────────────────────────────
CC = (REPO / "governance" / "check_contracts.py").read_text(encoding="utf-8")
TREE = ast.parse(CC)

OLD_KY_SPILL = ("utility = 'KYUSHU' AND source_file IN ('jisseki_local00_line_2024_09.csv', "
                "'jisseki_local00_tr_2024_09.csv') AND ts >= '2024-01-01 00:00:00+09' AND ts < '2024-03-01 00:00:00+09'")
OLD_KY = f"CASE WHEN {OLD_KY_SPILL} THEN 2024 ELSE fiscal_year END"


def old_input_read(member, hold):
    parts = ["""WITH g AS MATERIALIZED (
                  SELECT utility, fiscal_year, equipment_id FROM public_data.flow_estimation_input GROUP BY 1, 2, 3)
                SELECT 'year'::text, utility, fiscal_year::text FROM g GROUP BY 2, 3"""]
    if member:
        parts += ["SELECT 'member', count(*)::text, NULL FROM g JOIN validation.flow_truth_membership m USING (utility, fiscal_year, equipment_id)",
                  f"""SELECT 'leak', count(*)::text, NULL FROM g JOIN validation.flow_truth_membership m USING (utility, fiscal_year, equipment_id)
                       WHERE EXISTS (SELECT 1 FROM public_data.flow_measured k WHERE k.utility = g.utility AND k.equipment_id = g.equipment_id
                                                     AND {OLD_KY} = g.fiscal_year)"""]
    if hold:
        parts += ["SELECT 'hold', count(*)::text, NULL FROM g JOIN public_data.flow_input_hold h USING (utility, fiscal_year, equipment_id)"]
    return "\n            UNION ALL ".join(parts)


OLD_LOADED = f"""WITH RECURSIVE p AS (
                    (SELECT utility, fiscal_year FROM public_data.flow_measured ORDER BY 1, 2 LIMIT 1)
                    UNION ALL
                    SELECT n.utility, n.fiscal_year FROM p CROSS JOIN LATERAL (
                      SELECT f.utility, f.fiscal_year FROM public_data.flow_measured f
                       WHERE (f.utility, f.fiscal_year) > (p.utility, p.fiscal_year) ORDER BY 1, 2 LIMIT 1) n)
                  SELECT p.utility, p.fiscal_year FROM p CROSS JOIN LATERAL (
                    SELECT 1 FROM public_data.flow_measured f WHERE f.utility = p.utility AND f.fiscal_year = p.fiscal_year
                       AND ({OLD_KY_SPILL}) IS NOT TRUE LIMIT 1) o
                  UNION
                  SELECT 'KYUSHU', 2024 WHERE EXISTS (SELECT 1 FROM public_data.flow_measured WHERE {OLD_KY_SPILL})"""

OLD_C33_FLAG = f"""
          WITH f AS (SELECT utility, {OLD_KY} AS fy, equipment_id FROM public_data.flow_measured
                      WHERE is_lt_truth GROUP BY 1, 2, 3)
          SELECT (SELECT count(*) FROM f WHERE NOT EXISTS (SELECT 1 FROM validation.flow_truth_membership m
                    WHERE m.utility = f.utility AND m.fiscal_year = f.fy AND m.equipment_id = f.equipment_id)),
                 (SELECT count(*) FROM validation.flow_truth_membership m WHERE NOT EXISTS
                    (SELECT 1 FROM f WHERE m.utility = f.utility AND m.fiscal_year = f.fy AND m.equipment_id = f.equipment_id))"""


def _contracts_ns():
    """The runner's fragments and _input_read, executed alone (the module runs its contracts on import)."""
    ns = {"_sql": sql}
    for node in TREE.body:
        names = {t.id for t in getattr(node, "targets", []) if isinstance(t, ast.Name)} | {getattr(node, "name", "")}
        if names & {"_KY_SPILL", "_KY", "_input_read"}:
            exec(compile(ast.Module([node], []), "check_contracts.py", "exec"), ns)
    return ns


def _rendered(expr, ns):
    return eval(compile(ast.Expression(expr), "check_contracts.py", "eval"), ns).as_string()


@pytest.mark.parametrize("member,hold", [(True, True), (True, False), (False, True), (False, False)])
def test_contracts_input_read_is_the_same_text(member, hold):
    assert _contracts_ns()["_input_read"](member, hold) == old_input_read(member, hold)


def test_contracts_loaded_years_and_c33_flag_read_are_the_same_text():
    ns = _contracts_ns()
    loaded = next(n.value for n in ast.walk(TREE) if isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "_loaded" for t in n.targets))
    assert _rendered(loaded, ns) == OLD_LOADED
    c33 = [n.args[0] for n in ast.walk(TREE) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "q" and n.args
           and isinstance(n.args[0], ast.Call) and getattr(n.args[0].func, "attr", "") == "format" and "WITH f AS" in ast.unparse(n.args[0])]
    assert len(c33) == 1 and _rendered(c33[0], ns) == OLD_C33_FLAG


# ── governance/check_flow_sources.py: the source id, utility and year (identical text) ──────────────────────────────────────────────
def old_flow_sources(u, fy):
    sid = f"tso_flow_{u.lower()}_fy{fy}"
    return [f"SELECT official_url FROM metadata.source_catalog WHERE source_id = '{sid}'",
            f"SELECT source_file, to_char(min(ts) AT TIME ZONE 'Asia/Tokyo', 'YYYY-MM-DD HH24:MI'), "
            f"to_char(max(ts) AT TIME ZONE 'Asia/Tokyo', 'YYYY-MM-DD HH24:MI'), "
            f"count(*) FROM public_data.flow_measured WHERE utility = '{u}' AND fiscal_year = {fy} "
            f"GROUP BY source_file ORDER BY source_file"]


def test_flow_sources_binds_each_declared_source_with_the_same_text():
    declared = cfs.load_declared()
    sent = []
    cfs.db_problems(declared, lambda q: sent.append(q) or [])
    assert declared["sources"] and sent == [t for s in declared["sources"] for t in old_flow_sources(s["utility"], s["fiscal_year"])]


# ── governance/golden.py: the run prefix (identical text) ───────────────────────────────────────────────────────────────────────────
def old_golden():
    return [f"""SELECT utility, count(*), count(DISTINCT station_id),
                        round(sum(demand_net_mw::numeric),2),
                        round(sum(demand_gross_mw::numeric),2),
                        round(sum(pv_mw::numeric),2)
                 FROM {E}.estimated_demand
                 WHERE fiscal_year=2024 AND run_id LIKE '{golden.RUN_PREFIX}%'
                 GROUP BY 1 ORDER BY 1""",
            f"""SELECT src, count(DISTINCT utility||':'||station_id)
                 FROM {E}.estimated_demand
                 WHERE fiscal_year=2024 AND run_id LIKE '{golden.RUN_PREFIX}%'
                 GROUP BY 1 ORDER BY 1"""]


class _Done(Exception):
    pass


def test_golden_binds_the_run_prefix_with_the_same_text(monkeypatch):
    sent = []

    def q(text):
        sent.append(text)
        if len(sent) == 2:
            raise _Done
        return []

    monkeypatch.setattr(golden, "q", q)
    with pytest.raises(_Done):
        golden.collect()
    assert sent == old_golden()


# ── governance/role_probes.py: the login roles and the appended tables, one bound array each (changed on purpose) ───────────────────
def test_direct_grants_bind_the_login_roles_as_one_array():
    old_list = "IN (" + ", ".join(f"'{r}'::regrole" for r in rp.LAYERS) + ")"
    new_list = "= ANY(" + array(rp.LAYERS, "regrole[]") + ")"
    assert rp.DIRECT_GRANTS_SQL.count(new_list) == 1
    tail = "WHERE x.grantee " + old_list + " AND x.grantee <> o.owner"
    assert rp.DIRECT_GRANTS_SQL.endswith(tail.replace(old_list, new_list))


def old_stray(role):
    allowed = ", ".join(f"'{t}'" for t in rp.APPENDS.get(role, ())) or "''"
    return f"""SELECT coalesce(string_agg(t || ':' || privs, ' ' ORDER BY t), '') FROM (
        SELECT n.nspname || '.' || c.relname AS t, concat_ws(',',
          CASE WHEN has_any_column_privilege('{role}', c.oid, 'INSERT')
                AND n.nspname || '.' || c.relname NOT IN ({allowed}) THEN 'INSERT' END,
          CASE WHEN has_any_column_privilege('{role}', c.oid, 'UPDATE') THEN 'UPDATE' END,
          CASE WHEN has_table_privilege('{role}', c.oid, 'DELETE') THEN 'DELETE' END,
          CASE WHEN has_table_privilege('{role}', c.oid, 'TRUNCATE') THEN 'TRUNCATE' END) AS privs
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relkind IN ('r','p','v','m','f')
          AND n.nspname NOT IN ('exp_estimation', 'pg_catalog', 'information_schema')) s
      WHERE privs <> ''"""


@pytest.mark.parametrize("role", [EST, PLAT, ENGINE])
def test_stray_writes_bind_the_role_and_the_appended_tables(role):
    allowed = ", ".join(f"'{t}'" for t in rp.APPENDS.get(role, ())) or "''"
    before = old_stray(role).replace(f"NOT IN ({allowed})", "<> ALL(" + array(rp.APPENDS.get(role, ()), "text[]") + ")")
    assert rp.stray_writes_sql(role) == before


# ── governance/check_role_grants.py: role and table names are identifiers, schema lists are arrays (changed on purpose) ────────────
def old_hidden_rows(role, schemas, t):
    inlist = "(" + ", ".join(f"'{s}'" for s in schemas) + ")"
    return [f"""SELECT coalesce(string_agg(n.nspname||'.'||c.relname, ' '
                                              ORDER BY n.nspname, c.relname), '')
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relrowsecurity AND c.relkind IN ('r','p') AND n.nspname IN {inlist};""",
            f"SELECT count(*) FROM {t};", f"SET ROLE {role}; SELECT count(*) FROM {t};"]


@pytest.mark.parametrize("role", [EST, PLAT, ENGINE])
def test_hidden_rows_bind_the_schemas_and_name_the_table_and_role_as_identifiers(role):
    t, named = f"{E}.estimation_run", f'"{E}"."estimation_run"'
    sent = []
    c.hidden_rows(lambda q: (sent.append(q), (0, t if "relrowsecurity" in q else "1"))[1], role, rp.READS[role])
    old = old_hidden_rows(role, rp.READS[role], t)
    inlist = "(" + ", ".join(f"'{s}'" for s in rp.READS[role]) + ")"
    assert sent[0] == old[0].replace(f"n.nspname IN {inlist}", "n.nspname::text = ANY(" + array(rp.READS[role], "text[]") + ")")
    assert sent[1] == old[1].replace(t, named)
    assert sent[2] == old[2].replace(t, named).replace(f"SET ROLE {role};", f"SET ROLE {quoted(role)};")


def test_login_coverage_binds_the_two_agent_roles_with_the_same_text():
    sent = []
    c.login_coverage(lambda q: (sent.append(q), (1, ""))[1], lambda ok, what, detail="": ok)
    assert sent == [f"""SELECT string_agg(rolname||':login='||rolcanlogin||',super='||rolsuper||',password='||(rolpassword IS NOT NULL),
                      ' ' ORDER BY rolname) FROM pg_authid WHERE rolcanlogin OR rolname IN ('{EST}','{PLAT}');"""]


def test_each_probe_takes_its_role_as_an_identifier_and_is_otherwise_the_same_text():
    short = {**c.SHORT, ENGINE: "engine", rp.PROJECTION: "projection", rp.OPS_RO: "ops_ro"}   # a role without a SHORT name: its own, without pgdt_
    roles = (EST, PLAT, ENGINE, rp.PROJECTION, rp.OPS_RO)
    old = [(f"{short[role]} {what}", expect, f"SET ROLE {role}; {q}") for role in roles for what, expect, q in rp.PROBES[role]]
    old += [("platform sees a table estimation created", "ok",
             f"SET ROLE {EST}; CREATE TABLE exp_estimation.{rp.PROBE}(x int); RESET ROLE; SET ROLE {PLAT}; SELECT * FROM exp_estimation.{rp.PROBE};"),
            ("estimation sees a table platform created in public_data", "ok",
             f"SET ROLE {PLAT}; CREATE TABLE public_data.{rp.PROBE}(x int); RESET ROLE; SET ROLE {EST}; SELECT * FROM public_data.{rp.PROBE};")]
    for role in roles:
        old = [(w, e, q.replace(f"SET ROLE {role};", f"SET ROLE {quoted(role)};")) for w, e, q in old]
    assert c.PROBES == old


def test_the_superuser_side_binds_its_coverage_read_and_names_each_validation_table(monkeypatch):
    """superuser_main against a recording run(): the coverage read and the per-table read of validation are the statements converted."""
    monkeypatch.delenv("DT_DSN", raising=False)
    monkeypatch.setenv("DT_DB_CONTAINER", "rehearsal")
    monkeypatch.setenv("DT_DB_SUPERUSER", "1")
    sent = []

    def run(q):
        sent.append(q)
        if "FROM pg_authid" in q:
            return 0, f"{EST}:login=true,super=false,password=false {PLAT}:login=true,super=false,password=false"
        if "relrowsecurity" in q:
            return 0, ""
        if "n.nspname = 'validation'" in q:
            return 0, "validation.station_key_map"
        if q.startswith(c.as_role(EST, "SELECT count(*) FROM (")) and '"validation".' in q:
            raise _Done
        return 0, "t"

    monkeypatch.setattr(c, "run", run)
    with pytest.raises(_Done):
        c.superuser_main("rehearsal")
    old_coverage = f"""SELECT coalesce(string_agg(n.nspname||'.'||c.relname, ' ' ORDER BY 1), '')
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relkind IN ('r','p','v','m','f') AND n.nspname IN {rp.READS[EST]}
          AND NOT has_table_privilege('{EST}', c.oid, 'SELECT');"""
    # the schemas were the tuple's Python repr, IN ('canonical', 'grid', ...); now one bound array
    assert old_coverage.replace(f" IN {rp.READS[EST]}", "::text = ANY(" + array(rp.READS[EST], "text[]") + ")") in sent
    t = "validation.station_key_map"
    assert sent[-1] == f"SET ROLE {EST}; SELECT count(*) FROM (SELECT 1 FROM {t} LIMIT 1) s;".replace(
        f"SET ROLE {EST};", f"SET ROLE {quoted(EST)};").replace(t, '"validation"."station_key_map"')


# ── governance/migration_engine_reads.py: the fingerprint (identical text) and the self-test table (an identifier) ──────────────────
def old_fingerprint(i, phase, body):
    body = body.strip().rstrip(";")
    return (f"SELECT '{phase}', {i}, count(*), "
            f"coalesce(sum(('x' || substr(md5(q::text), 1, 16))::bit(64)::bigint), 0) "
            f"FROM ({body}) q;")


@pytest.mark.parametrize("phase", ["before", "after"])
def test_the_rehearsals_fingerprint_is_the_same_text(phase):
    bodies = ["SELECT 1;", mer.PLANTED, "SELECT a, b FROM canonical.demand WHERE utility = 'TEPCO' AND x LIKE 'a%' ;  \n"]
    for i, body in enumerate(bodies):
        assert mer.fingerprint_sql(i, phase, body) == old_fingerprint(i, phase, body)


def test_the_self_test_table_is_an_identifier():
    name = mer.UNRELATED.split('"staging"."', 1)[1].split('"', 1)[0]
    before = f"CREATE TABLE staging.{name} (x int);INSERT INTO staging.{name} VALUES (1)"
    assert mer.UNRELATED == before.replace(f"staging.{name}", f'"staging"."{name}"')
