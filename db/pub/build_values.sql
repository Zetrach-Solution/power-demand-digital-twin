-- Read-only: the build values the publication database records in metadata.build_definition, computed from the data (nothing typed). Counts and shares only.
-- Run as the read layer's login pgdt_ops_ro (db/migrate_202612181620), SELECT only:   docker exec -i pgdt-db psql -U pgdt_ops_ro -d lab_database -X -A -F '|' -t < build_values.sql
-- Output: rows of  name | value | unit  , the form of metadata.build_definition (run_id is added by the build). The build writes these rows with its run; a figure
-- on a page or in a document is read from them, never copied by hand (CLAUDE.md, discipline 5).
--
-- 1. Long feeder (Lead 2026-10-22: >= 4 km on each station's own register id).
--    n = inhabited 1 km meshes (population > 0) allocated to the station (canonical.mesh_substation_allocation, 8-digit mesh codes, public_data.census_mesh_1km);
--    radius = sqrt(n / pi) km, so the flag is n >= 51 at 4 km. A station with no inhabited mesh has n = 0, radius 0, and is counted, not dropped.
--    Stations: the register's stations that have an estimate (estimated_demand_fy2024), the estimate key bridged through kind = 'master' of
--    validation.station_key_map (the 5,968 basis; do not count on the engine-id basis).
--    Rows: long_feeder_radius_km (the named threshold), long_feeder_stations, long_feeder_flagged, long_feeder_flagged_pct, and per area long_feeder_flagged_<AREA> and
--    long_feeder_flagged_pct_<AREA>. The Validator counted 1,112 where the Operator counted 1,109: the build's own count is the one the legend reads.
--
-- 2. Estimate above capacity under the engine's C and under the operating capacity (Lead 2026-10-22; the pair and the readings are the Validator's ruling on Zetrach-Solution/power-grid-dt-history#800).
--    Capacities (MW), for every register station that has BOTH:
--      opcap     = lab_data.substation_master.opcap_mva read as MW, through the 'master' bridge from the estimate's key (the Validator's C);
--      engine_c  = canonical.haihen_roster: equip_mw where positive, else opcap_mw (the engine's rule), joined on name_norm = the estimate's station_id; where several
--                  roster rows share a key, the largest capacity (the engine's rule for norm2 collisions).
--      (cap_kva is not used: the engine never reads it. An earlier revision compared opcap with cap_kva / 1000; the Validator ruled that pair wrong.)
--    Two readings, both on the reverse direction of the station's FY2024 hourly net flow (demand_net_mw, of the area's champion run:
--    canonical.v_champion_run, migrate_202612250000; #2101):
--      exceeds  : the unfloored reverse headroom is below zero, C + p10(net) < 0 (the contract's exceedsCapacity; the map's mark);
--      (The any-hour reading, some hour with -net > C, is not shipped as a mark and is not a build value: the Validator's ruling on Zetrach-Solution/power-grid-dt-history#800. The first run, kept as
--      a dated record in build_values_out_2026-10-22.txt, still carries those rows.)
--    Rows, overall and per area:  above_capacity_exceeds_opcap[_AREA], above_capacity_exceeds_engine[_AREA],
--    above_capacity_exceeds_opcap_not_engine[_AREA]  (marked under the operating capacity but not under the engine C), and capacity_both_stations[_AREA].
--    The Validator's rule, fixed before the numbers: in an area the mismatch is material if the opcap-not-engine stations are more than 25 in number or more than
--    25% of the stations marked under the engine C. Where it is material the mark ships only beside the capacity-gap area note; the rows
--    above_capacity_mark_needs_gap_note_<AREA> (1 or 0) apply that rule to the counts (on the 2026-10-22 run: CHUGOKU and HOKURIKU).
BEGIN READ ONLY;
SET LOCAL statement_timeout = '15min';
WITH est AS (SELECT DISTINCT utility, station_id FROM lab_data.estimated_demand_fy2024),
reg AS (
  SELECT DISTINCT sm.utility, sm.station_id
    FROM est e
    JOIN validation.station_key_map k ON k.kind = 'master' AND k.utility = e.utility AND k.key = e.station_id
    JOIN lab_data.substation_master sm ON sm.utility = e.utility AND sm.station_id = k.src_name AND sm.node_type = 'haihen'
),
inhabited AS (
  SELECT a.utility, a.station_id, count(DISTINCT a.mesh_code) AS n
    FROM canonical.mesh_substation_allocation a
    JOIN public_data.census_mesh_1km c ON c.mesh_1km = a.mesh_code AND c.population > 0
   WHERE length(a.mesh_code) = 8
   GROUP BY 1, 2
),
radius AS (
  SELECT r.utility, r.station_id, sqrt(coalesce(i.n, 0) / pi()) AS km
    FROM reg r LEFT JOIN inhabited i ON i.utility = r.utility AND i.station_id = r.station_id
),
threshold AS (SELECT 4::numeric AS km),
lf AS (
  SELECT utility, count(*) AS stations, count(*) FILTER (WHERE km >= (SELECT km FROM threshold)) AS flagged FROM radius GROUP BY utility
),
lf_rows AS (
  SELECT 'long_feeder_radius_km' AS name, (SELECT km FROM threshold)::text AS value, 'km' AS unit
  UNION ALL SELECT 'long_feeder_stations', sum(stations)::text, 'stations' FROM lf
  UNION ALL SELECT 'long_feeder_flagged', sum(flagged)::text, 'stations' FROM lf
  UNION ALL SELECT 'long_feeder_flagged_pct', round(100.0 * sum(flagged) / sum(stations), 1)::text, 'percent' FROM lf
  UNION ALL SELECT 'long_feeder_flagged_' || utility, flagged::text, 'stations' FROM lf
  UNION ALL SELECT 'long_feeder_flagged_pct_' || utility, round(100.0 * flagged / stations, 1)::text, 'percent' FROM lf
),
cap_est AS (
  SELECT e.utility, e.station_id, percentile_cont(0.10) WITHIN GROUP (ORDER BY e.demand_net_mw) AS p10_net, min(e.demand_net_mw) AS min_net
    FROM lab_data.estimated_demand_fy2024 e
    JOIN canonical.v_champion_run c ON c.utility = e.utility AND c.run_id = e.run_id
   WHERE e.demand_net_mw IS NOT NULL
   GROUP BY 1, 2
),
cap_master AS (
  SELECT DISTINCT ON (k.utility, k.key) k.utility, k.key AS station_id, sm.opcap_mva AS opcap_mw
    FROM validation.station_key_map k
    JOIN lab_data.substation_master sm ON sm.utility = k.utility AND sm.station_id = k.src_name AND sm.node_type = 'haihen'
   WHERE k.kind = 'master' AND sm.opcap_mva > 0
   ORDER BY k.utility, k.key, sm.opcap_mva DESC, sm.station_id COLLATE "C"
),
cap_roster AS (
  SELECT DISTINCT ON (r.utility, r.name_norm) r.utility, r.name_norm AS station_id,
         CASE WHEN r.equip_mw > 0 THEN r.equip_mw ELSE r.opcap_mw END AS engine_c
    FROM canonical.haihen_roster r
   WHERE r.equip_mw > 0 OR r.opcap_mw > 0
   ORDER BY r.utility, r.name_norm, CASE WHEN r.equip_mw > 0 THEN r.equip_mw ELSE r.opcap_mw END DESC, r.official_code COLLATE "C"
),
both_cap AS (
  SELECT m.utility, m.station_id, m.opcap_mw, r.engine_c, e.p10_net, e.min_net
    FROM cap_master m JOIN cap_roster r USING (utility, station_id) JOIN cap_est e USING (utility, station_id)
),
marks AS (
  SELECT utility,
         (opcap_mw + p10_net < 0) AS ex_op, (engine_c + p10_net < 0) AS ex_en
    FROM both_cap
),
by_area AS (
  SELECT utility, count(*) AS n,
         count(*) FILTER (WHERE ex_op) AS ex_op, count(*) FILTER (WHERE ex_en) AS ex_en, count(*) FILTER (WHERE ex_op AND NOT ex_en) AS ex_op_not_en
    FROM marks GROUP BY utility
),
by_all AS (SELECT NULL::text AS utility, sum(n) AS n, sum(ex_op) AS ex_op, sum(ex_en) AS ex_en, sum(ex_op_not_en) AS ex_op_not_en FROM by_area),
cap_rows AS (
  SELECT v.name || coalesce('_' || t.utility, '') AS name, v.value::text AS value, 'stations' AS unit
    FROM (SELECT * FROM by_area UNION ALL SELECT * FROM by_all) t
    CROSS JOIN LATERAL (VALUES
      ('capacity_both_stations', t.n), ('above_capacity_exceeds_opcap', t.ex_op), ('above_capacity_exceeds_engine', t.ex_en),
      ('above_capacity_exceeds_opcap_not_engine', t.ex_op_not_en)) v(name, value)
),
note_rows AS (                                           -- the Validator's rule, computed here and not typed: more than 25 stations, or more than 25% of the engine-C marks
  SELECT 'above_capacity_mark_needs_gap_note_' || utility AS name, (ex_op_not_en > 25 OR ex_op_not_en > 0.25 * ex_en)::int::text AS value, 'flag' AS unit FROM by_area
)
SELECT name, value, unit FROM (SELECT * FROM lf_rows UNION ALL SELECT * FROM cap_rows UNION ALL SELECT * FROM note_rows) x ORDER BY name COLLATE "C";
ROLLBACK;
