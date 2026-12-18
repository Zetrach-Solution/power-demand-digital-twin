-- How much certified PV capacity the area-weighted roll-up puts on a different substation than the register allocation (one mesh, one substation,
-- canonical.mesh_substation_allocation) did, one row per class of 1 km mesh: straddling (its 500 m children have different main substations); not
-- straddling, in three kinds; or not in the register allocation. The same SQL as step 4 of db/migrate_031_grid_pv_capacity.sql (there is no Python builder;
-- the table was made by that migration). The one writer of these rows: grid.pv_rollup_movement is a view over this model as the prod target builds it
-- (migrate_067). Lands in its target's schema only (dbt_dev, or dbt_prod in the Airflow DAG pgdt_dbt). A materialized view (models/schema.yml): a build
-- refreshes it with its stored definition, so a change of this SQL ships with dbt run --full-refresh -s pv_rollup_movement+ (dbt/README.md).
-- Public feed-in-tariff capacity, the grid, the service-area crosswalk and the register allocation only: no estimate, no measured flow, no examiner statistic.
-- The crosswalk's station_key column is not read. Like the migration, it reads the 1 km capacity tables and the grid, not the cells or the roll-up.
-- `kids`, `cov`, `cell_main`, `cell_nsub`, `parent_class` and `parent_share` are the migration's temp tables of the same names with a leading underscore.
-- One change of form, not of value: the migration reads a mesh's `stay` (the share of it the area weighting leaves on the substation the register
-- allocation chose) with a correlated subquery, sum(ps.share) over _parent_share; here it is a left join on the same three columns. _parent_share's
-- primary key is (parent, utility, station_id), and parent_share is grouped by those columns, so the join finds at most one row and its share is that
-- sum; where there is no row, both forms give 0. Measured read only on pgdt-db (2026-11-27), the correlated form ran for over 16 minutes and the join
-- form for seconds.
-- The four capacities are double precision sums over meshes that arrive in no fixed order, so their last digits can differ between two builds of the
-- same rows. migrate_067 compared them with the stored table to the strangler macro's relative tolerance of 1e-12 (macros/strangler.sql) before the swap;
-- class and meshes exactly.
-- The class labels keep the migration's text word for word: in them, "old allocation" is the register allocation, "old station" the substation it chose and
-- "main station" the children's main substation.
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
cell_main as (
    select distinct on (mesh_code) mesh_code, left(mesh_code, 8) as parent, utility, station_id
    from {{ source('grid', 'crosswalk_substation') }} order by mesh_code, overlap_area_m2 desc, utility, station_id
),
cell_nsub as (
    select mesh_code, count(*) as n from {{ source('grid', 'crosswalk_substation') }} group by 1
),
parent_class as (
    select m.parent, count(distinct (m.utility, m.station_id)) as n_main,
           min(m.utility) as main_utility, min(m.station_id) as main_station,
           max(n.n) as max_stations_per_cell
    from cell_main m join cell_nsub n using (mesh_code) group by 1
),
parent_share as (
    select left(s.mesh_code, 8) as parent, s.utility, s.station_id, sum(s.overlap_area_m2 / cv.covered) / k.n as share
    from {{ source('grid', 'crosswalk_substation') }} s join cov cv using (mesh_code) join kids k on k.parent = left(s.mesh_code, 8)
    group by 1, 2, 3, k.n
),
m as (
    select u.mesh_1km, coalesce(p.pv_res_kw, 0)::double precision as res, coalesce(c.pv_com_kw, 0)::double precision as com,
           (a.mesh_code is not null) as in_old,
           coalesce(pc.n_main, 1) as n_main,
           (a.utility is distinct from pc.main_utility or a.station_id is distinct from pc.main_station) as old_is_not_main,
           coalesce(pc.max_stations_per_cell, 1) as max_cell_stations,
           coalesce(ps.share, 0) as stay
    from (select mesh_1km from {{ ref('pv_mesh_1km') }} union select mesh_1km from {{ source('public_data', 'pv_com_mesh_1km') }}) u
    left join {{ ref('pv_mesh_1km') }} p using (mesh_1km)
    left join {{ source('public_data', 'pv_com_mesh_1km') }} c using (mesh_1km)
    left join {{ source('canonical', 'mesh_substation_allocation') }} a on a.mesh_code = u.mesh_1km
    left join parent_class pc on pc.parent = u.mesh_1km
    left join parent_share ps on ps.parent = u.mesh_1km and ps.utility = a.utility and ps.station_id = a.station_id
    where exists (select 1 from kids k where k.parent = u.mesh_1km)
)
select case when not in_old then 'not in the old allocation'
            when n_main > 1 then 'straddling'
            when old_is_not_main then 'not straddling: the old station is not the children''s main station'
            when max_cell_stations > 1 then 'not straddling: a child cell is shared with another station'
            else 'not straddling: every child cell lies wholly in the old station' end as class,
       count(*) as meshes, sum(res) as pv_res_kw, sum(res * (1 - stay)) as pv_res_moved, sum(com) as pv_com_kw, sum(com * (1 - stay)) as pv_com_moved
from m group by 1
