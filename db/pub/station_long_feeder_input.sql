-- Read-only: each register station's equivalent territory radius, for pub.station_headroom.long_feeder_likely (db/pub/load_headroom.py), on the published 5,968 register basis.
-- Run as the read layer's login pgdt_ops_ro (db/migrate_202612181620), SELECT only, and write the output where the loader can read it (PGDT_state, never a served folder):
--   docker exec -i pgdt-db psql -U pgdt_ops_ro -d lab_database -X -A -t < station_long_feeder_input.sql > station_long_feeder_input.jsonl
-- One JSON object per line, one per REGISTER station, in unit order (utility, then station id, byte order):
--   key           UTILITY/station_id, the register's own station id (the bridge's src_name): the station key of the publication database, as in station_roster_input.sql.
--   radius_km     sqrt(n / pi), n = the inhabited 1 km meshes (public_data.census_mesh_1km, population > 0) allocated to the station (canonical.mesh_substation_allocation, 8-digit
--                 mesh codes); a station with no inhabited mesh has n = 0 and radius 0 and is kept. Public geometry only: territory_radius.csv of the exploration lane is never read.
--   threshold_km  the threshold this file was made with (the Lead's 4 km, 2026-10-22). It is the same definition as build_values.sql's `threshold`, which records it as the build
--                 definition long_feeder_radius_km; the loader stops if the two differ. It decides nothing here: the loader flags radius_km >= the build's recorded threshold.
-- Basis and the one-to-many rule are those of build_values.sql (est -> validation.station_key_map kind = 'master' -> lab_data.substation_master, node_type = 'haihen'); the
-- estimate key is the smallest in byte order, so the flag never depends on row order.
BEGIN READ ONLY;
SET LOCAL statement_timeout = '30min';
WITH est AS (SELECT DISTINCT utility, station_id FROM lab_data.estimated_demand_fy2024),
reg AS (
  SELECT DISTINCT sm.utility, sm.station_id
    FROM est e
    JOIN validation.station_key_map k ON k.kind = 'master' AND k.utility = e.utility AND k.key = e.station_id
    JOIN lab_data.substation_master sm ON sm.utility = e.utility AND sm.station_id = k.src_name AND sm.node_type = 'haihen'
),
-- Assumption: public_data.census_mesh_1km holds one row per 1 km mesh, so counting DISTINCT mesh_code over the allocation counts inhabited meshes once. build_values.sql
-- (the long-feeder count the legend reads) uses the same definition; the loader's flagged-count check stops the first live run if the two ever disagree.
inhabited AS (
  SELECT a.utility, a.station_id, count(DISTINCT a.mesh_code) AS n
    FROM canonical.mesh_substation_allocation a
    JOIN public_data.census_mesh_1km c ON c.mesh_1km = a.mesh_code AND c.population > 0
   WHERE length(a.mesh_code) = 8
   GROUP BY 1, 2
),
threshold AS (SELECT 4::numeric AS km)
SELECT json_build_object('key', r.utility || '/' || r.station_id, 'radius_km', sqrt(coalesce(i.n, 0) / pi()), 'threshold_km', (SELECT km FROM threshold))::text
  FROM reg r LEFT JOIN inhabited i ON i.utility = r.utility AND i.station_id = r.station_id
 ORDER BY r.utility COLLATE "C", r.station_id COLLATE "C";
ROLLBACK;
