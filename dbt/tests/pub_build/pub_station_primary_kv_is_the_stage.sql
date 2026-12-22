-- What pub.station serves as the primary voltage of the run being built is the stage's, no more and no less (#1504): the symmetric difference over
-- (station_key, primary_kv), one row per differing row, and one row if the run holds another number of stations than the stage (the merge adds none).
{%- set run_id = env_var(var('pub_target').run_id_var, '') %}

with served as (
    select station_key, primary_kv from {{ ref('pub_station_primary_kv') }} where run_id = '{{ run_id }}'
),

staged as (
    select station_key, primary_kv from {{ ref('stg_pub__station_primary_kv') }}
),

served_only as (select * from served except select * from staged),

staged_only as (select * from staged except select * from served)

select 'served, not in the export' as problem, station_key, primary_kv from served_only
union all
select 'in the export, not served', station_key, primary_kv from staged_only
union all
select 'the run holds another number of stations than the export', null, null
where (select count(*) from served) <> (select count(*) from staged)
