-- What pub.station_typical serves for the run being built is the stage's, no more and no less (#1569): the symmetric difference over the six columns the
-- model writes, one row per differing row. The arrays compare value for value as float32.
{{ config(tags=['pub_after_series']) }}
{%- set run_id = env_var(var('pub_target').run_id_var, '') %}
{%- set columns = ['station_key', 'month', 'daytype', 'net', 'gross', 'pv'] %}

with served as (
    select {{ columns | join(', ') }} from {{ ref('pub_station_typical') }} where run_id = '{{ run_id }}'
),

staged as (
    select {{ columns | join(', ') }} from {{ ref('stg_pub__station_typical') }}
)

select 'pub.station_typical: served, not staged' as problem, station_key, month, daytype from (select * from served except select * from staged)
union all
select 'pub.station_typical: staged, not served', station_key, month, daytype from (select * from staged except select * from served)
