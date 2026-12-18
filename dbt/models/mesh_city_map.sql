-- Which city each 1 km mesh cell belongs to (the N03 administrative boundaries): the cell's centroid inside a city polygon ('contains'); a cell whose
-- centroid is in no polygon (coastal cells) takes the nearest city ('nearest'). city_key is the prefecture name followed by the city name, so a
-- designated city's wards share the city's key. The one writer of these rows: canonical.mesh_city_map is a view over this model as the prod target
-- builds it (migrate_066), and the four columns are text, as that table's were. Both inputs are pinned (tests/japan_land_is_the_pinned_polygon.sql
-- beside them: mesh_grid and admin_boundaries), and on them this recipe is exactly repeatable: no cell has centroid in two cities and no cell has two
-- cities at the same distance (tests/mesh_city_map_*). Lands in its target's schema only (dbt_dev, or dbt_prod in the Airflow DAG pgdt_dbt). A
-- materialized view (models/schema.yml): a build refreshes it with its stored definition, so a change of this SQL ships with dbt run --full-refresh -s mesh_city_map+ (dbt/README.md).
with contained as (
    select g.mesh_1km, min(a.city_code) as city_code, a.pref_name || a.city_name as city_key, 'contains'::text as method
    from {{ source('canonical_geometry', 'mesh_grid') }} g
    join {{ source('public_data_inputs', 'admin_boundaries') }} a on ST_Contains(a.geom, ST_Centroid(g.geom))
    where a.city_name is not null
    group by g.mesh_1km, a.pref_name || a.city_name
),
coastal as (
    select g.mesh_1km, x.city_code, x.city_key, 'nearest'::text as method
    from {{ source('canonical_geometry', 'mesh_grid') }} g
    cross join lateral (
        select a.city_code, a.pref_name || a.city_name as city_key
        from {{ source('public_data_inputs', 'admin_boundaries') }} a
        where a.city_name is not null
        order by a.geom <-> ST_Centroid(g.geom)
        limit 1
    ) x
    where not exists (select 1 from contained c where c.mesh_1km = g.mesh_1km)
)
select mesh_1km::text as mesh_1km, city_code::text as city_code, city_key::text as city_key, method::text as method from contained
union all
select mesh_1km::text, city_code::text, city_key::text, method::text from coastal
