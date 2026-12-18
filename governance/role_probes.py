"""What each agent role may and may not do, stated once.

governance/check_role_grants.py reads this list from opposite sides:

    --container NAME  the superuser side: SET ROLE, before and after
                      db/migrate_018 is applied
    --agent           the agent's own session, through its DT_DSN

One list, so the two sides cannot come to assert different things.

For the estimation scientist this follows decision 0003
(docs/decisions/0003-truth-for-analysis.md). It reads canonical, lab_data,
public_data and validation, with nothing withheld: validation truth, the tables
computed from it, the examiner statistics. It is refused every write outside
exp_estimation, the estimate included, except appending its run registrations
(APPENDS, below). Reading truth is allowed.

Each probe is (what, expect, sql). "ok" passes when the statement succeeds;
"denied" passes only on "permission denied", or on "must be owner of" for a statement
only an owner may run (COMMENT ON), so a probe that breaks for any other reason fails.
Every statement runs inside BEGIN ... ROLLBACK and leaves nothing.

pgdt_engine (db/migrate_080) is the estimate's own login: its probes run only once the
role exists, and are skipped, loudly, until then.
"""

import re
import uuid

from psycopg import sql as _sql

# The estimates schema by the one constant that writes its physical name (dt/db/client.py): the engine's probes below name it through this.
from dt.db import bind  # values bound by dt.db, never formatted into the SQL (#345)
from dt.db.client import ESTIMATES_SCHEMA as ESTIMATES


def _on_estimates(template):
    """One probe on the estimates schema: each `{s}` in `template` is ESTIMATES, composed as a quoted identifier by psycopg.sql."""
    return _sql.SQL(template).format(s=_sql.Identifier(ESTIMATES)).as_string(None)


EST, PLAT = "pgdt_estimation", "pgdt_platform"
CI_RO = "pgdt_ci_ro"
# The published estimate's login (db/migrate_080): reads what the estimate and its calibration step read (migrate_202612181410), writes the estimate,
# its run records and the run registry, creates nothing, and joins no layer role. Until migrate_080 is applied its probes are skipped, loudly.
ENGINE = "pgdt_engine"
ENGINE_PRESENT_SQL = "SELECT to_regrole('pgdt_engine') IS NOT NULL"

# Decision 0065: a login role holds its privileges through its layer's NOLOGIN group role, which it joins with INHERIT (db/migrate_078, 079, 081),
# and holds no privilege of its own but what it owns and DECLARED_DIRECT: dbt_dev_runner's USAGE and CREATE on dbt_dev (migrate_081, dbt/grants.yml).
LAYERS = {PLAT: "pgdt_ingest", CI_RO: "pgdt_read", "dbt_runner": "pgdt_transform", "dbt_dev_runner": "pgdt_transform"}
DECLARED_DIRECT = {"dbt_dev_runner": ("schema dbt_dev",)}
# The login roles that join no layer and hold their own grants, each by its decision; check_role_grants fails any other login outside LAYERS.
DIRECT_HOLDERS = {ENGINE: "decision 0065 point 4, 0075", EST: "decision 0065 points 2 and 4", "pgdt_migrator": "decision 0064, the owner", "postgres": "decision 0064, break-glass"}

# Each schema, relation, column and routine a login of LAYERS holds a grant on directly, not as owner: 'role:kind object' per line; a missing role errs.
DIRECT_GRANTS_SQL = bind("""SELECT coalesce(string_agg(DISTINCT x.grantee::regrole::text || ':' || o.name, E'\\n'), '')
          FROM (SELECT 'schema ' || oid::regnamespace::text, nspowner, nspacl FROM pg_namespace
                UNION ALL SELECT 'relation ' || oid::regclass::text, relowner, relacl FROM pg_class
                UNION ALL SELECT 'column ' || a.attrelid::regclass::text || '.' || quote_ident(a.attname), c.relowner, a.attacl
                            FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid WHERE a.attnum > 0 AND NOT a.attisdropped
                UNION ALL SELECT 'routine ' || oid::regprocedure::text, proowner, proacl FROM pg_proc) o(name, owner, acl), aclexplode(o.acl) x
         WHERE x.grantee = ANY(%s::regrole[]) AND x.grantee <> o.owner""", [list(LAYERS)])

# The schemas each role reads. A grant says a role may read a table; row-level
# security can still show it no rows at all, without an error. On 2026-09-11 both
# roles read lab_data.estimation_run and lab_data.substation_master as empty for
# that reason (IWA-86). So both sides of the checker also ask, for every row-secured table in
# these schemas, whether the role actually sees its rows.
READS = {
    EST: ("canonical", "grid", "lab_data", "public_data", "validation"),
    PLAT: ("canonical", "grid", "lab_data", "metadata", "public_data", "raw_data", "release",
           "staging", "validation"),
    # the row-secured tables it reads (estimation_run, substation_master) are in the estimates schema; canonical and public_data too, and two of validation
    ENGINE: (ESTIMATES, "validation"),
}

# The only writes outside exp_estimation a role may hold: INSERT, and nothing else,
# on these tables. Estimation appends its run registrations (db/migrate_019, option
# A on IWA-75, ruled 2026-09-11). The two logs are also append-only by trigger, and
# promoting a champion stays with the project lead.
APPENDS = {EST: ("lab_data.run_registration", "lab_data.run_input")}

# The grid schema (migrate_026/027, IWA-154, decision 0019) exists only once the apply window
# has run, and this list is checked on every gate run. A probe that names grid.* is therefore
# skipped, loudly, while the schema is absent -- never counted as a pass -- and runs as soon as
# it exists. Both roles read it and neither writes it: the owner (the migration role) is the only
# writer, and stray_writes_sql() below already lists any other writer in every schema.
# Probes name their columns and never SELECT *: after an h3-pg rollback SELECT * on grid.cell_500m
# fails outright (db/Dockerfile).
# It reads the catalogue, never to_regclass(): to_regclass needs USAGE on the schema, so a role that does not read the grid (pgdt_engine)
# got "permission denied for schema grid" there, and the agent side stopped before any of its probes ran (#559, 2026-12-11).
GRID_PRESENT_SQL = ("SELECT count(*) = 2 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'grid' AND c.relname IN ('cell_500m', 'crosswalk_substation')")
# The research schema exp_estimation is not created on the ESI warehouse of record; it lives on the frozen copy (RUNBOOK, "Freezing the
# Windows warehouse"), and its probes are skipped where it is absent, as the grid's are (#842). The catalogue again, so that no role needs USAGE to ask.
EXP_PRESENT_SQL = "SELECT count(*) = 1 FROM pg_catalog.pg_namespace n WHERE n.nspname = 'exp_estimation'"
CALIB_PRESENT_SQL = ("SELECT count(*) = 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
                     "WHERE n.nspname = 'validation' AND c.relname = 'v_tepco_truth_key' AND c.relkind = 'v'")
# One mechanism for every absent relation: a probe whose SQL matches a gate's pattern is skipped, loudly, while the gate's catalogue query is false.
# proprietary is not PGDT's (#728). db/migrate_202612181410 creates the calibration step's view and grants pgdt_engine its two reads, and can be
# unapplied while pgdt_engine exists (migrate_080).
GATES = {
    "grid": (r"\bgrid\.", GRID_PRESENT_SQL, "the grid schema is not applied yet: migrate_026/027"),
    "exp_estimation": (r"\bexp_estimation\.", EXP_PRESENT_SQL, "the schema exp_estimation does not exist on this database"),
    "proprietary": (r"\bproprietary\.", EXP_PRESENT_SQL.replace("exp_estimation", "proprietary"), "the schema proprietary does not exist on this database"),
    "calib": (r"\bvalidation\.(?:v_tepco_truth_key|tepco_bank_fy2024_full)\b", CALIB_PRESENT_SQL,
              "migrate_202612181410 is not applied yet: validation.v_tepco_truth_key does not exist, nor pgdt_engine's grants on TEPCO's truth"),
}


def needs(gate, sql):
    return bool(re.search(GATES[gate][0], sql))


GRID_PROBES = [
    ("reads the grid registry (migrate_026)", "ok",
     "SELECT count(*) FROM (SELECT mesh_code FROM grid.cell_500m LIMIT 1) s;"),
    ("reads the grid crosswalks (migrate_027)", "ok",
     "SELECT count(*) FROM (SELECT mesh_code FROM grid.crosswalk_substation LIMIT 1) s;"),
    ("cannot write the grid registry", "denied",
     "DELETE FROM grid.cell_500m WHERE false;"),
    ("cannot write a grid crosswalk", "denied",
     "DELETE FROM grid.crosswalk_substation WHERE false;"),
]


def stray_writes_sql(role):
    """SQL listing every table outside exp_estimation `role` can write, beyond APPENDS.

    Gives 'schema.table:PRIV,...' per table, space-separated, or '' when clean.
    INSERT and UPDATE use has_any_column_privilege, so a grant on one column counts.
    INSERT on a table in APPENDS[role] is expected and not listed; any other
    privilege on it is. Both sides of the checker run this, so they cannot disagree on it.
    """
    return bind("""SELECT coalesce(string_agg(t || ':' || privs, ' ' ORDER BY t), '') FROM (
        SELECT n.nspname || '.' || c.relname AS t, concat_ws(',',
          CASE WHEN has_any_column_privilege(%(role)s, c.oid, 'INSERT')
                AND n.nspname || '.' || c.relname <> ALL(%(allowed)s::text[]) THEN 'INSERT' END,
          CASE WHEN has_any_column_privilege(%(role)s, c.oid, 'UPDATE') THEN 'UPDATE' END,
          CASE WHEN has_table_privilege(%(role)s, c.oid, 'DELETE') THEN 'DELETE' END,
          CASE WHEN has_table_privilege(%(role)s, c.oid, 'TRUNCATE') THEN 'TRUNCATE' END) AS privs
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relkind IN ('r','p','v','m','f')
          AND n.nspname NOT IN ('exp_estimation', 'pg_catalog', 'information_schema')) s
      WHERE privs <> ''""", {"role": role, "allowed": list(APPENDS.get(role, ()))})


PROBES = {
    EST: [
        ("creates, writes and drops a table in exp_estimation", "ok",
         "CREATE TABLE exp_estimation._probe(x int); INSERT INTO exp_estimation._probe VALUES (1); "
         "DROP TABLE exp_estimation._probe;"),
        ("reads the estimate", "ok",
         "SELECT count(*) FROM (SELECT 1 FROM lab_data.estimated_demand LIMIT 1) s;"),
        ("reads canonical.demand", "ok",
         "SELECT count(*) FROM (SELECT 1 FROM canonical.demand LIMIT 1) s;"),
        ("reads measured flows", "ok",
         "SELECT count(*) FROM (SELECT 1 FROM public_data.flow_measured LIMIT 1) s;"),
        ("reads validation truth (decision 0003)", "ok", "SELECT count(*) FROM (SELECT 1 FROM validation.flow_lt_truth LIMIT 1) s;"),
        # The live band is lab_data's; canonical.uncertainty_band is a dormant older design (IWA-92).
        ("reads the uncertainty band the map shows, computed from truth (decision 0003)", "ok",
         "SELECT count(*) FROM (SELECT 1 FROM lab_data.uncertainty_band LIMIT 1) s;"),
        ("reads t2_capture_pct, from an examiner statistic (decision 0003)", "ok",
         "SELECT count(t2_capture_pct) FROM lab_data.estimation_run;"),
        ("cannot write the estimate", "denied",
         "DELETE FROM lab_data.estimated_demand WHERE false;"),
        ("cannot write validation", "denied",
         "DELETE FROM validation.station_key_map WHERE false;"),
        ("cannot write public_data", "denied",
         "DELETE FROM public_data.area_demand_by_voltage WHERE false;"),
        ("cannot create tables in public_data", "denied",
         "CREATE TABLE public_data._probe(x int);"),
        ("cannot create tables in validation", "denied",
         "CREATE TABLE validation._probe(x int);"),
        ("cannot use the staging schema", "denied",
         "CREATE TABLE staging._probe(x int);"),
        ("appends a run registration (migrate_019, option A)", "ok",
         "INSERT INTO lab_data.run_registration SELECT * FROM lab_data.run_registration WHERE false;"),
        ("appends a run input", "ok",
         "INSERT INTO lab_data.run_input SELECT * FROM lab_data.run_input WHERE false;"),
        ("cannot update a run registration", "denied",
         "UPDATE lab_data.run_registration SET run_id = run_id WHERE false;"),
        ("cannot delete a run registration", "denied",
         "DELETE FROM lab_data.run_registration WHERE false;"),
        ("cannot update a run input", "denied",
         "UPDATE lab_data.run_input SET name = name WHERE false;"),
        ("cannot delete a run input", "denied",
         "DELETE FROM lab_data.run_input WHERE false;"),
        ("cannot promote a champion", "denied",
         "INSERT INTO lab_data.champion SELECT * FROM lab_data.champion WHERE false;"),
        ("cannot retire a champion", "denied",
         "UPDATE lab_data.champion SET retired_at = retired_at WHERE false;"),
        # Registering a run needs the latest load of each input; migrate_023 gives that
        # as one view, and the metadata schema stays closed (migrate_018). IWA-79.
        ("reads the latest load of each table (migrate_023)", "ok",
         "SELECT count(*) FROM (SELECT 1 FROM lab_data.latest_ingestion LIMIT 1) s;"),
        ("cannot read the metadata schema", "denied",
         "SELECT 1 FROM metadata.raw_ingestion LIMIT 1;"),
    ],
    PLAT: [
        ("cannot create tables in exp_estimation", "denied",
         "CREATE TABLE exp_estimation._probe(x int);"),
        ("writes an ingested source", "ok",
         "DELETE FROM public_data.area_demand_by_voltage WHERE false;"),
        ("writes measured flows through the partition parent", "ok",
         "DELETE FROM public_data.flow_measured WHERE false;"),
        ("rebuilds canonical.demand", "ok",
         "DELETE FROM canonical.demand WHERE false;"),
        ("cannot write the estimate", "denied",
         "DELETE FROM lab_data.estimated_demand WHERE false;"),
        ("updates t2_capture_pct on the run register", "ok",
         "UPDATE lab_data.estimation_run SET t2_capture_pct = t2_capture_pct WHERE false;"),
        ("cannot update other run-register columns", "denied",
         "UPDATE lab_data.estimation_run SET run_id = run_id WHERE false;"),
        ("appends to the audit trail", "ok",
         "INSERT INTO canonical.correction_log SELECT * FROM canonical.correction_log WHERE false;"),
        ("cannot delete from the audit trail", "denied",
         "DELETE FROM canonical.correction_log WHERE false;"),
        ("completes the naming bridge", "ok",
         "INSERT INTO validation.station_key_map SELECT * FROM validation.station_key_map WHERE false;"),
        ("cannot delete from the naming bridge", "denied",
         "DELETE FROM validation.station_key_map WHERE false;"),
        ("creates a scratch table in staging", "ok",
         "CREATE TABLE staging._probe(x int); DROP TABLE staging._probe;"),
        ("cannot write release", "denied",
         "DELETE FROM release.v63_run_meta WHERE false;"),
        ("reads the run registrations", "ok",
         "SELECT count(*) FROM (SELECT 1 FROM lab_data.run_registration LIMIT 1) s;"),
        ("reads the run inputs", "ok",
         "SELECT count(*) FROM (SELECT 1 FROM lab_data.run_input LIMIT 1) s;"),
        ("reads the champions", "ok",
         "SELECT count(*) FROM (SELECT 1 FROM lab_data.champion LIMIT 1) s;"),
        ("cannot append a run registration", "denied",
         "INSERT INTO lab_data.run_registration SELECT * FROM lab_data.run_registration WHERE false;"),
        ("cannot promote a champion", "denied",
         "INSERT INTO lab_data.champion SELECT * FROM lab_data.champion WHERE false;"),
    ],
    ENGINE: [
        # the roster, not canonical.substation_pv: migrate_070's header lists every code reader of that name, and a probe is not one
        ("reads an input of the estimate", "ok", "SELECT count(*) FROM (SELECT 1 FROM canonical.haihen_roster LIMIT 1) s;"),
        ("reads the register through its row policy", "ok", _on_estimates("SELECT count(*) FROM (SELECT 1 FROM {s}.substation_master LIMIT 1) s;")),
        ("deletes from the estimate", "ok", _on_estimates("DELETE FROM {s}.estimated_demand WHERE false;")),
        ("inserts into the estimate", "ok", _on_estimates("INSERT INTO {s}.estimated_demand SELECT * FROM {s}.estimated_demand WHERE false;")),
        ("appends a run registration", "ok", _on_estimates("INSERT INTO {s}.run_registration SELECT * FROM {s}.run_registration WHERE false;")),
        ("writes a run record", "ok", _on_estimates("UPDATE {s}.estimation_run SET notes = notes WHERE false;")),
        # the calibration step, dt/calib/p0_phantom_lf.py (migrate_202612181410): TEPCO's truth through one view, and no other truth
        ("reads TEPCO's truth banks", "ok", "SELECT count(*) FROM (SELECT 1 FROM validation.tepco_bank_fy2024_full LIMIT 1) s;"),
        ("reads the TEPCO truth keys", "ok", "SELECT count(*) FROM (SELECT 1 FROM validation.v_tepco_truth_key LIMIT 1) s;"),
        ("cannot read the whole naming bridge", "denied", "SELECT 1 FROM validation.station_key_map LIMIT 1;"),
        ("cannot read the whole answer key, only TEPCO's view of it", "denied", "SELECT count(*) FROM (SELECT 1 FROM validation.flow_lt_truth LIMIT 1) s;"),
        ("cannot read proprietary", "denied", "SELECT 1 FROM proprietary.sm_catalog LIMIT 1;"),
        # tables, not views: an insert into a view that cannot be updated fails for that reason before any privilege is checked
        ("cannot write canonical", "denied", "INSERT INTO canonical.correction_log SELECT * FROM canonical.correction_log WHERE false;"),
        ("cannot write public_data", "denied",
         "INSERT INTO public_data.area_demand_by_voltage SELECT * FROM public_data.area_demand_by_voltage WHERE false;"),
        ("cannot create a table in the estimates schema", "denied", _on_estimates("CREATE TABLE {s}._probe(x int);")),
        ("cannot comment on the estimate (only its owner can)", "denied", _on_estimates("COMMENT ON TABLE {s}.estimated_demand IS 'probe';")),
        ("cannot promote a champion", "denied", _on_estimates("INSERT INTO {s}.champion SELECT * FROM {s}.champion WHERE false;")),
    ],
}

for _role in (EST, PLAT):
    PROBES[_role] = PROBES[_role] + GRID_PROBES

# Every probe that creates a table names it `_probe`, and two sessions running the checkers at once would
# contend for that one name. Each process gets its own, so two runs cannot collide (IWA-150, criterion 1).
PROBE = "_probe_" + uuid.uuid4().hex[:8]
for _role in (EST, PLAT, ENGINE):
    PROBES[_role] = [(what, expect, sql.replace("._probe", "." + PROBE)) for what, expect, sql in PROBES[_role]]
