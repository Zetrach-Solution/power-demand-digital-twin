-- Certified PV capacity (kW) rolled up from the 500 m cells to each substation's service area by overlap area, normalised by the cell's covered share so a
-- cell's value is conserved. The headroom's PV input. The same SQL as the INSERT of db/migrate_031_grid_pv_capacity.sql (step 2; there is no Python
-- builder), reading the dbt-built cells (pv_capacity_cell) instead of grid.pv_capacity_cell. The one writer of these rows: grid.substation_pv_area_weighted
-- is a view over this model as the prod target builds it (migrate_067). Lands in its target's schema only (dbt_dev, or dbt_prod in the Airflow DAG pgdt_dbt).
-- A materialized view (models/schema.yml): a build refreshes it with its stored definition, so a change of this SQL ships with
-- dbt run --full-refresh -s substation_pv_area_weighted+ (dbt/README.md). `cv` is the migration's temp table _cov: the sum of a cell's overlaps over all stations.
-- The sums are of double precision values grouped by station, so their last digits depend on the order the rows are added in. migrate_067 compared them
-- with the stored table to the strangler macro's relative tolerance of 1e-12 (macros/strangler.sql) before the swap; only a difference above it was a finding.
with cv as (
    select mesh_code, sum(overlap_area_m2) as covered
    from {{ source('grid', 'crosswalk_substation') }}
    group by 1
)
select s.utility, s.station_id, max(s.station_key) as station_key,
       sum(v.pv_res_kw * s.overlap_area_m2 / cv.covered) as pv_res_kw,
       sum(v.pv_com_kw * s.overlap_area_m2 / cv.covered) as pv_com_kw,
       sum((v.pv_res_kw + v.pv_com_kw) * s.overlap_area_m2 / cv.covered) as pv_total_kw
from {{ source('grid', 'crosswalk_substation') }} s
join {{ ref('pv_capacity_cell') }} v using (mesh_code)
join cv using (mesh_code)
group by s.utility, s.station_id
