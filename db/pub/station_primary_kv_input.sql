-- Read-only: the primary-voltage export, dbt's source pub_inputs.station_primary_kv (dbt/models/pub_build/pub_build.yml), on the published 5,968 register basis.
-- Run as the read layer's login pgdt_ops_ro (db/migrate_202612181620), SELECT only, and write the output where dbt's target pub can read it (PGDT_state, never a
-- served folder); PGDT_PUB_PRIMARY_KV_INPUT names that file to dbt (RUNBOOK.md, the pub build):
--   docker exec -i pgdt-db psql -U pgdt_ops_ro -d lab_database -X -A -t < station_primary_kv_input.sql > station_primary_kv_input.jsonl
-- One JSON object per line, one per REGISTER station, in unit order (utility, then station id, byte order): {"key", "pri_kv"}.
--   key    : UTILITY/station_id, the register's own station id (the bridge's src_name), the same key the service-area input uses.
--   pri_kv : the roster's primary-voltage TEXT as it is (canonical.haihen_roster.pri_kv), or null. It is NOT parsed here: "110kV/66kV" and the roster's words for
--            unknown are the stage's to turn into a number or a null (dt/publish/station_search.parse_primary_kv), so that the rule lives in one tested place.
-- Never substation_master.voltage_kv: for 2,060 stations it holds 6 or 7 where the roster's primary is 22 kV or more (Validator, Zetrach-Solution/power-grid-dt-history#821).
-- Basis: est -> validation.station_key_map (kind = 'master') -> lab_data.substation_master (node_type = 'haihen'), exactly as the 5,968 count is made. The roster
-- is reached the way the engine and build_values.sql reach it: name_norm = the estimate's station_id; where several roster rows share a key, the one with the
-- largest capacity (equip_mw where positive, else opcap_mw), then the smallest official_code in byte order, so the choice never depends on row order.
-- Where the bridge is one-to-many (one register station, several estimate keys), the register station keeps the smallest estimate key in byte order, so the roster row
-- it is joined to, and the pri_kv published, are the same on every run (Reviewer, Zetrach-Solution/power-grid-dt-history#823).
BEGIN READ ONLY;
SET LOCAL statement_timeout = '10min';
WITH est AS (SELECT DISTINCT utility, station_id FROM lab_data.estimated_demand_fy2024),
reg AS (
  SELECT DISTINCT ON (sm.utility, sm.station_id) sm.utility, sm.station_id, e.station_id AS est_key
    FROM est e
    JOIN validation.station_key_map k ON k.kind = 'master' AND k.utility = e.utility AND k.key = e.station_id
    JOIN lab_data.substation_master sm ON sm.utility = e.utility AND sm.station_id = k.src_name AND sm.node_type = 'haihen'
   ORDER BY sm.utility, sm.station_id, e.station_id COLLATE "C"
),
roster AS (
  SELECT DISTINCT ON (r.utility, r.name_norm) r.utility, r.name_norm, r.pri_kv
    FROM canonical.haihen_roster r
   ORDER BY r.utility, r.name_norm, CASE WHEN r.equip_mw > 0 THEN r.equip_mw ELSE r.opcap_mw END DESC NULLS LAST, r.official_code COLLATE "C"
)
SELECT json_build_object('key', g.utility || '/' || g.station_id, 'pri_kv', r.pri_kv)::text
  FROM reg g LEFT JOIN roster r ON r.utility = g.utility AND r.name_norm = g.est_key
 ORDER BY g.utility COLLATE "C", g.station_id COLLATE "C";
ROLLBACK;
