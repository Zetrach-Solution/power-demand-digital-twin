-- The totals behind the area-weighted PV roll-up, one row per named total: the input mass, the mass of 1 km meshes with no 500 m child, the mass on the
-- cells, the mass on cells no service area touches, the rolled-up mass, the raw-area variant (overlap over the cell's own area) and what that variant loses.
-- The same SQL as the seven INSERTs of step 3 of db/migrate_031_grid_pv_capacity.sql (there is no Python builder; the table was made by that migration),
-- reading the dbt-built cells and roll-up (pv_capacity_cell, substation_pv_area_weighted) instead of the grid tables, as pv_cell_weight does. The one
-- writer of these rows: grid.pv_rollup_report is a view over this model as the prod target builds it (migrate_067). Lands in its target's schema only
-- (dbt_dev, or dbt_prod in the Airflow DAG pgdt_dbt). A materialized view (models/schema.yml): a build refreshes it with its stored definition, so a change
-- of this SQL ships with dbt run --full-refresh -s pv_rollup_report+ (dbt/README.md).
-- Public feed-in-tariff capacity, the grid and the service-area crosswalk only: no estimate, no measured flow, no examiner statistic. The crosswalk's
-- station_key column is not read. `kids` and `cov` are the migration's temp tables _kids and _cov.
-- Each value is cast to double precision, the stored table's column type, as the INSERT's assignment does; the two input sums are exact numeric sums.
-- The notes keep the migration's text word for word; the two that name grid tables name the views over the dbt-built cells and roll-up (migrate_067).
-- `totals` is materialised once, so the last row is exactly the difference of the two rows it is computed from, as in the migration, which subtracts the
-- stored rows (tests/pv_rollup_report_loss_is_the_difference.sql).
-- The residential PV is the model pv_mesh_1km, named by ref so dbt builds it first: the rows public_data.pv_mesh_1km is a view over since migrate_066.
with kids as (
    select left(mesh_code, 8) as parent, count(*)::bigint as n
    from {{ source('grid', 'cell_500m') }}
    group by 1
),
cov as (
    select mesh_code, sum(overlap_area_m2) as covered
    from {{ source('grid', 'crosswalk_substation') }}
    group by 1
),
totals as materialized (
    select 'mesh_1km_total'::text as item,
           (select coalesce(sum(pv_res_kw), 0) from {{ ref('pv_mesh_1km') }})::double precision as pv_res_kw,
           (select coalesce(sum(pv_com_kw), 0) from {{ source('public_data', 'pv_com_mesh_1km') }})::double precision as pv_com_kw,
           'the input'::text as note
    union all
    select 'no_registry_child',
           (select coalesce(sum(r.pv_res_kw), 0) from {{ ref('pv_mesh_1km') }} r where not exists (select 1 from kids k where k.parent = r.mesh_1km))::double precision,
           (select coalesce(sum(m.pv_com_kw), 0) from {{ source('public_data', 'pv_com_mesh_1km') }} m where not exists (select 1 from kids k where k.parent = m.mesh_1km))::double precision,
           '1 km meshes with no 500 m child in the registry (cannot be placed)'
    union all
    select 'on_cells', coalesce(sum(pv_res_kw), 0)::double precision, coalesce(sum(pv_com_kw), 0)::double precision, 'grid.pv_capacity_cell'
    from {{ ref('pv_capacity_cell') }}
    union all
    select 'uncovered_cells', coalesce(sum(v.pv_res_kw), 0)::double precision, coalesce(sum(v.pv_com_kw), 0)::double precision, 'cells no station''s service area touches'
    from {{ ref('pv_capacity_cell') }} v where not exists (select 1 from cov c where c.mesh_code = v.mesh_code)
    union all
    select 'normalised_rollup', coalesce(sum(pv_res_kw), 0)::double precision, coalesce(sum(pv_com_kw), 0)::double precision, 'grid.substation_pv_area_weighted'
    from {{ ref('substation_pv_area_weighted') }}
    union all
    select 'raw_area_rollup', coalesce(sum(v.pv_res_kw * s.overlap_area_m2 / c.area_m2), 0)::double precision,
           coalesce(sum(v.pv_com_kw * s.overlap_area_m2 / c.area_m2), 0)::double precision, 'overlap / cell area: loses the uncovered part of a border cell; a diagnostic, never used'
    from {{ source('grid', 'crosswalk_substation') }} s join {{ ref('pv_capacity_cell') }} v using (mesh_code) join {{ source('grid', 'cell_500m') }} c using (mesh_code)
)
select item, pv_res_kw, pv_com_kw, note from totals
union all
select 'raw_area_border_loss', n.pv_res_kw - r.pv_res_kw, n.pv_com_kw - r.pv_com_kw, 'normalised minus raw: what the raw weighting would lose at border cells'
from totals n, totals r where n.item = 'normalised_rollup' and r.item = 'raw_area_rollup'
