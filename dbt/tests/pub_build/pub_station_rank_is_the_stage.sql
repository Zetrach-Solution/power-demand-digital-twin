-- What pub.station_rank and pub_internal.station_rank_strict serve for the run being built is the stage's, no more and no less (#1598): the symmetric
-- difference over the set, the station and the rank's md5, one row per differing station, as the retired loader compared them inside the database.
{{ config(tags=['pub_after_series']) }}
{%- set run_id = env_var(var('pub_target').run_id_var, '') %}

with served as (
    select 'member' as rank_set, station_key, md5(rank) as rank_md5 from {{ ref('pub_station_rank') }} where run_id = '{{ run_id }}'
    union all
    select 'strict', station_key, md5(rank) from {{ ref('pub_station_rank_strict') }} where run_id = '{{ run_id }}'
),

staged as (
    select rank_set, station_key, md5(rank) as rank_md5 from {{ ref('stg_pub__station_rank') }}
)

select 'station_rank: served, not staged' as problem, rank_set, station_key from (select * from served except select * from staged)
union all
select 'station_rank: staged, not served', rank_set, station_key from (select * from staged except select * from served)
