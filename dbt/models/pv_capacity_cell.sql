-- Certified PV capacity on the 500 m grid (kW): each 1 km mesh's capacity divided equally among its 500 m children in grid.cell_500m (areal weighting,
-- homogeneous inside the mesh). Residential from public_data.pv_mesh_1km, commercial from public_data.pv_com_mesh_1km.
-- The same SQL as the INSERT of db/migrate_031_grid_pv_capacity.sql (step 1; there is no Python builder, the table was made by that migration).
-- The one writer of these rows: grid.pv_capacity_cell is a view over this model as the prod target builds it (migrate_067), which found the two equal on
-- every column before the swap. Lands in its target's schema only (dbt_dev, or dbt_prod in the Airflow DAG pgdt_dbt). A materialized view (models/schema.yml):
-- a build refreshes it with its stored definition, so a change of this SQL ships with dbt run --full-refresh -s pv_capacity_cell+ (dbt/README.md).
-- `kids` is the migration's temp table _kids: how many 500 m children each 1 km parent has in the registry.
-- The residential PV is the model pv_mesh_1km, named by ref so dbt builds it first: the rows public_data.pv_mesh_1km is a view over since migrate_066.
with kids as (
    select left(mesh_code, 8) as parent, count(*)::bigint as n
    from {{ source('grid', 'cell_500m') }}
    group by 1
)
select c.mesh_code,
       coalesce(r.pv_res_kw, 0)::double precision / k.n as pv_res_kw,
       coalesce(m.pv_com_kw, 0)::double precision / k.n as pv_com_kw
from {{ source('grid', 'cell_500m') }} c
join kids k on k.parent = left(c.mesh_code, 8)
left join {{ ref('pv_mesh_1km') }} r on r.mesh_1km = left(c.mesh_code, 8)
left join {{ source('public_data', 'pv_com_mesh_1km') }} m on m.mesh_1km = left(c.mesh_code, 8)
where r.mesh_1km is not null or m.mesh_1km is not null
