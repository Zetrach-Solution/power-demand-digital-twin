-- What pub.station and pub_internal.station_internal serve for the run being built is the stages', no more and no less (#1504, #1524): the symmetric
-- difference over every column the models write, one row per differing row, and one row per table whose count of stations is not the roster's.
{%- set run_id = env_var(var('pub_target').run_id_var, '') %}
{%- set station = ['station_key', 'utility', 'name', 'municipality', 'municipality_code', 'operating_capacity_mw', 'operating_capacity_source',
                   'rank_eligible_member', 'reverse_eligible', 'primary_kv'] %}
{%- set internal = ['station_key', 'validation_tier', 'layer', 'series_basis', 'ineligible_reason', 'rank_eligible_strict', 'load_eligible', 'radius_km'] %}

with served as (
    select {{ station | join(', ') }} from {{ ref('pub_station') }} where run_id = '{{ run_id }}'
),

staged as (
    select r.{{ station[:-1] | join(', r.') }}, k.primary_kv
    from {{ ref('stg_pub__station_roster') }} as r
    left join {{ ref('stg_pub__station_primary_kv') }} as k on k.station_key = r.station_key
),

served_internal as (
    select {{ internal | join(', ') }} from {{ ref('pub_station_internal') }} where run_id = '{{ run_id }}'
),

staged_internal as (
    select {{ internal | join(', ') }} from {{ ref('stg_pub__station_roster') }}
),

differs as (
    select 'pub.station: served, not staged' as problem, station_key from (select * from served except select * from staged)
    union all
    select 'pub.station: staged, not served', station_key from (select * from staged except select * from served)
    union all
    select 'station_internal: served, not staged', station_key from (select * from served_internal except select * from staged_internal)
    union all
    select 'station_internal: staged, not served', station_key from (select * from staged_internal except select * from served_internal)
)

select problem, station_key from differs
union all
select 'pub.station holds another number of stations than the roster', null
where (select count(*) from served) <> (select count(*) from staged)
union all
select 'station_internal holds another number of stations than the roster', null
where (select count(*) from served_internal) <> (select count(*) from staged_internal)
