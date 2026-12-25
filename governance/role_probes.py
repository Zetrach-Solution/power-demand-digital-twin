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
exp_estimation, the estimate and the retired run registration included (decision
0082 point 2, migrate_202612242113). Reading truth is allowed.

Each probe is (what, expect, sql). "ok" passes when the statement succeeds;
"denied" passes only on "permission denied", or on "must be owner of" for a statement
only an owner may run (COMMENT ON), so a probe that breaks for any other reason fails.
Every statement runs inside BEGIN ... ROLLBACK and leaves nothing.

pgdt_engine (db/migrate_080) is the estimate's own login, pgdt_projection (migrate_202612181600) the projection's, pgdt_ops_ro (migrate_202612181620)
the read layer's docker exec login, pgdt_verify_ro (migrate_202612241900) the nightly tests' read login: the probes of each run only once the role exists, and are skipped, loudly, until then.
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


EST, PLAT, CI_RO, OPS_RO, VERIFY_RO = "pgdt_estimation", "pgdt_platform", "pgdt_ci_ro", "pgdt_ops_ro", "pgdt_verify_ro"   # OPS_RO: read-only production jobs, migrate_202612181620; VERIFY_RO: pgdt_verify's dbt tests (verify_read), migrate_202612241900 (#1973)
# The published estimate's login (db/migrate_080): reads what the estimate and its calibration step read (migrate_202612181410), writes the estimate,
# and its run records, creates nothing, and joins no layer role. Until migrate_080 is applied its probes are skipped, loudly.
ENGINE = "pgdt_engine"
ENGINE_PRESENT_SQL = "SELECT to_regrole('pgdt_engine') IS NOT NULL"
# The canonical projection's login (db/migrate_202612181600): sync_canonical and publish_capture write as it; it reads through pgdt_read alone.
PROJECTION = "pgdt_projection"

# Decision 0065: a login role holds its privileges through its layer's NOLOGIN group role, which it joins with INHERIT (db/migrate_078, 079, 081),
# and holds no privilege of its own but what it owns and DECLARED_DIRECT: dbt_dev_runner's on dbt_dev (migrate_081), dbt_runner's on the reader schemas (migrate_202612181610; dbt/grants.yml).
LAYERS = {PLAT: "pgdt_ingest", CI_RO: "pgdt_read", OPS_RO: "pgdt_read", VERIFY_RO: "pgdt_read", "dbt_runner": "pgdt_transform", "dbt_dev_runner": "pgdt_transform"}
# What the five publication extracts read (db/pub/build_values.sql, db/pub/*_input.sql; runs by champion since #2101), and the warehouse reads of the published-figures generator (orchestration/pgdt_loaders.py SCRIPTS): pgdt_ops_ro reads each through pgdt_read.
EXTRACT_READS = ("canonical.haihen_roster", "canonical.mesh_substation_allocation", "canonical.substation_voronoi", "canonical.v_champion_run", f"{ESTIMATES}.estimated_demand_fy2024", f"{ESTIMATES}.substation_master", "public_data.census_mesh_1km", "public_data.jepx_spot", "validation.station_key_map")
KEY_NUMBERS_READS = ("canonical.demand", "canonical.station_features", f"{ESTIMATES}.estimated_demand", f"{ESTIMATES}.estimation_run", f"{ESTIMATES}.substation_master", "metadata.raw_ingestion", "public_data.input_coverage", "validation.station_key_map")
DECLARED_DIRECT = {"dbt_dev_runner": ("schema dbt_dev",), "dbt_runner": ("schema canonical", "schema grid", "schema public_data", "schema staging")}
# The login roles that join no layer and hold their own grants, each by its decision; check_role_grants fails any other login outside LAYERS. A
# holder of DIRECT_READS also inherits that one read layer, for its reads alone.
DIRECT_HOLDERS = {ENGINE: "decision 0065 point 4, 0075", EST: "decision 0065 points 2 and 4", "pgdt_migrator": "decision 0064, the owner", "postgres": "decision 0064, break-glass",
                  PROJECTION: "decision 0065 point 4, as 0083 applies it"}
DIRECT_READS = {PROJECTION: "pgdt_read"}

# Each schema, relation, column and routine the logins bound to %s (of LAYERS) hold a grant on directly, not as owner: 'role:kind object' per line; a missing role errs.
DIRECT_GRANTS_SQL = ("""SELECT coalesce(string_agg(DISTINCT x.grantee::regrole::text || ':' || o.name, E'\\n'), '')
          FROM (SELECT 'schema ' || oid::regnamespace::text, nspowner, nspacl FROM pg_namespace
                UNION ALL SELECT 'relation ' || oid::regclass::text, relowner, relacl FROM pg_class
                UNION ALL SELECT 'column ' || a.attrelid::regclass::text || '.' || quote_ident(a.attname), c.relowner, a.attacl
                            FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid WHERE a.attnum > 0 AND NOT a.attisdropped
                UNION ALL SELECT 'routine ' || oid::regprocedure::text, proowner, proacl FROM pg_proc) o(name, owner, acl), aclexplode(o.acl) x
         WHERE x.grantee = ANY(%s::regrole[]) AND x.grantee <> o.owner""")

# The schemas each role reads. Row-level security can show a granted role no rows, without an error (IWA-86, 2026-09-11), so both sides of the
# checker also ask, for every row-secured table in these schemas, whether the role actually sees its rows.
READS = {
    EST: ("canonical", "grid", "lab_data", "public_data", "validation"),
    PLAT: ("canonical", "grid", "lab_data", "metadata", "public_data", "raw_data", "release",
           "staging", "validation"),
    # the row-secured tables it reads (estimation_run, substation_master) are in the estimates schema; canonical and public_data too, and two of validation
    ENGINE: (ESTIMATES, "validation"),
}

# The grid schema (migrate_026/027, decision 0019) exists once the apply window has run: a probe naming grid.* is skipped, loudly, while it is absent.
# Both roles read it and neither writes it; probes name their columns, never SELECT * (it fails after an h3-pg rollback, db/Dockerfile). Every
# presence query reads the catalogue, never to_regclass(), which needs USAGE on the schema: a role that lacks it stopped the agent side (#559).
GRID_PRESENT_SQL = ("SELECT count(*) = 2 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'grid' AND c.relname IN ('cell_500m', 'crosswalk_substation')")
# exp_estimation is not on the ESI warehouse of record, only on the frozen copy (RUNBOOK, "Freezing the Windows warehouse"; #842).
EXP_PRESENT_SQL = "SELECT count(*) = 1 FROM pg_catalog.pg_namespace n WHERE n.nspname = 'exp_estimation'"
CALIB_PRESENT_SQL = ("SELECT count(*) = 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
                     "WHERE n.nspname = 'validation' AND c.relname = 'v_tepco_truth_key' AND c.relkind = 'v'")
REGISTRY_RETIRED_SQL = ("SELECT count(*) = 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'lab_data' "
                        "AND c.relname = 'run_registration' AND strpos(obj_description(c.oid, 'pg_class'), 'migrate_202612242113') > 0")   # its marker
# The sequences of the six schemas pgdt_ingest may use or set that no table it may insert into draws from, by a column default or an identity
# (migrate_202612242114, which revokes them, derives its keep set the same way): one name per row, none once the migration has run.
INGEST_STRAY_SEQUENCES_SQL = """SELECT s.oid::regclass::text FROM pg_class s JOIN pg_namespace n ON n.oid = s.relnamespace
     WHERE s.relkind = 'S' AND n.nspname IN ('canonical', 'lab_data', 'public_data', 'metadata', 'raw_data', 'validation')
       AND CASE WHEN s.relkind = 'S' THEN has_sequence_privilege('pgdt_ingest', s.oid, 'USAGE') OR has_sequence_privilege('pgdt_ingest', s.oid, 'UPDATE') END
       AND NOT EXISTS (SELECT 1 FROM pg_class t WHERE t.relkind IN ('r', 'p') AND has_any_column_privilege('pgdt_ingest', t.oid, 'INSERT')
               AND (EXISTS (SELECT 1 FROM pg_depend d JOIN pg_attrdef ad ON ad.oid = d.objid
                             WHERE d.classid = 'pg_attrdef'::regclass AND d.refclassid = 'pg_class'::regclass AND d.refobjid = s.oid AND ad.adrelid = t.oid)
                    OR EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_class'::regclass AND d.objid = s.oid
                                 AND d.refclassid = 'pg_class'::regclass AND d.refobjid = t.oid AND d.deptype = 'i')))"""
INGEST_SEQUENCES_SQL = ("SELECT count(*) = 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'lab_data' "
                        "AND c.relname = 'run_registration_reg_id_seq' AND strpos(obj_description(c.oid, 'pg_class'), 'migrate_202612242114') > 0")   # its marker
# One mechanism for every absent relation or role: a probe whose SQL matches a gate's pattern is skipped, loudly, while the gate's catalogue query is
# false. migrate_202612181410 (the calibration view and pgdt_engine's two reads) can be unapplied while pgdt_engine
# exists (migrate_080). A login's probes take it with SET ROLE (check_role_grants.as_role), skipped until it exists; the engine's gate first, as the cause.
GATES = {
    "engine": (rf'\bSET ROLE "{ENGINE}"', ENGINE_PRESENT_SQL, f"the role {ENGINE} does not exist yet: migrate_080"),
    "grid": (r"\bgrid\.", GRID_PRESENT_SQL, "the grid schema is not applied yet: migrate_026/027"),
    "exp_estimation": (r"\bexp_estimation\.", EXP_PRESENT_SQL, "the schema exp_estimation does not exist on this database"),
    "calib": (r"\bvalidation\.(?:v_tepco_truth_key|tepco_bank_fy2024_full)\b", CALIB_PRESENT_SQL,
              "migrate_202612181410 is not applied yet: validation.v_tepco_truth_key does not exist, nor pgdt_engine's grants on TEPCO's truth"),
    "projection": (rf'\bSET ROLE "{PROJECTION}"', f"SELECT to_regrole('{PROJECTION}') IS NOT NULL", f"the role {PROJECTION} does not exist yet: migrate_202612181600"),
    "ops": (rf'\bSET ROLE "{OPS_RO}"', f"SELECT to_regrole('{OPS_RO}') IS NOT NULL", f"the role {OPS_RO} does not exist yet: migrate_202612181620"),
    "verify": (rf'\bSET ROLE "{VERIFY_RO}"', f"SELECT to_regrole('{VERIFY_RO}') IS NOT NULL", f"the role {VERIFY_RO} does not exist yet: migrate_202612241900"),
    "registry": (rf'\bINSERT INTO "?{ESTIMATES}"?\.run_(?:registration|input)\b', REGISTRY_RETIRED_SQL, "migrate_202612242113 is not applied yet: the retired appends (decision 0082 point 2) are granted"),
    "ingest_sequences": (r"\bhas_sequence_privilege\('pgdt_ingest'", INGEST_SEQUENCES_SQL, "migrate_202612242114 is not applied yet: pgdt_ingest holds USAGE on every sequence of six schemas"),
}


def needs(gate, sql):
    return bool(re.search(GATES[gate][0], sql))


GRID_PROBES = [
    ("reads the grid registry (migrate_026)", "ok", "SELECT count(*) FROM (SELECT mesh_code FROM grid.cell_500m LIMIT 1) s;"),
    ("reads the grid crosswalks (migrate_027)", "ok", "SELECT count(*) FROM (SELECT mesh_code FROM grid.crosswalk_substation LIMIT 1) s;"),
    ("cannot write the grid registry", "denied", "DELETE FROM grid.cell_500m WHERE false;"),
    ("cannot write a grid crosswalk", "denied", "DELETE FROM grid.crosswalk_substation WHERE false;"),
]


def stray_writes_sql(role):
    """SQL listing every table outside exp_estimation `role` can write: 'schema.table:PRIV,...' per table, space-separated, or ''.

    INSERT and UPDATE use has_any_column_privilege, so a grant on one column counts. Nothing is exempt; check_role_grants.stray_line skips what a
    closed gate names. Both sides of the checker run this, so they cannot disagree on it."""
    return bind("""SELECT coalesce(string_agg(t || ':' || privs, ' ' ORDER BY t), '') FROM (
        SELECT n.nspname || '.' || c.relname AS t, concat_ws(',',
          CASE WHEN has_any_column_privilege(%(role)s, c.oid, 'INSERT') THEN 'INSERT' END,
          CASE WHEN has_any_column_privilege(%(role)s, c.oid, 'UPDATE') THEN 'UPDATE' END,
          CASE WHEN has_table_privilege(%(role)s, c.oid, 'DELETE') THEN 'DELETE' END,
          CASE WHEN has_table_privilege(%(role)s, c.oid, 'TRUNCATE') THEN 'TRUNCATE' END) AS privs
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relkind IN ('r','p','v','m','f')
          AND n.nspname NOT IN ('exp_estimation', 'pg_catalog', 'information_schema')) s
      WHERE privs <> ''""", {"role": role})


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
        ("cannot write the estimate", "denied", "DELETE FROM lab_data.estimated_demand WHERE false;"),
        ("cannot write validation", "denied", "DELETE FROM validation.station_key_map WHERE false;"),
        ("cannot write public_data", "denied", "DELETE FROM public_data.area_demand_by_voltage WHERE false;"),
        ("cannot create tables in public_data", "denied", "CREATE TABLE public_data._probe(x int);"),
        ("cannot create tables in validation", "denied", "CREATE TABLE validation._probe(x int);"),
        ("cannot use the staging schema", "denied", "CREATE TABLE staging._probe(x int);"),
        ("cannot append a run registration (retired, decision 0082 point 2)", "denied",
         "INSERT INTO lab_data.run_registration SELECT * FROM lab_data.run_registration WHERE false;"),
        ("cannot append a run input (retired, decision 0082 point 2)", "denied",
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
        ("cannot create tables in exp_estimation", "denied", "CREATE TABLE exp_estimation._probe(x int);"),
        ("writes an ingested source", "ok", "DELETE FROM public_data.area_demand_by_voltage WHERE false;"),
        ("writes measured flows through the partition parent", "ok", "DELETE FROM public_data.flow_measured WHERE false;"),
        # the projection's writes are pgdt_projection's (migrate_202612181600); the naming bridge's INSERT goes in the superuser's step after it
        ("cannot rebuild canonical.demand", "denied", "DELETE FROM canonical.demand WHERE false;"),
        ("cannot write the estimate", "denied", "DELETE FROM lab_data.estimated_demand WHERE false;"),
        ("cannot update t2_capture_pct on the run register", "denied", "UPDATE lab_data.estimation_run SET t2_capture_pct = t2_capture_pct WHERE false;"),
        ("cannot update other run-register columns", "denied", "UPDATE lab_data.estimation_run SET run_id = run_id WHERE false;"),
        ("appends to the audit trail", "ok", "INSERT INTO canonical.correction_log SELECT * FROM canonical.correction_log WHERE false;"),
        ("cannot delete from the audit trail", "denied", "DELETE FROM canonical.correction_log WHERE false;"),
        ("cannot delete from the naming bridge", "denied", "DELETE FROM validation.station_key_map WHERE false;"),
        ("creates a scratch table in staging", "ok", "CREATE TABLE staging._probe(x int); DROP TABLE staging._probe;"),
        ("cannot write release", "denied", "DELETE FROM release.v63_run_meta WHERE false;"),
        ("reads the run registrations", "ok", "SELECT count(*) FROM (SELECT 1 FROM lab_data.run_registration LIMIT 1) s;"),
        ("reads the run inputs", "ok", "SELECT count(*) FROM (SELECT 1 FROM lab_data.run_input LIMIT 1) s;"),
        ("reads the champions", "ok", "SELECT count(*) FROM (SELECT 1 FROM lab_data.champion LIMIT 1) s;"),
        ("cannot append a run registration", "denied", "INSERT INTO lab_data.run_registration SELECT * FROM lab_data.run_registration WHERE false;"),
        ("cannot promote a champion", "denied", "INSERT INTO lab_data.champion SELECT * FROM lab_data.champion WHERE false;"),
        # read from the catalogue, never by drawing: a sequence is not rolled back. 1 / 0 fails when the privilege is there (migrate_202612242114)
        ("uses no sequence that none of its inserts draws from (decision 0065)", "ok", f"SELECT 1 / (count(*) = 0)::int FROM ({INGEST_STRAY_SEQUENCES_SQL}) s;"),  # noqa: S608 (a constant)
        ("cannot draw an id of the retired run registration (decision 0082 point 2)", "ok", "SELECT 1 / (NOT has_sequence_privilege('pgdt_ingest', "
         "'lab_data.run_registration_reg_id_seq', 'USAGE') AND NOT has_sequence_privilege('pgdt_ingest', 'lab_data.run_registration_reg_id_seq', 'UPDATE'))::int;"),
    ],
    ENGINE: [
        # the roster, not canonical.substation_pv: migrate_070's header lists every code reader of that name, and a probe is not one
        ("reads an input of the estimate", "ok", "SELECT count(*) FROM (SELECT 1 FROM canonical.haihen_roster LIMIT 1) s;"),
        ("reads the register through its row policy", "ok", _on_estimates("SELECT count(*) FROM (SELECT 1 FROM {s}.substation_master LIMIT 1) s;")),
        ("deletes from the estimate", "ok", _on_estimates("DELETE FROM {s}.estimated_demand WHERE false;")),
        ("inserts into the estimate", "ok", _on_estimates("INSERT INTO {s}.estimated_demand SELECT * FROM {s}.estimated_demand WHERE false;")),
        ("cannot append a run registration (retired, decision 0082 point 2)", "denied", _on_estimates("INSERT INTO {s}.run_registration SELECT * FROM {s}.run_registration WHERE false;")),
        ("writes a run record", "ok", _on_estimates("UPDATE {s}.estimation_run SET notes = notes WHERE false;")),
        # the calibration step, dt/training/p0_phantom_lf.py (migrate_202612181410): TEPCO's truth through one view, and no other truth
        ("reads TEPCO's truth banks", "ok", "SELECT count(*) FROM (SELECT 1 FROM validation.tepco_bank_fy2024_full LIMIT 1) s;"),
        ("reads the TEPCO truth keys", "ok", "SELECT count(*) FROM (SELECT 1 FROM validation.v_tepco_truth_key LIMIT 1) s;"),
        ("cannot read the whole naming bridge", "denied", "SELECT 1 FROM validation.station_key_map LIMIT 1;"),
        ("cannot read the whole answer key, only TEPCO's view of it", "denied", "SELECT count(*) FROM (SELECT 1 FROM validation.flow_lt_truth LIMIT 1) s;"),
        # tables, not views: an insert into a view that cannot be updated fails for that reason before any privilege is checked
        ("cannot write canonical", "denied", "INSERT INTO canonical.correction_log SELECT * FROM canonical.correction_log WHERE false;"),
        ("cannot write public_data", "denied",
         "INSERT INTO public_data.area_demand_by_voltage SELECT * FROM public_data.area_demand_by_voltage WHERE false;"),
        ("cannot create a table in the estimates schema", "denied", _on_estimates("CREATE TABLE {s}._probe(x int);")),
        ("cannot comment on the estimate (only its owner can)", "denied", _on_estimates("COMMENT ON TABLE {s}.estimated_demand IS 'probe';")),
        ("cannot promote a champion", "denied", _on_estimates("INSERT INTO {s}.champion SELECT * FROM {s}.champion WHERE false;")),
    ],
    PROJECTION: [   # the writes of pipelines/sync_canonical.py and dt/validate/publish_capture.py, and nothing else (migrate_202612181600)
        ("rebuilds canonical.demand", "ok", "DELETE FROM canonical.demand WHERE false;"),
        ("updates t2_capture_pct", "ok", _on_estimates("UPDATE {s}.estimation_run SET t2_capture_pct = t2_capture_pct WHERE false;")),
        ("completes the naming bridge", "ok", "INSERT INTO validation.station_key_map SELECT * FROM validation.station_key_map WHERE false;"),
        ("cannot update other run-register columns", "denied", _on_estimates("UPDATE {s}.estimation_run SET run_id = run_id WHERE false;")),
        ("cannot write public_data", "denied", "DELETE FROM public_data.area_demand_by_voltage WHERE false;"),
        ("cannot write the estimate", "denied", _on_estimates("DELETE FROM {s}.estimated_demand WHERE false;")),
        ("cannot create in canonical", "denied", "CREATE TABLE canonical._probe(x int);"),
    ],
    OPS_RO: [("reads the register through the read layer's policy", "ok", _on_estimates("SELECT count(*) FROM (SELECT 1 FROM {s}.substation_master LIMIT 1) s;")),
             *((f"reads {rel}, which {who} reads", "ok", f"SELECT count(*) FROM (SELECT 1 FROM {rel} LIMIT 1) s;") for who, rels in (("a publication extract", EXTRACT_READS), ("the published-figures generator", KEY_NUMBERS_READS)) for rel in rels),  # noqa: S608 (the two lists)
             ("cannot write public_data", "denied", "DELETE FROM public_data.area_demand_by_voltage WHERE false;"),
             ("cannot write canonical", "denied", "INSERT INTO canonical.correction_log SELECT * FROM canonical.correction_log WHERE false;"),
             # a login takes ALTER ROLE ... SET at connection and SET ROLE does not, so its rolconfig is read: 1 / 0 fails when it is not on
             ("its session is read-only", "ok", "SELECT 1 / count(*) FROM pg_roles WHERE rolname = current_user AND 'default_transaction_read_only=on' = ANY(rolconfig);")],
}

# The nightly tests' login: ops_ro's probes but the extracts' and the generator's reads (migrate_202612241900): the register, no write, a read-only session
PROBES[VERIFY_RO] = [p for p in PROBES[OPS_RO] if not p[0].endswith(("which a publication extract reads", "which the published-figures generator reads"))]

for _role in (EST, PLAT):
    PROBES[_role] = PROBES[_role] + GRID_PROBES

# Every probe that creates a table names it `_probe`, and two sessions running the checkers at once would
# contend for that one name. Each process gets its own, so two runs cannot collide (IWA-150, criterion 1).
PROBE = "_probe_" + uuid.uuid4().hex[:8]
for _role in PROBES:
    PROBES[_role] = [(what, expect, sql.replace("._probe", "." + PROBE)) for what, expect, sql in PROBES[_role]]
