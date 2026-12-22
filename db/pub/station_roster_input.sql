-- Read-only: the database facts the station roster needs, dbt's source pub_inputs.station_roster (dbt/models/pub_build/pub_build.yml), on the published 5,968 register basis.
-- Run as the read layer's login pgdt_ops_ro (db/migrate_202612181620), SELECT only, and write the output where dbt's target pub can read it (PGDT_state, never a
-- served folder); PGDT_PUB_ROSTER_INPUT names that file to dbt (RUNBOOK.md, the pub build):
--   docker exec -i pgdt-db psql -U pgdt_ops_ro -d lab_database -X -A -t < station_roster_input.sql > station_roster_input.jsonl
-- One JSON object per line, one per REGISTER station, in unit order (utility, then station id, byte order):
--   key         UTILITY/station_id, the register's own station id (the bridge's src_name). THE station key of the publication database; not the engine id and not
--               the "utility:station_id" of a comment in migrate_pub_002 (a migration is never edited once it can have been applied).
--   utility     the area code.
--   name        the register's name (station_name, else the station id: the tier file's rule).
--   opcap_mva   the register's operating capacity, read as MW; null when it is missing or not positive.
--   layer       the estimate's source layer of the station: z1, z1s or z2 (lab_data.estimated_demand_fy2024.src, max over the station's rows, the rule of gen_key_numbers.py).
--   neg_gross   true when total demand (demand_gross_mw) is below zero in any FY2024 hour of the published stage 2 runs: the third condition of the Validator's
--               eligibility filter (eligibility_filter_2026-10-22.md). Derived here from the estimate, because no per-station flag is stored.
-- Basis: est -> validation.station_key_map (kind = 'master') -> lab_data.substation_master (node_type = 'haihen'), exactly as the 5,968 count is made. The estimate is
-- keyed on the engine id (norm2); a register station that shares an engine id with another (a norm2 collision) gets that engine id's layer and flag, which is how the
-- tier file treats it as well. Where the bridge is one-to-many (one register station, several estimate keys) the register station keeps the smallest estimate key in
-- byte order, the same rule as station_primary_kv_input.sql, so the layer and the negative-demand flag it takes never depend on row order. Published runs only: lab_data.estimation_run.is_published, run_id like stage2_pvaware_fy2024_%.
--   series_fallback  true when the station has no series of its own because the engine gave it the covariate-less fallback (the Validator's ruling of 2026-10-23,
--               headroom_ruling_2026-10-22.md addendum section 3): layer z2, AND no row in canonical.mesh_substation_allocation for the register station (utility and the
--               register station id, the join build_values.sql uses for the radius), AND a PV estimate of zero in every hour of the published runs. The tier file does not
--               change. The loader prints how many there are per area (46 expected: TEPCO 31, KANSAI 10, OKINAWA 3, CHUGOKU 1, KYUSHU 1).
--   radius_km   the equivalent territory radius, sqrt(n / pi), n = the inhabited 1 km meshes (public_data.census_mesh_1km, population > 0) allocated to the station
--               (canonical.mesh_substation_allocation, 8-digit mesh codes); a station with no inhabited mesh has n = 0 and radius 0 and is kept. Public geometry only:
--               territory_radius.csv of the exploration lane is never read. The headroom loader flags radius_km >= the build definition long_feeder_radius_km, which
--               build_values.sql records with the same definition.
-- The tier (T1, T2, T3), the series state (own, shared, not available) and the municipality are NOT read here: they come from the tier file and the municipality file,
-- which the loader reads (the tier file is read at build time and never served).
BEGIN READ ONLY;
SET LOCAL statement_timeout = '30min';
WITH runs AS (
  SELECT run_id FROM lab_data.estimation_run WHERE run_id LIKE 'stage2_pvaware_fy2024_%' AND is_published
),
est AS (
  SELECT e.utility, e.station_id, max(e.src) AS src, bool_or(e.demand_gross_mw < 0) AS neg_gross, bool_and(coalesce(e.pv_mw, 0) = 0) AS pv_zero
    FROM lab_data.estimated_demand_fy2024 e JOIN runs r ON r.run_id = e.run_id
   GROUP BY e.utility, e.station_id
),
reg AS (
  SELECT DISTINCT ON (sm.utility, sm.station_id) sm.utility, sm.station_id, sm.station_name, sm.opcap_mva, e.src, e.neg_gross,
         (e.src = 'z2' AND e.pv_zero AND NOT EXISTS (SELECT 1 FROM canonical.mesh_substation_allocation a WHERE a.utility = sm.utility AND a.station_id = sm.station_id)) AS series_fallback
    FROM est e
    JOIN validation.station_key_map k ON k.kind = 'master' AND k.utility = e.utility AND k.key = e.station_id
    JOIN lab_data.substation_master sm ON sm.utility = e.utility AND sm.station_id = k.src_name AND sm.node_type = 'haihen'
   ORDER BY sm.utility, sm.station_id, e.station_id COLLATE "C"
),
-- Assumption: public_data.census_mesh_1km holds one row per 1 km mesh, so counting DISTINCT mesh_code over the allocation counts inhabited meshes once. build_values.sql
-- (the long-feeder count the legend reads) uses the same definition; the headroom loader's flagged-count check stops the first live run if the two ever disagree.
inhabited AS (
  SELECT a.utility, a.station_id, count(DISTINCT a.mesh_code) AS n
    FROM canonical.mesh_substation_allocation a
    JOIN public_data.census_mesh_1km c ON c.mesh_1km = a.mesh_code AND c.population > 0
   WHERE length(a.mesh_code) = 8
   GROUP BY 1, 2
)
SELECT json_build_object('key', g.utility || '/' || g.station_id, 'utility', g.utility, 'name', coalesce(g.station_name, g.station_id),
                         'opcap_mva', CASE WHEN g.opcap_mva > 0 THEN g.opcap_mva END, 'layer', g.src, 'neg_gross', coalesce(g.neg_gross, false),
                         'series_fallback', coalesce(g.series_fallback, false), 'radius_km', sqrt(coalesce(i.n, 0) / pi()))::text
  FROM reg g LEFT JOIN inhabited i ON i.utility = g.utility AND i.station_id = g.station_id
 ORDER BY g.utility COLLATE "C", g.station_id COLLATE "C";
ROLLBACK;
