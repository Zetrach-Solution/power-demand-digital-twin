-- Each distribution substation's JIS regional mesh code: mesh_1km (8 digits) and mesh_500m (9 digits). A deterministic function of the station's
-- latitude and longitude in the register, written in SQL (floor on floats). The one writer of these rows: canonical.substation_mesh is a view over this
-- model as the prod target builds it (migrate_064). Lands in its target's schema only (dbt_dev, or dbt_prod in the Airflow DAG pgdt_dbt). A materialized
-- view (models/schema.yml): a build refreshes it with its stored definition, so a change of this SQL ships with dbt run --full-refresh -s substation_mesh+ (dbt/README.md).
select utility, station_id, left(m9, 8) as mesh_1km, m9 as mesh_500m
from (
    select utility, station_id,
           lpad(p::int::text, 2, '0') || lpad(u::int::text, 2, '0') || q::int || w::int || r::int || s::int
             || ((case when a3 >= 0.25 then 3 else 1 end) + (case when f3 >= 0.375 then 1 else 0 end)) as m9
    from (
        select *, a2 - r * 0.5 as a3, f2 - s * 0.75 as f3
        from (
            select *, floor(a2 / 0.5) as r, floor(f2 / 0.75) as s
            from (
                select *, a - q * 5.0 as a2, fmin - w * 7.5 as f2
                from (
                    select *, floor(a / 5.0) as q, floor(fmin / 7.5) as w
                    from (
                        select utility, station_id, floor(lat60 / 40.0) as p, lat60 - floor(lat60 / 40.0) * 40.0 as a,
                               floor(lon - 100) as u, (lon - 100 - floor(lon - 100)) * 60.0 as fmin
                        from (select utility, station_id, lat::float8 * 60.0 as lat60, lon::float8 as lon
                              from {{ source('estimates', 'substation_master') }}
                              where node_type = 'haihen' and lon is not null) s0
                    ) s1
                ) s2
            ) s3
        ) s4
    ) s5
) s6
