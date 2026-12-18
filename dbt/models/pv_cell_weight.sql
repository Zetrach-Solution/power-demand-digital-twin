-- A 500 m cell's share of its utility area's certified PV capacity. The same SQL as the INSERT of step 1 of db/migrate_033_pv_weights.sql (there is
-- no Python builder; the table was made by that migration), reading the dbt-built cells (pv_capacity_cell) instead of grid.pv_capacity_cell, as
-- substation_pv_area_weighted does. The one writer of these rows: grid.pv_cell_weight is a view over this model as the prod target builds it (migrate_069).
-- Lands in its target's schema only (dbt_dev, or dbt_prod in the Airflow DAG pgdt_dbt). A materialized view (models/schema.yml): a build refreshes it with
-- its stored definition, so a change of this SQL ships with dbt run --full-refresh -s pv_cell_weight+ (dbt/README.md). As a materialized view it depends
-- on the model pv_capacity_cell, so a full refresh of that relation drops this one with it: pv_capacity_cell+ rebuilds both.
-- Public feed-in-tariff capacity and the service-area crosswalk only: neither the owner's pv1 tables nor anything fitted to an examiner statistic.
-- `cov` is the sum of a cell's overlaps over all stations; `inarea` the part of the cell's capacity inside each utility area; `tot` the area's total.
-- cap_kw and w_cell are double precision sums over rows that arrive in no fixed order, so their last digits can differ between two builds of the
-- same rows. migrate_069 compared them with the stored table to the strangler macro's relative tolerance of 1e-12 (macros/strangler.sql) before the swap;
-- the keys and the three label columns exactly.
-- basis_source keeps the migration's text word for word; the cells it names, grid.pv_capacity_cell, are a view over the model pv_capacity_cell since migrate_067.
with cov as (
    select mesh_code, sum(overlap_area_m2) as covered
    from {{ source('grid', 'crosswalk_substation') }}
    group by 1
),
inarea as (
    select s.utility as utility_area, s.mesh_code,
           sum((v.pv_res_kw + v.pv_com_kw) * s.overlap_area_m2 / cov.covered) as cap_kw
    from {{ source('grid', 'crosswalk_substation') }} s
    join {{ ref('pv_capacity_cell') }} v using (mesh_code)
    join cov using (mesh_code)
    group by 1, 2
),
tot as (
    select utility_area, sum(cap_kw) as total
    from inarea
    group by 1
)
select i.utility_area, i.mesh_code, i.cap_kw,
       case when t.total > 0 then i.cap_kw / t.total end as w_cell,
       '1km'::text as native_resolution,
       (case when t.total > 0 then 'equal_split' else 'undefined_zero_weight' end)::text as derivation,
       'public_data.pv_mesh_1km + pv_com_mesh_1km (FIT capacity), grid.pv_capacity_cell'::text as basis_source
from inarea i
join tot t using (utility_area)
