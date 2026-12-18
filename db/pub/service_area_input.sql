-- Read-only: the build input of the service-area resource, on the published 5,968 register basis (Lead 2026-10-22, Zetrach-Solution/power-grid-dt-history#814).
-- Run as the read layer's login pgdt_ops_ro (db/migrate_202612181620), SELECT only, and write the output where the build can read it (PGDT_state, never a served folder):
--   docker exec -i pgdt-db psql -U pgdt_ops_ro -d lab_database -X -A -t < service_area_input.sql > service_area_input.jsonl
-- One JSON object per line, one per REGISTER station, in unit order (utility, then station id, byte order): {"key", "g", "c", "lon", "lat"}.
--   key       : UTILITY/station_id, the register's own station id (the bridge's src_name).
--   g         : the station's service-area polygon as a MultiPolygon (canonical.substation_voronoi, snapped to a 0.003 degree grid and made valid, 4 decimals), or
--               null when the station has none (87 expected).
--   c         : a point on the polygon (label point), null when there is no polygon.
--   lon, lat  : the register's own coordinates (lab_data.substation_master), used for the Point of a station with no polygon.
-- Basis: est -> validation.station_key_map (kind = 'master') -> lab_data.substation_master (node_type = 'haihen'), exactly as the 5,968 count is made. The
-- voronoi polygons are keyed on the same station id, so a register station has at most one polygon and none is shared. A polygon whose station is not in
-- the register (the rest of the 6,105 crosswalk basis) never leaves this query. Nothing is subtracted anywhere.
BEGIN READ ONLY;
SET LOCAL statement_timeout = '10min';
WITH est AS (SELECT DISTINCT utility, station_id FROM lab_data.estimated_demand_fy2024),
reg AS (
  SELECT DISTINCT ON (sm.utility, sm.station_id) sm.utility, sm.station_id, sm.lon, sm.lat
    FROM est e
    JOIN validation.station_key_map k ON k.kind = 'master' AND k.utility = e.utility AND k.key = e.station_id
    JOIN lab_data.substation_master sm ON sm.utility = e.utility AND sm.station_id = k.src_name AND sm.node_type = 'haihen'
   ORDER BY sm.utility, sm.station_id, sm.node_type
),
poly AS (
  SELECT v.utility, v.station_id, ST_CollectionExtract(ST_MakeValid(ST_SnapToGrid(v.geom, 0.003)), 3) AS g
    FROM canonical.substation_voronoi v WHERE NOT ST_IsEmpty(v.geom)
)
SELECT json_build_object(
         'key', r.utility || '/' || r.station_id,
         'g', CASE WHEN p.g IS NULL OR ST_IsEmpty(p.g) THEN NULL ELSE ST_AsGeoJSON(ST_Multi(p.g), 4)::json END,
         'c', CASE WHEN p.g IS NULL OR ST_IsEmpty(p.g) THEN NULL
                   ELSE json_build_array(round(ST_X(ST_PointOnSurface(p.g))::numeric, 4), round(ST_Y(ST_PointOnSurface(p.g))::numeric, 4)) END,
         'lon', r.lon, 'lat', r.lat)::text
  FROM reg r LEFT JOIN poly p ON p.utility = r.utility AND p.station_id = r.station_id
 ORDER BY r.utility COLLATE "C", r.station_id COLLATE "C";
ROLLBACK;
