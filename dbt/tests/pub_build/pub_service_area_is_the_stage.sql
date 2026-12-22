-- What pub.service_area serves for the run being built is the stage's, no more and no less (#1580): the symmetric difference over the five columns the
-- model writes, one row per differing row. The geometry compares as a JSON value: both sides go through DuckDB's json(), which drops the spacing jsonb
-- prints, and the stage writes each object's keys in jsonb's order (type, then coordinates), so neither spacing nor key order reads as a difference. The
-- JSON null of a unit with no geometry compares as the text null. Every other column compares exactly.
{%- set run_id = env_var(var('pub_target').run_id_var, '') %}
{%- set columns = 'station_key, cast(json(geometry) as varchar) as geometry, label_lon, label_lat, frame_col' %}

with served as (
    select {{ columns }} from {{ ref('pub_service_area') }} where run_id = '{{ run_id }}'
),

staged as (
    select {{ columns }} from {{ ref('stg_pub__service_area') }}
)

select 'pub.service_area: served, not staged' as problem, station_key from (select * from served except select * from staged)
union all
select 'pub.service_area: staged, not served', station_key from (select * from staged except select * from served)
