-- Each 500 m cell's utility area: the utility whose stations' service-area polygons cover the largest share of the cell, a tie going to the lower name.
-- The same SQL as the last INSERT of db/migrate_027_grid_crosswalks.sql (there is no Python builder; the table was made by that migration), reading the
-- declared crosswalk source. The one writer of these rows: grid.crosswalk_utility_area is a view over this model as the prod target builds it (migrate_069),
-- which found the two equal on both columns before the swap. Lands in its target's schema only (dbt_dev, or dbt_prod in the Airflow DAG pgdt_dbt).
-- A materialized view (models/schema.yml): a build refreshes it with its stored definition, so a change of this SQL ships with dbt run --full-refresh -s crosswalk_utility_area+ (dbt/README.md).
-- Geometry overlaps only: no estimate, no measured flow, no examiner statistic. The crosswalk's station_key column is not read.
-- `share` is a double precision sum over a cell's stations of one utility, so in a cell where two utilities cover almost the same area the winner could
-- depend on the order the overlaps are added in. tests/crosswalk_utility_area_has_no_near_tie.sql returns any such cell; migrate_069 compared the
-- utility areas exactly.
select distinct on (s.mesh_code) s.mesh_code, s.utility as utility_area
from (
    select mesh_code, utility, sum(overlap_area_m2) as share
    from {{ source('grid', 'crosswalk_substation') }}
    group by mesh_code, utility
) s
order by s.mesh_code, s.share desc, s.utility
